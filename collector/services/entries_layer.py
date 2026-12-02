"""Entries Layer — stage 1: docket entries + parties (CL first, CM/ECF fallback)."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from . import billing
from . import live_impl
from .courtlistener_client import RecapClient
from .entries_normalize import (
    entries_to_case_documents,
    flatten_entries_for_display,
    parties_to_ui,
)

log = logging.getLogger(__name__)


@dataclass
class EntriesResult:
    found: bool = False
    source: str = ""
    case: dict = field(default_factory=dict)
    files: list = field(default_factory=list)
    parties: list = field(default_factory=list)
    entries_rows: list = field(default_factory=list)
    entries_raw: list = field(default_factory=list)
    skipped_cl: bool = False
    docket_cost: float | None = None
    pacer_locked: bool = False
    cl_tier_blocked: str = ""
    error: str = ""
    output_dir: str = ""
    pacer_case_id: str = ""
    had_cl_docket: bool = False
    canceled: bool = False

    def as_run_dict(self) -> dict:
        return {
            "found": self.found,
            "source": self.source,
            "case": self.case,
            "files": self.files,
            "parties": self.parties,
            "entries_rows": self.entries_rows,
            "entries_raw": self.entries_raw,
            "skipped_cl": self.skipped_cl,
            "docket_cost": self.docket_cost,
            "pacer_locked": self.pacer_locked,
            "cl_tier_blocked": self.cl_tier_blocked or None,
            "error": self.error,
            "output_dir": self.output_dir,
            "pacer_case_id": self.pacer_case_id,
            "had_cl_docket": self.had_cl_docket,
            "canceled": self.canceled,
            "stage": "entries",
        }


def _docket_to_case(dk, court_id, docket):
    from collector.services.contact_parse import normalize_nos

    return {
        "caseid": str(dk.get("id", "")),
        "court_id": court_id,
        "court_label": court_id.upper(),
        "docket": docket,
        "title": dk.get("case_name") or dk.get("case_name_full") or "",
        "nos": normalize_nos(dk.get("nature_of_suit") or ""),
        "status": "closed" if dk.get("date_terminated") else "open",
        "filed": str(dk.get("date_filed") or "")[:10],
        "terminated": str(dk.get("date_terminated") or "")[:10],
    }


def _fetch_cl_entries(court_id, docket, cl_token) -> EntriesResult | None:
    client = RecapClient(cl_token)
    dockets = client.find_dockets_by_number(docket, court=court_id)
    if not dockets:
        return None
    dk = dockets[0]
    docket_id = dk["id"]
    try:
        entries = list(client.iter_docket_entries(docket_id))
    except Exception as exc:
        log.warning("CL docket-entries failed for %s/%s: %s", court_id, docket, exc)
        return EntriesResult(found=False, had_cl_docket=True, error=str(exc))

    if not entries:
        return EntriesResult(found=False, had_cl_docket=True, case=_docket_to_case(dk, court_id, docket))

    parties_ui = []
    try:
        parties_raw = list(client.iter_parties_expanded(docket_id))
        parties_ui = parties_to_ui(parties_raw)
    except Exception as exc:
        log.warning("CL parties failed for %s/%s: %s", court_id, docket, exc)

    files = entries_to_case_documents(entries)
    rows = flatten_entries_for_display(entries)
    return EntriesResult(
        found=True,
        source="courtlistener",
        case=_docket_to_case(dk, court_id, docket),
        files=files,
        parties=parties_ui,
        entries_rows=rows,
        entries_raw=entries,
        had_cl_docket=True,
    )


def _entries_from_cmecf_run(result: dict) -> EntriesResult:
    files = result.get("files") or []
    entries_rows = []
    for f in files:
        entries_rows.append({
            "entry_number": str(f.get("no") or ""),
            "date_filed": str(f.get("date") or "")[:10],
            "document_number": str(f.get("no") or ""),
            "attachment_number": "" if f.get("attachment_number") in (None, "") else str(f.get("attachment_number")),
            "description": f.get("short_description") or f.get("text") or "",
            "pages": str(f.get("pages") or ""),
            "availability": "Download PDF" if f.get("available") else (f.get("reason") or "n/a"),
            "pacer_doc_id": str(f.get("pacer_doc_id") or ""),
        })
    return EntriesResult(
        found=bool(result.get("found")),
        source="cmecf",
        case=result.get("case") or {},
        files=files,
        parties=result.get("parties") or [],
        entries_rows=entries_rows,
        entries_raw=[],
        error=result.get("error") or "",
        output_dir=result.get("output_dir") or "",
        pacer_case_id=str(result.get("pacer_case_id") or ""),
        docket_cost=result.get("docket_cost"),
        canceled=bool(result.get("canceled")),
    )


def run_entries_layer(
    court_id,
    docket,
    *,
    cl_token="",
    skip_cl=False,
    session=None,
    allow_paid_fallback=True,
    force=False,
    should_cancel=None,
) -> EntriesResult:
    """Stage 1 cascade: CourtListener docket-entries (+ parties), else Juriscraper."""
    skipped = bool(skip_cl or not cl_token)
    cl_result = None
    if not skipped:
        cl_result = _fetch_cl_entries(court_id, docket, cl_token)
        if cl_result and cl_result.found:
            cl_result.skipped_cl = False
            return cl_result

    if should_cancel is not None and should_cancel():
        return EntriesResult(found=False, skipped_cl=skipped, canceled=True, error="Canceled")

    if not allow_paid_fallback:
        out = cl_result or EntriesResult(found=False, skipped_cl=skipped)
        out.skipped_cl = skipped
        if not out.error:
            out.error = "No CourtListener entries; paid CM/ECF fallback disabled"
        return out

    result = live_impl.cmecf_scrape(
        court_id, docket, django_session=session, force=force,
        should_cancel=should_cancel,
    )
    out = _entries_from_cmecf_run(result)
    out.skipped_cl = skipped
    if cl_result and cl_result.had_cl_docket:
        out.had_cl_docket = True
    return out
