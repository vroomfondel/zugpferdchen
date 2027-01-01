"""Entry point for uvicorn: the app with loguru logging and the startup banner.

Run it with `uvicorn zugpferdchen.asgi:app`.
"""

from zugpferdchen.log import configure_logging, print_banner

configure_logging()
print_banner()

from zugpferdchen.main import app  # noqa: E402  # after the banner, so that it comes first

__all__ = ["app"]
