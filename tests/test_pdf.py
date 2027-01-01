"""Tests for PDF/A-3 conversion and XML embedding with a real Ghostscript."""

import shutil
import subprocess
from pathlib import Path

import pytest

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
