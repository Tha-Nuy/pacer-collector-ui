"""Session-backed bulk request draft (landing page + policy; no runner yet)."""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone

from collector.models import OpenedCase
from collector.services.case_identity import (
    canonical_docket,
    case_key,
    find_opened_case,
    normalize_court,
)

SESSION_KEY = "bulk_draft"

API_MODES = ("pacer_only", "cl_only", "cl_then_pacer")
LIMIT_BY_MODE = {
    "pacer_only": ("hard_stop",),
    "cl_only": ("wait", "hard_stop"),
    "cl_then_pacer": ("fallback_to_pacer", "hard_stop"),
}
DEFAULT_LIMIT = {
    "pacer_only": "hard_stop",
    "cl_only": "wait",
    "cl_then_pacer": "fallback_to_pacer",
}
DOC_TYPE_PRESETS = (
    "COMPLAINT",
    "AMENDED COMPLAINT",
    "MOTION",
    "ORDER",
    "ANSWER",
)


def default_policy():
    return {
        "api_mode": "cl_then_pacer",
        "limit_behaviour": "fallback_to_pacer",
        "entries_docket": True,
        "entries_attorneys": True,
        "entries_case_detail": True,
        "fetch_enabled": False,
        "fetch_doc_types": [],
        "fetch_doc_regexes": [],
        "fetch_free_only": True,
    }


def parse_doc_regex_input(raw) -> tuple[list[str], list[str]]:
    """Split user regex keys (newline / semicolon / comma). Returns (patterns, errors)."""
    if raw is None:
        return [], []
    if isinstance(raw, (list, tuple)):
        chunks = [str(x) for x in raw]
    else:
        text = str(raw).replace("\r\n", "\n").replace("\r", "\n")
        chunks = []
        for line in text.split("\n"):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            # allow several keys on one line: a; b  or  a, b  (commas only if not inside (?…))
            if ";" in line:
                chunks.extend(p.strip() for p in line.split(";") if p.strip())
            else:
                chunks.append(line)

    patterns: list[str] = []
    errors: list[str] = []
    seen: set[str] = set()
    for pat in chunks:
        if pat in seen:
            continue
        try:
            re.compile(pat, re.IGNORECASE)
        except re.error as exc:
            errors.append(f"Invalid regex {pat!r}: {exc}")
            continue
        seen.add(pat)
        patterns.append(pat)
    return patterns, errors


def doc_matches_filter(doc_type: str, description: str, policy: dict) -> bool:
    """True if presets/regexes empty (match all) or any preset/regex hits."""
    presets = policy.get("fetch_doc_types") or []
    regexes = policy.get("fetch_doc_regexes") or []
    if not presets and not regexes:
        return True
    blob = f"{doc_type or ''} {description or ''}".strip()
    upper = blob.upper()
    for t in presets:
        if t and t.upper() in upper:
            return True
    for pat in regexes:
        try:
            if re.search(pat, blob, re.IGNORECASE):
                return True
        except re.error:
            continue
    return False


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def get_draft(session):
    raw = session.get(SESSION_KEY)
    if not isinstance(raw, dict) or not raw.get("rows"):
        return None
    return raw


def _touch(session):
    if hasattr(session, "modified"):
        session.modified = True


def clear_draft(session):
    if SESSION_KEY in session:
        del session[SESSION_KEY]
        _touch(session)


def create_draft_from_csv_rows(session, parsed_rows, *, source_name=""):
    """Build draft from _parse_csv-style rows {court_id, docket_str}."""
    rows = []
    for raw in parsed_rows or []:
        court = normalize_court(raw.get("court_id") or "")
        docket = canonical_docket(raw.get("docket_str") or raw.get("docket") or "")
        if not court or not docket:
            rows.append({
                "court_id": court or (raw.get("court_id") or ""),
                "docket": docket or (raw.get("docket_str") or ""),
                "ok": False,
                "error": "Need court_id and docket_str",
                "in_inventory": False,
                "case_key": "",
                "include": False,
                "rerun": False,
            })
            continue
        ck = case_key(court, docket)
        existing = find_opened_case(court, docket) or OpenedCase.objects.filter(case_key=ck).first()
        in_inv = existing is not None
        rows.append({
            "court_id": court,
            "docket": docket,
            "ok": True,
            "error": "",
            "in_inventory": in_inv,
            "case_key": existing.case_key if existing else ck,
            "include": True,
            "rerun": False,
        })

    draft = {
        "id": str(uuid.uuid4()),
        "created_at": _now_iso(),
        "source_name": (source_name or "").strip() or "csv",
        "rows": rows,
        "policy": default_policy(),
        "error_queue": [],
    }
    session[SESSION_KEY] = draft
    _touch(session)
    return draft


def append_rows_to_bulk_draft(session, parsed_rows, *, source_name="Associated Cases"):
    """Append normalized court/docket rows to the current draft, without duplicates."""
    draft = get_draft(session)
    if not draft:
        draft = create_draft_from_csv_rows(
            session, parsed_rows, source_name=source_name
        )
        return draft, sum(1 for row in draft.get("rows") or [] if row.get("ok"))

    rows = list(draft.get("rows") or [])
    existing_keys = {
        row.get("case_key")
        for row in rows
        if row.get("case_key")
    }
    added = 0
    for raw in parsed_rows or []:
        court = normalize_court(raw.get("court_id") or "")
        docket = canonical_docket(raw.get("docket_str") or raw.get("docket") or "")
        if not court or not docket:
            continue
        ck = case_key(court, docket)
        if ck in existing_keys:
            continue
        existing = find_opened_case(court, docket) or OpenedCase.objects.filter(
            case_key=ck
        ).first()
        rows.append({
            "court_id": court,
            "docket": docket,
            "ok": True,
            "error": "",
            "in_inventory": existing is not None,
            "case_key": existing.case_key if existing else ck,
            "include": True,
            "rerun": False,
        })
        existing_keys.add(ck)
        added += 1
    draft["rows"] = rows
    session[SESSION_KEY] = draft
    _touch(session)
    return draft, added


