"""Canonical court/docket identity for inventory keys and lookups."""
from __future__ import annotations

import re

from collector.models import OpenedCase

_DOCKET_BODY_RE = re.compile(
    r"^(\d{2,4})-?([A-Za-z]{2,4})-?0*(\d+)(?:-([A-Za-z0-9]+))?$"
)


def normalize_court(court: str) -> str:
    return (court or "").strip().lower()


def canonical_docket(docket: str) -> str:
    """Normalize a docket string into PACER's canonical ``office:YY-type-#####`` form.

    Locator links and manual entry often arrive as ``4:2014cv00092`` (4-digit year
    glued to the case type). PACER misreads that and cache keys miss, so convert to
    ``4:14-cv-00092`` at every entry point.
  """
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
    year, letters, number, suffix = match.groups()
    if len(year) == 4:
        year = year[-2:]
    core = f"{year}-{letters.lower()}-{number.zfill(5)}"
    if suffix:
        core = f"{core}-{suffix.upper()}"
    return f"{office}:{core}" if office else core


def normalize_docket(docket: str) -> str:
    canonical = canonical_docket(docket)
    slug = canonical.replace(":", "-")
    slug = re.sub(r"\s+", "", slug)
    m = re.match(r"^(\d+-\d+-[a-z]+-)(\d+)$", slug, re.I)
    if m:
        return m.group(1).lower() + str(int(m.group(2)))
    return slug.lower()


def case_key(court: str, docket: str) -> str:
    return f"{normalize_court(court)}|{normalize_docket(docket)}"


def dockets_match(a: str, b: str) -> bool:
    return normalize_docket(a) == normalize_docket(b)


def find_opened_case(court: str, docket: str) -> OpenedCase | None:
    ck = case_key(court, docket)
    obj = OpenedCase.objects.filter(case_key=ck).first()
    if obj:
        return obj
    nc = normalize_court(court)
    for candidate in OpenedCase.objects.filter(court_id__iexact=nc):
        if dockets_match(candidate.docket, docket):
            return candidate
    legacy = f"{court.strip()}|{docket.strip()}"
    if legacy != ck:
        obj = OpenedCase.objects.filter(case_key=legacy).first()
        if obj:
            return obj
    return None


def case_on_disk(court: str, docket: str, django_session=None) -> bool:
    from collector.services.live_impl import _find_case_dir
    from collector.services.pacer_runtime import cases_root

    root = cases_root(django_session)
    return _find_case_dir(normalize_court(court), docket, root) is not None


def file_pick_key(f: dict) -> str:
    if f.get("pick_key"):
        return str(f["pick_key"])
    no = str(f.get("no") or "")
    att = f.get("attachment_number")
    if f.get("source") == "courtlistener" and f.get("cl_rd_id"):
        return f"cl-{f['cl_rd_id']}"
    if att not in (None, "", 0, "0"):
        return f"{no}-att{att}"
    return no or "0"
