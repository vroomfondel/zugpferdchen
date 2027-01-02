"""Tests for invoice totals, number parsing, validation and XML generation."""

import xml.etree.ElementTree as ET
from decimal import Decimal

import pytest

from tests.data import ROWS, form_values
from zugpferdchen import invoice as core

RAM = "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"


def test_totals_per_rate() -> None:
    built = core.make_invoice(form_values(), ROWS)
    totals = core.compute_totals(built.lines)
    assert [(g.rate, g.basis, g.tax, built.category(g.rate)) for g in totals.groups] == [
        (Decimal(19), Decimal("225.25"), Decimal("42.80"), "S"),
        (Decimal(7), Decimal("29.97"), Decimal("2.10"), "S"),
        (Decimal(0), Decimal("10.00"), Decimal("0.00"), "Z"),
    ]
    assert (totals.net, totals.tax, totals.gross) == (Decimal("265.22"), Decimal("44.90"), Decimal("310.12"))


def test_round_half_up_and_discount_line() -> None:
    rows = [ROWS[0] | {"quantity": "1", "unit_price": "0,125"}, ROWS[1] | {"quantity": "-1", "unit_price": "0,125"}]
    lines = core.make_invoice(form_values(exemption=""), rows).lines
    assert [line.net for line in lines] == [Decimal("0.13"), Decimal("-0.13")]


@pytest.mark.parametrize(
    ("text", "expected"), [("1.234,56", "1234.56"), ("1234.56", "1234.56"), ("0.500", "0.500"), ("12 €", "12")]
)
def test_parse_decimal(text: str, expected: str) -> None:
    assert core.parse_decimal(text) == Decimal(expected)


@pytest.mark.parametrize("text", ["1.234", "abc", "", "NaN", "1,23456", "1e20"])
def test_parse_decimal_rejects(text: str) -> None:
    with pytest.raises(ValueError):
        core.parse_decimal(text)


def test_validation_errors() -> None:
    with pytest.raises(core.InvoiceError) as caught:
        core.make_invoice(form_values(seller_iban="DE00120300000000202051", buyer_buyer_reference="", number=""), [])
    text = " ".join(caught.value.errors)
    for expected in ("IBAN", "BT-10", "Rechnungsnummer", "Rechnungsposition"):
        assert expected in text


def test_duplicate_position() -> None:
    with pytest.raises(core.InvoiceError, match="doppelt"):
        core.make_invoice(form_values(), [ROWS[0], ROWS[0]])


def test_errors_name_the_shown_position() -> None:
    rows = [ROWS[0], ROWS[2] | {"description": ""}]
    with pytest.raises(core.InvoiceError) as caught:
        core.make_invoice(form_values(), rows)
    assert caught.value.errors == ["Position 3: Bezeichnung fehlt."]


def test_no_negative_zero() -> None:
    rows = [ROWS[0], ROWS[2] | {"quantity": "-1"}]
    built = core.make_invoice(form_values(), rows)
    assert str(core.compute_totals(built.lines).groups[1].tax) == "0.00"
    assert b"-0.00" not in core.build_xml(built)
    assert str(core.money(Decimal("-0.001"))) == "0.00"


@pytest.mark.parametrize(
    "vat_id", ["DE123456788", "de 123.456.788", "ATU12345675", "EL094259216", "CHE-107.787.577 MWST", "IT00743110157"]
)
def test_vat_id_accepted(vat_id: str) -> None:
    assert core.make_invoice(form_values(buyer_vat_id=vat_id), ROWS).buyer.vat_id.isalnum()


@pytest.mark.parametrize("vat_id", ["DE1", "ABC", "HALLO", "XX12345", "DE123456789", "123456788", "ATU12345670"])
def test_vat_id_rejected(vat_id: str) -> None:
    with pytest.raises(core.InvoiceError, match="Kunde: USt-IdNr"):
        core.make_invoice(form_values(buyer_vat_id=vat_id), ROWS)


@pytest.mark.parametrize(
    ("country", "vat_id", "hint"),
    [
        ("DE", "DE123456788", False),
        ("FR", "DE123456788", True),
        ("GR", "EL094259216", False),
        ("GB", "XI980780684", False),
        ("CH", "CHE107787577MWST", False),
    ],
)
def test_vat_id_country_hint(country: str, vat_id: str, hint: bool) -> None:
    built = core.make_invoice(form_values(buyer_country=country, buyer_vat_id=vat_id), ROWS)
    assert bool(built.hints()) is hint


