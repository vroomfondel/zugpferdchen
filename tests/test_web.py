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


def test_vat_group_profile(client: TestClient, tmp_path: Path) -> None:
    data = BUYER | {"vat_id": "", "email": "a@example.com", "vat_group": "1"}
    client.post("/profiles/customers/save", data=data)
    assert '"vat_group": "1"' in (tmp_path / "customers" / "beispiel-ag.json").read_text()
    checked = 'name="vat_group" value="1" data-vat-group checked'
    assert checked in client.get("/profiles/customers/edit/beispiel-ag").text
    client.post("/profiles/customers/save", data=BUYER | {"slug": "beispiel-ag"})
    assert checked not in client.get("/profiles/customers/edit/beispiel-ag").text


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


HEADER = "Nr: T-00 1 Ort: X Dat.: 02.01.2027"
HEADINGS = ["Pos.", "Menge", "Bezeichnung", "Leistungszeit-raum", "Einheit", "E-Preis", "G-Preis"]
GOOD = ["1", "2", "Ding", "01.01.2027", "Stück", "3,50 €", "7,00 €"]
VAT19 = ["USt", "19% USt.", "1,33 €"]


def gross(amount: str) -> list[str]:
    """Build the row with the gross total."""
    return ["Ges", "Gesamtbetrag", amount]


def odt_bytes(header: str, *rows: list[str], headings: list[str] = HEADINGS) -> bytes:
    """Build a minimal ODT with one paragraph and a table."""
    table = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
    body = "".join(
        "<t:table-row>" + "".join(f"<t:table-cell><p>{c}</p></t:table-cell>" for c in cells) + "</t:table-row>"
        for cells in [headings, *rows]
    )
    content = f'<doc xmlns:t="{table}"><p>{header}</p><t:table>{body}</t:table></doc>'
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("content.xml", content)
    return buffer.getvalue()


def test_odt(client: TestClient) -> None:
    data = odt_bytes(HEADER, GOOD, ["", "", "", "", "", "", ""], ["Netto", "", "7,00 €"], VAT19, gross("8,33 €"))
    parsed = parse_odt(data)
    assert (parsed.number, parsed.issue_date.isoformat(), parsed.warnings) == ("T-001", "2027-01-02", [])
    assert parsed.delivery_date is not None and parsed.delivery_date.isoformat() == "2027-01-01"
    assert parsed.rows[0]["unit_price"] == "3,50" and parsed.rows[0]["vat_rate"] == "19"
    response = client.post("/create", data={"action": "odt"}, files={"odt": ("a.odt", data)})
    assert response.status_code == 200 and "T-001" in response.text and 'value="2027-01-01"' in response.text
    response = client.post("/create", data={"action": "odt"}, files={"odt": ("a.odt", b"junk")})
    assert response.status_code == 422 and "keine lesbare ODT" in response.text


def test_odt_sample(client: TestClient) -> None:
    response = client.get("/static/beispielrechnung.odt")
    assert response.status_code == 200 and "/static/beispielrechnung.odt" in client.get("/create").text
    parsed = parse_odt(response.content)
    assert parsed.warnings == [] and parsed.delivery_date is not None
    assert [r["unit"] for r in parsed.rows] == ["H87", "HUR", "LS"]


def test_odt_headings() -> None:
    swapped = [*HEADINGS[:3], "Einheit", "Leistungszeitraum", *HEADINGS[5:]]
    with pytest.raises(OdtError, match="Spalten im ODT müssen so angeordnet sein: Pos., Menge"):
        parse_odt(odt_bytes(HEADER, GOOD, VAT19, gross("8,33 €"), headings=swapped))
    english = ["Pos.", "Amt", "Description", "Period", "Unit", "PPU", "SUM"]
    parsed = parse_odt(odt_bytes(HEADER, GOOD, VAT19, gross("8,33 €"), headings=english))
    assert parsed.warnings == ["Spaltenüberschriften im ODT nicht erkannt, bitte alle Positionen prüfen."]


def test_odt_compares_totals() -> None:
    parsed = parse_odt(odt_bytes(HEADER, GOOD, ["Netto", "", "7,01 €"], VAT19, gross("8.34 €")))
    assert ["Netto im ODT 7,01 €, in der E-Rechnung 7,00 €" in parsed.warnings[0], len(parsed.warnings)] == [True, 2]
    assert "Gesamtbetrag im ODT 8,34 €, in der E-Rechnung 8,33 €" in parsed.warnings[1]
    assert "Gesamtbetrag im ODT nicht gefunden" in parse_odt(odt_bytes(HEADER, GOOD, VAT19)).warnings[0]


