"""Heuristic document-type classification from docket entry text."""

from __future__ import annotations

import re
from typing import Any

COMPLAINT_RE = re.compile(r"^\s*COMPLAINT\b", re.I)
AMENDED_RE = re.compile(r"\bAMENDED\b", re.I)


def is_complaint_entry(entry: dict[str, Any]) -> bool:
    """Return True when an entry looks like an original complaint filing."""
    text = " ".join(
        filter(
            None,
            [
                entry.get("short_description"),
                entry.get("description"),
            ],
        )
    )
    if not text:
        return False
    if AMENDED_RE.search(text):
        return False
    return bool(COMPLAINT_RE.search(text))


def filter_complaint_entries(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [entry for entry in entries if is_complaint_entry(entry)]
