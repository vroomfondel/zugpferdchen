"""Invoice data model, input validation and XRechnung XML generation."""

import re
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Self

from drafthorse.models.accounting import ApplicableTradeTax
from drafthorse.models.document import Document
from drafthorse.models.note import IncludedNote
from drafthorse.models.party import TaxRegistration, TradeParty
from drafthorse.models.payment import PaymentMeans, PaymentTerms
from drafthorse.models.tradelines import LineItem
from stdnum.eu import vat

type JsonValue = str | int | float | bool | None | list[JsonValue] | dict[str, JsonValue]

CUSTOMIZATION = "urn:cen.eu:en16931:2017#compliant#urn:xeinkauf.de:kosit:xrechnung_3.0"
BUSINESS_PROCESS = "urn:fdc:peppol.eu:2017:poacc:billing:01:1.0"
CENT = Decimal("0.01")
UNITS = {"H87": "Stück", "HUR": "Stunde", "DAY": "Tag", "MON": "Monat", "LS": "pauschal", "C62": "Einheit"}
VAT_RATES = (Decimal(19), Decimal(7), Decimal(0))
# EAS code list: electronic address scheme "VAT number" per country
VAT_EAS = {
    "AD": "9922",
    "AL": "9923",
    "AT": "9914",
    "BA": "9924",
    "BE": "9925",
    "BG": "9926",
    "CH": "9927",
    "CY": "9928",
    "CZ": "9929",
    "DE": "9930",
    "EE": "9931",
    "ES": "9920",
    "FR": "9957",
    "GB": "9932",
    "GR": "9933",
    "HR": "9934",
    "HU": "9910",
    "IE": "9935",
    "LI": "9936",
    "LT": "9937",
    "LU": "9938",
    "LV": "9939",
    "MC": "9940",
    "ME": "9941",
    "MK": "9942",
    "MT": "9943",
    "NL": "9944",
    "PL": "9945",
    "PT": "9946",
    "RO": "9947",
    "RS": "9948",
    "SI": "9949",
    "SK": "9950",
    "SM": "9951",
    "TR": "9952",
}
# prefixes of VAT IDs with a known check digit; Greece uses EL, Northern Ireland XI
EU_VAT_PREFIXES = {code.upper() for code in vat.MEMBER_STATES} - {"GR"} | {"EL", "XI"}
VAT_PREFIXES = VAT_EAS.keys() - {"GR"} | EU_VAT_PREFIXES


@dataclass(frozen=True)
class Exemption:
    """Why positions are billed without VAT.

    Attributes:
        label: German name shown in the form.
        category: VAT category code: ``O`` not subject to VAT, ``AE`` reverse charge,
            ``K`` intra-community supply of goods, ``E`` exempt, ``Z`` zero rate.
        reason: Default German reason (BT-120); empty if the user has to give one or none is allowed.
        code: VATEX code of the reason (BT-121), if there is one.
    """

    label: str
    category: str
    reason: str = ""
    code: str = ""


