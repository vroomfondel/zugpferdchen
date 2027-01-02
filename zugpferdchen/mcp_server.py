"""MCP endpoint: the e-invoice tools and the skill that explains them (Streamable HTTP, stateless)."""

import base64
import binascii
import contextlib
from collections.abc import AsyncIterator, Callable
from typing import Annotated, Literal, NotRequired, Protocol, TypedDict

from mcp.extensions.skills.server import Skills
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import ToolAnnotations
from pydantic import Field
from starlette.routing import BaseRoute

from zugpferdchen import __version__, kosit, pdf, skills_http
from zugpferdchen import invoice as core
from zugpferdchen.api_json import EntryJson, MailEntryJson, MessageJson, ResultJson, entry_json, result_json
from zugpferdchen.check import check_upload, is_eml
from zugpferdchen.config import Settings
from zugpferdchen.pipeline import create_einvoice
from zugpferdchen.profiles import slugify
from zugpferdchen.render import RenderError, render

MCP_PATH = "/mcp"
SKILL_NAME = "german-e-invoices"
INSTRUCTIONS = (
    "Validate, display and create German e-invoices (XRechnung, ZUGFeRD). "
    f"A skill for these tools exists, read it before using them: skill://{SKILL_NAME}/SKILL.md, "
    f"or over HTTP at {skills_http.WELL_KNOWN_PREFIX}/{SKILL_NAME}/SKILL.md on this server."
)

type Number = str | int | float


