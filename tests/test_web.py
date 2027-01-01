"""Tests for the web pages, the API, profiles, ODT import and report parsing."""

import io
import zipfile
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.data import BUYER, SELLER, form_values
from zugpferdchen import kosit
from zugpferdchen.config import Settings
from zugpferdchen.invoice import Seller
from zugpferdchen.main import create_app, format_eur
from zugpferdchen.odt import OdtError, parse_odt
from zugpferdchen.profiles import ProfileStore, slugify

XML = {"Content-Type": "application/xml"}


def make_client(tmp_path: Path, max_upload: int = 1024 * 1024) -> TestClient:
    """Create a test client whose validator URL is unreachable."""
    settings = Settings("http://127.0.0.1:1/", tmp_path, max_upload, 30)
    return TestClient(create_app(settings))


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    """Provide a test client with the default upload limit."""
    return make_client(tmp_path)


def test_pages(client: TestClient) -> None:
    for path in ("/", "/create", "/profiles", "/api", "/profiles/sellers/new", "/healthz", "/static/app.js"):
        assert client.get(path).status_code == 200, path


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Origin": "http://testserver", "X-Forwarded-Proto": "https"},
    ],
)
def test_cross_site_rejected(client: TestClient, headers: dict[str, str]) -> None:
    for path in ("/", "/create", "/api/validate", "/profiles/sellers/save", "/profiles/sellers/delete/x"):
        assert client.post(path, headers=headers).status_code == 403, path
    assert client.put("/anything", headers=headers).status_code == 403
    assert client.delete("/anything", headers=headers).status_code == 403


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"},
        {"Origin": "https://z.example", "X-Forwarded-Proto": "https", "X-Forwarded-Host": "z.example"},
        {"Origin": "https://z.example", "Host": "z.example:443"},
    ],
)
def test_same_site_and_scripts_allowed(client: TestClient, headers: dict[str, str]) -> None:
    response = client.post("/profiles/sellers/save", data=SELLER, headers=headers, follow_redirects=False)
    assert response.status_code == 303
    assert client.post("/api/validate", content=b"<a/>", headers=XML | headers).status_code == 502


def test_upload_limit(tmp_path: Path) -> None:
    client = make_client(tmp_path, max_upload=1000)
    assert client.post("/api/validate", content=b"x" * 2000, headers=XML).status_code == 413
    assert client.post("/api/validate", content=b"x" * 3_000_000, headers=XML).status_code == 413
    chunks = (b"x" * 500_000 for _ in range(6))
    assert client.post("/api/validate", content=chunks, headers=XML).status_code == 413
    files = {"file": ("a.xml", b"x" * 3_000_000)}
    response = client.post("/", files=files)
    assert response.status_code == 413
    assert "<form" in response.text and "Upload zu groß." in response.text


def test_create_upload_limit_is_a_page(tmp_path: Path) -> None:
    client = make_client(tmp_path, max_upload=1024 * 1024)
    response = client.post("/create", data=form_values(), files={"pdf": ("a.pdf", b"x" * 3_000_000)})
    assert response.status_code == 413
    assert "<form" in response.text and "Erlaubt sind 1 MB" in response.text
    assert 'data-max-bytes="1048576"' in client.get("/create").text


def test_format_eur() -> None:
    assert [format_eur(Decimal(v)) for v in ("2482.80", "-1234567.05", "0.00")] == [
        "2.482,80 €",
        "-1.234.567,05 €",
        "0,00 €",
    ]


def test_too_many_files(client: TestClient) -> None:
    files = [("file", (f"{n}.xml", b"<a/>")) for n in range(21)]
    response = client.post("/", files=files)
    assert response.status_code == 400
    assert "<form" in response.text and "mehr als 20 Dateien" in response.text
    response = client.post("/api/validate", files=files)
    assert response.status_code == 400
    assert "mehr als 20 Dateien" in response.json()["error"]


def test_api_errors(client: TestClient) -> None:
    assert client.post("/api/validate", content=b"x", headers={"Content-Type": "text/plain"}).status_code == 415
    assert client.post("/api/validate", content=b"", headers=XML).status_code == 400
    assert client.post("/api/validate?format=zip", content=b"<a/>", headers=XML).status_code == 400
    response = client.post("/api/validate", content=b"<a/>", headers=XML)
    assert response.status_code == 502 and "nicht erreichbar" in response.json()["error"]


def test_profiles_roundtrip(client: TestClient, tmp_path: Path) -> None:
    client.post("/profiles/sellers/save", data=SELLER)
    client.post("/profiles/customers/save", data=BUYER)
    assert (tmp_path / "sellers" / "muster-gmbh.json").is_file()
    assert (tmp_path / "customers" / "beispiel-ag.json").is_file()
    assert "Muster GmbH" in client.get("/profiles").text
    client.post("/profiles/sellers/save", data=SELLER | {"city": "Neustadt", "slug": "muster-gmbh"})
    assert "Neustadt" in client.get("/profiles/sellers/edit/muster-gmbh").text
    client.post("/profiles/sellers/delete/muster-gmbh")
    assert not list((tmp_path / "sellers").iterdir())