@pytest.mark.parametrize(
    "summary",
    [
        [["USt", "- entfällt, da Auslagen -", ""], gross("7,00 €")],
        [["USt", "", ""], gross("7,00 €")],
        [["USt", "", ""], ["USt", "19% USt", "0,00 €"], gross("7,00 €")],
        [["Netto", "", "7,00 €"], gross("7,00 €")],
        [gross("7,00 €")],
    ],
)
def test_odt_without_vat(summary: list[list[str]]) -> None:
    parsed = parse_odt(odt_bytes(HEADER, GOOD, *summary))
    assert parsed.rows[0]["vat_rate"] == "0"
    assert len(parsed.warnings) == 1 and "keine USt" in parsed.warnings[0]


def test_odt_marked_rates() -> None:
    rows = [["1 **", *GOOD[1:]], ["2***", *GOOD[1:]]]
    vat = [["USt", "** 19% USt", "1,33 €"], ["USt", "*** 7% USt", "0,49 €"]]
    parsed = parse_odt(odt_bytes(HEADER, *rows, *vat, gross("15,82 €")))
    assert [(r["position"], r["vat_rate"]) for r in parsed.rows] == [("1", "19"), ("2", "7")]
    assert parsed.warnings == []
    vat[1][1] = "*** 16% USt"
    warnings = " ".join(parse_odt(odt_bytes(HEADER, *rows, *vat, gross("16,45 €"))).warnings)
    assert "Position 2: Steuersatz 16 % wird nicht unterstützt" in warnings and "Gesamtbetrag im ODT 16,45" in warnings
    warnings = " ".join(parse_odt(odt_bytes(HEADER, GOOD, *vat, gross("8,33 €"))).warnings)
    assert "Position 1: Steuersatz im ODT nicht eindeutig" in warnings


@pytest.mark.parametrize(
    ("text", "code"),
    [("Stck", "H87"), ("h", "HUR"), ("pausch.", "LS"), ("monatlich; pausch.", "MON"), ("mtl.", "MON"), ("Tag", "DAY")],
)
def test_odt_units(text: str, code: str) -> None:
    parsed = parse_odt(odt_bytes(HEADER, [*GOOD[:4], text, *GOOD[5:]], VAT19, gross("8,33 €")))
    assert (parsed.rows[0]["unit"], parsed.warnings) == (code, [])


def test_odt_unusual_rows() -> None:
    rows = [
        ["1", "", "Ohne Menge", "Oktober 2022", "1", "5,00 €", "5,00 €"],
        ["2", "-1", "Abzug", "", "360/12", "2,00 €", "-2,00 €"],
        ["3", "", "", "", "", "", ""],
        ["4", "1", "", "", "", "", ""],
        ["", "", "Fortsetzung", "", "", "", ""],
    ]
    parsed = parse_odt(odt_bytes("Nr:T-1//KORRIGIERTOrt:X Dat.:02.01.2027", *rows, VAT19, gross("3,57 €")))
    assert parsed.number == "T-1//KORRIGIERT" and parsed.delivery_date is None
    assert [r["quantity"] for r in parsed.rows] == ["1", "-1"]
    warnings = "\n".join(parsed.warnings)
    for expected in (
        "Zusatz",
        "Position 1: Menge fehlt im ODT, 1 eingetragen",
        "„360/12“ unbekannt",
        "Zeile „Fortsetzung“ nicht übernommen",
        "Kein einheitliches Leistungsdatum",
    ):
        assert expected in warnings
    assert "Achtung" not in warnings


def test_odt_missing_quantity() -> None:
    parsed = parse_odt(odt_bytes(HEADER, ["1", "", *GOOD[2:]], VAT19, gross("8,33 €")))
    assert parsed.rows[0]["quantity"] == ""
    assert parsed.warnings == [
        "Summen nicht geprüft, weil eine Menge oder ein Einzelpreis fehlt.",
        "Position 1: Menge fehlt im ODT, bitte eintragen.",
    ]


@pytest.mark.parametrize("price", ["", "€"])
def test_odt_missing_price(price: str) -> None:
    parsed = parse_odt(odt_bytes(HEADER, [*GOOD[:5], price, "7,00 EUR"], VAT19, gross("8,33 EUR")))
    assert parsed.rows[0]["unit_price"] == ""
    assert "Position 1: Einzelpreis fehlt im ODT, bitte eintragen." in parsed.warnings


def test_odt_two_rates_without_markers() -> None:
    vat7 = ["USt", "7% USt", "0,49 €"]
    parsed = parse_odt(odt_bytes(HEADER, GOOD, VAT19, vat7, gross("8,33 €")))
    assert parsed.rows[0]["vat_rate"] == "19" and "nicht eindeutig" in parsed.warnings[0]


def test_odt_row_without_number() -> None:
    net = ["", "", "", "", "", "Netto", "14,01 €"]
    parsed = parse_odt(odt_bytes(HEADER, GOOD, ["", *GOOD[1:]], net, VAT19, gross("16,66 €")))
    assert [r["position"] for r in parsed.rows] == ["1", "2"]
    assert len(parsed.warnings) == 2 and "Netto im ODT 14,01" in parsed.warnings[0]
    assert parsed.warnings[1] == "Position ohne Nummer im ODT als Position 2 übernommen."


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
