"""Safely inspect untrusted XML: reject DTDs and detect the invoice syntax and profile."""

import re
from dataclasses import dataclass
from typing import Literal
from xml.parsers import expat

type Syntax = Literal["ubl-invoice", "ubl-creditnote", "cii"]

ENCODINGS = {"utf-8", "utf-16", "utf-16le", "utf-16be", "iso-8859-1", "iso-8859-15", "windows-1252", "us-ascii"}
MAX_DEPTH = 100
UBL = "urn:oasis:names:specification:ubl:schema:xsd:"
CBC = f"{UBL}CommonBasicComponents-2"
RSM = "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"
RAM = "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"
CII_PROFILE = [
    f"{RSM} ExchangedDocumentContext",
    f"{RAM} GuidelineSpecifiedDocumentContextParameter",
    f"{RAM} ID",
]
ROOTS: dict[str, Syntax] = {
    f"{UBL}Invoice-2 Invoice": "ubl-invoice",
    f"{UBL}CreditNote-2 CreditNote": "ubl-creditnote",
    f"{RSM} CrossIndustryInvoice": "cii",
}
VERSION = re.compile(r"(?:xoev-de|xeinkauf\.de):kosit:(?:standard:)?xrechnung_(\d+)\.(\d+)")


class UnsafeXml(ValueError):
    """The XML uses a construct or encoding that is rejected."""


class MalformedXml(ValueError):
    """The XML is not well-formed."""


@dataclass(frozen=True)
class XmlInfo:
    """What inspection found out about an XML document.

    Attributes:
        syntax: Invoice syntax derived from the root element, empty if unknown.
        customization: Declared CustomizationID / guideline ID, empty if none.
    """

    syntax: Syntax | Literal[""]
    customization: str

    @property
    def xrechnung_version(self) -> tuple[int, int] | None:
        """(major, minor) of the declared XRechnung version, or None."""
        found = VERSION.search(self.customization)
        return (int(found[1]), int(found[2])) if found else None


def inspect(data: bytes) -> XmlInfo:
    """Parse XML once to find its invoice syntax and declared profile.

    Args:
        data: Raw XML bytes.

    Returns:
        Syntax and customization ID.

    Raises:
        UnsafeXml: On a DOCTYPE, an unsupported encoding or too deep nesting.
        MalformedXml: If the XML is not well-formed.
    """
    stack: list[str] = []
    syntax: Syntax | Literal[""] = ""
    text: list[str] = []
    collecting = False

    def declaration(version: str, encoding: str | None, standalone: int) -> None:
        """Reject encodings outside the allow list."""
        if encoding and encoding.lower() not in ENCODINGS:
            raise UnsafeXml(f"Die Zeichenkodierung {encoding[:40]} wird nicht unterstützt.")

    def doctype(*_: object) -> None:
        """Reject any document type declaration."""
        raise UnsafeXml("XML mit DOCTYPE- bzw. Entity-Deklarationen wird abgelehnt.")

    def start(name: str, attributes: dict[str, str]) -> None:
        """Track the element path and detect syntax and profile element."""
        nonlocal syntax, collecting
        stack.append(name)
        if len(stack) > MAX_DEPTH:
            raise UnsafeXml("Die XML ist zu tief verschachtelt.")
        if len(stack) == 1:
            syntax = ROOTS.get(name, "")
        collecting = (syntax.startswith("ubl") and stack[1:] == [f"{CBC} CustomizationID"]) or (
            syntax == "cii" and stack[1:] == CII_PROFILE
        )

    def end(name: str) -> None:
        """Leave the current element."""
        nonlocal collecting
        stack.pop()
        collecting = False

    def characters(chunk: str) -> None:
        """Collect the text of the profile element."""
        if collecting and sum(map(len, text)) < 500:
            text.append(chunk)

    parser = expat.ParserCreate(namespace_separator=" ")
    parser.XmlDeclHandler = declaration
    parser.StartDoctypeDeclHandler = doctype
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = characters
    try:
        parser.Parse(data, True)
    except UnsafeXml:
        raise
    except (expat.ExpatError, ValueError, LookupError) as exc:
        raise MalformedXml(f"Keine wohlgeformte XML-Datei ({str(exc)[:120]}).") from None
    return XmlInfo(syntax, "".join(text).strip())