def test_new_profile_does_not_overwrite(client: TestClient) -> None:
    client.post("/profiles/sellers/save", data=SELLER)
    data = SELLER | {"name": SELLER["name"].upper(), "city": "Neustadt"}
    response = client.post("/profiles/sellers/save", data=data)
    assert response.status_code == 422
    assert "existiert bereits" in response.text and "Neustadt" in response.text
    assert SELLER["city"] in client.get("/profiles/sellers/edit/muster-gmbh").text
    client.post("/create", data=form_values(action="save", seller_save="1", seller_city="Neustadt"))
    assert "Neustadt" in client.get("/profiles/sellers/edit/muster-gmbh").text


def test_invalid_profile_not_saved(client: TestClient, tmp_path: Path) -> None:
    assert client.post("/profiles/sellers/save", data=SELLER | {"iban": "DE00"}).status_code == 422
    assert not (tmp_path / "sellers").exists()


def test_no_path_traversal(client: TestClient, tmp_path: Path) -> None:
    (tmp_path / "secret.json").write_text("{}")
    assert client.post("/profiles/sellers/save", data=SELLER | {"slug": "../secret"}).status_code == 422
    assert client.post("/profiles/sellers/delete/..%2Fsecret").status_code == 404
    assert client.post("/profiles/sellers/delete/.hidden").status_code == 404
    assert client.get("/profiles/sellers/edit/..%2Fsecret").status_code == 404
    assert (tmp_path / "secret.json").read_text() == "{}"


def test_slugs(tmp_path: Path) -> None:
    assert slugify("Müller & Söhne ../") == "mueller-soehne"
    store = ProfileStore(tmp_path, Seller)
    assert store.save(Seller(name="A B")) == "a-b"
    assert store.save(Seller(name="a b")) == "a-b"
    assert store.save(Seller(name="A-B")) == "a-b-2"


def test_form_keeps_values_on_error(client: TestClient) -> None:
    data = form_values(
        number="KEEP-42",
        buyer_buyer_reference="",
        line_description="Dinge",
        line_position="1",
        line_quantity="1",
        line_unit="H87",
        line_unit_price="5,00",
        line_vat_rate="7",
    )
    response = client.post("/create", data=data)
    assert response.status_code == 422
    for expected in ("KEEP-42", "Dinge", "5,00", "BT-10"):
        assert expected in response.text


def test_html_is_escaped(client: TestClient) -> None:
    evil = "</script><img src=x>"
    client.post("/profiles/sellers/save", data=SELLER | {"name": evil})
    assert evil not in client.get("/create").text


def odt_bytes(header: str, cells: list[str]) -> bytes:
    """Build a minimal ODT with one paragraph and a one-row table."""
    table = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
    row = "".join(f"<t:table-cell><p>{c}</p></t:table-cell>" for c in cells)
    content = f'<doc xmlns:t="{table}"><p>{header}</p><t:table><t:table-row>{row}</t:table-row></t:table></doc>'
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("content.xml", content)
    return buffer.getvalue()


def test_odt(client: TestClient) -> None:
    data = odt_bytes("Nr: T-00 1 Ort: X Dat.: 02.01.2027", ["1", "2", "Ding", "", "", "3,50 €", "7,00 €"])
    parsed = parse_odt(data)
    assert (parsed.number, parsed.issue_date.isoformat(), parsed.warnings) == ("T-001", "2027-01-02", [])
    assert parsed.rows[0]["unit_price"] == "3,50"
    response = client.post("/create", data={"action": "odt"}, files={"odt": ("a.odt", data)})
    assert response.status_code == 200 and "T-001" in response.text
    response = client.post("/create", data={"action": "odt"}, files={"odt": ("a.odt", b"junk")})
    assert response.status_code == 422 and "keine lesbare ODT" in response.text


@pytest.mark.parametrize("data", [b"junk", odt_bytes("nichts", ["1"]), odt_bytes("Nr:1 Ort Dat.:99.99.2027", [])])
def test_odt_rejects(data: bytes) -> None:
    with pytest.raises(OdtError):
        parse_odt(data)


def test_report_parsing() -> None:
    report = (
        f'<r:report xmlns:r="{kosit.REP}" valid="false"><r:scenarioMatched><s:scenario xmlns:s="{kosit.SCENARIOS}">'
        "<s:name>Szenario</s:name></s:scenario><r:validationStepResult>"
        '<r:message level="error" code="BR-1">kaputt</r:message><r:message level="warning" code="W">na</r:message>'
        "</r:validationStepResult></r:scenarioMatched><r:assessment><r:reject><r:explanation>"
        f'<html xmlns="{kosit.XHTML}"><head><meta charset="utf-8"/></head><body>x</body></html>'
        "</r:explanation></r:reject></r:assessment></r:report>"
    ).encode()
    result = kosit.parse_report(report)
    assert (result.valid, result.recommendation, result.scenario) == (False, "reject", "Szenario")
    assert [m.code for m in result.errors] == ["BR-1"] and [m.code for m in result.warnings] == ["W"]
    assert result.html.startswith("<!DOCTYPE html><html>") and "x</body>" in result.html
    with pytest.raises(kosit.KositError):
        kosit.parse_report(b"<other/>")
