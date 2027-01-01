"""Tests for the MCP endpoint and the skill discovery."""

import base64
import hashlib
import io
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from tests.data import BUYER, SELLER
from zugpferdchen import kosit
from zugpferdchen.config import Settings
from zugpferdchen.invoice import JsonValue
from zugpferdchen.main import create_app

VERSION = "2026-07-28"
SKILL_URI = "skill://german-e-invoices/SKILL.md"
ACCEPT = {"Accept": "application/json, text/event-stream"}
XML = '<?xml version="1.0"?><a/>'


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    """Provide a running app (the MCP session manager needs the lifespan) with an unreachable validator."""
    settings = Settings("http://127.0.0.1:1/", tmp_path, 2 * 1024 * 1024, 30)
    with TestClient(create_app(settings)) as running:
        yield running


def rpc(client: TestClient, method: str, params: dict[str, JsonValue] | None = None) -> dict[str, JsonValue]:
    """Send one request of the current protocol revision and return the JSON-RPC response."""
    params = dict(params or {})
    params["_meta"] = {
        "io.modelcontextprotocol/protocolVersion": VERSION,
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    headers = {**ACCEPT, "MCP-Protocol-Version": VERSION, "Mcp-Method": method}
    name = params.get("name", params.get("uri"))
    if isinstance(name, str):
        headers["Mcp-Name"] = name
    response = client.post(
        "/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    )
    body: dict[str, JsonValue] = response.json()
    return body


def result(client: TestClient, method: str, params: dict[str, JsonValue] | None = None) -> dict[str, JsonValue]:
    """Return the result of a request that must succeed."""
    value = rpc(client, method, params)["result"]
    assert isinstance(value, dict)
    return value


def call(client: TestClient, name: str, arguments: dict[str, JsonValue]) -> tuple[bool, str]:
    """Call a tool and return its error flag and text."""
    value = result(client, "tools/call", {"name": name, "arguments": arguments})
    return bool(value.get("isError")), str(value["content"])


def test_discover_and_tools(client: TestClient) -> None:
    capabilities = result(client, "server/discover")["capabilities"]
    assert isinstance(capabilities, dict)
    assert "io.modelcontextprotocol/skills" in str(capabilities["extensions"])
    assert "resources" in capabilities
    tools = result(client, "tools/list")["tools"]
    assert isinstance(tools, list)
    assert [t["name"] for t in tools if isinstance(t, dict)] == [
        "validate_invoice",
        "render_invoice",
        "create_invoice",
    ]
    assert all(isinstance(t, dict) and t["outputSchema"] for t in tools)


def test_initialize_for_older_clients(client: TestClient) -> None:
    params = {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}
    response = client.post(
        "/mcp", headers=ACCEPT, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": params}
    )
    assert response.status_code == 200
    assert '"protocolVersion":"2025-11-25"' in response.text
    assert SKILL_URI in response.text
    assert "mcp-session-id" not in response.headers


@pytest.mark.parametrize("arguments", [{"xml": XML}, {"content_base64": base64.b64encode(XML.encode()).decode()}])
def test_validate_unreachable(client: TestClient, arguments: dict[str, JsonValue]) -> None:
    error, text = call(client, "validate_invoice", arguments)
    assert error and "KoSIT-Validator ist nicht erreichbar" in text


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({}, "Genau eines"),
        ({"xml": XML, "content_base64": "eA=="}, "Genau eines"),
        ({"content_base64": "no base64!"}, "Base64"),
        ({"content_base64": base64.b64encode(b"%PDF-1.4 broken").decode()}, ""),
    ],
)
def test_validate_rejects(client: TestClient, arguments: dict[str, JsonValue], message: str) -> None:
    error, text = call(client, "validate_invoice", arguments)
    assert error and message in text


