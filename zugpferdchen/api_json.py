"""JSON shapes of validation results, shared by the HTTP API and the MCP endpoint."""

from typing import TypedDict

from zugpferdchen import kosit
from zugpferdchen.check import Report


class MessageJson(TypedDict):
    """One validation message in an API response.

    Attributes:
        code: Rule or error code.
        text: Message text.
        location: Location in the XML, may be empty.
    """

    code: str
    text: str
    location: str


class OutdatedJson(TypedDict):
    """Note on an outdated XRechnung version in an API response.

    Attributes:
        declared: Version the file declares.
        since: ISO date since which the successor applies.
        note: German explanation.
    """

    declared: str
    since: str
    note: str


class ResultJson(TypedDict):
    """Validation result of a single document in an API response.

    Attributes:
        valid: Whether the validator accepted the document.
        recommendation: Validator recommendation, empty without a result.
        scenario: Matched validation scenario, empty without a result.
        errors: Validation errors.
        warnings: Validation warnings.
        source: Where the XML came from.
        status: Status of the report.
        customization: Customization ID of the invoice.
        outdated: Outdated version note, or None.
    """

    valid: bool
    recommendation: str
    scenario: str
    errors: list[MessageJson]
    warnings: list[MessageJson]
    source: str
    status: str
    customization: str
    outdated: OutdatedJson | None


# functional syntax because "from" is a keyword
MailJson = TypedDict("MailJson", {"subject": str, "from": str, "date": str})


class EntryJson(ResultJson):
    """Result entry for one file in a multi-file API response.

    Attributes:
        file: File name, including the attachment name for e-mails.
        message: Human readable note, may be empty.
    """

    file: str
    message: str


class MailEntryJson(EntryJson):
    """Result entry for a file that came from an e-mail.

    Attributes:
        mail: Header data of the e-mail.
    """

    mail: MailJson


def _message_json(message: kosit.Message) -> MessageJson:
    """Convert a validator message to its JSON shape."""
    return {"code": message.code, "text": message.text, "location": message.location}


def result_json(report: Report) -> ResultJson:
    """Build the JSON representation of a report's validation result.

    Args:
        report: Checked document.

    Returns:
        The JSON object; result fields are empty if the report has no result.
    """
    result = report.result
    outdated = report.outdated
    return {
        "valid": result.valid if result else False,
        "recommendation": result.recommendation if result else "",
        "scenario": result.scenario if result else "",
        "errors": [_message_json(m) for m in result.errors] if result else [],
        "warnings": [_message_json(m) for m in result.warnings] if result else [],
        "source": report.source,
        "status": report.status,
        "customization": report.customization,
        "outdated": {"declared": outdated.declared, "since": outdated.since, "note": outdated.note}
        if outdated
        else None,
    }


def entry_json(report: Report) -> EntryJson | MailEntryJson:
    """Build the JSON entry for one file of a multi-file response.

    Args:
        report: Checked document.

    Returns:
        The result JSON plus file name, message and, if present, e-mail headers.
    """
    entry: EntryJson = {"file": report.file, "message": report.message, **result_json(report)}
    if not report.mail:
        return entry
    mail: MailJson = {"subject": report.mail.subject, "from": report.mail.sender, "date": report.mail.date}
    return {**entry, "mail": mail}
