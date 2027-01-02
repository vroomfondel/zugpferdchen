"""FastAPI application with the web pages and the JSON API for e-invoices."""

import asyncio
import base64
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from decimal import Decimal
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData, UploadFile
from starlette.exceptions import HTTPException
from starlette.types import Scope

from zugpferdchen import invoice as core
from zugpferdchen import kosit, pdf, skills_http
from zugpferdchen.api_json import entry_json, result_json
from zugpferdchen.check import Report, check_upload, is_eml
from zugpferdchen.config import Settings
from zugpferdchen.mcp_server import MCP_PATH, McpEndpoint, body_limit
from zugpferdchen.middleware import Guard
from zugpferdchen.odt import OdtError, parse_odt
from zugpferdchen.pipeline import Created, create_einvoice
from zugpferdchen.profiles import ProfileStore, slugify, stores
from zugpferdchen.render import MAX_XML, RenderError, render

BASE = Path(__file__).parent
LINE_FIELDS = ("position", "description", "quantity", "unit", "unit_price", "vat_rate")
PARTY_FIELDS = [
    ("name", "Name / Firma", True),
    ("street", "Straße und Hausnummer", True),
    ("zip", "PLZ", True),
    ("city", "Ort", True),
    ("country", "Land (ISO, z. B. DE)", True),
    ("vat_id", "USt-IdNr. (nötig bei Reverse Charge und EU-Lieferung, sonst genügt die E-Mail)", False),
]
PROFILE_FIELDS = {
    "sellers": PARTY_FIELDS[:-1]
    + [
        ("vat_id", "USt-IdNr. (oder Steuernummer und Handelsregisternummer)", False),
        ("tax_number", "Steuernummer", False),
        ("register_id", "Handelsregisternummer (nötig ohne USt-IdNr. und bei Organschaft)", False),
        ("contact_name", "Ansprechpartner", True),
        ("phone", "Telefon", True),
        ("email", "E-Mail", True),
        ("iban", "IBAN", True),
        ("bic", "BIC", False),
        ("account_holder", "Kontoinhaber (falls abweichend)", False),
        ("payment_terms", "Standard-Zahlungsbedingungen", False),
    ],
    "customers": PARTY_FIELDS
    + [("buyer_reference", "Käuferreferenz / Leitweg-ID (BT-10)", True), ("email", "E-Mail", False)],
}
# HTML autofill tokens of the party fields, all others are "off"
AUTOCOMPLETE = {
    "name": "organization",
    "street": "address-line1",
    "zip": "postal-code",
    "city": "address-level2",
    "country": "country",
    "contact_name": "name",
    "phone": "tel",
    "email": "email",
}
MAX_FILES = 20
# starlette reports too many files and broken multipart data the same way
UNREADABLE_UPLOAD = f"Der Upload ist nicht lesbar oder enthält mehr als {MAX_FILES} Dateien."
VIEW_CSP = (
    "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; "
    "form-action 'none'; frame-ancestors 'none'"
)
KINDS = {"sellers": ("Rechnungssteller", "seller_"), "customers": ("Kunden", "buyer_")}


type TemplateValue = (
    str
    | int
    | None
    | Report
    | kosit.Result
    | core.Invoice
    | core.Totals
    | core.Party
    | Created
    | Sequence[TemplateValue]
    | Mapping[str, TemplateValue]
)


def data_url(data: bytes, mime: str) -> str:
    """Encode bytes as a base64 data URL.

    Args:
        data: Payload to encode.
        mime: MIME type of the payload.

    Returns:
        The data URL.
    """
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


def format_eur(amount: Decimal) -> str:
    """Format an amount the German way, like formatCents() in app.js.

    Args:
        amount: Amount with two decimal places.

    Returns:
        The amount, for example ``2.482,80 €``.
    """
    return f"{amount:,.2f} €".translate(str.maketrans(",.", ".,"))