def test_xml_content() -> None:
    built = core.make_invoice(form_values(note="Hinweis\x00"), ROWS)
    root = ET.fromstring(core.build_xml(built))
    taxes = root.findall(f".//{{{RAM}}}ApplicableHeaderTradeSettlement/{{{RAM}}}ApplicableTradeTax")
    assert [t.findtext(f"{{{RAM}}}CategoryCode") for t in taxes] == ["S", "S", "Z"]
    assert root.findtext(f".//{{{RAM}}}GrandTotalAmount") == "310.12"
    assert core.CUSTOMIZATION in [e.text for e in root.iter(f"{{{RAM}}}ID")]
    assert built.note == "Hinweis"


ZERO = [ROWS[2]]


def texts(root: ET.Element, path: str) -> list[str | None]:
    """Return the texts of all elements under a path of RAM tags."""
    return [e.text for e in root.findall(".//" + "/".join(f"{{{RAM}}}{tag}" for tag in path.split("/")))]


def test_vat_group_has_no_vat_ids() -> None:
    values = form_values(exemption="", buyer_vat_group="1", seller_register_id="HRB 1", seller_tax_number="12/345")
    built = core.make_invoice(values, ZERO)
    root = ET.fromstring(core.build_xml(built))
    schemes = [e.get("schemeID") for e in root.iter(f"{{{RAM}}}ID") if e.get("schemeID")]
    assert schemes == ["FC"]
    assert texts(root, "SellerTradeParty/SpecifiedLegalOrganization/ID") == ["HRB 1"]
    assert texts(root, "SpecifiedLineTradeSettlement/ApplicableTradeTax/CategoryCode") == ["O"]
    assert texts(root, "SpecifiedLineTradeSettlement/ApplicableTradeTax/RateApplicablePercent") == []
    assert texts(root, "ExemptionReasonCode") == ["VATEX-EU-O"]
    assert "Organschaft" in str(texts(root, "ExemptionReason")[0])


def test_vat_group_member_without_vat_id() -> None:
    values = form_values(buyer_vat_group="1", exemption="", seller_register_id="HRB 1", seller_vat_id="")
    values |= {"buyer_vat_id": "", "buyer_email": "kreditoren@example.com"}
    root = ET.fromstring(core.build_xml(core.make_invoice(values, ZERO)))
    assert texts(root, "URIUniversalCommunication/URIID") == ["rechnung@example.com", "kreditoren@example.com"]
    with pytest.raises(core.InvoiceError, match="E-Mail-Adresse nötig"):
        core.make_invoice(values | {"buyer_email": ""}, ZERO)
    with pytest.raises(core.InvoiceError, match="Rechnungssteller: USt-IdNr. oder Steuernummer fehlt"):
        core.make_invoice(form_values(seller_register_id="HRB 1", seller_vat_id="", exemption=""), ROWS[:1])


TAX_NUMBER_ONLY = {"seller_vat_id": "", "seller_tax_number": "12/345/67890", "seller_register_id": "HRB 1"}


def test_seller_with_tax_number_only() -> None:
    root = ET.fromstring(core.build_xml(core.make_invoice(form_values(**TAX_NUMBER_ONLY), ROWS)))
    ids = [(e.get("schemeID"), e.text) for e in root.iter(f"{{{RAM}}}ID") if e.get("schemeID")]
    assert ids == [("FC", "12/345/67890"), ("VA", "DE987654328")]
    assert texts(root, "SellerTradeParty/SpecifiedLegalOrganization/ID") == ["HRB 1"]
    assert texts(root, "SellerTradeParty/URIUniversalCommunication/URIID") == ["rechnung@example.com"]
    both = ET.fromstring(core.build_xml(core.make_invoice(form_values(seller_tax_number="12/345/67890"), ROWS)))
    assert [e.get("schemeID") for e in both.iter(f"{{{RAM}}}ID") if e.get("schemeID")] == ["VA", "FC", "VA"]


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"seller_register_id": ""}, "ersatzweise Steuernummer und Handelsregisternummer"),
        ({"seller_tax_number": ""}, "USt-IdNr. oder Steuernummer fehlt"),
        ({"exemption": "eu_goods", "buyer_country": "AT", "buyer_vat_id": "ATU13585627"}, "braucht eine USt-IdNr."),
        ({"exemption": "reverse_charge", "buyer_country": "AT", "buyer_vat_id": "ATU13585627"}, "braucht eine USt"),
    ],
)
def test_seller_without_vat_id_errors(values: dict[str, str], message: str) -> None:
    with pytest.raises(core.InvoiceError, match=message):
        core.make_invoice(form_values(**TAX_NUMBER_ONLY | values), ROWS)
    # reverse charge inside the country works with the tax number
    core.make_invoice(form_values(**TAX_NUMBER_ONLY, exemption="reverse_charge"), ROWS)


