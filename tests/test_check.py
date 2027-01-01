"""Tests for upload checking: XML safety, versions, e-mails, HTTP endpoints and rendering."""

import base64
from email.message import EmailMessage
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.data import ROWS, form_values
from zugpferdchen import check, kosit, mail, pdf, render, xmlsafe
from zugpferdchen import invoice as core
from zugpferdchen.config import Settings
from zugpferdchen.main import create_app

XML = {"Content-Type": "application/xml"}
UBL = "urn:oasis:names:specification:ubl:schema:xsd:"
OLD_ID = "urn:cen.eu:en16931:2017#compliant#urn:xoev-de:kosit:standard:xrechnung_2.3"
LAUGHS = b'<?xml version="1.0"?><!DOCTYPE a [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;">]><a>&b;</a>'
XXE = b'<?xml version="1.0"?><!DOCTYPE a [<!ENTITY x SYSTEM "file:///etc/passwd">]><a>&x;</a>'


def ubl(customization: str) -> bytes:
    """Minimal UBL invoice with the given CustomizationID."""
    return (
        f'<Invoice xmlns="{UBL}Invoice-2" xmlns:cbc="{UBL}CommonBasicComponents-2">'
        f"<cbc:CustomizationID>{customization}</cbc:CustomizationID><cbc:ID>T-1</cbc:ID></Invoice>"
    ).encode()


def cii() -> bytes:
    """CII invoice built from the test form data."""
    return core.build_xml(core.make_invoice(form_values(), ROWS))


def eml(*attachments: tuple[str, bytes, str]) -> bytes:
    """E-mail with (name, data, content type) attachments."""
    message = EmailMessage()
    message["Subject"], message["From"], message["Date"] = (
        "Rechnung",
        "a@example.com",
        "Fri, 01 Jan 2027 10:00:00 +0100",
    )
    message.set_content("Anbei.")
    for name, data, content_type in attachments:
        main, sub = content_type.split("/")
        message.add_attachment(data, maintype=main, subtype=sub, filename=name)
    return message.as_bytes()


def fake_validate(xml: bytes, url: str) -> kosit.Result:
    """Stand-in for the validator that accepts everything."""
    return kosit.Result(True, "accept", "Szenario", [], [], b"<report/>", "")


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """App client with a faked validator."""
    monkeypatch.setattr(kosit, "validate", fake_validate)
    return TestClient(create_app(Settings("http://127.0.0.1:1/", tmp_path, 1024 * 1024, 30)))


