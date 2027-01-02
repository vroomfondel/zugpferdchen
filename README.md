# zugpferdchen

[![lint, mypy and pytests](https://github.com/vroomfondel/zugpferdchen/actions/workflows/lintnmypyntests.yml/badge.svg)](https://github.com/vroomfondel/zugpferdchen/actions/workflows/lintnmypyntests.yml)
[![BuildAndPushMultiarch](https://github.com/vroomfondel/zugpferdchen/actions/workflows/buildmultiarchandpush.yml/badge.svg)](https://github.com/vroomfondel/zugpferdchen/actions/workflows/buildmultiarchandpush.yml)
![Cumulative Clones](https://img.shields.io/endpoint?logo=github&url=https://gist.githubusercontent.com/vroomfondel/bbd0b99fa6259c0a5941b4df89398838/raw/zugpferdchen_clone_count.json)
[![GHCR web pulls](https://img.shields.io/endpoint?url=https://gist.githubusercontent.com/vroomfondel/bbd0b99fa6259c0a5941b4df89398838/raw/zugpferdchen_ghcr_web.json)](https://github.com/users/vroomfondel/packages/container/package/zugpferdchen%2Fweb)
[![GHCR kosit pulls](https://img.shields.io/endpoint?url=https://gist.githubusercontent.com/vroomfondel/bbd0b99fa6259c0a5941b4df89398838/raw/zugpferdchen_ghcr_kosit.json)](https://github.com/users/vroomfondel/packages/container/package/zugpferdchen%2Fkosit)
[![PyPI Downloads](https://static.pepy.tech/personalized-badge/zugpferdchen?period=total&units=INTERNATIONAL_SYSTEM&left_color=BLACK&right_color=GREEN&left_text=PyPi+Downloads)](https://pepy.tech/projects/zugpferdchen)
[![PyPI](https://img.shields.io/pypi/v/zugpferdchen?logo=pypi&logoColor=white)](https://pypi.org/project/zugpferdchen/)

Small web UI, HTTP API and MCP server for e-invoices: validates XRechnung/ZUGFeRD against a KoSIT validator and adds
the matching XML to an existing invoice PDF (PDF/A-3, profile XRechnung 3.0). The UI and its messages are German.

It checks XML, ZUGFeRD PDFs and emails (`.eml`, all XML and PDF attachments), several files at once if needed. Every
recognised invoice can be shown in readable form (KoSIT `xrechnung-visualization`, without scripts, in a CSP sandbox).
XML with a DOCTYPE is rejected.

The application has **no authentication of its own**; TLS, the LAN restriction and basic auth are the reverse proxy's
job. Writing requests from foreign sites (`Origin`, `Sec-Fetch-Site`) are rejected with 403.

## What's in here

| Part              | Path            | What it is                                                                 |
|-------------------|-----------------|----------------------------------------------------------------------------|
| **Web app**       | `zugpferdchen/` | FastAPI app (`zugpferdchen.asgi:app`), templates, static files, skill.     |
| **Web image**     | `Dockerfile`    | `ghcr.io/vroomfondel/zugpferdchen/web`, build context is the repo root.    |
| **KoSIT image**   | `kosit/`        | `ghcr.io/vroomfondel/zugpferdchen/kosit`, the KoSIT validator as a daemon. |
| **Examples**      | `examples/k8s/` | Kubernetes manifests; `compose.yaml` in the root is for Docker Compose.    |
| **Build tooling** | `repo_scripts/` | Multi-arch (amd64 + arm64) image build and the dist content check.         |
| **Tests**         | `tests/`        | pytest; the PDF tests need ghostscript, the view test needs `VIZ_DIR`.     |

## Running it

The app needs the KoSIT validator next to it. Both examples start the two together and keep the profiles in a volume.

**Docker Compose**, see [compose.yaml](compose.yaml):

```bash
docker compose up -d           # pull the images from ghcr.io
docker compose up -d --build   # or build them from this checkout
```

The app then listens on `http://127.0.0.1:8080`, or on the port in `ZUGPFERDCHEN_PORT`.

**Kubernetes**, see [examples/k8s](examples/k8s):

```bash
kubectl apply -k examples/k8s
kubectl -n zugpferdchen port-forward svc/web 8080:8080
```

This creates no ingress. [ingress-traefik.yaml](examples/k8s/ingress-traefik.yaml) is an example for Traefik with TLS
and basic auth; its header says what to adapt.

The app has no authentication of its own, so never expose it without a reverse proxy that adds it. Pin the images to a
`sha-<commit>` tag instead of `latest` to decide yourself when to update.

## Invoices without VAT

Lines with 0 % need a reason, chosen below the lines. It decides the VAT category in the XML, so it is a tax decision.

| Reason              | Category | Rules                                                                                    |
|---------------------|----------|------------------------------------------------------------------------------------------|
| VAT group           | `O`      | German *Organschaft*. All lines 0 %, seller needs a commercial register number.          |
| Reverse charge      | `AE`     | Buyer needs a VAT ID, the seller too if the buyer is in another country.                 |
| EU goods            | `K`      | Goods delivered to a company in another EU country. Both parties need a VAT ID.          |
| Small business      | `E`      | § 19 UStG.                                                                               |
| Exempt              | `E`      | For example § 4 UStG; the reason has to be entered as text.                              |
| Not subject to VAT  | `O`      | For example pass-through items; same rules as for a VAT group, reason as text.           |
| Zero rate           | `Z`      | § 12 (3) UStG, photovoltaics.                                                            |

Mark a customer of the same VAT group in the customer profile: the form then sets everything to 0 % and refuses lines
with VAT. Invoices of category `O` must not contain VAT IDs, so the XML leaves them out as tax registration and only
uses them as electronic address; without a VAT ID the email address takes that role.
For EU goods the address of the buyer is also the delivery address. Exports to other countries are not supported. VAT
IDs are checked by format and check digit, not against VIES.

## ODT import

The form can fill in number, dates and positions from an ODT invoice. This is an optional shortcut for one specific
German layout, not a general ODT reader; any other invoice can be entered by hand or through MCP. Start from the
[sample file](zugpferdchen/static/beispielrechnung.odt), which the form also offers as a download.

- **Head**: the text `Nr:`, `Ort:` and `Dat.:` in this order, with the date as `DD.MM.YYYY`.
- **Table**: seven columns in this order. Known headings in another order are rejected.
- **Totals**: rows of three cells below the positions, labelled `Netto` (optional), `USt` (with the rate, such as
  `19% USt`) and `Ges`. They are compared with the computed totals, and the form warns about any difference.

| Column              | Content                                                                                       |
|---------------------|-----------------------------------------------------------------------------------------------|
| `Pos.`              | Number. With several VAT rates, asterisks refer to a VAT row: `3 **` belongs to `** 19% USt`. |
| `Menge`             | Quantity, negative for deductions.                                                            |
| `Bezeichnung`       | Item name.                                                                                    |
| `Leistungszeitraum` | Used as the delivery date if all positions have the same `DD.MM.YYYY`.                        |
| `Einheit`           | `Stück`, `h`, `Tag`, `monatlich`, `pauschal` and common short forms; others become `Stück`.   |
| `E-Preis`           | Net price per unit.                                                                           |
| `G-Preis`           | Net line total, only compared.                                                                |

Everything that is missing or ambiguous is shown as a notice above the form.

## Environment

| Variable        | Default                  | Meaning                                         |
|-----------------|--------------------------|-------------------------------------------------|
| `KOSIT_URL`     | `http://127.0.0.1:8082/` | Base URL of the KoSIT daemon                    |
| `DATA_DIR`      | `/data`                  | Profiles (`sellers/*.json`, `customers/*.json`) |
| `MAX_UPLOAD_MB` | `25`                     | Maximum upload size                             |
| `GS_TIMEOUT`    | `120`                    | Maximum ghostscript run time in seconds         |
| `VIZ_DIR`       | `/app/visualization`     | `xsl` directory of `xrechnung-visualization`    |
| `LOGURU_LEVEL`  | `INFO`                   | Log level                                       |

The web image listens on port 8080 with `GET /healthz` and runs as UID/GID 1000 on a read-only root file system; only
`/tmp` and `DATA_DIR` have to be writable. Created invoices are not stored.

The KoSIT image listens on port 8080 with `GET /server/health`, also as UID 1000 on a read-only root file system with a
writable `/tmp`.

## Development

Requires Python 3.14. The PDF tests need ghostscript (`gs`) and skip themselves without it.

```bash
make install        # create .venv, install the package with dev dependencies
make format         # ruff format + import sorting
make lint           # ruff format --check + ruff check
make tcheck         # mypy (strict)
make tests          # pytest
make commit-checks  # all pre-commit hooks, including gitleaks (needs a git repo)

# readable view, locally and in its test: VIZ_DIR=<unpacked xrechnung-visualization>/xsl
DATA_DIR=/tmp/zw-data KOSIT_URL=http://127.0.0.1:8082/ .venv/bin/uvicorn zugpferdchen.asgi:app --port 8080
```

The version lives in `zugpferdchen/__init__.py`. `pyproject.toml` carries dependency floors; `requirements.txt` pins
the exact versions the web image installs.

## API

```bash
curl -u USER:PASS -F file=@rechnung.pdf https://HOST/api/validate
curl -u USER:PASS -H 'Content-Type: application/xml' --data-binary @rechnung.xml https://HOST/api/validate
curl -u USER:PASS -F file=@rechnung.xml -o bericht.xml "https://HOST/api/validate?format=report"
curl -u USER:PASS -F file=@rechnung.xml -o bericht.html "https://HOST/api/validate?format=html"
```

Response: `{valid, recommendation, scenario, errors[], warnings[], source}`, with HTTP 200 for invalid invoices too.
Errors: 400, 413, 415, 422 (PDF without XML, unreadable, XML with DOCTYPE), 502 (KoSIT).

Several files or an email return `{"results": [...]}` instead, each entry with the additional keys `file`, `message`
and, for emails, `mail`:

```bash
curl -u USER:PASS -F file=@rechnung.xml -F file=@sichtkopie.pdf https://HOST/api/validate
curl -u USER:PASS -F file=@rechnung.eml https://HOST/api/validate
```

| `status`      | Meaning                                                    |
|---------------|------------------------------------------------------------|
| `valid`       | valid                                                      |
| `outdated`    | formally valid by the rules of XRechnung 2.x, superseded   |
| `unsupported` | superseded version without validation rules (1.x)          |
| `invalid`     | rule violations or not well-formed                         |
| `copy`        | PDF without XML next to an invoice (visual copy)           |
| `skipped`     | other attachment                                           |
| `error`       | unreadable or rejected                                     |

## MCP endpoint

The app serves a [Model Context Protocol](https://modelcontextprotocol.io/specification/2026-07-28) server at `/mcp`:
Streamable HTTP, stateless, revision 2026-07-28 and the older `initialize` based revisions. It needs no configuration.

| Tool               | Input                                                   | Result                               |
|--------------------|---------------------------------------------------------|--------------------------------------|
| `validate_invoice` | `xml` or `content_base64` (PDF, `.eml`), `filename`     | same shape as `/api/validate`        |
| `render_invoice`   | `xml` or `content_base64` (PDF)                         | `html`                               |
| `create_invoice`   | `invoice` (seller, buyer, lines, ...) and `pdf_base64`  | `pdf_base64`, `xml`, totals, `check` |

Files travel as base64 inside the JSON message. A language model cannot type that reliably, so the calling agent
needs a way to fill the argument from a file (a script), or validates with the HTTP API instead.

Requests with an `Origin` header are refused with 403, so browser based MCP clients are not supported. As everywhere,
authentication is the reverse proxy's job.

### Claude Code

```bash
claude mcp add --transport http zugpferdchen https://HOST/mcp \
  --header "Authorization: Basic $(printf 'USER:PASS' | base64)"
```

Leave out `--header` without basic auth, for example `claude mcp add --transport http zugpferdchen
http://127.0.0.1:8080/mcp`.

### Hermes and other MCP clients

Any client that speaks Streamable HTTP works with the URL `https://HOST/mcp`. Hermes, in `~/.hermes/config.yaml`:

```yaml
mcp_servers:
  zugpferdchen:
    url: "https://HOST/mcp"
    headers:
      Authorization: "Basic ${ZUGPFERDCHEN_BASIC_AUTH}"   # base64 of USER:PASS, e.g. from ~/.hermes/.env
```

### The skill

`zugpferdchen/skills/german-e-invoices/SKILL.md` tells an agent when and how to use the tools. The server offers it
twice:

- **MCP Skills extension** (`io.modelcontextprotocol/skills`, SEP-2640): `skills/list`, `skills/get` and the resource
  `skill://german-e-invoices/SKILL.md`. Claude Code 2.1.331 or later loads it as `/zugpferdchen:german-e-invoices`;
  whether MCP skills are enabled also depends on the account and model, see
  [Claude Code's requirements](https://code.claude.com/docs/en/mcp#use-skills-from-mcp-servers). Clients without the
  extension can read it as a normal resource.
- **Well-known discovery** over plain HTTP: `/.well-known/agent-skills/index.json` (Agent Skills Discovery RFC 0.2.0,
  with sha256 digests) and `/.well-known/skills/index.json` (Hermes). For Hermes:
  `hermes skills install https://HOST/.well-known/agent-skills/german-e-invoices/SKILL.md`. Skill installers usually
  send no credentials, so behind basic auth the proxy has to exempt these two paths.

## Limits

- At most 30 results per upload and 20 attachments per email; ZIP attachments are not unpacked.
- XRechnung 2.0 to 2.3 is checked against the last KoSIT configuration of that version.
- Invoices only (type 380) in EUR, tax rates 19 %, 7 % and 0 %, see [Invoices without VAT](#invoices-without-vat).
- Not supported: exports to non-EU countries, a delivery address other than the buyer's, allowances and charges,
  prepayments, structured cash discounts, credit notes as a type of their own.
- The seller needs a VAT ID, or a tax number together with a commercial register number. The buyer needs a VAT ID or
  an email address; reverse charge and EU goods need the VAT ID. For EU countries the check digit of a VAT ID has to be
  right.
- Amounts are not compared with the visible PDF.
- Embedded as `factur-x.xml` with the XMP profile `EN 16931`.

## Building the images

```bash
make container            # both images, amd64 + arm64, pushed to ghcr.io/vroomfondel/zugpferdchen/{web,kosit}:latest
make container-web        # only the web image
make container-kosit      # only the KoSIT validator image
make container-local      # both, native architecture only, no push
```

The validator, the XRechnung configurations and the visualization are pinned with checksums as `ARG`s in the two
Dockerfiles. The build script has no `--help`: any unknown argument starts a real build and push.

## License

MIT, see [LICENSE.md](LICENSE.md).

## ⚠️ Note

This is a development/experimental project. For production use, review security settings, customize configurations, and test thoroughly in your environment. Provided "as is" without warranty of any kind, express or implied, including but not limited to the warranties of merchantability, fitness for a particular purpose and noninfringement. In no event shall the authors or copyright holders be liable for any claim, damages or other liability, whether in an action of contract, tort or otherwise, arising from, out of or in connection with the software or the use or other dealings in the software. Use at your own risk.