async def read_files(form: FormData) -> list[tuple[str, str, bytes]]:
    """Read all named uploads of the "file" field.

    Args:
        form: Parsed form data.

    Returns:
        One (file name, lower-case content type without parameters, content) tuple per upload.
    """
    files: list[tuple[str, str, bytes]] = []
    for upload in form.getlist("file"):
        if isinstance(upload, UploadFile) and upload.filename:
            content_type = (upload.content_type or "").split(";")[0].strip().lower()
            files.append((upload.filename, content_type, await upload.read()))
    return files


async def read_upload(form: FormData, name: str) -> bytes:
    """Read a single optional upload.

    Args:
        form: Parsed form data.
        name: Form field name.

    Returns:
        The file content, or empty bytes if no file was sent.
    """
    upload = form.get(name)
    if isinstance(upload, UploadFile) and upload.filename:
        return await upload.read()
    return b""


def form_rows(form: FormData) -> list[dict[str, str]]:
    """Collect the invoice line fields of a form into rows.

    Args:
        form: Parsed form data with repeated `line_*` fields.

    Returns:
        One dict per line; missing values are empty strings.
    """
    columns = [[str(v) for v in form.getlist(f"line_{name}")] for name in LINE_FIELDS]
    count = max((len(c) for c in columns), default=0)
    return [
        {name: column[i] if i < len(column) else "" for name, column in zip(LINE_FIELDS, columns, strict=False)}
        for i in range(count)
    ]


