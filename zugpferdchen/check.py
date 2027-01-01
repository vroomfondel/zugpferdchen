"""Check uploaded invoices (XML, PDF, e-mail) and collect one report per document."""

from collections.abc import Iterator
from dataclasses import dataclass, replace
from typing import Literal

from zugpferdchen import kosit, mail, pdf, xmlsafe
from zugpferdchen.mail import Mail

MAX_ITEMS = 30
# https://xeinkauf.de/xrechnung/versionen-und-bundles/
XRECHNUNG_3_SINCE = "2024-02-01"
PLAIN_COPY = "PDF ohne eingebettete XML: Sichtkopie zur XRechnung."

# valid, outdated, unsupported, invalid, copy, skipped, error
type Status = Literal["valid", "outdated", "unsupported", "invalid", "copy", "skipped", "error"]


@dataclass(frozen=True)
class Outdated:
    """A superseded XRechnung version declared by a document.

    Attributes:
        declared: Name of the declared version, such as "XRechnung 2.3".
        since: ISO date from which XRechnung 3.0 applies.
    """

    declared: str
    since: str = XRECHNUNG_3_SINCE

    @property
    def note(self) -> str:
        """German explanation of why the declared version is outdated."""
        day = ".".join(reversed(self.since.split("-")))
        return (
            f"Die Datei ist als {self.declared} deklariert. Seit dem {day} gilt XRechnung 3.0, "
            "ältere Fassungen sind außer Kraft und nicht mehr zur Nutzung empfohlen."
        )


@dataclass(frozen=True)
class Report:
    """Check outcome for one document.

    Attributes:
        file: Display name of the document.
        status: Overall outcome.
        source: Where the XML came from ("xml" or "pdf"), empty if not applicable.
        message: German explanation when there is no validator result.
        result: Validator result, or the rejection of malformed XML.
        xml: The validated XML, empty if its invoice syntax was not recognised.
        customization: CustomizationID / guideline ID declared by the XML.
        outdated: Set if the XML declares an XRechnung version before 3.
        mail: The e-mail the document was attached to.
    """

    file: str
    status: Status
    source: str = ""
    message: str = ""
    result: kosit.Result | None = None
    xml: bytes = b""
    customization: str = ""
    outdated: Outdated | None = None
    mail: Mail | None = None


def is_eml(name: str, content_type: str) -> bool:
    """Tell whether an upload is an e-mail, by content type or ".eml" suffix.

    Args:
        name: File name of the upload.
        content_type: Content type of the upload.

    Returns:
        True if the upload is to be treated as an e-mail.
    """
    return content_type == "message/rfc822" or name.lower().endswith(".eml")


def _rejected(code: str, text: str) -> kosit.Result:
    """Build a rejecting result that carries a single error."""
    return kosit.Result(False, "reject", "", [kosit.Message(code, text)], [], b"", "")


def check_xml(name: str, xml: bytes, source: str, kosit_url: str) -> Report:
    """Inspect an XML document and validate it with KoSIT.

    Unsafe or malformed XML is reported without being sent to the validator.

    Args:
        name: Display name of the document.
        xml: Raw XML bytes.
        source: Origin of the XML ("xml" or "pdf").
        kosit_url: URL of the KoSIT validator.

    Returns:
        The report for this document.

    Raises:
        kosit.KositError: If the validator is unreachable or returns no usable report.
    """
    try:
        info = xmlsafe.inspect(xml)
    except xmlsafe.UnsafeXml as exc:
        return Report(name, "error", source, str(exc))
    except xmlsafe.MalformedXml as exc:
        result = _rejected("xml-not-well-formed", str(exc))
        return Report(name, "invalid", source, result=result)
    result = kosit.validate(xml, kosit_url)
    version = info.xrechnung_version
    outdated = Outdated(f"XRechnung {version[0]}.{version[1]}") if version and version[0] < 3 else None
    status: Status
    if outdated and [m.code for m in result.errors] == ["no-scenario"]:
        status = "unsupported"
    elif result.valid:
        status = "outdated" if outdated else "valid"
    else:
        status = "invalid"
    return Report(
        name,
        status,
        source,
        result=result,
        xml=xml if info.syntax else b"",
        customization=info.customization,
        outdated=outdated,
    )


def check_document(name: str, data: bytes, kosit_url: str) -> Report:
    """Check an XML file or the XML embedded in a PDF.

    Args:
        name: Display name of the document.
        data: Raw file content.
        kosit_url: URL of the KoSIT validator.

    Returns:
        The report, with status "copy" for a PDF without embedded XML.

    Raises:
        kosit.KositError: If the validator is unreachable or returns no usable report.
    """
    if not pdf.is_pdf(data):
        return check_xml(name, data, "xml", kosit_url)
    try:
        xml = pdf.extract_xml(data)
    except pdf.NoEmbeddedXml as exc:
        return Report(name, "copy", "pdf", str(exc))
    except pdf.PdfError as exc:
        return Report(name, "error", "pdf", str(exc))
    return check_xml(name, xml, "pdf", kosit_url)


def _from_mail(name: str, data: bytes, kosit_url: str, max_bytes: int) -> Iterator[Report]:
    """Yield one report per attachment of an e-mail, or an error report."""
    try:
        message = mail.parse_eml(data, max_bytes)
    except mail.MailError as exc:
        yield Report(name, "error", message=str(exc))
        return
    if not message.attachments:
        yield Report(name, "error", message="Die E-Mail hat keine Anhänge.", mail=message)
    for attachment in message.attachments:
        label = f"{name} / {attachment.name}"
        is_xml = attachment.name.lower().endswith(".xml") or attachment.content_type in mail.XML_TYPES
        if pdf.is_pdf(attachment.data) or is_xml:
            report = check_document(label, attachment.data, kosit_url)
        else:
            report = Report(label, "skipped", message=f"Übersprungen ({attachment.content_type[:60]}).")
        yield replace(report, mail=message)


def check_upload(files: list[tuple[str, str, bytes]], kosit_url: str, max_bytes: int) -> list[Report]:
    """Check all uploaded files, expanding e-mails into their attachments.

    At most MAX_ITEMS documents are checked. A PDF without XML is a "copy" if
    another report carries invoice XML and an "error" otherwise.

    Args:
        files: Uploads as (file name, content type, data).
        kosit_url: URL of the KoSIT validator.
        max_bytes: Limit for the total attachment size of each e-mail.

    Returns:
        The reports in upload order.

    Raises:
        kosit.KositError: If the validator is unreachable or returns no usable report.
    """
    reports: list[Report] = []
    for name, content_type, data in files:
        name = mail.safe_name(name, "datei")
        if is_eml(name, content_type):
            found = _from_mail(name, data, kosit_url, max_bytes)
        else:
            found = iter([check_document(name, data, kosit_url)])
        for report in found:
            if len(reports) >= MAX_ITEMS:
                reports.append(Report(name, "skipped", message=f"Mehr als {MAX_ITEMS} Dateien, Rest übersprungen."))
                break
            reports.append(report)
        if len(reports) > MAX_ITEMS:
            break
    has_invoice = any(r.xml for r in reports)
    return [
        r if r.status != "copy" else replace(r, message=PLAIN_COPY) if has_invoice else replace(r, status="error")
        for r in reports
    ]
