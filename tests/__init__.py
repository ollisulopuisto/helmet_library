"""Tests of the Helmet libraries integration."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from bs4 import BeautifulSoup
from bs4.element import Tag

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def count_strong_reads(monkeypatch: pytest.MonkeyPatch) -> Callable[[], int]:
    """Counts the reads of bold label text, so a test can tell how often a row's labels are walked."""
    original = Tag.get_text
    reads = 0

    def counted(self: Tag, *args: Any, **kwargs: Any) -> str:
        nonlocal reads
        if self.name == "strong":
            reads += 1
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Tag, "get_text", counted)
    return lambda: reads


def count_soup_builds(monkeypatch: pytest.MonkeyPatch) -> Callable[[], int]:
    """Counts the pages parsed into soup, so a test can tell how often one page is parsed."""
    from custom_components.helmet import parser

    original = parser.BeautifulSoup
    builds = 0

    def counted(*args: Any, **kwargs: Any) -> BeautifulSoup:
        nonlocal builds
        builds += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(parser, "BeautifulSoup", counted)
    return lambda: builds
