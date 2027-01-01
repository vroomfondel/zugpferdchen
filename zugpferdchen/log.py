"""Logging through loguru and the startup banner."""

import inspect
import logging
import os
import sys
from types import FrameType

from loguru import logger
from tabulate import tabulate

from zugpferdchen import __version__

LOG_FORMAT = (
    "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | <level>{level: <8}</level> | "
    "<cyan>{module}</cyan>::<cyan>{extra[classname]}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> - "
    "<level>{message}</level>"
)


class InterceptHandler(logging.Handler):
    """Forward stdlib log records to loguru."""

    def emit(self, record: logging.LogRecord) -> None:
        """Log one stdlib record with its original level, call site and exception.

        Args:
            record: Record to forward.
        """
        level: str | int
        try:
            level = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno
        # leave the logging module, so that the real caller is shown
        frame: FrameType | None = inspect.currentframe()
        depth = 0
        while frame and (depth == 0 or frame.f_code.co_filename == logging.__file__):
            frame = frame.f_back
            depth += 1
        logger.bind(classname=record.name).opt(depth=depth, exception=record.exc_info).log(level, record.getMessage())


def configure_logging() -> None:
    """Send all logging, including uvicorn's, to stderr through loguru at LOGURU_LEVEL (default INFO).

    Raises:
        ValueError: If LOGURU_LEVEL is not a loguru level.
    """
    level = logger.level(os.environ.get("LOGURU_LEVEL", "INFO").upper())
    logger.remove()
    logger.configure(extra={"classname": "None"})
    # diagnose would print variable values, and with them invoice data, in tracebacks
    logger.add(sys.stderr, level=level.name, format=LOG_FORMAT, diagnose=False)
    logging.basicConfig(handlers=[InterceptHandler()], level=level.no, force=True)
    for name in ("uvicorn", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(name)
        # no handlers: switched off with --no-access-log
        if uvicorn_logger.handlers:
            uvicorn_logger.handlers.clear()
            uvicorn_logger.propagate = True


def banner() -> str:
    """Return the startup banner with version, build time and project links."""
    rows = [
        ["version", __version__],
        ["buildtime", os.environ.get("BUILDTIME", "unknown")],
        ["github", "https://github.com/vroomfondel/zugpferdchen"],
        ["ghcr.io", "https://github.com/vroomfondel?tab=packages&repo_name=zugpferdchen"],
        ["pypi", "https://pypi.org/project/zugpferdchen/"],
    ]
    top, *body = tabulate(rows, tablefmt="mixed_grid", disable_numparse=True).split("\n")
    width = len(top)
    title = "│ " + "zugpferdchen starting up".center(width - 4) + " │"
    separator = top.replace("┍", "┝").replace("┑", "┥").replace("┯", "┿")
    return "\n".join(["┍" + "━" * (width - 2) + "┑", title, separator, *body])


def print_banner() -> None:
    """Log the startup banner without the usual line prefix."""
    logger.opt(raw=True).info("\n{}\n", banner())
