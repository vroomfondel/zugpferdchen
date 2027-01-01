"""Import of invoice data from ODT files with a known layout."""

import io
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from zugpferdchen.invoice import UNITS, VAT_RATES, compute_totals, money, parse_decimal, parse_lines

TABLE = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
MAX_CONTENT = 20 * 1024 * 1024
# columns by position, each with the accepted beginnings of its heading without punctuation
HEADINGS = (
    ("Pos.", ("pos",)),
    ("Menge", ("menge",)),
    ("Bezeichnung", ("bezeichnung",)),
    ("Leistungszeitraum", ("leistungszeit",)),
    ("Einheit", ("einheit",)),
    ("E-Preis", ("epreis", "einzelpreis")),
    ("G-Preis", ("gpreis", "gesamtpreis")),
)
COLUMNS = len(HEADINGS)
DEFAULT_RATE = Decimal(19)
UNIT_CODES = {
    "stück": "H87",
    "stck": "H87",
    "stk": "H87",
    "pcs": "H87",
    "h": "HUR",
    "std": "HUR",
    "stunde": "HUR",
    "stunden": "HUR",
    "tag": "DAY",
    "tage": "DAY",
    "pausch": "LS",
    "pauschal": "LS",
    "monat": "MON",
    "monate": "MON",
    "monatlich": "MON",
    "mtl": "MON",
}


class OdtError(ValueError):
    """The ODT file cannot be read or does not match the expected layout."""


@dataclass(frozen=True)
class OdtInvoice:
    """Invoice data extracted from an ODT file.

    Attributes:
        number: Invoice number.
        issue_date: Invoice date.
        delivery_date: Date of service, if all positions have the same one.
        rows: Line rows in the form-input format.
        warnings: German warnings about inconsistencies in the file.
    """

    number: str
    issue_date: date
    delivery_date: date | None
    rows: list[dict[str, str]]
    warnings: list[str]


@dataclass
class _Summary:
    """Totals printed below the positions.

    Attributes:
        net: Net total, if printed.
        gross: Gross total, if printed.
        rates: VAT rates by their marker, which is empty or asterisks.
        waived: Whether there is a VAT row without a rate or with an amount of zero.
    """

    net: Decimal | None = None
    gross: Decimal | None = None
    rates: dict[str, set[Decimal]] = field(default_factory=dict)
    waived: bool = False

    def read(self, cells: list[str]) -> None:
        """Take over a row if it is one of the totals."""
        filled = [c for c in cells if c]
        # some files have the net total in a row without merged cells
        if len(cells) == COLUMNS and len(filled) == 2:
            cells = [filled[0], "", filled[1]]
        if len(cells) != 3:
            return
        label = cells[0].rstrip(".:").lower()
        if label == "netto":
            self.net = _amount(cells[2])
        elif label == "ges":
            self.gross = _amount(cells[2])
        elif label == "ust":
            found = re.search(r"(\**)\s*\+?\s*(\d+(?:,\d+)?)\s*%", cells[1])
            if found and _amount(cells[2]) != 0:
                self.rates.setdefault(found[1], set()).add(parse_decimal(found[2]))
            else:
                self.waived = True


def _german(value: Decimal) -> str:
    """Format a number with a decimal comma."""
    return format(value, "f").replace(".", ",")


def _bare(text: str) -> str:
    """Remove the currency from an amount."""
    return re.sub(r"€|EUR", "", text).strip()


def _amount(text: str) -> Decimal | None:
    """Parse an amount, or return None if the text is not one."""
    try:
        return parse_decimal(_bare(text))
    except ValueError:
        return None


def _check_headings(cells: list[str]) -> bool:
    """Check the column order if the row holds the column headings.

    Args:
        cells: Texts of a table row.

    Returns:
        True if the row holds the headings.

    Raises:
        OdtError: If a known heading is in the wrong column.
    """
    found: list[int | None] = []
    for cell in cells:
        word = re.sub(r"[\W_]", "", cell.lower())
        found.append(next((i for i, (_, starts) in enumerate(HEADINGS) if word.startswith(starts)), None))
    if sum(i is not None for i in found) < 4:
        return False
    if any(i is not None and i != column for column, i in enumerate(found)):
        raise OdtError(f"Die Spalten im ODT müssen so angeordnet sein: {', '.join(h for h, _ in HEADINGS)}.")
    return True