def test_validate_eml_result_shape(client: TestClient) -> None:
    mail = "Subject: x\nContent-Type: text/plain\n\nhello\n"
    value = result(
        client,
        "tools/call",
        {"name": "validate_invoice", "arguments": {"xml": mail, "filename": "a.eml"}},
    )
    assert not value.get("isError")
    assert "Anhänge" in str(value["structuredContent"])


def test_create(client: TestClient) -> None:
    line: dict[str, JsonValue] = {"description": "Beratung", "quantity": 1.125, "unit_price": 100, "vat_rate": 19}
    seller: dict[str, JsonValue] = dict(SELLER)
    buyer: dict[str, JsonValue] = dict(BUYER)
    invoice: dict[str, JsonValue] = {
        "number": "R-1",
        "issue_date": "2027-01-01",
        "payment_terms": "sofort",
        "seller": seller,
        "buyer": buyer,
        "lines": [line],
    }
    pdf = base64.b64encode(b"%PDF-1.4").decode()
    error, text = call(client, "create_invoice", {"invoice": invoice, "pdf_base64": pdf})
    # the data is accepted, only the validator is missing
    assert error and "KoSIT-Validator ist nicht erreichbar" in text
    error, text = call(client, "create_invoice", {"invoice": {**invoice, "number": ""}, "pdf_base64": pdf})
    assert error and "Rechnungsnummer fehlt" in text
    group: dict[str, JsonValue] = {**invoice, "buyer": {**buyer, "vat_group": True}}
    error, text = call(client, "create_invoice", {"invoice": group, "pdf_base64": pdf})
    assert error and "USt darf nicht berechnet werden" in text
    group |= {"lines": [{**line, "vat_rate": 0}], "seller": {**seller, "register_id": "HRB 1"}}
    error, text = call(client, "create_invoice", {"invoice": group, "pdf_base64": pdf})
    assert error and "KoSIT-Validator ist nicht erreichbar" in text
    plain: dict[str, JsonValue] = {**invoice, "buyer": {**buyer, "vat_group": False}}
    assert "nicht erreichbar" in call(client, "create_invoice", {"invoice": plain, "pdf_base64": pdf})[1]


def test_skill_extension(client: TestClient) -> None:
    skills = result(client, "skills/list")["skills"]
    assert isinstance(skills, list) and len(skills) == 1
    entry = skills[0]
    assert isinstance(entry, dict)
    assert entry["uri"] == SKILL_URI
    assert result(client, "skills/get", {"uri": SKILL_URI})["skill"] == entry
    contents = result(client, "resources/read", {"uri": SKILL_URI})["contents"]
    assert isinstance(contents, list) and isinstance(contents[0], dict)
    content = contents[0]
    digest = f"sha256:{hashlib.sha256(str(content['text']).encode()).hexdigest()}"
    assert digest in str(entry["resources"])
    assert SKILL_URI in str(result(client, "resources/list"))


def test_skill_well_known(client: TestClient) -> None:
    (entry,) = client.get("/.well-known/agent-skills/index.json").json()["skills"]
    skill = client.get(entry["url"])
    assert skill.status_code == 200
    assert skill.headers["content-type"].startswith("text/markdown")
    assert entry["digest"] == f"sha256:{hashlib.sha256(skill.content).hexdigest()}"
    assert skill.headers["etag"] == f'"{entry["digest"]}"'
    (hermes,) = client.get("/.well-known/skills/index.json").json()["skills"]
    assert hermes["files"] == ["SKILL.md"]
    assert client.get(f"/.well-known/skills/{hermes['name']}/SKILL.md").content == skill.content
    assert client.get("/.well-known/skills/x/SKILL.md").status_code == 404
    assert client.get("/.well-known/agent-skills/german-e-invoices/%2e%2e/%2e%2e/main.py").status_code == 404


@pytest.mark.parametrize("origin", ["https://evil.example", "http://testserver", "null"])
def test_origin_refused(client: TestClient, origin: str) -> None:
    for version in (VERSION, "2025-11-25"):
        headers = {**ACCEPT, "Origin": origin, "MCP-Protocol-Version": version}
        assert client.post("/mcp", headers=headers, json={}).status_code == 403
        assert client.get("/mcp", headers=headers).status_code == 403


