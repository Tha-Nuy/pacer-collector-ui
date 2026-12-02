"""Document batch for selected member cases. Paid buys stay behind confirmation."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from collector.models import MdlDocument
from collector.services.mdl.doc_filter import doc_matches_filter
from collector.services.mdl.store import member_dir

DOCKET_ROOT = (
    Path(__file__).resolve().parents[5]
    / "MDL_implementation"
    / "Claims_Analysis"
    / "Docket_Report_Document_Download"
)


class SelectionError(Exception):
    """A requested member does not belong to this MDL."""


def members_for_request(matter, member_ids: list[int]):
    wanted = {int(item) for item in member_ids}
    found = list(matter.members.filter(id__in=wanted, active=True))
    if len(found) != len(wanted) or not wanted:
        raise SelectionError("Every selected case must be an active member of this MDL.")
    return found


def _record(member, *, description: str, doc_type: str, status: str, source: str = "", path: str = ""):
    MdlDocument.objects.create(
        member=member,
        description=description[:500],
        doc_type=doc_type[:80],
        status=status[:30],
        source=source[:20],
        path=path[:500],
    )


def plan_documents(member, descriptions: list[dict], presets: list[str], regexes: list[str]) -> int:
    """Record which descriptions match. Does not contact PACER."""
    kept = 0
    for item in descriptions:
        text = item.get("description") or item.get("short_description") or ""
        if not doc_matches_filter(text, presets, regexes):
            continue
        kept += 1
        _record(
            member,
            description=text,
            doc_type=item.get("doc_type") or "",
            status="planned",
            source=item.get("source") or "",
        )
    return kept


def live_process_member(member, matter, policy: dict, session: dict) -> dict:
    """Run the existing docket pipeline into the MDL store.

    Imported only after paid confirmation. allow_paid is passed through so the
    reference pipeline keeps its own CM/ECF and PDF gates.
    """
    if not policy.get("allow_paid"):
        raise RuntimeError("Refusing to import the paid docket pipeline.")
    if not DOCKET_ROOT.is_dir():
        return {"status": "error", "error": "Docket download package is not on this machine."}
    if str(DOCKET_ROOT) not in sys.path:
        sys.path.insert(0, str(DOCKET_ROOT))
    from docket.pipeline import process_member

    folder = member_dir(matter.key, member.court_id, member.docket)
    result = process_member(
        {
            "court_id": member.court_id,
            "docket": member.docket,
            "title": member.title,
            "pacer_case_id": member.pacer_case_id,
        },
        output_root=folder.parent,
        cl_token=(session or {}).get("courtlistener_token") or "",
        doc_types=list(policy.get("doc_types") or []),
        district_fallback=member.court_id,
        force=bool(policy.get("force")),
        allow_paid=True,
        skip_cl=bool(policy.get("skip_cl")),
    )
    status_path = folder / "status.json"
    if not status_path.is_file():
        status_path.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    return result if isinstance(result, dict) else {"status": "done"}
