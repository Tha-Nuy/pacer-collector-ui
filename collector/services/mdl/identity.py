"""Canonical court and docket identity for MDL member cases."""
from __future__ import annotations

import re

_DOCKET_BODY_RE = re.compile(
    r"^(\d{2,4})-?([A-Za-z]{2,4})-?0*(\d+)(?:-([A-Za-z0-9]+))?$"
)


def normalize_court(court: str) -> str:
    return (court or "").strip().lower()


def canonical_docket(docket: str) -> str:
    raw = (docket or "").strip()
    if not raw:
        return ""
    office = ""
    body = raw
    if ":" in raw:
        office, body = raw.split(":", 1)
        office = office.strip()
    match = _DOCKET_BODY_RE.match(body.replace(" ", ""))
    if not match:
        return raw
    year, letters, number, _suffix = match.groups()
    if len(year) == 4:
        year = year[-2:]
    core = f"{year}-{letters.lower()}-{number.zfill(5)}"
    return f"{office}:{core}" if office else core


def matter_key(mdl_number: str, court_id: str, lead_docket: str) -> str:
    raw = (mdl_number or f"{court_id}-{lead_docket}" or "mdl").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", raw).strip("-")
    return (slug or "mdl")[:80]
