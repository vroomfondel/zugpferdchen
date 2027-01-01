# zugpferdchen

[![PyPI](https://img.shields.io/pypi/v/zugpferdchen?logo=pypi&logoColor=white)](https://pypi.org/project/zugpferdchen/)
[![lint, mypy and pytests](https://github.com/vroomfondel/zugpferdchen/actions/workflows/lintnmypyntests.yml/badge.svg)](https://github.com/vroomfondel/zugpferdchen/actions/workflows/lintnmypyntests.yml)

Small web UI, HTTP API and MCP server for German e-invoices (ZUGFeRD and XRechnung). The UI and its messages are German.

- **Validate** XML, ZUGFeRD PDFs and emails (`.eml` with attachments) against the official KoSIT validator.
- **Create** a ZUGFeRD invoice: adds the matching XML to an existing invoice PDF (PDF/A-3, profile XRechnung 3.0).
- **Show** the XML of an invoice in readable form.

## Installation

Requires Python 3.14, and ghostscript (`gs`) to create invoices.

```bash
pip install zugpferdchen
```

The app needs a running KoSIT validator. There is a container image for it:

```bash
docker run -d --name kosit --read-only --tmpfs /tmp -p 127.0.0.1:8082:8080 ghcr.io/vroomfondel/zugpferdchen/kosit
DATA_DIR=./data KOSIT_URL=http://127.0.0.1:8082/ uvicorn zugpferdchen.asgi:app --port 8080
```

Then open `http://127.0.0.1:8080`, or use the API:

```bash
curl -F file=@rechnung.pdf http://127.0.0.1:8080/api/validate
```

The readable view also needs the stylesheets of
[xrechnung-visualization](https://github.com/itplr-kosit/xrechnung-visualization/releases): unpack a release and set
`VIZ_DIR` to its `xsl` directory.

To run everything in containers, use the image `ghcr.io/vroomfondel/zugpferdchen/web` (amd64 and arm64), which already
contains ghostscript and the stylesheets. The repo has examples for
[Docker Compose](https://github.com/vroomfondel/zugpferdchen/blob/main/compose.yaml) and
[Kubernetes](https://github.com/vroomfondel/zugpferdchen/tree/main/examples/k8s).

## Configuration

| Variable        | Default                  | Meaning                                         |
|-----------------|--------------------------|-------------------------------------------------|
| `KOSIT_URL`     | `http://127.0.0.1:8082/` | Base URL of the KoSIT daemon                    |
| `DATA_DIR`      | `/data`                  | Profiles (`sellers/*.json`, `customers/*.json`) |
| `MAX_UPLOAD_MB` | `25`                     | Maximum upload size                             |
| `GS_TIMEOUT`    | `120`                    | Maximum ghostscript run time in seconds         |
| `VIZ_DIR`       | `/app/visualization`     | `xsl` directory of `xrechnung-visualization`    |
| `LOGURU_LEVEL`  | `INFO`                   | Log level                                       |

## Security

The app has **no authentication of its own**. Never expose it without a reverse proxy that adds authentication and TLS.

## Limits

- Creates invoices only (type 380) in EUR with the tax rates 19 %, 7 % and 0 %. Lines with 0 % need a reason, such as
  a VAT group, reverse charge, goods for EU companies or § 19 UStG.
- Not supported: exports to non-EU countries, allowances and charges, credit notes as a type of their own.
- Amounts are not compared with the visible PDF.

The HTTP API, the MCP endpoint at `/mcp` and all limits are documented in the
[README on GitHub](https://github.com/vroomfondel/zugpferdchen#readme).

## Status

Early development: interfaces may still change between versions. This is not an official KoSIT project and no tax or
legal advice. Check your invoices yourself before you send them.

## License

MIT, see [LICENSE.md](https://github.com/vroomfondel/zugpferdchen/blob/main/LICENSE.md).

## ⚠️ Note

This is a development/experimental project. For production use, review security settings, customize configurations, and test thoroughly in your environment. Provided "as is" without warranty of any kind, express or implied, including but not limited to the warranties of merchantability, fitness for a particular purpose and noninfringement. In no event shall the authors or copyright holders be liable for any claim, damages or other liability, whether in an action of contract, tort or otherwise, arising from, out of or in connection with the software or the use or other dealings in the software. Use at your own risk.