def empty_row(position: int = 1) -> dict[str, str]:
    """Create a blank invoice line with default quantity, unit and VAT rate.

    Args:
        position: Position number of the line.

    Returns:
        The line as form values.
    """
    return {
        "position": str(position),
        "description": "",
        "quantity": "1",
        "unit": "H87",
        "unit_price": "",
        "vat_rate": "19",
    }


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create the web application.

    Args:
        settings: Configuration; read from the environment if omitted.

    Returns:
        The configured FastAPI app.
    """
    settings = settings or Settings.from_env()
    # Ghostscript and large uploads are the memory peaks
    heavy = asyncio.Semaphore(2)

    async def limited[**P, R](function: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> R:
        """Run a blocking function in the thread pool, bounded by the heavy-work semaphore."""
        async with heavy:
            return await run_in_threadpool(function, *args, **kwargs)

    mcp = McpEndpoint(settings, limited)
    app = FastAPI(title="ZUGFeRD-Web", docs_url=None, redoc_url=None, openapi_url=None, lifespan=mcp.lifespan)
    app.router.routes.extend(mcp.routes)
    app.include_router(skills_http.router)
    app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
    templates = Jinja2Templates(directory=BASE / "templates")
    templates.env.filters["b64"] = lambda data: base64.b64encode(data).decode()
    templates.env.filters["eur"] = format_eur
    templates.env.globals.update(
        data_url=data_url, max_mb=settings.max_upload_bytes // (1024 * 1024), max_files=MAX_FILES, view_limit=MAX_XML
    )
    profile_stores = stores(settings.data_dir)

    def page(request: Request, name: str, status: int = 200, **context: TemplateValue) -> HTMLResponse:
        """Render a template with the given context and status code."""
        return templates.TemplateResponse(request, name, context, status_code=status)

    def upload_error(scope: Scope, status: int, text: str) -> Response | None:
        """Render a rejected upload of a form as its page; other paths get JSON."""
        if status != 413:
            return None
        if scope["path"] == "/":
            return page(Request(scope), "validate.html", status, error=text)
        if scope["path"] == "/create":
            text += (
                f" Erlaubt sind {settings.max_upload_bytes // (1024 * 1024)} MB. Die Eingaben gingen dabei verloren."
            )
            return create_page(Request(scope), status=status, error=text)
        return None

    app.add_middleware(
        Guard,
        max_bytes=settings.max_upload_bytes,
        error_page=upload_error,
        path_max_bytes={MCP_PATH: body_limit(settings)},
    )

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        """Report that the app is running."""
        return {"status": "ok"}

    @app.get("/", response_class=HTMLResponse)
    async def validator(request: Request) -> HTMLResponse:
        """Show the validation form."""
        return page(request, "validate.html")

    async def check(files: list[tuple[str, str, bytes]]) -> list[Report]:
        """Check the uploaded files against the validator."""
        return await limited(check_upload, files, settings.kosit_url, settings.max_upload_bytes)

    def single(files: list[tuple[str, str, bytes]]) -> bool:
        """Tell whether the upload is exactly one file that is not an e-mail."""
        return len(files) == 1 and not is_eml(files[0][0], files[0][1])

    def too_large(files: list[tuple[str, str, bytes]]) -> bool:
        """Tell whether the files together exceed the upload limit."""
        return sum(len(data) for _, _, data in files) > settings.max_upload_bytes

    @app.post("/", response_class=HTMLResponse)
    async def validator_submit(request: Request) -> HTMLResponse:
        """Validate the uploaded files and show the reports."""
        try:
            async with request.form(max_files=MAX_FILES) as form:
                files = await read_files(form)
        except HTTPException:
            return page(request, "validate.html", 400, error=UNREADABLE_UPLOAD)
        if not any(data for _, _, data in files):
            return page(request, "validate.html", 400, error="Bitte mindestens eine Datei auswählen.")
        if too_large(files):
            return page(request, "validate.html", 413, error="Upload zu groß.")
        try:
            reports = await check(files)
        except kosit.KositError as exc:
            return page(request, "validate.html", 502, error=str(exc))
        status = 422 if all(r.status == "error" for r in reports) else 200
        return page(request, "validate.html", status, reports=reports)

    @app.post("/api/validate")
    async def api_validate(request: Request, format: str = "json") -> Response:
        """Validate files and answer with JSON, the XML report or the HTML report."""

        def fail(status: int, text: str) -> JSONResponse:
            """Build a JSON error response."""
            return JSONResponse({"error": text}, status_code=status)

        if format not in ("json", "report", "html"):
            return fail(400, "format muss json, report oder html sein.")
        content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if content_type == "multipart/form-data":
            try:
                async with request.form(max_files=MAX_FILES) as form:
                    files = await read_files(form)
            except HTTPException:
                return fail(400, UNREADABLE_UPLOAD)
        elif content_type in ("application/xml", "text/xml", "application/pdf", "message/rfc822"):
            name = "mail.eml" if content_type == "message/rfc822" else "upload"
            files = [(name, content_type, await request.body())]
        else:
            return fail(
                415,
                "Content-Type muss multipart/form-data, application/xml, application/pdf oder message/rfc822 sein.",
            )
        if not any(data for _, _, data in files):
            return fail(400, "Keine Datei übergeben (Multipart-Feld „file“).")
        if too_large(files):
            return fail(413, "Upload zu groß.")
        try:
            reports = await check(files)
        except kosit.KositError as exc:
            return fail(502, str(exc))
        if single(files) and reports[0].result is None:
            return fail(422, reports[0].message)
        if format != "json":
            results = [r.result for r in reports if r.result]
            if len(results) != 1:
                return fail(400, "format=report bzw. html geht nur bei genau einem Prüfergebnis.")
            if format == "report" and results[0].report:
                return Response(results[0].report, media_type="application/xml")
            if format == "html" and results[0].html:
                return HTMLResponse(results[0].html)
            return fail(404, "Für diese Datei gibt es keinen Prüfbericht.")
        if single(files):
            return JSONResponse(result_json(reports[0]))
        return JSONResponse({"results": [entry_json(r) for r in reports]})

    @app.post("/view")
    async def view(request: Request) -> Response:
        """Render the posted base64 XML as a sandboxed HTML view."""
        async with request.form(max_files=0, max_part_size=MAX_XML * 2) as form:
            encoded = form.get("xml")
        try:
            xml = base64.b64decode(str(encoded or ""), validate=True)
            html = await limited(render, xml)
        except ValueError:
            return Response("Ungültige Anfrage.", status_code=400)
        except RenderError as exc:
            return Response(str(exc), status_code=422, media_type="text/plain; charset=utf-8")
        return HTMLResponse(html, headers={"Content-Security-Policy": VIEW_CSP})

    @app.get("/api", response_class=HTMLResponse)
    async def api_docs(request: Request) -> HTMLResponse:
        """Show the API documentation with this server's base URL."""
        host = request.headers.get("host", "localhost:8080")
        scheme = request.headers.get("x-forwarded-proto", request.url.scheme)
        return page(request, "api.html", base=f"{scheme}://{host}")

    def create_page(
        request: Request,
        values: dict[str, str] | None = None,
        rows: list[dict[str, str]] | None = None,
        status: int = 200,
        **context: TemplateValue,
    ) -> HTMLResponse:
        """Render the invoice form, with default values if none are given."""
        if values is None:
            values = {"issue_date": date.today().isoformat(), "seller_country": "DE", "buyer_country": "DE"}
        profiles = {
            kind: {slug: p.to_dict() for slug, p in store.all().items()} for kind, store in profile_stores.items()
        }
        return page(
            request,
            "create.html",
            status,
            values=values,
            rows=rows or [empty_row()],
            profiles=profiles,
            kinds=KINDS,
            fields=PROFILE_FIELDS,
            autocomplete=AUTOCOMPLETE,
            max_bytes=settings.max_upload_bytes,
            units=core.UNITS,
            exemptions={key: entry.label for key, entry in core.EXEMPTIONS.items()},
            outside_vat=[key for key, entry in core.EXEMPTIONS.items() if entry.category == "O"],
            rates=[str(r) for r in core.VAT_RATES],
            **context,
        )

    @app.get("/create", response_class=HTMLResponse)
    async def create(request: Request) -> HTMLResponse:
        """Show the empty invoice form."""
        return create_page(request)

    def save_profiles(values: dict[str, str]) -> tuple[list[str], list[str]]:
        """Save the ticked profiles and return success notices and errors."""
        saved: list[str] = []
        errors: list[str] = []
        for kind, (label, prefix) in KINDS.items():
            if not values.get(f"{prefix}save"):
                continue
            store = profile_stores[kind]
            profile = store.kind.from_mapping(values, prefix)
            problems = profile.errors()
            if problems:
                errors += problems
                continue
            selected = values.get(f"{prefix}profile", "")
            try:
                values[f"{prefix}profile"] = store.save(profile, selected)
                saved.append(f"Profil „{profile.name}“ ({label}) gespeichert.")
            except KeyError, OSError:
                errors.append(f"Profil „{profile.name}“ konnte nicht gespeichert werden.")
        return saved, errors

    @app.post("/create", response_class=HTMLResponse)
    async def create_submit(request: Request) -> HTMLResponse:
        """Import an ODT, save profiles or create the e-invoice, depending on the action."""
        async with request.form(max_files=2, max_fields=5000) as form:
            values = {k: v for k, v in form.items() if isinstance(v, str) and not k.startswith("line_")}
            rows = form_rows(form)
            action = values.get("action", "create")
            visible = await read_upload(form, "pdf")
            odt = await read_upload(form, "odt")

        if action == "odt":
            try:
                if not odt:
                    raise OdtError("Bitte eine ODT-Datei auswählen.")
                parsed = await run_in_threadpool(parse_odt, odt)
            except OdtError as exc:
                return create_page(request, values, rows, 422, errors=[str(exc)])
            delivery = parsed.delivery_date.isoformat() if parsed.delivery_date else ""
            values |= {"number": parsed.number, "issue_date": parsed.issue_date.isoformat(), "delivery_date": delivery}
            rates = " / ".join(sorted({f"{row['vat_rate']} %" for row in parsed.rows}))
            notices = [f"{len(parsed.rows)} Positionen aus dem ODT übernommen (Steuersatz {rates}, bitte prüfen)."]
            return create_page(request, values, parsed.rows, notices=notices + parsed.warnings)

        notices, errors = save_profiles(values)
        if action == "save":
            if not any(values.get(f"{prefix}save") for _, prefix in KINDS.values()):
                errors.append("Kein Profil zum Speichern angehakt.")
            return create_page(request, values, rows, 422 if errors else 200, errors=errors, notices=notices)

        def again(status: int, messages: list[str], **context: TemplateValue) -> HTMLResponse:
            """Show the invoice form again with the entered values and errors."""
            return create_page(request, values, rows, status, errors=messages, notices=notices, **context)

        try:
            invoice = core.make_invoice(values, rows)
        except core.InvoiceError as exc:
            return again(422, errors + [e for e in exc.errors if e not in errors])
        if not visible:
            return again(422, ["Bitte die sichtbare Rechnung als PDF hochladen."])
        if len(visible) > settings.max_upload_bytes:
            return again(413, ["Upload zu groß."])
        try:
            created = await limited(create_einvoice, invoice, visible, settings.kosit_url, settings.gs_timeout)
        except pdf.PdfError as exc:
            return again(422, [str(exc)])
        except kosit.KositError as exc:
            return again(502, [str(exc)])
        if not created.ok:
            text = "Die E-Rechnung hat die Prüfung nicht bestanden und wurde nicht erzeugt."
            return again(422, [text], check=created.embedded_check or created.check)
        return page(
            request,
            "created.html",
            invoice=invoice,
            totals=core.compute_totals(invoice.lines),
            created=created,
            filename=slugify(invoice.number),
            notices=notices + invoice.hints(),
            errors=errors,
        )

    def lookup(kind: str) -> ProfileStore[core.Seller | core.Buyer] | None:
        """Return the profile store for a kind, or None for an unknown kind."""
        return profile_stores.get(kind)

    @app.get("/profiles", response_class=HTMLResponse)
    async def profiles(request: Request) -> HTMLResponse:
        """List all stored profiles."""
        listing = {kind: store.all() for kind, store in profile_stores.items()}
        return page(request, "profiles.html", listing=listing, kinds=KINDS)

    def edit_page(
        request: Request,
        kind: str,
        slug: str,
        values: dict[str, str],
        status: int = 200,
        errors: list[str] | None = None,
    ) -> HTMLResponse:
        """Render the profile editor."""
        return page(
            request,
            "profile_edit.html",
            status,
            kind=kind,
            slug=slug,
            values=values,
            kinds=KINDS,
            fields=PROFILE_FIELDS,
            autocomplete=AUTOCOMPLETE,
            errors=errors,
        )

    @app.get("/profiles/{kind}/new", response_class=HTMLResponse)
    async def profile_new(request: Request, kind: str) -> Response:
        """Show the form for a new profile."""
        if lookup(kind) is None:
            return Response(status_code=404)
        return edit_page(request, kind, "", {"country": "DE"})

    @app.get("/profiles/{kind}/edit/{slug}", response_class=HTMLResponse)
    async def profile_edit(request: Request, kind: str, slug: str) -> Response:
        """Show the form for an existing profile."""
        store = lookup(kind)
        try:
            profile = store.get(slug) if store else None
        except KeyError:
            profile = None
        if profile is None:
            return Response("Profil nicht gefunden.", status_code=404)
        return edit_page(request, kind, slug, profile.to_dict())

    @app.post("/profiles/{kind}/save", response_class=HTMLResponse)
    async def profile_save(request: Request, kind: str) -> Response:
        """Validate and store a profile."""
        store = lookup(kind)
        if store is None:
            return Response(status_code=404)
        async with request.form(max_files=0) as form:
            values = {k: v for k, v in form.items() if isinstance(v, str)}
        slug = values.get("slug", "")
        profile = store.kind.from_mapping(values)
        errors = profile.errors()
        if not slug and store.has_name(profile.name):
            errors.append(f"Ein Profil „{profile.name}“ existiert bereits. Bitte das vorhandene bearbeiten.")
        if not errors:
            try:
                store.save(profile, slug)
            except KeyError, OSError:
                errors = ["Profil konnte nicht gespeichert werden."]
        if errors:
            return edit_page(request, kind, slug, values, 422, errors)
        return RedirectResponse("/profiles", status_code=303)

    @app.post("/profiles/{kind}/delete/{slug}")
    async def profile_delete(kind: str, slug: str) -> Response:
        """Delete a profile."""
        store = lookup(kind)
        if store is None:
            return Response(status_code=404)
        try:
            store.delete(slug)
        except KeyError:
            return Response(status_code=404)
        return RedirectResponse("/profiles", status_code=303)

    return app


app = create_app()
