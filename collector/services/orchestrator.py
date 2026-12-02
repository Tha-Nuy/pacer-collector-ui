"""Document-finding pipeline: Entries Layer (CL → CM/ECF), Fetch separate."""
from . import billing
from .case_identity import case_key as build_case_key
from .courtlistener_counters import get_counters
from .entries_layer import run_entries_layer
from .settings_store import _tier_block_reason, cl_tier_info, cl_tier_status, should_bypass_cl


def run_document_finding(
    court_id,
    docket,
    *,
    skip_cl=False,
    cl_token="",
    case_key=None,
    session=None,
    force=False,
    allow_paid_fallback=True,
    should_cancel=None,
):
    """Stage 1 only — populate entries/parties/file list. Downloads use Fetch Layer."""
    ck = case_key or build_case_key(court_id, docket)
    bypass = skip_cl or (session and should_bypass_cl(session))
    cl_blocked = False
    cl_block_reason = ""

    if session and not bypass and cl_token:
        snap = get_counters().snapshot()
        tier_st = cl_tier_status(session, snap)
        if tier_st["locked"]:
            bypass = True
            cl_blocked = True
            cl_block_reason = _tier_block_reason(cl_tier_info(session), tier_st)

    entries = run_entries_layer(
        court_id,
        docket,
        cl_token=cl_token,
        skip_cl=bypass,
        session=session,
        allow_paid_fallback=allow_paid_fallback,
        force=force,
        should_cancel=should_cancel,
    )

    if entries.canceled:
        out = entries.as_run_dict()
        out["case_key"] = ck
        return out

    if entries.found and entries.source == "courtlistener":
        billing.record_receipt(
            ck, "CourtListener entries (free)", 0, "courtlistener", session=session,
        )
        out = entries.as_run_dict()
        out["case_key"] = ck
        if cl_blocked:
            out["cl_tier_blocked"] = cl_block_reason
        return out

    if not entries.found:
        out = entries.as_run_dict()
        out["case_key"] = ck
        if cl_blocked:
            out["cl_tier_blocked"] = cl_block_reason
        return out

    # CM/ECF paid path — receipt for docket report
    cost = entries.docket_cost
    if cost is None:
        n_files = len(entries.files)
        cost = billing.report_cost(billing.estimate_docket_bytes(n_files))
    charge = billing.record_receipt(
        ck, f"CM/ECF docket · {docket}", cost, "docket", session=session,
    )
    out = entries.as_run_dict()
    out["case_key"] = ck
    out["docket_cost"] = charge["amount"]
    out["pacer_locked"] = charge.get("note") == "pacer_locked"
    if cl_blocked:
        out["cl_tier_blocked"] = cl_block_reason
    return out