@pytest.mark.parametrize("payload", [LAUGHS, XXE, XXE.decode().encode("utf-16")])
def test_dtd_rejected(client: TestClient, payload: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(kosit, "validate", lambda *_: pytest.fail("reached the validator"))
    response = client.post("/api/validate", content=payload, headers=XML)
    assert response.status_code == 422 and "DOCTYPE" in response.json()["error"]
    assert client.post("/view", data={"xml": base64.b64encode(payload).decode()}).status_code == 422
    assert client.post("/", files={"file": ("a.xml", payload)}).status_code == 422


def test_exotic_encoding_rejected() -> None:
    with pytest.raises((xmlsafe.UnsafeXml, xmlsafe.MalformedXml)):
        xmlsafe.inspect(b'<?xml version="1.0" encoding="cp037"?><a/>')


def test_malformed_never_reaches_validator(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(kosit, "validate", lambda *_: pytest.fail("reached the validator"))
    report = check.check_xml("a.xml", b"not xml", "xml", "")
    assert report.result is not None
    assert report.status == "invalid" and report.result.errors[0].code == "xml-not-well-formed"


def test_versions() -> None:
    assert xmlsafe.inspect(ubl(OLD_ID)).xrechnung_version == (2, 3)
    assert xmlsafe.inspect(cii()).xrechnung_version == (3, 0)
    assert xmlsafe.inspect(cii()).syntax == "cii"
    assert xmlsafe.inspect(ubl("urn:cen.eu:en16931:2017")).xrechnung_version is None


def test_outdated_is_not_plain_valid(client: TestClient) -> None:
    body = client.post("/api/validate", content=ubl(OLD_ID), headers=XML).json()
    assert (body["status"], body["valid"], body["outdated"]["declared"]) == ("outdated", True, "XRechnung 2.3")
    page = client.post("/", files={"file": ("a.xml", ubl(OLD_ID))}).text
    assert "⚠ veraltet" in page and "01.02.2024" in page and "✔ gültig" not in page


def test_unsupported_version(monkeypatch: pytest.MonkeyPatch) -> None:
    result = kosit.Result(False, "reject", "", [kosit.Message("no-scenario", "x")], [], b"", "")
    monkeypatch.setattr(kosit, "validate", lambda *_: result)
    assert check.check_xml("a", ubl(OLD_ID.replace("2.3", "1.2")), "xml", "").status == "unsupported"


def test_single_file_shape_unchanged(client: TestClient) -> None:
    body = client.post("/api/validate", content=cii(), headers=XML).json()
    assert {"valid", "recommendation", "scenario", "errors", "warnings", "source"} <= body.keys()
    assert "results" not in body and body["status"] == "valid"


def test_multiple_files(client: TestClient) -> None:
    files = [("file", ("a.xml", cii())), ("file", ("b.xml", ubl(OLD_ID)))]
    results = client.post("/api/validate", files=files).json()["results"]
    assert [(r["file"], r["status"]) for r in results] == [("a.xml", "valid"), ("b.xml", "outdated")]
    assert client.post("/api/validate?format=report", files=files).status_code == 400
    assert client.post("/", files=files).text.count('action="/view"') == 2


def test_total_limit(client: TestClient) -> None:
    files = [("file", (f"{i}.xml", b"x" * 400_000)) for i in range(3)]
    assert client.post("/api/validate", files=files).status_code == 413


def test_eml(client: TestClient) -> None:
    data = eml(
        ("rechnung.xml", cii(), "application/xml"),
        ("../../bild.png", b"\x89PNG", "image/png"),
        ("kaputt.pdf", b"%PDF-1.4 kaputt", "application/pdf"),
    )
    body = client.post("/api/validate", content=data, headers={"Content-Type": "message/rfc822"}).json()
    assert [(r["file"], r["status"]) for r in body["results"]] == [
        ("mail.eml / rechnung.xml", "valid"),
        ("mail.eml / bild.png", "skipped"),
        ("mail.eml / kaputt.pdf", "error"),
    ]
    assert body["results"][0]["mail"]["subject"] == "Rechnung"
    assert "a@example.com" in client.post("/", files={"file": ("m.eml", data)}).text


def test_nested_mail_and_limits() -> None:
    inner = EmailMessage()
    inner["Subject"] = "innen"
    inner.set_content("x")
    inner.add_attachment(cii(), maintype="application", subtype="xml", filename="innen.xml")
    outer = EmailMessage()
    outer["Subject"] = "aussen"
    outer.set_content("y")
    outer.add_attachment(inner)
    assert [a.name for a in mail.parse_eml(outer.as_bytes(), 10**6).attachments] == ["innen.xml"]
    many = eml(*[(f"{i}.xml", b"<a/>", "application/xml") for i in range(30)])
    parsed = mail.parse_eml(many, 10**6)
    assert len(parsed.attachments) == mail.MAX_ATTACHMENTS and parsed.notes
    with pytest.raises(mail.MailError):
        mail.parse_eml(many, 10)
    with pytest.raises(mail.MailError):
        mail.parse_eml(b"junk", 100)


def test_deeply_nested_mail() -> None:
    body = b"Content-Type: text/plain\n\nx\n"
    for _ in range(2000):
        body = b"Content-Type: message/rfc822\n\n" + body
    try:
        assert mail.parse_eml(b"Subject: n\n" + body, 10**7).notes
    except mail.MailError:
        pass


def test_plain_pdf_next_to_xml(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(kosit, "validate", fake_validate)
    monkeypatch.setattr(pdf, "extract_xml", _no_xml)
    files = [("a.xml", "", cii()), ("b.pdf", "", b"%PDF-1.4")]
    assert [r.status for r in check.check_upload(files, "", 10**6)] == ["valid", "copy"]
    assert [r.status for r in check.check_upload(files[1:], "", 10**6)] == ["error"]


def _no_xml(data: bytes) -> bytes:
    """Stand-in for extract_xml that finds no XML."""
    raise pdf.NoEmbeddedXml("keine eingebettete XML")


def test_safe_name() -> None:
    assert mail.safe_name("..\\..\\x\u202egpj.exe") == "xgpj.exe"
    assert len(mail.safe_name("a" * 300 + ".xml")) <= 100


def test_view_headers(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("zugpferdchen.main.render", lambda xml: "<html>ok</html>")
    response = client.post("/view", data={"xml": base64.b64encode(cii()).decode()})
    policy = response.headers["content-security-policy"]
    assert response.status_code == 200 and policy.startswith("sandbox;") and "default-src 'none'" in policy
    assert "allow-scripts" not in policy
    assert client.post("/view", data={"xml": "!!"}).status_code == 400


@pytest.mark.skipif(not render.xsl_dir().is_dir(), reason="VIZ_DIR not set")
def test_render() -> None:
    evil = form_values(number="<script>alert(1)</script>", seller_name="Müller GmbH")
    xml = core.build_xml(core.make_invoice(evil, ROWS))
    html = render.render(xml)
    assert "Müller GmbH" in html and "<script" not in html and "Beratung" in html
    latin = xml.decode().replace("encoding='utf-8'", "encoding='iso-8859-1'").encode("iso-8859-1")
    assert "Müller GmbH" in render.render(latin)
