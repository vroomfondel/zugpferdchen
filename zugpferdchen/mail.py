"""Read the attachments and headers of an uploaded e-mail (.eml) within fixed limits."""

import email
import email.policy
import re
import unicodedata
from dataclasses import dataclass
from email.message import Message

MAX_ATTACHMENTS = 20
MAX_DEPTH = 5
MAX_PARTS = 200
XML_TYPES = ("application/xml", "text/xml")


class MailError(ValueError):
    """The e-mail is unreadable or its attachments are too large."""


@dataclass(frozen=True)
class Attachment:
    """One attachment of an e-mail.

    Attributes:
        name: Sanitised file name.
        content_type: Declared MIME type.
        data: Decoded content.
    """

    name: str
    content_type: str
    data: bytes


@dataclass(frozen=True)
class Mail:
    """The parts of a parsed e-mail that are shown and checked.

    Attributes:
        subject: Subject header.
        sender: From header.
        date: Date header.
        attachments: Extracted attachments.
        notes: German remarks about parts that were not checked.
    """

    subject: str
    sender: str
    date: str
    attachments: list[Attachment]
    notes: list[str]


def safe_name(name: str, fallback: str = "anhang") -> str:
    """Reduce a file name to a harmless display name.

    Drops directory parts and control characters and limits the length.

    Args:
        name: Untrusted file name.
        fallback: Returned if nothing is left of the name.

    Returns:
        The sanitised name.
    """
    name = re.split(r"[/\\]", name)[-1]
    name = "".join(c for c in name if unicodedata.category(c)[0] != "C").strip(" .")
    if len(name) > 100:
        stem, dot, suffix = name.rpartition(".")
        name = f"{stem[:90]}{dot}{suffix[:9]}" if dot else name[:100]
    return name or fallback


def _header(message: Message, name: str) -> str:
    """Return a header without control characters, cut to 300 characters."""
    try:
        value = str(message.get(name, ""))
    except Exception:
        return ""
    return "".join(c for c in value if unicodedata.category(c)[0] != "C")[:300]


def parse_eml(data: bytes, max_bytes: int) -> Mail:
    """Parse an e-mail and collect its attachments.

    Args:
        data: Raw e-mail bytes.
        max_bytes: Limit for the total decoded attachment size.

    Returns:
        The headers, attachments and notes.

    Raises:
        MailError: If the data is not a readable e-mail or the attachments are too large.
    """
    try:
        message = email.message_from_bytes(data, policy=email.policy.default)
        if not any(message.get(h) for h in ("From", "Subject", "Date", "MIME-Version")):
            raise MailError("Die Datei ist keine lesbare E-Mail.")
        attachments: list[Attachment] = []
        notes: list[str] = []
        parts = total = 0

        def walk(part: Message, depth: int) -> None:
            """Collect attachments from a part and its children."""
            nonlocal parts, total
            parts += 1
            if parts > MAX_PARTS:
                return
            if part.is_multipart():
                if depth >= MAX_DEPTH:
                    notes.append("Zu tief verschachtelte Teile der E-Mail wurden nicht geprüft.")
                    return
                children = part.get_payload()
                if isinstance(children, list):
                    for child in children:
                        if isinstance(child, Message):
                            walk(child, depth + 1)
                return
            content_type = part.get_content_type()
            filename = part.get_filename()
            wanted = content_type in (*XML_TYPES, "application/pdf")
            if not (filename or wanted or part.get_content_disposition() == "attachment"):
                return
            name = safe_name(filename or "", f"anhang-{parts}")
            if len(attachments) >= MAX_ATTACHMENTS:
                notes.append(f"Nur die ersten {MAX_ATTACHMENTS} Anhänge wurden geprüft.")
                return
            decoded = part.get_payload(decode=True)
            payload = decoded if isinstance(decoded, bytes) else b""
            total += len(payload)
            if total > max_bytes:
                raise MailError("Die Anhänge der E-Mail sind zu groß.")
            attachments.append(Attachment(name, content_type, payload))

        walk(message, 0)
    except MailError:
        raise
    except Exception:
        raise MailError("Die Datei ist keine lesbare E-Mail.") from None
    return Mail(
        _header(message, "Subject"),
        _header(message, "From"),
        _header(message, "Date"),
        attachments,
        list(dict.fromkeys(notes)),
    )
