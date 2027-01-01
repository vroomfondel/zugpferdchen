"""Extract invoice XML from PDFs, convert PDFs to PDF/A-3 and embed XML into them."""

import io
import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

import facturx
from pypdf import PdfReader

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


def convert_to_pdfa3(data: bytes, timeout: int = 120) -> bytes:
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