def _unit(text: str) -> str | None:
    """Map a printed unit such as ``monatlich; pausch.`` to its code."""
    word = re.match(r"[a-zäöü]+", text.lower())
    return UNIT_CODES.get(word[0]) if word else None


def _date(text: str) -> date | None:
    """Parse a date written as ``DD.MM.YYYY``, or return None."""
    found = re.fullmatch(r"(\d{2})\.(\d{2})\.(\d{4})", text)
    try:
        return date(int(found[3]), int(found[2]), int(found[1])) if found else None
    except ValueError:
        return None


def _set_rates(rows: list[dict[str, str]], markers: list[str], summary: _Summary) -> list[str]:
    """Fill in the VAT rate of every row.

    Args:
        rows: Line rows, changed in place.
        markers: Asterisks behind the position number of each row.
        summary: Totals printed in the ODT.

    Returns:
        German warnings about rates that are missing, unsupported or ambiguous.
    """
    for row in rows:
        row["vat_rate"] = "0"
    if not summary.rates:
        net = compute_totals(parse_lines(rows)[0]).net
        if summary.waived or (summary.gross is not None and summary.gross in (summary.net, net)):
            return [
                "Das ODT weist keine USt aus, daher sind 0 % eingetragen. Die E-Rechnung nennt das „Nullsatz“ ohne "
                "Befreiungsgrund. Für Reverse Charge, Kleinunternehmer oder steuerfreie Leistungen passt das nicht."
            ]
    warnings: list[str] = []
    every = set().union(*summary.rates.values())
    for row, marker in zip(rows, markers, strict=True):
        # a single rate applies to all positions, marked or not
        candidates = every if len(every) == 1 else summary.rates.get(marker, set())
        rate = next(iter(candidates)) if len(candidates) == 1 else None
        if rate is None:
            warnings.append(f"Position {row['position']}: Steuersatz im ODT nicht eindeutig, 19 % eingetragen.")
        elif rate not in VAT_RATES:
            warnings.append(
                f"Position {row['position']}: Steuersatz {_german(rate)} % wird nicht unterstützt, 19 % eingetragen."
            )
            rate = None
        row["vat_rate"] = _german(DEFAULT_RATE if rate is None else rate)
    return warnings


def _check_totals(rows: list[dict[str, str]], summary: _Summary) -> list[str]:
    """Compare the totals of the rows with the printed ones and return German warnings."""
    if not all(row["quantity"] and row["unit_price"] for row in rows):
        return ["Summen nicht geprüft, weil eine Menge oder ein Einzelpreis fehlt."]
    totals = compute_totals(parse_lines(rows)[0])
    warnings = []
    for label, printed, computed in (("Netto", summary.net, totals.net), ("Gesamtbetrag", summary.gross, totals.gross)):
        if printed is not None and money(printed) != computed:
            warnings.append(
                f"Achtung: {label} im ODT {_german(money(printed))} €, in der E-Rechnung {_german(computed)} €. "
                "XML und sichtbares PDF stimmen so nicht überein."
            )
    if summary.gross is None:
        warnings.append("Gesamtbetrag im ODT nicht gefunden, bitte mit der sichtbaren Rechnung vergleichen.")
    return warnings


