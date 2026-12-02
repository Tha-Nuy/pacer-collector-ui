"""Member discovery. Live PACER runs only after an explicit paid confirmation."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from collector.services.mdl.merge import merge_member_rows
from collector.services.mdl.store import matter_dir
from collector.services.mdl.sync import sync_members

CASE_FETCH_ROOT = (
    Path(__file__).resolve().parents[5]
    / "MDL_implementation"
    / "Claims_Analysis"
    / "Associated_Case_Fetch"
)


class PaidConfirmationRequired(Exception):
    """A CM/ECF or PDF step was requested without an explicit billing confirmation."""


class PacerMeterLocked(Exception):
    """The collector PACER meter is locked."""


def apply_member_groups(matter, groups: list[list[dict[str, Any]]]) -> int:
    merged = merge_member_rows(*groups)
    payload_path = matter_dir(matter.key) / "member_cases.json"
    payload_path.write_text(json.dumps(merged, indent=2), encoding="utf-8")
    return sync_members(matter, merged)


def load_member_snapshot(matter, payload) -> int:
    rows = payload.get("rows") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        raise ValueError("Member snapshot must be a list of cases or an object with rows.")
    return apply_member_groups(matter, [rows])


def live_member_rows(matter, session, *, allow_paid: bool) -> list[dict[str, Any]]:
    """Call the existing Case Fetch pipeline into the MDL store.

    The reference package stays the source of the PACER calls. This function
    refuses to import it unless the request confirmed billing and the meter
    is unlocked.
    """
    if not allow_paid:
        raise PaidConfirmationRequired(
            "Member search can bill PACER. Confirm the charge before running it."
        )
    from collector.services.settings_store import pacer_lock_status

    if pacer_lock_status(session or {}).get("locked"):
        raise PacerMeterLocked("PACER meter is locked. Member search was not started.")
    if not CASE_FETCH_ROOT.is_dir():
        raise PaidConfirmationRequired(
            "Case Fetch is not available on this machine, so no PACER search was started."
        )
    if str(CASE_FETCH_ROOT) not in sys.path:
        sys.path.insert(0, str(CASE_FETCH_ROOT))
    from run_case_fetch import run

    mdl_number = None
    raw_number = "".join(ch for ch in (matter.mdl_number or "") if ch.isdigit())
    if raw_number:
        mdl_number = int(raw_number)
    result = run(
        matter.court_id,
        matter.lead_docket,
        output_dir=matter_dir(matter.key),
        mdl_number=mdl_number,
    )
    return list(result.get("members") or [])
