"""Extract invoice XML from PDFs, convert PDFs to PDF/A-3 and embed XML into them."""

import io
import logging
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path

import facturx
from loguru import logger
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DictionaryObject, StreamObject

from zugpferdchen import xmlsafe

# both libraries can put document content into log messages
logging.getLogger("factur-x").setLevel(logging.CRITICAL)
logging.getLogger("pypdf").setLevel(logging.CRITICAL)

PREFERRED_NAMES = ("factur-x.xml", "zugferd-invoice.xml", "xrechnung.xml")
MAX_XML = 10 * 1024 * 1024
ICC_CANDIDATES = (
    "/usr/share/color/icc/ghostscript/srgb.icc",
    "/usr/share/color/icc/sRGB.icc",
    "/usr/share/color/icc/colord/sRGB.icc",
)
PDFA_DEF = """%!
[ /_objdef {icc_PDFA} /type /stream /OBJ pdfmark
[ {icc_PDFA} << /N 3 >> /PUT pdfmark
[ {icc_PDFA} (srgb.icc) (r) file /PUT pdfmark
[ /_objdef {OutputIntent_PDFA} /type /dict /OBJ pdfmark
[ {OutputIntent_PDFA} << /Type /OutputIntent /S /GTS_PDFA1 /DestOutputProfile {icc_PDFA}
  /OutputConditionIdentifier (sRGB) >> /PUT pdfmark
[ {Catalog} << /OutputIntents [ {OutputIntent_PDFA} ] >> /PUT pdfmark
"""


class PdfError(RuntimeError):
    """A PDF cannot be read, converted or written."""


class NoEmbeddedXml(PdfError):
    """The PDF has no embedded e-invoice XML."""


def is_pdf(data: bytes) -> bool:
    """Tell whether the data has a PDF header within its first 1024 bytes.

    Args:
        data: Raw file content.

    Returns:
        True if the header was found.
    """
    return b"%PDF-" in data[:1024]


def extract_xml(data: bytes) -> bytes:
    """Return the invoice XML embedded in a PDF.

    Attachments with a well-known name are preferred over other XML attachments
    that have a recognised invoice syntax.

    Args:
        data: Raw PDF bytes.

    Returns:
        The embedded XML.

    Raises:
        NoEmbeddedXml: If there is no suitable XML attachment.
        PdfError: If the PDF cannot be read or the XML is too large.
    """
    unreadable = PdfError("Das PDF kann nicht gelesen werden (beschädigt oder verschlüsselt).")
    try:
        attachments = [a for a in PdfReader(io.BytesIO(data)).attachment_list if a.name.lower().endswith(".xml")]
    except Exception:
        raise unreadable from None
    attachments.sort(key=lambda a: a.name.lower() not in PREFERRED_NAMES)
    for attachment in attachments[:10]:
        try:
            xml = attachment.content
        except Exception:
            raise unreadable from None
        if len(xml) > MAX_XML:
            raise PdfError("Die eingebettete XML ist zu groß.")
        if attachment.name.lower() in PREFERRED_NAMES:
            return xml
        try:
            if xmlsafe.inspect(xml).syntax:
                return xml
        except xmlsafe.UnsafeXml, xmlsafe.MalformedXml:
            continue
    raise NoEmbeddedXml("Das PDF enthält keine eingebettete E-Rechnungs-XML (ZUGFeRD/Factur-X).")


def _unicode_maps(writer: PdfWriter) -> Iterator[StreamObject]:
    """Yield the ToUnicode map of every font, shared ones once."""
    seen: set[int] = set()
    for item in writer._objects:
        font = item.get_object() if item is not None else None
        if not isinstance(font, DictionaryObject) or "/ToUnicode" not in font:
            continue
        stream = font["/ToUnicode"].get_object()
        if isinstance(stream, StreamObject) and id(stream) not in seen:
            seen.add(id(stream))
            yield stream


def _replace_targets(cmap: bytes, replace: Callable[[bytes], bytes]) -> bytes:
    """Apply a function to the hex text that single character codes map to.

    Args:
        cmap: Decoded ToUnicode map.
        replace: Receives the lower-case hex digits and returns the new ones.

    Returns:
        The changed map. Ranges that count up from one text are left alone.
    """

    def target(match: re.Match[bytes]) -> bytes:
        return b"<" + replace(re.sub(rb"\s", b"", match[1]).lower()) + b">"

    def chars(block: re.Match[bytes]) -> bytes:
        return re.sub(rb"(<[^<>]*>\s*)(<[^<>]*>)", lambda m: m[1] + re.sub(rb"<([^<>]*)>", target, m[2]), block[0])

    def ranges(block: re.Match[bytes]) -> bytes:
        def entry(match: re.Match[bytes]) -> bytes:
            single = match[2].lower() == match[3].lower() or match[4].startswith(b"[")
            return match[1] + (re.sub(rb"<([^<>]*)>", target, match[4]) if single else match[4])

        return re.sub(rb"(<([^<>]*)>\s*<([^<>]*)>\s*)(<[^<>]*>|\[[^\]]*\])", entry, block[0])

    cmap = re.sub(rb"beginbfchar.*?endbfchar", chars, cmap, flags=re.DOTALL)
    return re.sub(rb"beginbfrange.*?endbfrange", ranges, cmap, flags=re.DOTALL)