def normalize_policy(data: dict | None) -> dict:
    """Validate / coerce Layer Setting fields from a POST or dict."""
    base = default_policy()
    if not isinstance(data, dict):
        return base

    mode = data.get("api_mode") or base["api_mode"]
    if mode not in API_MODES:
        mode = base["api_mode"]
    allowed = LIMIT_BY_MODE[mode]
    limit = data.get("limit_behaviour") or DEFAULT_LIMIT[mode]
    if limit not in allowed:
        limit = DEFAULT_LIMIT[mode]

    doc_types = data.get("fetch_doc_types") or []
    if isinstance(doc_types, str):
        doc_types = [doc_types]
    cleaned_types = []
    for t in doc_types:
        t = (t or "").strip().upper()
        if t in DOC_TYPE_PRESETS and t not in cleaned_types:
            cleaned_types.append(t)

    regexes, _regex_errs = parse_doc_regex_input(
        data.get("fetch_doc_regexes")
        if data.get("fetch_doc_regexes") is not None
        else data.get("fetch_doc_regex_text")
    )

    def _bool(key, default):
        if key not in data:
            return default
        val = data[key]
        if isinstance(val, bool):
            return val
        return str(val).lower() in ("1", "true", "on", "yes")

    policy = {
        "api_mode": mode,
        "limit_behaviour": limit,
        "entries_docket": _bool("entries_docket", True),
        "entries_attorneys": _bool("entries_attorneys", True),
        "entries_case_detail": _bool("entries_case_detail", True),
        "fetch_enabled": _bool("fetch_enabled", False),
        "fetch_doc_types": cleaned_types,
        "fetch_doc_regexes": regexes,
        "fetch_free_only": _bool("fetch_free_only", True),
    }
    return policy


def policy_errors(policy: dict, *, regex_input=None) -> list[str]:
    errs = []
    if not policy.get("entries_docket") and not policy.get("entries_attorneys"):
        errs.append("Enable at least one Entries Layer option (docket or attorneys).")
    if regex_input is not None:
        _, regex_errs = parse_doc_regex_input(regex_input)
        errs.extend(regex_errs)
    return errs


def update_draft_from_post(session, post) -> tuple[dict | None, list[str]]:
    """Apply Case Reiterate + Layer Setting from landing POST. Returns (draft, errors)."""
    draft = get_draft(session)
    if not draft:
        return None, ["No bulk draft in session — upload a CSV first."]

    getlist = post.getlist if hasattr(post, "getlist") else lambda k: post.get(k) or []
    regex_text = post.get("fetch_doc_regex_text", "")
    policy = normalize_policy({
        "api_mode": post.get("api_mode"),
        "limit_behaviour": post.get("limit_behaviour"),
        "entries_docket": "entries_docket" in post,
        "entries_attorneys": "entries_attorneys" in post,
        "entries_case_detail": "entries_case_detail" in post,
        "fetch_enabled": "fetch_enabled" in post,
        "fetch_free_only": "fetch_free_only" in post,
        "fetch_doc_types": getlist("fetch_doc_types"),
        "fetch_doc_regex_text": regex_text,
    })

    errs = policy_errors(policy, regex_input=regex_text)
    if errs:
        # Keep draft.policy partially updated for form redisplay of regex text via session? No —
        # attach proposed regexes that parsed OK so the form doesn't wipe good lines.
        draft = dict(draft)
        draft["policy"] = {**(draft.get("policy") or {}), **policy}
        draft["_regex_text"] = regex_text
        return draft, errs

    include_keys = set(getlist("include"))
    rerun_keys = set(getlist("rerun"))

    rows = []
    for i, row in enumerate(draft.get("rows") or []):
        r = dict(row)
        token = r.get("case_key") or f"row-{i}"
        if not r.get("ok"):
            r["include"] = False
            r["rerun"] = False
        else:
            r["include"] = token in include_keys
            r["rerun"] = bool(r.get("in_inventory") and token in rerun_keys)
        rows.append(r)

    draft["rows"] = rows
    draft["policy"] = policy
    draft.pop("_regex_text", None)
    draft.setdefault("error_queue", [])
    session[SESSION_KEY] = draft
    _touch(session)
    return draft, []


def final_run_list(draft: dict | None) -> list[dict]:
    if not draft:
        return []
    out = []
    for r in draft.get("rows") or []:
        if not r.get("ok") or not r.get("include"):
            continue
        if r.get("in_inventory") and not r.get("rerun"):
            continue
        out.append(r)
    return out


def draft_counts(draft: dict | None) -> dict:
    rows = (draft or {}).get("rows") or []
    return {
        "total": len(rows),
        "valid": sum(1 for r in rows if r.get("ok")),
        "invalid": sum(1 for r in rows if not r.get("ok")),
        "in_inventory": sum(1 for r in rows if r.get("in_inventory")),
        "selected": len(final_run_list(draft)),
        "errors": len((draft or {}).get("error_queue") or []),
    }


def entries_layer_kwargs(policy: dict) -> dict:
    """Map landing policy → run_entries_layer kwargs (for future runner)."""
    mode = policy.get("api_mode") or "cl_then_pacer"
    if mode == "pacer_only":
        return {"skip_cl": True, "allow_paid_fallback": True}
    if mode == "cl_only":
        return {"skip_cl": False, "allow_paid_fallback": False}
    return {"skip_cl": False, "allow_paid_fallback": True}
