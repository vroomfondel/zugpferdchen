"""ASGI middleware for security headers, cross-site protection and the upload limit."""

from collections.abc import Callable, Mapping
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "frame-ancestors 'none'; form-action 'self'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
}
DEFAULT_PORTS = {"http": ":80", "https": ":443"}


class BodyTooLarge(Exception):
    """Raised when a request body exceeds the upload limit."""


def _first(value: str) -> str:
    """Return the first entry of a comma separated header value, lower-cased."""
    return value.split(",")[0].strip().lower()


def cross_site(headers: Headers) -> bool:
    """Decide whether a request comes from another site.

    Args:
        headers: Request headers.

    Returns:
        True if Sec-Fetch-Site says cross-site or the Origin does not match the (forwarded) scheme and host.
    """
    # the browser attaches basic auth to cross-site requests
    if headers.get("sec-fetch-site") == "cross-site":
        return True
    origin = headers.get("origin")
    if origin is None:
        return False
    parts = urlsplit(origin.lower())
    proto = _first(headers.get("x-forwarded-proto", ""))
    if proto and parts.scheme != proto:
        return True
    host = _first(headers.get("x-forwarded-host") or headers.get("host", ""))
    port = DEFAULT_PORTS.get(parts.scheme, "")
    return parts.netloc.removesuffix(port) != host.removesuffix(port)


# (scope, status, text) -> page, or None to answer with JSON
type ErrorPage = Callable[[Scope, int, str], Response | None]


class Guard:
    """Middleware that adds security headers, rejects cross-site writes and limits the body size."""

    def __init__(
        self,
        app: ASGIApp,
        max_bytes: int,
        error_page: ErrorPage | None = None,
        path_max_bytes: Mapping[str, int] | None = None,
    ) -> None:
        """Wrap an ASGI app.

        Args:
            app: Application to protect.
            max_bytes: Upload limit; 1 MiB is added for the multipart overhead.
            error_page: Renders a rejection as a page; JSON is used if it is missing or returns None.
            path_max_bytes: Other upload limits for single paths; the same 1 MiB is added.
        """
        self.app = app
        self.error_page = error_page
        # multipart framing and the other form fields
        self.max_bytes = max_bytes + 1024 * 1024
        self.path_max_bytes = {path: limit + 1024 * 1024 for path, limit in (path_max_bytes or {}).items()}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Handle one ASGI connection; non-HTTP scopes pass through unchanged.

        Args:
            scope: ASGI scope.
            receive: ASGI receive channel.
            send: ASGI send channel.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        static = str(scope["path"]).startswith("/static/")
        max_bytes = self.path_max_bytes.get(scope["path"], self.max_bytes)
        received = 0
        exceeded = False
        started = False

        async def send_with_headers(message: Message) -> None:
            """Send a message, adding security headers to the response start."""
            nonlocal started
            if message["type"] == "http.response.start":
                response_headers = MutableHeaders(scope=message)
                for key, value in SECURITY_HEADERS.items():
                    response_headers.setdefault(key, value)
                if not static:
                    response_headers["Cache-Control"] = "no-store"
            started = True
            await send(message)

        async def reject(status: int, text: str) -> None:
            """Answer the request with the error page, or with a JSON error."""
            response = self.error_page(scope, status, text) if self.error_page else None
            if response is None:
                response = JSONResponse({"error": text}, status_code=status)
            await response(scope, receive, send_with_headers)

        if scope["method"] not in ("GET", "HEAD", "OPTIONS") and cross_site(headers):
            await reject(403, "Anfrage von fremder Seite abgelehnt.")
            return
        length = headers.get("content-length", "")
        if length.isdigit() and int(length) > max_bytes:
            await reject(413, "Upload zu groß.")
            return

        async def limited_receive() -> Message:
            """Receive a message and abort once the body exceeds the limit."""
            nonlocal received, exceeded
            message = await receive()
            body: object = message.get("body", b"")
            if isinstance(body, bytes | bytearray | memoryview):
                received += len(body)
            if received > max_bytes:
                exceeded = True
                raise BodyTooLarge
            return message

        async def guarded_send(message: Message) -> None:
            """Drop the app's response if the limit was hit before it started."""
            if exceeded and not started:
                return
            await send_with_headers(message)

        try:
            await self.app(scope, limited_receive, guarded_send)
        except Exception:
            if not exceeded:
                raise
        if exceeded and not started:
            await reject(413, "Upload zu groß.")
