# AGENTS.md

Web UI and HTTP API that validates and creates ZUGFeRD and XRechnung e-invoices, plus the container images for it and
for the KoSIT validator. Code, docs and commit messages are in English; the web UI and its messages are German.

## Commit messages

Format:

```
<summary>

- <change 1>
- <change 2>
```

Rules:

- Subject: just the summary, no type or scope prefix (no `feat:`, `fix:`, `docs:`, no `feat(<area>):`), no trailing
  period, at most 72 characters.
- Summary in English, imperative mood, capitalized: `Add`, `Update`, `Remove`, `Fix`, `Bump`.
- One blank line, then a bullet list (`- `), one bullet per logical change, each starting with a capitalized imperative
  verb and ending with a period.
- Put file names, modules, classes, functions, config keys and env vars in backticks: `zugpferdchen/__init__.py`,
  `__version__`.
- A version bump is its own bullet: `- Bump version to X.Y.Z.`
- Describe what the diff changes. Do not invent motivation, test results or deployment state.
- No emojis, no em dashes, no `Co-Authored-By` or other trailers, no closing remarks.
- Never copy secret values (tokens, passwords, private keys) or personal data (names, addresses, IPs, hostnames) from
  the diff into the message; name the variable or file instead.
- Output only the commit message, without a code fence.

Example:

```
Validate the embedded invoice XML

- Check the embedded XML against the schema.
- Add tests for invalid invoices.
- Bump version to 0.0.2.
```

## Code

- Code comments: one line, only for constraints (what breaks, which version, which upstream bug), no em dashes.
- Python 3.14, no `from __future__` imports.
- Google-style docstrings on every module, class and function (ruff `D`, tests exempt for functions).
- Strict types: no `typing.Any` and no `Any`-parametrised containers; use dataclasses, `TypedDict`, `Protocol` or precise
  unions and narrow untyped library results at the boundary.
- Ruff format and ruff check, mypy strict (`make prepare` or `make commit-checks` before committing).
- Markdown tables are column-aligned.
- Never put real credentials or real invoice data in this repo; local files go into untracked `*.local.*` files.