VAT_GROUP = "vat_group"
EU_GOODS = "eu_goods"
EXEMPTIONS = {
    VAT_GROUP: Exemption(
        "Organschaft (nicht steuerbarer Innenumsatz)",
        "O",
        "Nicht steuerbarer Innenumsatz innerhalb einer umsatzsteuerlichen Organschaft (§ 2 Abs. 2 Nr. 2 UStG)",
        "VATEX-EU-O",
    ),
    "reverse_charge": Exemption(
        "Reverse Charge (§ 13b UStG und Dienstleistungen an EU-Firmen)",
        "AE",
        "Steuerschuldnerschaft des Leistungsempfängers (Reverse Charge)",
        "VATEX-EU-AE",
    ),
    EU_GOODS: Exemption(
        "Warenlieferung an EU-Firma (innergemeinschaftliche Lieferung)",
        "K",
        "Steuerfreie innergemeinschaftliche Lieferung (§ 4 Nr. 1 Buchst. b, § 6a UStG)",
        "VATEX-EU-IC",
    ),
    "small_business": Exemption(
        "Kleinunternehmer (§ 19 UStG)", "E", "Steuerfreier Umsatz eines Kleinunternehmers (§ 19 UStG)"
    ),
    "exempt": Exemption("Steuerfrei, Grund angeben (z. B. § 4 UStG)", "E"),
    "not_taxable": Exemption("Nicht steuerbar, Grund angeben (z. B. durchlaufender Posten)", "O", "", "VATEX-EU-O"),
    "zero_rate": Exemption("Nullsteuersatz (z. B. Photovoltaik, § 12 Abs. 3 UStG)", "Z"),
}
XML_ILLEGAL = re.compile("[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def clean(value: JsonValue) -> str:
    """Convert a value to a stripped string without XML-illegal characters.

    Args:
        value: Raw input value; falsy values become an empty string.

    Returns:
        The cleaned string.
    """
    return XML_ILLEGAL.sub("", str(value or "")).strip()


def vat_id_valid(vat_id: str) -> bool:
    """Check a VAT ID: format and check digit for the EU, only a known country prefix for other countries.

    Args:
        vat_id: VAT ID in upper case without spaces.

    Returns:
        True if the VAT ID is plausible.
    """
    if not re.fullmatch(r"[A-Z]{2}[A-Z0-9+*]{2,}", vat_id):
        return False
    prefix = vat_id[:2]
    return prefix in VAT_PREFIXES and (prefix not in EU_VAT_PREFIXES or vat.is_valid(vat_id))


@dataclass(frozen=True)
class Party:
    """Name, address and identifiers of an invoice party.

    Attributes:
        name: Company or person name.
        street: Street and house number.
        zip: Postal code.
        city: City.
        country: Two-letter country code.
        vat_id: VAT identification number.
        email: E-mail address.
    """

    name: str = ""
    street: str = ""
    zip: str = ""
    city: str = ""
    country: str = "DE"
    vat_id: str = ""
    email: str = ""

    @classmethod
    def from_mapping(cls, data: Mapping[str, JsonValue], prefix: str = "") -> Self:
        """Build an instance from a mapping, cleaning and normalising the values.

        Args:
            data: Values keyed by field name, each optionally preceded by the prefix.
            prefix: Key prefix such as ``seller_``.

        Returns:
            The new instance; missing fields are empty and the country defaults to ``DE``.
        """
        values = {f.name: clean(data.get(prefix + f.name)) for f in fields(cls)}
        values["country"] = values["country"].upper() or "DE"
        for key in ("vat_id", "iban", "bic"):
            if key in values:
                values[key] = values[key].replace(" ", "").upper()
        # often printed with separators: DE 123.456.788, CHE-107.787.577 MWST
        values["vat_id"] = re.sub(r"[.\-]", "", values["vat_id"])
        return cls(**values)

    def to_dict(self) -> dict[str, str]:
        """Return the fields as a dictionary.

        Returns:
            Field names mapped to their values.
        """
        return asdict(self)

    def hints(self, who: str) -> list[str]:
        """Find data that is allowed but may be a mistake.

        Args:
            who: Role label that starts every message.

        Returns:
            German hints; empty if nothing stands out.
        """
        # Northern Ireland uses XI for goods, the address is in GB
        expected = {"GR": ("EL",), "GB": ("GB", "XI")}.get(self.country, (self.country,))
        if not self.vat_id or self.vat_id.startswith(expected):
            return []
        return [f"{who}: USt-IdNr. {self.vat_id} passt nicht zum Land {self.country}, bitte prüfen."]

    def errors(self, who: str) -> list[str]:
        """Validate the party data.

        Args:
            who: Role label that starts every message.

        Returns:
            German error messages; empty if the data is valid.
        """
        required = {"name": "Name", "street": "Straße", "zip": "PLZ", "city": "Ort"}
        errors = [f"{who}: {label} fehlt." for key, label in required.items() if not getattr(self, key)]
        if not re.fullmatch(r"[A-Z]{2}", self.country):
            errors.append(f"{who}: Land muss ein zweistelliger ISO-Code sein (z. B. DE).")
        elif self.country not in VAT_EAS:
            errors.append(f"{who}: Land {self.country} wird nicht unterstützt.")
        if self.vat_id and not vat_id_valid(self.vat_id):
            errors.append(f"{who}: USt-IdNr. {self.vat_id} ist ungültig (Länderkürzel, Format oder Prüfziffer).")
        if self.email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", self.email):
            errors.append(f"{who}: E-Mail-Adresse ist ungültig.")
        return errors


def iban_valid(iban: str) -> bool:
    """Check the format and mod-97 checksum of an IBAN.

    Args:
        iban: IBAN in upper case without spaces.

    Returns:
        True if the IBAN is valid.
    """
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", iban):
        return False
    return int("".join(str(int(c, 36)) for c in iban[4:] + iban[:4])) % 97 == 1


@dataclass(frozen=True)
class Seller(Party):
    """The invoicing party, including contact and payment details.

    Attributes:
        tax_number: National tax number (BT-32); enough instead of the VAT ID for most sales.
        register_id: Number in the commercial register (BT-30).
        contact_name: Contact person.
        phone: Contact telephone number.
        iban: IBAN for payment.
        bic: BIC for payment.
        account_holder: Account holder if different from the name.
        payment_terms: Default payment terms text.
    """

    tax_number: str = ""
    register_id: str = ""
    contact_name: str = ""
    phone: str = ""
    iban: str = ""
    bic: str = ""
    account_holder: str = ""
    payment_terms: str = ""

    def errors(self, who: str = "Rechnungssteller") -> list[str]:
        """Validate the party data plus the seller's contact and bank details.

        Args:
            who: Role label that starts every message.

        Returns:
            German error messages; empty if the data is valid.
        """
        errors = super().errors(who)
        # BR-CO-26 wants the VAT ID (BT-31) or the legal registration (BT-30)
        if not self.vat_id and not self.register_id:
            errors.append(f"{who}: USt-IdNr. fehlt (ersatzweise Steuernummer und Handelsregisternummer).")
        required = {"contact_name": "Ansprechpartner", "phone": "Telefon", "email": "E-Mail", "iban": "IBAN"}
        errors += [f"{who}: {label} fehlt." for key, label in required.items() if not getattr(self, key)]
        if self.iban and not iban_valid(self.iban):
            errors.append(f"{who}: IBAN ist ungültig (Prüfsumme).")
        return errors


@dataclass(frozen=True)
class Buyer(Party):
    """The invoiced party.

    Attributes:
        buyer_reference: Buyer reference (BT-10).
        vat_group: ``1`` if the buyer is in the same VAT group as the seller, otherwise empty.
    """

    buyer_reference: str = ""
    vat_group: str = ""

    def errors(self, who: str = "Kunde") -> list[str]:
        """Validate the party data plus the buyer reference.

        Args:
            who: Role label that starts every message.

        Returns:
            German error messages; empty if the data is valid.
        """
        errors = super().errors(who)
        if not self.buyer_reference:
            errors.append(f"{who}: Käuferreferenz (BT-10) fehlt.")
        if not self.vat_id and not self.email:
            errors.append(f"{who}: Ohne USt-IdNr. ist eine E-Mail-Adresse nötig (elektronische Adresse).")
        return errors


@dataclass(frozen=True)
class Line:
    """A single invoice position.

    Attributes:
        position: Position identifier.
        description: Item name.
        quantity: Billed quantity; negative for discounts.
        unit: Unit code, a key of ``UNITS``.
        unit_price: Net price per unit.
        vat_rate: VAT rate in percent.
    """

    position: str
    description: str
    quantity: Decimal
    unit: str
    unit_price: Decimal
    vat_rate: Decimal

    @property
    def net(self) -> Decimal:
        """Net line total rounded to cents."""
        return money(self.quantity * self.unit_price)


@dataclass(frozen=True)
class TaxGroup:
    """Totals for one VAT rate.

    Attributes:
        rate: VAT rate in percent.
        basis: Net amount taxed at this rate.
        tax: VAT amount.
    """

    rate: Decimal
    basis: Decimal
    tax: Decimal


@dataclass(frozen=True)
class Totals:
    """Invoice totals.

    Attributes:
        groups: Totals per VAT rate.
        net: Total net amount.
        tax: Total VAT amount.
        gross: Total gross amount.
    """

    groups: tuple[TaxGroup, ...]
    net: Decimal
    tax: Decimal
    gross: Decimal


@dataclass(frozen=True)
class Invoice:
    """Data of one invoice.

    Attributes:
        number: Invoice number.
        issue_date: Invoice date.
        delivery_date: Date of delivery or service.
        due_date: Payment due date, if any.
        seller: Invoicing party.
        buyer: Invoiced party.
        lines: Invoice positions.
        payment_terms: Payment terms text.
        note: Free-text note.
        currency: Currency code.
        exemption: Why positions have a rate of zero, if any has.
    """

    number: str
    issue_date: date
    delivery_date: date
    due_date: date | None
    seller: Seller
    buyer: Buyer
    lines: tuple[Line, ...]
    payment_terms: str = ""
    note: str = ""
    currency: str = "EUR"
    exemption: Exemption | None = None

    @property
    def outside_vat(self) -> bool:
        """Whether the invoice is not subject to VAT at all (category ``O``)."""
        return self.exemption is not None and self.exemption.category == "O"

    def category(self, rate: Decimal) -> str:
        """Return the VAT category code of a rate.

        Args:
            rate: VAT rate in percent.

        Returns:
            ``S`` for a non-zero rate, otherwise the category of the exemption.
        """
        return "S" if rate or self.exemption is None else self.exemption.category

    def hints(self) -> list[str]:
        """Return German hints on party data that is allowed but may be a mistake."""
        return self.seller.hints("Rechnungssteller") + self.buyer.hints("Kunde")


class InvoiceError(ValueError):
    """Invoice data failed validation.

    Attributes:
        errors: German error messages.
    """

    def __init__(self, errors: list[str]) -> None:
        """Create the error from a list of messages.

        Args:
            errors: German error messages.
        """
        super().__init__("; ".join(errors))
        self.errors = errors


def money(value: Decimal) -> Decimal:
    """Round an amount to cents, halves away from zero.

    Args:
        value: Amount to round.

    Returns:
        The amount with two decimal places.
    """
    # + 0 turns -0.00 into 0.00, KoSIT rejects a negative zero (BR-Z-09)
    return value.quantize(CENT, rounding=ROUND_HALF_UP) + 0


def parse_decimal(text: str) -> Decimal:
    """Parse a number written with a decimal comma or decimal point.

    Args:
        text: User input; spaces and euro signs are ignored.

    Returns:
        The parsed number.

    Raises:
        ValueError: If the text is ambiguous, not a number, out of range or has more than four decimals.
    """
    value = clean(text).replace("\xa0", "").replace(" ", "").replace("€", "")
    if "," in value:
        value = value.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?[1-9]\d{0,2}(\.\d{3})+", value):
        raise ValueError(f"„{text}“ ist mehrdeutig, bitte Dezimalkomma verwenden")
    try:
        number = Decimal(value)
    except InvalidOperation:
        raise ValueError(f"„{text}“ ist keine Zahl") from None
    if not number.is_finite() or abs(number) >= Decimal("1e12"):
        raise ValueError(f"„{text}“ liegt außerhalb des zulässigen Bereichs")
    if number != number.quantize(Decimal("0.0001")):
        raise ValueError(f"„{text}“ hat mehr als vier Nachkommastellen")
    return number


def compute_totals(lines: tuple[Line, ...]) -> Totals:
    """Sum the lines per VAT rate and overall.

    Args:
        lines: Invoice positions.

    Returns:
        The totals, with groups ordered by descending rate.
    """
    basis: dict[Decimal, Decimal] = {}
    for line in lines:
        basis[line.vat_rate] = basis.get(line.vat_rate, Decimal(0)) + line.net
    groups = tuple(
        TaxGroup(rate, money(amount), money(amount * rate / 100))
        for rate, amount in sorted(basis.items(), reverse=True)
    )
    net = money(sum((g.basis for g in groups), Decimal(0)))
    tax = money(sum((g.tax for g in groups), Decimal(0)))
    return Totals(groups, net, tax, net + tax)


def parse_lines(rows: list[dict[str, str]]) -> tuple[tuple[Line, ...], list[str]]:
    """Convert raw form rows into invoice lines.

    Rows with neither description nor unit price are skipped.

    Args:
        rows: One mapping of field names to input text per row.

    Returns:
        The parsed lines and the German error messages.
    """
    lines: list[Line] = []
    errors: list[str] = []
    seen: set[str] = set()
    for index, row in enumerate(rows, start=1):
        if not any(clean(row.get(k)) for k in ("description", "unit_price")):
            continue
        position = clean(row.get("position")) or str(index)
        label = f"Position {position}"
        if position in seen:
            errors.append(f"{label}: Positionsnummer {position} ist doppelt.")
        seen.add(position)
        description = clean(row.get("description"))
        if not description:
            errors.append(f"{label}: Bezeichnung fehlt.")
        unit = clean(row.get("unit")) or "H87"
        if unit not in UNITS:
            errors.append(f"{label}: unbekannte Einheit {unit}.")
        try:
            quantity = parse_decimal(row.get("quantity", ""))
            unit_price = parse_decimal(row.get("unit_price", ""))
            rate = parse_decimal(row.get("vat_rate", ""))
        except ValueError as exc:
            errors.append(f"{label}: {exc}.")
            continue
        if unit_price < 0:
            errors.append(f"{label}: Einzelpreis darf nicht negativ sein (Menge negativ angeben).")
        if rate not in VAT_RATES:
            errors.append(f"{label}: Steuersatz {rate} % wird nicht unterstützt.")
            continue
        lines.append(Line(position, description, quantity, unit, unit_price, rate))
    if not lines and not errors:
        errors.append("Mindestens eine Rechnungsposition ist erforderlich.")
    return tuple(lines), errors


def parse_date(text: str, label: str, errors: list[str]) -> date | None:
    """Parse an ISO date.

    Args:
        text: User input.
        label: Field name used in the error message.
        errors: List that receives a message if the date is invalid.

    Returns:
        The date, or None if the input is empty or invalid.
    """
    if not clean(text):
        return None
    try:
        return date.fromisoformat(clean(text))
    except ValueError:
        errors.append(f"{label} ist kein gültiges Datum.")
        return None


def parse_exemption(
    data: Mapping[str, str], seller: Seller, buyer: Buyer, lines: tuple[Line, ...], errors: list[str]
) -> Exemption | None:
    """Read and check the reason for a VAT rate of zero.

    A buyer in the VAT group of the seller makes the reason default to ``VAT_GROUP``.

    Args:
        data: Form values with ``exemption``, a key of ``EXEMPTIONS``, and ``exemption_reason``.
        seller: Invoicing party.
        buyer: Invoiced party.
        lines: Invoice positions.
        errors: List that receives the German error messages.

    Returns:
        The exemption with its final reason, or None without one.
    """
    key = clean(data.get("exemption")) or (VAT_GROUP if buyer.vat_group else "")
    chosen = EXEMPTIONS.get(key)
    zero = [line for line in lines if not line.vat_rate]
    if key and chosen is None:
        errors.append(f"Unbekannter Grund für 0 % USt: {key}.")
    elif buyer.vat_group and key != VAT_GROUP:
        errors.append("Der Kunde gehört zur Organschaft, als Grund für 0 % USt ist nur „Organschaft“ möglich.")
    if chosen is None or chosen.category != "O":
        # without a register number the party check already reports it
        if not seller.vat_id and not seller.tax_number and seller.register_id:
            errors.append("Rechnungssteller: USt-IdNr. oder Steuernummer fehlt.")
        # BR-IC-02 for goods, § 14a Abs. 1 UStG for reverse charge across a border
        abroad = chosen is not None and chosen.category == "AE" and buyer.country != seller.country
        if not seller.vat_id and (key == EU_GOODS or abroad):
            errors.append(f"{EXEMPTIONS[key].label}: Der Rechnungssteller braucht eine USt-IdNr.")
    # BR-AE-02 and BR-IC-02
    if chosen is not None and chosen.category in ("AE", "K") and not buyer.vat_id:
        errors.append(f"Kunde: USt-IdNr. fehlt ({chosen.label}).")
    if chosen is None:
        if zero and not key:
            errors.append("Bei 0 % USt bitte den Grund auswählen.")
        return None
    if chosen.category == "O":
        taxed = ", ".join(line.position for line in lines if line.vat_rate)
        if taxed:
            errors.append(f"{chosen.label}: USt darf nicht berechnet werden, bitte 0 % wählen (Position {taxed}).")
        if not seller.register_id:
            errors.append(
                f"{chosen.label}: Beim Rechnungssteller fehlt die Handelsregisternummer. "
                "Die USt-IdNr. darf in dieser E-Rechnung nicht als Kennung stehen."
            )
    elif lines and not zero:
        errors.append(f"{chosen.label}: Keine Position hat 0 % USt.")
    if key == EU_GOODS:
        # Northern Ireland counts as EU for goods
        in_eu = {"GR": "EL", "GB": "XI"}.get(buyer.country, buyer.country) in EU_VAT_PREFIXES
        if not in_eu or buyer.country == seller.country:
            errors.append(f"{chosen.label}: Der Kunde muss seine Anschrift in einem anderen EU-Land haben.")
        if buyer.vat_id and (buyer.vat_id[:2] not in EU_VAT_PREFIXES or buyer.vat_id[:2] == seller.vat_id[:2]):
            errors.append(f"{chosen.label}: Der Kunde braucht die USt-IdNr. eines anderen EU-Landes.")
    reason = clean(data.get("exemption_reason"))
    if chosen.category == "Z":
        if reason:
            errors.append(f"{chosen.label}: Hier ist kein Text zum Grund erlaubt.")
        return chosen
    if not (reason or chosen.reason):
        errors.append(f"{chosen.label}: Bitte den Grund als Text angeben.")
    return replace(chosen, reason=reason or chosen.reason)


def make_invoice(data: Mapping[str, str], rows: list[dict[str, str]]) -> Invoice:
    """Build and validate an invoice from form data.

    The delivery date defaults to the issue date and the payment terms to the seller's.

    Args:
        data: Form values; party fields are prefixed with ``seller_`` and ``buyer_``.
        rows: Raw invoice line rows.

    Returns:
        The validated invoice.

    Raises:
        InvoiceError: If any input is missing or invalid.
    """
    seller = Seller.from_mapping(data, "seller_")
    buyer = Buyer.from_mapping(data, "buyer_")
    errors = seller.errors() + buyer.errors()
    number = clean(data.get("number"))
    if not number:
        errors.append("Rechnungsnummer fehlt.")
    issue = parse_date(data.get("issue_date", ""), "Rechnungsdatum", errors)
    if issue is None:
        errors.append("Rechnungsdatum fehlt.")
    delivery = parse_date(data.get("delivery_date", ""), "Liefer-/Leistungsdatum", errors) or issue
    due = parse_date(data.get("due_date", ""), "Fälligkeitsdatum", errors)
    terms = clean(data.get("payment_terms")) or seller.payment_terms
    if not terms and not due:
        errors.append("Zahlungsbedingungen oder Fälligkeitsdatum angeben.")
    lines, line_errors = parse_lines(rows)
    errors += line_errors
    exemption = parse_exemption(data, seller, buyer, lines, errors)
    if errors or issue is None or delivery is None:
        raise InvoiceError(errors)
    return Invoice(
        number, issue, delivery, due, seller, buyer, lines, terms, clean(data.get("note")), exemption=exemption
    )


def _fill_party(party: TradeParty, data: Party, outside_vat: bool) -> None:
    """Copy name, address, VAT ID and electronic address into a drafthorse party."""
    party.name = data.name
    party.address.line_one = data.street
    party.address.postcode = data.zip
    party.address.city_name = data.city
    party.address.country_id = data.country
    # drafthorse ID tuples are (schemeID, value)
    # BR-O-02 forbids VAT IDs in invoices that are not subject to VAT
    if data.vat_id and not outside_vat:
        party.tax_registrations.add(TaxRegistration(id=("VA", data.vat_id)))
    party.electronic_address.uri_ID = (VAT_EAS[data.country], data.vat_id) if data.vat_id else ("EM", data.email)


def build_xml(invoice: Invoice) -> bytes:
    """Build the XRechnung CII XML of an invoice.

    Args:
        invoice: Validated invoice.

    Returns:
        The UTF-8 encoded XML document.
    """
    totals = compute_totals(invoice.lines)
    doc = Document()
    doc.context.guideline_parameter.id = CUSTOMIZATION
    doc.context.business_parameter.id = BUSINESS_PROCESS
    doc.header.id = invoice.number
    doc.header.type_code = "380"
    doc.header.issue_date_time = invoice.issue_date
    if invoice.note:
        note = IncludedNote()
        note.content = invoice.note
        doc.header.notes.add(note)
    doc.trade.settlement.currency_code = invoice.currency
    doc.trade.agreement.buyer_reference = invoice.buyer.buyer_reference

    seller = doc.trade.agreement.seller
    _fill_party(seller, invoice.seller, invoice.outside_vat)
    if invoice.seller.register_id:
        seller.legal_organization.id = ("", invoice.seller.register_id)
    if invoice.seller.tax_number:
        seller.tax_registrations.add(TaxRegistration(id=("FC", invoice.seller.tax_number)))
    seller.contact.person_name = invoice.seller.contact_name
    seller.contact.telephone.number = invoice.seller.phone
    seller.contact.email.address = invoice.seller.email

    buyer = doc.trade.agreement.buyer
    _fill_party(buyer, invoice.buyer, invoice.outside_vat)
    if invoice.buyer.email:
        buyer.contact.email.address = invoice.buyer.email

    doc.trade.delivery.event.occurrence = invoice.delivery_date
    # BR-IC-12 wants the country, BR-DE-10 and BR-DE-11 then also city and postal code
    if invoice.exemption and invoice.exemption.category == "K":
        ship_to = doc.trade.delivery.ship_to
        ship_to.name = invoice.buyer.name
        ship_to.address.line_one = invoice.buyer.street
        ship_to.address.postcode = invoice.buyer.zip
        ship_to.address.city_name = invoice.buyer.city
        ship_to.address.country_id = invoice.buyer.country

    for line in invoice.lines:
        item = LineItem()
        item.document.line_id = line.position
        item.product.name = line.description
        item.agreement.net.amount = line.unit_price
        item.delivery.billed_quantity = (line.quantity, line.unit)
        item.settlement.trade_tax.type_code = "VAT"
        item.settlement.trade_tax.category_code = invoice.category(line.vat_rate)
        # BR-O-05 forbids the rate here, BR-DE-14 still wants it in the breakdown
        if not invoice.outside_vat:
            item.settlement.trade_tax.rate_applicable_percent = line.vat_rate
        item.settlement.monetary_summation.total_amount = line.net
        doc.trade.items.add(item)

    for group in totals.groups:
        tax = ApplicableTradeTax()
        tax.calculated_amount = group.tax
        tax.basis_amount = group.basis
        tax.type_code = "VAT"
        tax.category_code = invoice.category(group.rate)
        if not group.rate and invoice.exemption:
            tax.exemption_reason = invoice.exemption.reason
            tax.exemption_reason_code = invoice.exemption.code
        tax.rate_applicable_percent = group.rate
        doc.trade.settlement.trade_tax.add(tax)

    means = PaymentMeans()
    means.type_code = "58"
    means.payee_account.iban = invoice.seller.iban
    means.payee_account.account_name = invoice.seller.account_holder or invoice.seller.name
    if invoice.seller.bic:
        means.payee_institution.bic = invoice.seller.bic
    doc.trade.settlement.payment_means.add(means)
    terms = PaymentTerms()
    if invoice.payment_terms:
        terms.description = invoice.payment_terms
    if invoice.due_date:
        terms.due = invoice.due_date
    doc.trade.settlement.terms.add(terms)

    summation = doc.trade.settlement.monetary_summation
    summation.line_total = totals.net
    summation.tax_basis_total = totals.net
    summation.tax_total = (totals.tax, invoice.currency)
    summation.grand_total = totals.gross
    summation.due_amount = totals.gross

    # serialize() would validate against FACTUR-X BASIC and reject XRechnung fields
    root: ET.Element = doc.to_etree()
    xml: bytes = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    return xml