def test_buyer_without_vat_id() -> None:
    values = form_values(buyer_vat_id="", buyer_email="kreditoren@example.com")
    root = ET.fromstring(core.build_xml(core.make_invoice(values, ROWS)))
    assert [e.text for e in root.iter(f"{{{RAM}}}ID") if e.get("schemeID") == "VA"] == ["DE123456788"]
    assert texts(root, "BuyerTradeParty/URIUniversalCommunication/URIID") == ["kreditoren@example.com"]
    with pytest.raises(core.InvoiceError, match="E-Mail-Adresse nötig"):
        core.make_invoice(values | {"buyer_email": ""}, ROWS)
    with pytest.raises(core.InvoiceError, match="Kunde: USt-IdNr. fehlt"):
        core.make_invoice(values | {"exemption": "eu_goods", "buyer_country": "AT"}, ROWS)


def test_reverse_charge_keeps_vat_ids() -> None:
    values = form_values(exemption="reverse_charge", buyer_country="AT", buyer_vat_id="ATU13585627")
    root = ET.fromstring(core.build_xml(core.make_invoice(values, ROWS)))
    assert [e.text for e in root.iter(f"{{{RAM}}}ID") if e.get("schemeID") == "VA"] == ["DE123456788", "ATU13585627"]
    assert texts(root, "ApplicableHeaderTradeSettlement/ApplicableTradeTax/CategoryCode") == ["S", "S", "AE"]
    with pytest.raises(core.InvoiceError, match="Kunde: USt-IdNr. fehlt"):
        core.make_invoice(values | {"buyer_vat_id": ""}, ZERO)


def test_eu_goods_name_the_delivery_country() -> None:
    values = form_values(exemption="eu_goods", buyer_country="AT", buyer_vat_id="ATU13585627")
    root = ET.fromstring(core.build_xml(core.make_invoice(values, ROWS)))
    assert texts(root, "ShipToTradeParty/PostalTradeAddress/CountryID") == ["AT"]
    assert texts(root, "ApplicableHeaderTradeSettlement/ApplicableTradeTax/CategoryCode") == ["S", "S", "K"]
    assert texts(root, "ExemptionReasonCode") == ["VATEX-EU-IC"]


@pytest.mark.parametrize(
    ("values", "rows", "message"),
    [
        ({"exemption": ""}, ZERO, "den Grund auswählen"),
        ({"exemption": "nonsense"}, ZERO, "Unbekannter Grund"),
        ({"exemption": "exempt"}, ZERO, "den Grund als Text"),
        ({"exemption": "reverse_charge"}, ROWS[:1], "Keine Position hat 0 %"),
        ({"exemption": "zero_rate", "exemption_reason": "x"}, ZERO, "kein Text"),
        ({"exemption": "eu_goods"}, ZERO, "in einem anderen EU-Land"),
        ({"exemption": "eu_goods", "buyer_country": "AT"}, ZERO, "USt-IdNr. eines anderen EU-Landes"),
        ({"exemption": "eu_goods", "buyer_country": "CH"}, ZERO, "in einem anderen EU-Land"),
        ({"exemption": "vat_group"}, ZERO, "Handelsregisternummer"),
        ({"exemption": "", "buyer_vat_group": "1", "seller_register_id": "HRB 1"}, ROWS, "USt darf nicht berechnet"),
        ({"exemption": "reverse_charge", "buyer_vat_group": "1"}, ZERO, "nur „Organschaft“ möglich"),
    ],
)
def test_exemption_errors(values: dict[str, str], rows: list[dict[str, str]], message: str) -> None:
    with pytest.raises(core.InvoiceError, match=message):
        core.make_invoice(form_values(**values), rows)
