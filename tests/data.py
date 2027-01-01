"""Sample seller, buyer and line data shared by the tests."""

SELLER = {
    "name": "Muster GmbH",
    "street": "Musterweg 1",
    "zip": "12345",
    "city": "Musterstadt",
    "country": "DE",
    "vat_id": "DE123456788",
    "tax_number": "",
    "contact_name": "Max Mustermann",
    "phone": "+49 30 000000",
    "email": "rechnung@example.com",
    "iban": "DE02120300000000202051",
    "bic": "",
    "account_holder": "",
    "payment_terms": "Zahlbar sofort ohne Abzug.",
}
BUYER = {
    "name": "Beispiel AG",
    "street": "Beispielallee 2",
    "zip": "54321",
    "city": "Beispielhausen",
    "country": "DE",
    "vat_id": "DE987654328",
    "email": "",
    "buyer_reference": "KUNDE-0001",
}
ROWS = [
    {
        "position": "1",
        "description": "Beratung",
        "quantity": "2,5",
        "unit": "HUR",
        "unit_price": "90,10",
        "vat_rate": "19",
    },
    {"position": "2", "description": "Fachbuch", "quantity": "3", "unit": "H87", "unit_price": "9,99", "vat_rate": "7"},
    {
        "position": "3",
        "description": "Durchlaufposten",
        "quantity": "1",
        "unit": "LS",
        "unit_price": "10",
        "vat_rate": "0",
    },
]


def form_values(**override: str) -> dict[str, str]:
    """Return complete invoice form values, with the given keys overridden."""
    values = {f"seller_{k}": v for k, v in SELLER.items()} | {f"buyer_{k}": v for k, v in BUYER.items()}
    return values | {"number": "TEST-0001", "issue_date": "2027-01-01", "exemption": "zero_rate"} | override
