"""Small text helpers for DBC comments; imports nothing, so the window can use them at startup."""

from __future__ import annotations


def clean_comment(text: str | None) -> str:
    """A DBC comment without surrounding blanks; ``None`` (no comment) becomes ``""``."""
    return (text or "").strip()


def one_line(text: str) -> str:
    """``text`` on one line: every run of whitespace, line breaks included, becomes one space."""
    return " ".join(text.split())
