---
name: german-e-invoices
description: Validate, read and create German e-invoices (XRechnung, ZUGFeRD, Factur-X) with the zugpferdchen tools. Use when the user wants an E-Rechnung checked (XML, PDF or e-mail), wants to know why it is rejected, wants a readable view of invoice XML, or wants to turn an invoice PDF plus invoice data into a ZUGFeRD PDF.
license: MIT
---

# German e-invoices

Three tools of the `zugpferdchen` MCP server:

| Tool               | Purpose                                                       |
|--------------------|---------------------------------------------------------------|
| `validate_invoice` | Check XML, ZUGFeRD PDF or `.eml` with the KoSIT validator     |
| `render_invoice`   | Turn invoice XML (or a ZUGFeRD PDF) into a readable HTML page |
| `create_invoice`   | Build a ZUGFeRD PDF from invoice data and a visible PDF       |

Your client may prefix the tool names with the server name. Error texts and validator messages are German. Quote rule
codes (`BR-DE-15` and the like) unchanged and explain them in the user's language.

## Passing files

- XML: pass the text as `xml`. If the file is not UTF-8, pass its bytes as `content_base64` instead.
- PDF and e-mail: pass `content_base64`. For an e-mail set `filename` to a name ending in `.eml`.
- Never type base64 from memory or shorten it. Produce it with a program (`base64 -w0 file.pdf`). If you cannot
  hand a large file to a tool without copying it through your own output, write a script that calls the MCP tool,
  or validate over the HTTP API of the same server: `curl -F file=@rechnung.pdf https://HOST/api/validate`
  (add `-u USER:PASS` if the server asks for it).

## Validating

The result has `valid`, `status`, `recommendation`, `scenario`, `errors[]`, `warnings[]`, `source` (`xml` or `pdf`),
`customization` and `outdated`. An e-mail returns `results[]`, whose entries also have `file`, `message` and `mail`.
An invalid invoice is a normal result. A tool error means the file could not be checked at all (PDF without XML,
unreadable, XML with a DOCTYPE, validator unreachable); do not report that as "invalid".

| `status`      | Meaning                                                  | What to tell the user               |
|---------------|----------------------------------------------------------|-------------------------------------|
| `valid`       | valid                                                    | Accepted; mention warnings          |
| `outdated`    | formally valid by the rules of XRechnung 2.x, superseded | Ask the sender for XRechnung 3.0    |
| `unsupported` | superseded version without validation rules (1.x)        | Cannot be checked; ask for 3.0      |
| `invalid`     | rule violations or not well-formed                       | List the errors and how to fix them |
| `copy`        | PDF without XML next to an invoice (visual copy)         | Normal for XRechnung mails          |
| `skipped`     | other attachment                                         | Nothing to do                       |
| `error`       | unreadable or rejected                                   | Report `message`                    |

The validator does not compare the XML with what the PDF shows. If both are available, compare number, date,
amounts and IBAN yourself and point out differences, above all an IBAN that differs from the one known so far.

## Creating

1. Get the visible invoice as a PDF from the user. This tool does not lay out a PDF.
2. Collect the data. Read it from the PDF where possible, but never invent VAT IDs, IBAN, Leitweg-ID or amounts;
   ask for what is missing.
   - Invoice: `number`, `issue_date`, `lines`; optional `delivery_date`, `due_date`, `payment_terms`, `note`.
     Payment terms or a due date are required.
   - Seller: `name`, `street`, `zip`, `city`, `vat_id`, `contact_name`, `phone`, `email`, `iban`.
     A seller without a VAT ID sends `tax_number` (Steuernummer) and `register_id` (Handelsregisternummer) instead;
     send all that exist. `eu_goods` and `reverse_charge` with a buyer in another country always need `vat_id`.
     VAT IDs of EU countries are rejected if the check digit is wrong; ask the user instead of guessing.
   - Buyer: `name`, `street`, `zip`, `city`, `buyer_reference` (BT-10, for public buyers the Leitweg-ID), and
     `vat_id` or `email`. `reverse_charge` and `eu_goods` always need the `vat_id` of the buyer.
   - Line: `description`, `quantity`, `unit_price` (net), `vat_rate`, `unit` (`H87` piece, `HUR` hour, `DAY` day,
     `MON` month, `LS` lump sum, `C62` unit).
   - Lines with `vat_rate` 0 need the `exemption` of the invoice: `vat_group` (Organschaft), `reverse_charge` (the buyer
     owes the VAT: §13b or services to EU companies),
     `eu_goods` (goods delivered to the address of a company in another EU country, with its VAT ID there),
     `small_business` (§19), `exempt` (§4 and others), `not_taxable`, `zero_rate`. `exempt` and `not_taxable` also need
     a German `exemption_reason`. Ask the user for the reason, it is a tax decision.
   - VAT group: set `vat_group` of the buyer. Every line has `vat_rate` 0 and the seller needs `register_id`
     (Handelsregisternummer). The XML then contains no VAT IDs; a buyer without one needs `email`.
   - Numbers: send JSON numbers, or strings without thousands separators.
3. Call `create_invoice`.
4. Compare `net`, `tax` and `gross` of the result with the totals printed on the PDF. If they differ, tell the user
   and do not hand out the file as correct.
5. If `created` is true, decode `pdf_base64` with a program and save it under `filename`. A large result may have
   been saved to a file by your client; decode from that file. Nothing is kept on the server.
   Pass on any hint in `message`, for example a VAT ID that does not match the country.
6. If `created` is false, fix the data according to `check.errors` and call again.

## Limits

- At most 30 results per upload and 20 attachments per e-mail; ZIP attachments are not unpacked.
- The upload limit is 25 MB unless the server is configured otherwise.
- XRechnung 2.0 to 2.3 is checked against the last KoSIT configuration of that version.
- Creating: invoices only (type 380) in EUR, tax rates 19 %, 7 % and 0 %.
- Creating does not support: exports to non-EU countries, a delivery address other than the buyer's, allowances and
  charges, prepayments, structured cash discounts, credit notes as a type of their own. Say so instead of working
  around it with another `exemption`.
- The seller needs a VAT ID, or a tax number together with a commercial register number. The buyer needs a VAT ID
  or an email address; reverse charge and EU goods need the VAT ID.
- The result is embedded as `factur-x.xml` with the XMP profile `EN 16931`.
