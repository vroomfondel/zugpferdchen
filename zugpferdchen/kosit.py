"""Client for the KoSIT validator daemon and parser for its XML reports."""

import copy
import http.client
import urllib.error
import urllib.request
from dataclasses import dataclass

from lxml import etree

REP = "http://www.xoev.de/de/validator/varl/1"
SCENARIOS = "http://www.xoev.de/de/validator/framework/1/scenarios"
XHTML = "http://www.w3.org/1999/xhtml"


class KositError(RuntimeError):
    """The validator is unreachable or did not return a usable report."""


@dataclass(frozen=True)
class Message:
    """One error or warning of a validation report.

    Attributes:
        code: Rule or error code.
        text: Message text.
        location: XPath of the affected node, empty if unknown.
    """

    code: str
    text: str
    location: str = ""


@dataclass(frozen=True)
class Result:
    """Parsed validation report.

    Attributes:
        valid: Whether the report marks the document as valid.
        recommendation: Assessment element name, "reject" if there is none.
        scenario: Name of the matched scenario, empty if none.
        errors: Error messages.
        warnings: Warning messages.
        report: The raw XML report.
        html: The HTML explanation from the report, empty if there is none.
    """

    valid: bool
    recommendation: str
    scenario: str
    errors: list[Message]
    warnings: list[Message]
    report: bytes
    html: str


def _extract_html(root: etree._Element) -> str:
    """Return the embedded XHTML explanation as plain HTML."""
    node = root.find(f".//{{{REP}}}explanation/{{{XHTML}}}html")
    if node is None:
        return ""
    node = copy.deepcopy(node)
    for element in node.iter(etree.Element):
        element.tag = etree.QName(element).localname
    etree.cleanup_namespaces(node)
    return "<!DOCTYPE html>" + etree.tostring(node, method="html", encoding="unicode")


def parse_report(report: bytes) -> Result:
    """Parse a KoSIT XML report.

    Args:
        report: Raw report bytes.

    Returns:
        The parsed result.

    Raises:
        KositError: If the bytes are not a KoSIT report.
    """
    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)
    try:
        root = etree.fromstring(report, parser)
    except etree.XMLSyntaxError:
        raise KositError("Der Validator hat keinen lesbaren Prüfbericht geliefert.") from None
    if root.tag != f"{{{REP}}}report":
        raise KositError("Der Validator hat keinen Prüfbericht geliefert.")

    messages: dict[str, list[Message]] = {"error": [], "warning": []}
    for node in root.iter(f"{{{REP}}}message"):
        level = node.get("level", "")
        if level in messages:
            messages[level].append(
                Message(node.get("code", ""), (node.text or "").strip(), node.get("xpathLocation", ""))
            )

    assessment = root.find(f"{{{REP}}}assessment/*")
    recommendation = etree.QName(assessment).localname if assessment is not None else "reject"
    scenario = root.findtext(f"{{{REP}}}scenarioMatched/{{{SCENARIOS}}}scenario/{{{SCENARIOS}}}name", "")
    if root.find(f"{{{REP}}}noScenarioMatched") is not None:
        messages["error"].append(
            Message("no-scenario", "Kein Prüfszenario passt: unbekannter Dokumenttyp oder Profil-Kennung.")
        )
    return Result(
        valid=root.get("valid") == "true",
        recommendation=recommendation,
        scenario=scenario.strip(),
        errors=messages["error"],
        warnings=messages["warning"],
        report=report,
        html=_extract_html(root),
    )


def validate(xml: bytes, url: str, timeout: float = 90) -> Result:
    """Send an XML document to the validator and parse the report.

    Args:
        xml: Raw XML bytes.
        url: URL of the KoSIT validator.
        timeout: Request timeout in seconds.

    Returns:
        The parsed result, also for rejected documents.

    Raises:
        KositError: If the validator is unreachable, answers with an unexpected
            HTTP status or returns no usable report.
    """
    request = urllib.request.Request(url, data=xml, headers={"Content-Type": "application/xml"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            report: bytes = response.read()
    except urllib.error.HTTPError as exc:
        # KoSIT answers "reject" with 406 (unparseable XML: 422) and the report in the body
        if exc.code not in (406, 422):
            raise KositError(f"Der Validator antwortet mit HTTP {exc.code}.") from None
        report = exc.read()
    except urllib.error.URLError, OSError, http.client.HTTPException:
        raise KositError("Der KoSIT-Validator ist nicht erreichbar.") from None
    return parse_report(report)