class Limiter(Protocol):
    """Runs a blocking function with the concurrency limit of the application."""

    async def __call__[**P, R](self, function: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> R:
        """Run the function off the event loop."""
        ...


class ResultsJson(TypedDict):
    """Response for an e-mail: one entry per attachment.

    Attributes:
        results: The entries.
    """

    results: list[MailEntryJson | EntryJson]


class RenderJson(TypedDict):
    """Readable view of an invoice.

    Attributes:
        html: Self-contained HTML page without scripts.
    """

    html: str


class CheckJson(TypedDict):
    """Validator verdict on a created invoice.

    Attributes:
        valid: Whether the validator accepted the XML.
        recommendation: Validator recommendation.
        scenario: Matched validation scenario.
        errors: Validation errors.
        warnings: Validation warnings.
    """

    valid: bool
    recommendation: str
    scenario: str
    errors: list[MessageJson]
    warnings: list[MessageJson]


class CreateJson(TypedDict):
    """Outcome of creating an e-invoice.

    Attributes:
        created: Whether a PDF was produced that passed validation.
        message: German explanation.
        filename: Suggested file name of the PDF.
        net: Total net amount in EUR.
        tax: Total VAT amount in EUR.
        gross: Total gross amount in EUR.
        pdf_base64: The ZUGFeRD PDF, empty if not created.
        xml: The generated invoice XML.
        check: Validator verdict.
    """

    created: bool
    message: str
    filename: str
    net: str
    tax: str
    gross: str
    pdf_base64: str
    xml: str
    check: CheckJson


class SellerInput(TypedDict):
    """The invoicing party."""

    name: str
    street: Annotated[str, Field(description="Street and house number")]
    zip: str
    city: str
    country: NotRequired[Annotated[str, Field(description="ISO 3166 alpha-2, default DE")]]
    vat_id: NotRequired[
        Annotated[
            str,
            Field(
                description="VAT ID, e.g. DE123456788; without it tax_number and register_id are required. "
                "Always required for eu_goods and for reverse_charge with a buyer in another country"
            ),
        ]
    ]
    tax_number: NotRequired[
        Annotated[str, Field(description="German Steuernummer; enough instead of vat_id, sent along if both exist")]
    ]
    register_id: NotRequired[
        Annotated[
            str,
            Field(
                description="Commercial register number; required without vat_id or if the sale is not subject to VAT"
            ),
        ]
    ]
    contact_name: str
    phone: str
    email: str
    iban: str
    bic: NotRequired[str]
    account_holder: NotRequired[Annotated[str, Field(description="Only if different from name")]]
    payment_terms: NotRequired[Annotated[str, Field(description="Default payment terms of this seller")]]


class BuyerInput(TypedDict):
    """The invoiced party."""

    name: str
    street: Annotated[str, Field(description="Street and house number")]
    zip: str
    city: str
    country: NotRequired[Annotated[str, Field(description="ISO 3166 alpha-2, default DE")]]
    vat_id: NotRequired[
        Annotated[str, Field(description="VAT ID; required for reverse_charge and eu_goods, otherwise email is enough")]
    ]
    vat_group: NotRequired[
        Annotated[bool, Field(description="Same German VAT group (Organschaft) as the seller: never charge VAT")]
    ]
    buyer_reference: Annotated[str, Field(description="Buyer reference (BT-10), the Leitweg-ID for public buyers")]
    email: NotRequired[Annotated[str, Field(description="Required without vat_id")]]


class LineInput(TypedDict):
    """One invoice position."""

    position: NotRequired[Annotated[str, Field(description="Defaults to the line index")]]
    description: str
    quantity: Annotated[Number, Field(description="Negative for a discount line; at most 4 decimals")]
    unit: NotRequired[
        Annotated[str, Field(description="H87 piece (default), HUR hour, DAY day, MON month, LS flat, C62 unit")]
    ]
    unit_price: Annotated[Number, Field(description="Net price per unit in EUR, not negative")]
    vat_rate: Annotated[Number, Field(description="19, 7 or 0 (percent); 0 needs the exemption of the invoice")]


class InvoiceInput(TypedDict):
    """Data of one invoice. Dates are ISO 8601 (YYYY-MM-DD)."""

    number: str
    issue_date: str
    delivery_date: NotRequired[Annotated[str, Field(description="Defaults to issue_date")]]
    due_date: NotRequired[str]
    payment_terms: NotRequired[Annotated[str, Field(description="Needed if neither due_date nor seller terms exist")]]
    note: NotRequired[str]
    exemption: NotRequired[
        Annotated[
            Literal["vat_group", "reverse_charge", "eu_goods", "small_business", "exempt", "not_taxable", "zero_rate"],
            Field(description="Why lines have a VAT rate of 0; vat_group and not_taxable need 0 on every line"),
        ]
    ]
    exemption_reason: NotRequired[
        Annotated[str, Field(description="German reason text, required for exempt and not_taxable")]
    ]
    seller: SellerInput
    buyer: BuyerInput
    lines: list[LineInput]


def body_limit(settings: Settings) -> int:
    """Largest MCP request body: the upload limit grown by the base64 overhead.

    Args:
        settings: Application settings.

    Returns:
        The limit in bytes, without the allowance for the rest of the message.
    """
    return (settings.max_upload_bytes + 2) // 3 * 4


def _decode(encoded: str, max_bytes: int) -> bytes:
    """Decode a base64 argument and enforce the upload limit."""
    try:
        data = base64.b64decode("".join(encoded.split()), validate=True)
    except binascii.Error, ValueError:
        raise ToolError("Die Daten sind kein gültiges Base64.") from None
    if len(data) > max_bytes:
        raise ToolError("Upload zu groß.")
    return data


def _document(xml: str | None, content_base64: str | None, max_bytes: int) -> bytes:
    """Return the bytes of exactly one of the two document arguments."""
    if bool(xml) == bool(content_base64):
        raise ToolError("Genau eines von xml und content_base64 angeben.")
    if content_base64:
        return _decode(content_base64, max_bytes)
    data = (xml or "").encode("utf-8")
    if len(data) > max_bytes:
        raise ToolError("Upload zu groß.")
    return data


def _text(value: Number) -> str:
    """Write a number with a decimal comma, which parse_decimal never takes for a thousands separator."""
    return value if isinstance(value, str) else str(value).replace(".", ",")


def _form(invoice: InvoiceInput) -> tuple[dict[str, str], list[dict[str, str]]]:
    """Convert the typed input into the form data that make_invoice expects."""
    data = {
        "number": invoice["number"],
        "issue_date": invoice["issue_date"],
        "delivery_date": invoice.get("delivery_date", ""),
        "due_date": invoice.get("due_date", ""),
        "payment_terms": invoice.get("payment_terms", ""),
        "note": invoice.get("note", ""),
        "exemption": invoice.get("exemption", ""),
        "exemption_reason": invoice.get("exemption_reason", ""),
    }
    data |= {f"seller_{key}": str(value) for key, value in invoice["seller"].items()}
    data |= {f"buyer_{key}": str(value) for key, value in invoice["buyer"].items()}
    data["buyer_vat_group"] = "1" if invoice["buyer"].get("vat_group") else ""
    rows = [
        {
            "position": line.get("position", ""),
            "description": line["description"],
            "quantity": _text(line["quantity"]),
            "unit": line.get("unit", ""),
            "unit_price": _text(line["unit_price"]),
            "vat_rate": _text(line["vat_rate"]),
        }
        for line in invoice["lines"]
    ]
    return data, rows


def _check_json(result: kosit.Result) -> CheckJson:
    """Convert the validator result of a created invoice."""
    return {
        "valid": result.valid,
        "recommendation": result.recommendation,
        "scenario": result.scenario,
        "errors": [{"code": m.code, "text": m.text, "location": m.location} for m in result.errors],
        "warnings": [{"code": m.code, "text": m.text, "location": m.location} for m in result.warnings],
    }


def _build_server(settings: Settings, limited: Limiter) -> MCPServer[None]:
    """Create the MCP server with its tools and the skill."""
    server = MCPServer[None](
        "zugpferdchen",
        title="zugpferdchen e-invoices",
        version=__version__,
        instructions=INSTRUCTIONS,
        # the SDK configures the root logger; keep it at the Python default
        log_level="WARNING",
        extensions=[Skills(skills_http.CATALOG)],
        # no list changes ever happen, and a stateless server has nothing to push
        subscriptions=False,
    )
    # no tool stores anything
    read_only = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
    max_bytes = settings.max_upload_bytes

    @server.tool(title="Validate e-invoice", annotations=read_only)
    async def validate_invoice(
        xml: Annotated[str | None, Field(description="Invoice XML as UTF-8 text")] = None,
        content_base64: Annotated[
            str | None, Field(description="Base64 of a ZUGFeRD PDF, an e-mail (.eml) or XML in another encoding")
        ] = None,
        filename: Annotated[str, Field(description="File name; must end in .eml for an e-mail")] = "upload",
    ) -> ResultJson | ResultsJson:
        """Validate an XRechnung or ZUGFeRD e-invoice with the KoSIT validator.

        Pass exactly one of `xml` and `content_base64`. An e-mail yields `results` with one entry per attachment.
        Invalid invoices are a normal result (`valid` false, see `status` and `errors`), not a tool error.
        """
        data = _document(xml, content_base64, max_bytes)
        try:
            reports = await limited(check_upload, [(filename, "", data)], settings.kosit_url, max_bytes)
        except kosit.KositError as exc:
            raise ToolError(str(exc)) from None
        if is_eml(filename, ""):
            return {"results": [entry_json(report) for report in reports]}
        if reports[0].result is None:
            raise ToolError(reports[0].message)
        return result_json(reports[0])

    @server.tool(title="Render e-invoice", annotations=read_only)
    async def render_invoice(
        xml: Annotated[str | None, Field(description="Invoice XML as UTF-8 text")] = None,
        content_base64: Annotated[
            str | None, Field(description="Base64 of a ZUGFeRD PDF or of XML in another encoding")
        ] = None,
    ) -> RenderJson:
        """Render an e-invoice as a readable HTML page (KoSIT xrechnung-visualization). Does not validate.

        Pass exactly one of `xml` and `content_base64`.
        """
        data = _document(xml, content_base64, max_bytes)
        try:
            if pdf.is_pdf(data):
                data = await limited(pdf.extract_xml, data)
            return {"html": await limited(render, data)}
        except (pdf.PdfError, RenderError) as exc:
            raise ToolError(str(exc)) from None

    @server.tool(title="Create ZUGFeRD e-invoice", annotations=read_only)
    async def create_invoice(
        invoice: InvoiceInput,
        pdf_base64: Annotated[str, Field(description="Base64 of the human-readable invoice PDF")],
    ) -> CreateJson:
        """Create a ZUGFeRD e-invoice (PDF/A-3, XRechnung 3.0) from invoice data and the visible PDF.

        The server does not compare the amounts with the PDF and stores nothing. Decode `pdf_base64` of the result
        and save it. `created` false means the validator rejected the XML; see `check.errors`.
        """
        data, rows = _form(invoice)
        visible = _decode(pdf_base64, max_bytes)
        try:
            parsed = core.make_invoice(data, rows)
            created = await limited(create_einvoice, parsed, visible, settings.kosit_url, settings.gs_timeout)
        except core.InvoiceError as exc:
            raise ToolError(" ".join(exc.errors)) from None
        except (pdf.PdfError, kosit.KositError) as exc:
            raise ToolError(str(exc)) from None
        totals = core.compute_totals(parsed.lines)
        return {
            "created": created.ok,
            "message": " ".join(["E-Rechnung erzeugt.", *parsed.hints()])
            if created.ok
            else "Die E-Rechnung hat die Prüfung nicht bestanden und wurde nicht erzeugt.",
            "filename": f"{slugify(parsed.number)}.pdf",
            "net": str(totals.net),
            "tax": str(totals.tax),
            "gross": str(totals.gross),
            "pdf_base64": base64.b64encode(created.pdf).decode() if created.pdf and created.ok else "",
            "xml": created.xml.decode("utf-8"),
            "check": _check_json(created.embedded_check or created.check),
        }

    return server


class McpEndpoint:
    """The MCP server as routes and a lifespan for the web application.

    Attributes:
        routes: The route serving MCP_PATH.
    """

    def __init__(self, settings: Settings, limited: Limiter) -> None:
        """Build the server.

        Args:
            settings: Application settings.
            limited: Runs blocking work under the application's concurrency limit.
        """
        self._server = _build_server(settings, limited)
        app = self._server.streamable_http_app(
            streamable_http_path=MCP_PATH,
            stateless_http=True,
            max_request_body_size=body_limit(settings) + 1024 * 1024,
            # no browser client exists, so any Origin is refused (DNS rebinding); the proxy checks Host
            transport_security=TransportSecuritySettings(validate_host=False, allowed_origins=[]),
        )
        self.routes: list[BaseRoute] = app.routes

    @contextlib.asynccontextmanager
    async def lifespan(self, app: object) -> AsyncIterator[None]:
        """Run the MCP session manager while the application runs; only possible once.

        Args:
            app: The application, unused.
        """
        async with self._server.session_manager.run():
            yield
