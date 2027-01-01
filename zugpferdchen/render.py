"""Render invoice XML as readable HTML with the XSLT stylesheets in VIZ_DIR.

Run as ``python -m zugpferdchen.render <xsl_dir> <stylesheet>`` it transforms stdin to stdout.
"""

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from zugpferdchen import xmlsafe

STYLESHEETS = {"cii": "cii-xr", "ubl-invoice": "ubl-invoice-xr", "ubl-creditnote": "ubl-creditnote-xr"}
MAX_XML = 5 * 1024 * 1024
# the viewer needs scripts for its tabs; show every section instead
EXTRA_CSS = (
    "<style>.menue,.noscript,.btnDownload,#uebersichtDownload{display:none}.divShow,.divHide{display:block}"
    ".borderSpacing .boxdaten.wert{overflow-wrap:normal}"
    # the specification identifier (BT-24) has no break point
    "@media(max-width:600px){.borderSpacing .boxdaten.wert{overflow-wrap:anywhere}}</style>"
)


class RenderError(RuntimeError):
    """No readable view can be produced."""


def xsl_dir() -> Path:
    """Directory of the visualization stylesheets.

    Returns:
        The VIZ_DIR environment variable, or /app/visualization.
    """
    return Path(os.environ.get("VIZ_DIR", "/app/visualization"))


def render(xml: bytes, timeout: int = 60) -> str:
    """Render an invoice as HTML in a separate process.

    Args:
        xml: Invoice XML.
        timeout: Process timeout in seconds.

    Returns:
        The HTML page with all script elements and inline event handlers removed.

    Raises:
        RenderError: If the XML is rejected, too large, of an unknown syntax or
            the transformation fails.
    """
    try:
        syntax = xmlsafe.inspect(xml).syntax
    except (xmlsafe.UnsafeXml, xmlsafe.MalformedXml) as exc:
        raise RenderError(str(exc)) from None
    if len(xml) > MAX_XML or syntax not in STYLESHEETS:
        raise RenderError("Für diese Datei gibt es keine lesbare Ansicht.")
    try:
        # saxonche is not safe to share between threads and holds on to its memory
        done = subprocess.run(
            [sys.executable, "-m", "zugpferdchen.render", str(xsl_dir()), STYLESHEETS[syntax]],
            input=xml,
            capture_output=True,
            check=True,
            timeout=timeout,
            cwd=Path(__file__).resolve().parents[1],
        )
    except subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError:
        raise RenderError("Die Ansicht konnte nicht erzeugt werden.") from None
    # the sandbox blocks scripts anyway; drop them from the page altogether
    html = re.sub(r"<script\b.*?</script>", "", done.stdout.decode("utf-8"), flags=re.S | re.I)
    return re.sub(r"""\son\w+\s*=\s*("[^"]*"|'[^']*')""", "", html, flags=re.I)


def _transform(xml: bytes, directory: Path, stylesheet: str) -> str:
    """Run both XSLT steps with Saxon and add the extra CSS."""
    from saxonche import PySaxonProcessor

    with tempfile.TemporaryDirectory() as tmp, PySaxonProcessor(license=False) as processor:
        processor.set_configuration_property("http://saxon.sf.net/feature/allowedProtocols", "file")
        xslt = processor.new_xslt30_processor()
        source = Path(tmp) / "source.xml"

        def apply(name: str, data: bytes) -> str:
            """Apply one stylesheet to the data."""
            source.write_bytes(data)
            compiled = xslt.compile_stylesheet(stylesheet_file=str(directory / f"{name}.xsl"))
            output: str = compiled.transform_to_string(xdm_node=processor.parse_xml(xml_file_name=str(source)))
            return output

        html = apply("xrechnung-html", apply(stylesheet, xml).encode("utf-8"))
    return html.replace("</head>", f"{EXTRA_CSS}</head>", 1)


if __name__ == "__main__":
    sys.stdout.buffer.write(_transform(sys.stdin.buffer.read(), Path(sys.argv[1]), sys.argv[2]).encode("utf-8"))
