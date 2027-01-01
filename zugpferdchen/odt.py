"""Import of invoice data from ODT files with a known layout."""

import io
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from zugpferdchen.invoice import money, parse_decimal

TABLE = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
MAX_CONTENT = 20 * 1024 * 1024


class OdtError(ValueError):
    """The ODT file cannot be read or does not match the expected layout."""


@dataclass(frozen=True)
class OdtInvoice:
    """Invoice data extracted from an ODT file.

    Attributes:
        number: Invoice number.
        issue_date: Invoice date.
        rows: Line rows in the form-input format.
        warnings: German warnings about inconsistencies in the file.
    """

    number: str
    issue_date: date
    rows: list[dict[str, str]]
    warnings: list[str]


def _german(value: Decimal) -> str:
    """Format a number with a decimal comma."""
    return format(value, "f").replace(".", ",")


def parse_odt(data: bytes) -> OdtInvoice:
    """Extract invoice number, date and positions from an ODT file.

    Every position gets the unit ``H87`` and a VAT rate of 19.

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
    number = re.search(r"Nr:?([A-Za-z0-9\-]+?)Ort", text)
    found = re.search(r"Dat\.?:?(\d{2})\.(\d{2})\.(\d{4})", text)
    if not (number and found):
        raise OdtError("Rechnungsnummer/Datum nicht gefunden – das ODT-Layout passt nicht.")
    day, month, year = map(int, found.groups())
    try:
        issued = date(year, month, day)
    except ValueError:
        raise OdtError("Das Datum im ODT ist ungültig.") from None

    rows: list[dict[str, str]] = []
    warnings: list[str] = []
    for row in root.iter(f"{{{TABLE}}}table-row"):
        cells = [re.sub(r"\s+", " ", "".join(c.itertext())).strip() for c in row.findall(f"{{{TABLE}}}table-cell")]
        if len(cells) < 7 or not cells[0].isdigit():
            continue
        try:
            quantity, price, total = (parse_decimal(cells[i]) for i in (1, 5, 6))
        except ValueError as exc:
            raise OdtError(f"Position {cells[0]}: {exc}.") from None
        if money(quantity * price) != money(total):
            warnings.append(f"Position {cells[0]}: Gesamtpreis im ODT weicht von Menge × Einzelpreis ab.")
        rows.append(
            {
                "position": cells[0],
                "description": cells[2],
                "quantity": _german(quantity),
                "unit": "H87",
                "unit_price": _german(price),
                "vat_rate": "19",
            }
        )
    if not rows:
        raise OdtError("Keine Positionszeilen gefunden – das ODT-Layout passt nicht.")
    return OdtInvoice(number.group(1), issued, rows, warnings)
