"""Normalize NoS codes and parse firm names from PACER-style contact blocks."""
from __future__ import annotations

import re

_NOS_NUM_RE = re.compile(r"^\s*(\d+)")
_NOTICE_LINE_RE = re.compile(
    r"^(PRO SE|COUNSEL NOT ADMITTED|ATTORNEY TO BE NOTICED|LEAD ATTORNEY)\b",
    re.I,
)


def normalize_nos(value) -> str:
    """Keep only the leading NoS number; drop descriptive text."""
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    m = _NOS_NUM_RE.match(text)
    return m.group(1) if m else text[:20]


def firm_from_contact(contact: str) -> str:
    """Extract law-firm name from a contact block.

    PACER contacts often look like::

        Jenner & Block LLP
        353 N Clark Street
        Chicago, IL 60654
        312-923-2625

    Rule: text before the first digit (usually the street number / phone),
    then the first non-notice line of that prefix.
    """
    text = (contact or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return ""

    m = re.search(r"\d", text)
    prefix = text[: m.start()].strip() if m else text
    if not prefix:
        return ""

    for line in prefix.split("\n"):
        line = line.strip(" ·\t")
        if not line:
            continue
        if _NOTICE_LINE_RE.match(line):
            continue
        if line.upper() == "PRO SE":
            continue
        # Cap length; firm names are usually one line
        return line[:160]
    return ""


def strip_firm_from_contact(contact: str, firm: str = "") -> str:
    """Optional: return contact without the firm line for cleaner display."""
    text = (contact or "").replace("\r\n", "\n").replace("\r", "\n")
    firm = (firm or firm_from_contact(text) or "").strip()
    if not firm:
        return text.strip()
    lines = text.split("\n")
    out = []
    skipped = False
    for line in lines:
        if not skipped and line.strip() == firm:
            skipped = True
            continue
        out.append(line)
    return "\n".join(out).strip()
