"""Tests for PDF/A-3 conversion and XML embedding with a real Ghostscript."""

import io
import shutil
import subprocess
from pathlib import Path

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DictionaryObject, NameObject, StreamObject

from tests.data import ROWS, form_values
from zugpferdchen import invoice as core
from zugpferdchen import pdf

pytestmark = pytest.mark.skipif(not shutil.which("gs"), reason="ghostscript missing")


def test_pdfa_has_output_intent(tmp_path: Path) -> None:
    plain = tmp_path / "plain.pdf"
    subprocess.run(
        [
            "gs",
            "-q",
            "-dBATCH",
            "-dNOPAUSE",
            "-sDEVICE=pdfwrite",
            "-o",
            str(plain),
            "-c",
            "newpath 10 10 moveto 100 100 lineto stroke showpage",
        ],
        check=True,
    )
    result = pdf.convert_to_pdfa3(plain.read_bytes())
    assert b"/OutputIntent" in result
    with pytest.raises(pdf.PdfError, match="keine eingebettete"):
        pdf.extract_xml(result)


def test_embed_does_not_duplicate_input(tmp_path: Path) -> None:
    plain = tmp_path / "plain.pdf"
    subprocess.run(
        ["gs", "-q", "-dBATCH", "-dNOPAUSE", "-sDEVICE=pdfwrite", "-o", str(plain), "-c", "showpage"], check=True
    )
    lines = core.make_invoice(form_values(), ROWS)
    xml = core.build_xml(lines)
    result = pdf.embed_xml(pdf.convert_to_pdfa3(plain.read_bytes()), xml)
    assert result.count(b"%PDF-") == 1
    assert pdf.extract_xml(result) == xml


def test_broken_pdf() -> None:
    with pytest.raises(pdf.PdfError):
        pdf.convert_to_pdfa3(b"%PDF-1.4 broken")


def ligature_pdf(cmap: bytes) -> bytes:
    """Build a one-page PDF that shows the codes A to D with the given ToUnicode map."""
    plain = subprocess.run(
        ["gs", "-q", "-dBATCH", "-dNOPAUSE", "-sDEVICE=pdfwrite", "-o", "-", "-c"]
        + ["/Helvetica 20 selectfont 50 500 moveto (ABCD) show showpage"],
        check=True,
        capture_output=True,
    ).stdout
    writer = PdfWriter(clone_from=io.BytesIO(plain))
    resources = writer.pages[0]["/Resources"]
    assert isinstance(resources, DictionaryObject)
    fonts = resources["/Font"]
    assert isinstance(fonts, DictionaryObject)
    stream = StreamObject()
    stream.set_data(
        b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /X def /CMapType 2 def\n"
        b"1 begincodespacerange <00> <FF> endcodespacerange\n" + cmap + b"\nendcmap end end"
    )
    for name in fonts:
        font = fonts[name].get_object()
        assert isinstance(font, DictionaryObject)
        font[NameObject("/ToUnicode")] = writer._add_object(stream)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


@pytest.mark.parametrize(
    "cmap",
    [
        b"4 beginbfchar <41> <00660069> <42> <00660066> <43> <0066006C> <44> <0078> endbfchar",
        b"2 beginbfrange <41> <43> [<00660069> <00660066> <0066006c>] <44> <44> <0078> endbfrange",
    ],
)
def test_ligatures_stay_searchable(cmap: bytes) -> None:
    source = ligature_pdf(cmap)
    assert PdfReader(io.BytesIO(source)).pages[0].extract_text().strip() == "fiffflx"
    result = pdf.convert_to_pdfa3(source)
    assert PdfReader(io.BytesIO(result)).pages[0].extract_text().strip() == "fiffflx"
    assert b"/OutputIntent" in result


def test_conversion_falls_back_to_the_original(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(data: bytes) -> tuple[bytes, dict[bytes, bytes]]:
        raise ValueError

    monkeypatch.setattr(pdf, "_hide_ligatures", fail)
    assert pdf.convert_to_pdfa3(ligature_pdf(b"1 beginbfchar <41> <00660069> endbfchar")).startswith(b"%PDF-")