def test_upload_limit(client: TestClient) -> None:
    # larger than the HTTP routes allow, but within the base64 allowance of /mcp
    data = base64.b64encode(b"x" * (2 * 1024 * 1024)).decode()
    assert call(client, "validate_invoice", {"content_base64": data})[1]
    big = base64.b64encode(b"x" * (2 * 1024 * 1024 + 1)).decode()
    error, text = call(client, "validate_invoice", {"content_base64": big})
    assert error and "Upload zu groß" in text
    assert client.post("/mcp", headers=ACCEPT, content=b"x" * (5 * 1024 * 1024)).status_code == 413


@pytest.fixture
def accepting(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replace the validator by one that accepts everything."""
    verdict = kosit.Result(True, "accept", "XRechnung", [], [kosit.Message("W1", "warn")], b"", "")
    monkeypatch.setattr(kosit, "validate", lambda xml, url, timeout=90: verdict)


def structured(client: TestClient, name: str, arguments: dict[str, JsonValue]) -> dict[str, JsonValue]:
    """Call a tool that must succeed and return its structured content."""
    value = result(client, "tools/call", {"name": name, "arguments": arguments})
    assert not value.get("isError"), value
    content = value["structuredContent"]
    assert isinstance(content, dict)
    # the SDK nests a union return type under "result"
    inner = content.get("result", content)
    assert isinstance(inner, dict)
    return inner


@pytest.mark.usefixtures("accepting")
def test_validate_matches_api(client: TestClient) -> None:
    api = client.post("/api/validate", content=XML, headers={"Content-Type": "application/xml"}).json()
    assert structured(client, "validate_invoice", {"xml": XML}) == api
    mail = (
        "Subject: s\nFrom: a@example.com\nDate: d\nContent-Type: application/xml\n"
        f'Content-Disposition: attachment; filename="r.xml"\n\n{XML}\n'
    )
    headers = {"Content-Type": "message/rfc822"}
    api = client.post("/api/validate", content=mail, headers=headers).json()
    assert api["results"][0]["mail"]["subject"] == "s"
    tool = structured(client, "validate_invoice", {"xml": mail, "filename": "mail.eml"})
    assert tool == api


@pytest.mark.skipif(shutil.which("gs") is None, reason="ghostscript not installed")
@pytest.mark.usefixtures("accepting")
def test_create_pdf(client: TestClient) -> None:
    writer = PdfWriter()
    writer.add_blank_page(595, 842)
    buffer = io.BytesIO()
    writer.write(buffer)
    invoice: dict[str, JsonValue] = {
        "number": "R 1",
        "issue_date": "2027-01-01",
        "payment_terms": "sofort",
        "seller": dict(SELLER),
        "buyer": dict(BUYER),
        "lines": [{"description": "Beratung", "quantity": 1.125, "unit_price": "100,00", "vat_rate": 19}],
    }
    arguments: dict[str, JsonValue] = {"invoice": invoice, "pdf_base64": base64.b64encode(buffer.getvalue()).decode()}
    created = structured(client, "create_invoice", arguments)
    assert created["created"] is True and created["message"] == "E-Rechnung erzeugt."
    assert (created["filename"], created["net"], created["tax"], created["gross"]) == (
        "r-1.pdf",
        "112.50",
        "21.38",
        "133.88",
    )
    assert base64.b64decode(str(created["pdf_base64"])).startswith(b"%PDF")
    assert structured(client, "validate_invoice", {"content_base64": created["pdf_base64"]})["source"] == "pdf"


def test_render(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("zugpferdchen.mcp_server.render", lambda xml: f"<p>{xml.decode()}</p>")
    assert structured(client, "render_invoice", {"xml": "<a/>"}) == {"html": "<p><a/></p>"}
