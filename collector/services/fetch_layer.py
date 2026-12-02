"""Fetch Layer — stage 2: download binaries (RECAP first, CM/ECF fallback)."""
from __future__ import annotations

from dataclasses import dataclass, field

from . import live_impl


@dataclass
class FetchResult:
    saved: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    results: list = field(default_factory=list)
    canceled: bool = False


def run_fetch_layer(
    court_id,
    docket,
    picks,
    file_map,
    *,
    default_source="cmecf",
    django_session=None,
    should_cancel=None,
) -> FetchResult:
    """Download selected documents via existing live_impl.download_document.

    ``should_cancel`` is polled between documents so an in-flight batch stops
    without abandoning documents that were already paid for and saved.
    """
    out = FetchResult()
    for pick in picks:
        if should_cancel is not None and should_cancel():
            out.canceled = True
            break
        meta = dict(file_map.get(pick) or {})
        if not meta.get("available"):
            reason = meta.get("reason") or "unavailable"
            out.errors.append(f"{pick}: {reason}")
            continue
        src = meta.get("source") or default_source
        result = live_impl.download_document(
            court_id, docket, pick, src, meta, django_session=django_session,
        )
        result = dict(result or {})
        result["pick_key"] = pick
        result["source"] = src
        result["meta"] = meta
        out.results.append(result)
        if result.get("ok"):
            if result.get("path"):
                out.saved.append(result["path"])
        else:
            out.errors.append(result.get("error") or f"Download failed for {pick}")
    return out
