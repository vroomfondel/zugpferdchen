"""Tests for the logging setup and the startup banner."""

import logging

import pytest
from loguru import logger

from zugpferdchen import __version__
from zugpferdchen.log import InterceptHandler, banner


def test_banner_is_a_closed_box(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BUILDTIME", "2027-01-01T00:00:00Z")
    lines = banner().split("\n")
    assert len({len(line) for line in lines}) == 1
    assert "zugpferdchen starting up" in lines[1]
    assert any("version" in line and __version__ in line for line in lines)
    assert any("2027-01-01T00:00:00Z" in line for line in lines)


def test_stdlib_records_reach_loguru() -> None:
    messages: list[str] = []
    sink = logger.add(messages.append, format="{level}|{extra[classname]}|{function}|{message}")
    source = logging.Logger("some.library")
    source.addHandler(InterceptHandler())
    try:
        source.warning("50 %s {braces}", "percent")
    finally:
        logger.remove(sink)
    assert messages == ["WARNING|some.library|test_stdlib_records_reach_loguru|50 percent {braces}\n"]