def _rewrite_maps(data: bytes, replace: Callable[[bytes], bytes]) -> bytes:
    """Apply a function to the targets in all ToUnicode maps of a PDF."""
    writer = PdfWriter(clone_from=io.BytesIO(data))
    for stream in _unicode_maps(writer):
        stream.set_data(_replace_targets(stream.get_data(), replace))
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _hide_ligatures(data: bytes) -> tuple[bytes, dict[bytes, bytes]]:
    """Replace texts of several characters in the ToUnicode maps by private-use characters.

    Args:
        data: Raw PDF bytes.

    Returns:
        The changed PDF and the original texts by placeholder; no placeholders if there is nothing to hide.
    """
    targets: set[bytes] = set()

    def collect(text: bytes) -> bytes:
        targets.add(text)
        return text

    for stream in _unicode_maps(PdfWriter(clone_from=io.BytesIO(data))):
        _replace_targets(stream.get_data(), collect)
    # every second code, so that gs cannot merge neighbours into a range
    free = (code for code in (b"%04x" % n for n in range(0xE000, 0xF900, 2)) if code not in targets)
    hidden = dict(zip(sorted(t for t in targets if len(t) > 4), free, strict=False))
    if not hidden:
        return data, {}
    return _rewrite_maps(data, lambda text: hidden.get(text, text)), {code: text for text, code in hidden.items()}


def convert_to_pdfa3(data: bytes, timeout: int = 120) -> bytes:
    """Convert a PDF to PDF/A-3 and keep the text of ligatures searchable.

    Args:
        data: Raw PDF bytes.
        timeout: Timeout in seconds of one Ghostscript run.

    Returns:
        The PDF/A-3 bytes, without previously embedded files.

    Raises:
        PdfError: If there is no sRGB ICC profile or the conversion fails.
    """
    # pdfwrite of gs 10.05 and 10.06 drops ToUnicode entries with more than one character
    try:
        prepared, hidden = _hide_ligatures(data)
        if hidden:
            return _rewrite_maps(_ghostscript(prepared, timeout), lambda text: hidden.get(text, text))
    except Exception:
        logger.warning("Ligatures are not kept, converting the original PDF")
    return _ghostscript(data, timeout)


def _ghostscript(data: bytes, timeout: int) -> bytes:
    """Convert a PDF to PDF/A-3 with Ghostscript.

    Args:
        data: Raw PDF bytes.
        timeout: Ghostscript timeout in seconds.

    Returns:
        The PDF/A-3 bytes, without previously embedded files.

    Raises:
        PdfError: If there is no sRGB ICC profile or the conversion fails.
    """
    icc = next((p for p in ICC_CANDIDATES if Path(p).is_file()), None)
    if icc is None:
        raise PdfError("Kein sRGB-ICC-Profil gefunden.")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        # gs SAFER only reads the ICC profile from the working directory
        shutil.copyfile(icc, work / "srgb.icc")
        (work / "PDFA_def.ps").write_text(PDFA_DEF)
        (work / "input.pdf").write_bytes(data)
        command = [
            "gs",
            "-dSAFER",
            "--permit-file-read=srgb.icc",
            "-dPDFA=3",
            "-dBATCH",
            "-dNOPAUSE",
            "-dQUIET",
            "-sColorConversionStrategy=RGB",
            "-sDEVICE=pdfwrite",
            "-dPDFACompatibilityPolicy=1",
            "-dPreserveEmbeddedFiles=false",
            "-dPDFSTOPONERROR",
            "-sOutputFile=output.pdf",
            "PDFA_def.ps",
            "input.pdf",
        ]
        try:
            done = subprocess.run(
                command,
                cwd=work,
                check=True,
                timeout=timeout,
                capture_output=True,
                env={"PATH": "/usr/local/bin:/usr/bin:/bin", "TMPDIR": tmp},
            )
        except subprocess.TimeoutExpired:
            raise PdfError("Die PDF/A-Konvertierung hat zu lange gedauert.") from None
        except subprocess.CalledProcessError, OSError:
            raise PdfError("Ghostscript kann das PDF nicht konvertieren (beschädigt oder verschlüsselt?).") from None
        output = work / "output.pdf"
        # gs exits 0 when it gives up on PDF/A
        if b"PDF/A processing aborted" in done.stdout + done.stderr:
            raise PdfError("Ghostscript konnte kein PDF/A-3 erzeugen.")
        if not output.is_file() or output.stat().st_size == 0:
            raise PdfError("Ghostscript hat kein PDF erzeugt.")
        return output.read_bytes()


def embed_xml(pdfa: bytes, xml: bytes) -> bytes:
    """Embed invoice XML into a PDF/A-3 as Factur-X (EN 16931 level).

    Args:
        pdfa: PDF/A-3 bytes.
        xml: CII invoice XML.

    Returns:
        The hybrid PDF.

    Raises:
        PdfError: If the XML cannot be embedded.
    """
    with tempfile.TemporaryDirectory() as tmp:
        source, target = Path(tmp) / "input.pdf", Path(tmp) / "output.pdf"
        source.write_bytes(pdfa)
        try:
            # generate_from_binary of factur-x 7.10 appends the result to the input
            facturx.generate_from_file(
                str(source),
                xml,
                flavor="factur-x",
                level="en16931",
                check_xsd=True,
                check_schematron=False,
                lang="de-DE",
                output_pdf_file=str(target),
            )
            return target.read_bytes()
        except Exception:
            raise PdfError("Die XML konnte nicht in das PDF eingebettet werden.") from None
