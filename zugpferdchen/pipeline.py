"""Pipeline from invoice data and visible PDF to a checked ZUGFeRD PDF."""

from dataclasses import dataclass

from zugpferdchen import kosit, pdf
from zugpferdchen.invoice import Invoice, build_xml


@dataclass(frozen=True)
class Created:
    """Result of creating an e-invoice.

    Attributes:
        xml: Generated invoice XML.
        check: Validation result of the generated XML.
        pdf: PDF/A-3 with embedded XML; None if the XML was invalid.
        embedded_check: Validation result of the XML extracted from the PDF.
    """

    xml: bytes
    check: kosit.Result
    pdf: bytes | None = None
    embedded_check: kosit.Result | None = None

    @property
    def ok(self) -> bool:
        """Whether a PDF was produced and its embedded XML is valid."""
        return self.pdf is not None and self.embedded_check is not None and self.embedded_check.valid


def create_einvoice(invoice: Invoice, visible_pdf: bytes, kosit_url: str, gs_timeout: int = 120) -> Created:
    """Build the XML, validate it and embed it into the visible PDF.

    Args:
        invoice: Validated invoice.
        visible_pdf: Human-readable invoice as PDF.
        kosit_url: URL of the KoSIT validator.
        gs_timeout: Ghostscript timeout in seconds.

    Returns:
        The XML and check results, plus the PDF if the XML was valid.

    Raises:
        pdf.PdfError: If the input is not a PDF or PDF processing fails.
        kosit.KositError: If the validator cannot be used.
    """
    if not pdf.is_pdf(visible_pdf):
        raise pdf.PdfError("Bitte die sichtbare Rechnung als PDF hochladen.")
    xml = build_xml(invoice)
    check = kosit.validate(xml, kosit_url)
    if not check.valid:
        return Created(xml, check)
    result = pdf.embed_xml(pdf.convert_to_pdfa3(visible_pdf, gs_timeout), xml)
    embedded = kosit.validate(pdf.extract_xml(result), kosit_url)
    return Created(xml, check, result, embedded)