def parse_odt(data: bytes) -> OdtInvoice:
    """Extract invoice number, dates, positions and VAT rates from an ODT file.

    Unknown units become ``H87`` with a warning. The printed totals are only compared.

    Args:
        data: Content of the ODT file.

    Returns:
        The extracted data.

    Raises:
        OdtError: If the file is unreadable, too large or does not match the layout.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if archive.getinfo("content.xml").file_size > MAX_CONTENT:
                raise OdtError("ODT ist zu groß.")
            root = ET.fromstring(archive.read("content.xml"))
    except zipfile.BadZipFile, KeyError, ET.ParseError, RuntimeError, NotImplementedError:
        raise OdtError("Die Datei ist keine lesbare ODT-Datei.") from None

    text = re.sub(r"\s+", "", "".join(root.itertext()))
    number = re.search(r"Nr:?([A-Za-z0-9\-/]+?)Ort", text)
    found = re.search(r"Dat\.?:?(\d{2}\.\d{2}\.\d{4})", text)
    if not (number and found):
        raise OdtError("Rechnungsnummer/Datum nicht gefunden – das ODT-Layout passt nicht.")
    issued = _date(found[1])
    if issued is None:
        raise OdtError("Das Datum im ODT ist ungültig.")

    rows: list[dict[str, str]] = []
    markers: list[str] = []
    periods: list[str] = []
    unknown_units: dict[str, list[str]] = {}
    warnings: list[str] = []
    if "/" in number[1]:
        warnings.append(
            f"Rechnungsnummer {number[1]} enthält einen Zusatz, bitte prüfen. Die E-Rechnung wird als normale "
            "Rechnung erstellt, nicht als Korrektur."
        )
    summary = _Summary()
    headings = False
    for row in root.iter(f"{{{TABLE}}}table-row"):
        cells = [re.sub(r"\s+", " ", "".join(c.itertext())).strip() for c in row.findall(f"{{{TABLE}}}table-cell")]
        summary.read(cells)
        if len(cells) < COLUMNS:
            continue
        label, amount, description, period, unit_text, price_text, total_text = cells[:COLUMNS]
        price_text, total_text = _bare(price_text), _bare(total_text)
        # asterisks refer to the VAT row with the same marker
        position = re.fullmatch(r"(\d*)\s*(\**)", label)
        if not (position and position[1]) and _check_headings(cells):
            headings = True
            continue
        complete = all(_amount(c) is not None for c in (amount, price_text, total_text))
        if not position or not (price_text or total_text) or not (position[1] or complete):
            if description and (position or _amount(total_text) is not None):
                warnings.append(f"Zeile „{f'{label} {description[:60]}'.strip()}“ nicht übernommen, bitte prüfen.")
            continue
        number_text = position[1]
        if not number_text:
            number_text = str(max((int(r["position"]) for r in rows), default=0) + 1)
            warnings.append(f"Position ohne Nummer im ODT als Position {number_text} übernommen.")
        name = f"Position {number_text}"
        try:
            quantity, price, total = (parse_decimal(c) if c else None for c in (amount, price_text, total_text))
        except ValueError as exc:
            raise OdtError(f"{name}: {exc}.") from None
        if quantity is None and price is not None and price == total:
            quantity = Decimal(1)
            warnings.append(f"{name}: Menge fehlt im ODT, 1 eingetragen.")
        elif quantity is None:
            warnings.append(f"{name}: Menge fehlt im ODT, bitte eintragen.")
        if price is None:
            warnings.append(f"{name}: Einzelpreis fehlt im ODT, bitte eintragen.")
        elif total is None:
            warnings.append(f"{name}: Gesamtpreis fehlt im ODT, bitte prüfen.")
        elif quantity is not None and money(quantity * price) != money(total):
            warnings.append(f"{name}: Gesamtpreis im ODT weicht von Menge × Einzelpreis ab.")
        unit = _unit(unit_text)
        if unit is None:
            unknown_units.setdefault(unit_text, []).append(number_text)
        markers.append(position[2])
        periods.append(period)
        rows.append(
            {
                "position": number_text,
                "description": description,
                "quantity": "" if quantity is None else _german(quantity),
                "unit": unit or "H87",
                "unit_price": "" if price is None else _german(price),
                "vat_rate": "",
            }
        )
    if not rows:
        raise OdtError("Keine Positionszeilen gefunden – das ODT-Layout passt nicht.")
    if not headings:
        warnings.append("Spaltenüberschriften im ODT nicht erkannt, bitte alle Positionen prüfen.")
    for unit_text, positions in unknown_units.items():
        reason = f"Einheit „{unit_text}“ unbekannt" if unit_text else "Einheit fehlt"
        warnings.append(f"{reason}, {UNITS['H87']} eingetragen (Position {', '.join(positions)}).")
    delivered = _date(periods[0]) if len(set(periods)) == 1 else None
    if delivered is None and any(periods):
        warnings.append("Kein einheitliches Leistungsdatum im ODT, bitte eintragen (leer = Rechnungsdatum).")
    rate_warnings = _set_rates(rows, markers, summary)
    return OdtInvoice(number[1], issued, delivered, rows, _check_totals(rows, summary) + rate_warnings + warnings)
