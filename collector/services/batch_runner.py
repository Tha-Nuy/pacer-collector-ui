"""Background bulk batch runner (Entries + optional Fetch) for github single-user."""
from __future__ import annotations

import logging
import threading
import time
import uuid
from copy import deepcopy
from datetime import datetime, timezone
from urllib.parse import urlencode

from django.db import close_old_connections, transaction
from django.utils import timezone as dj_tz

from collector.models import BatchJob
from collector.services.bulk_draft import (
    default_policy,
    doc_matches_filter,
    entries_layer_kwargs,
)
from collector.services.case_identity import case_key as build_case_key
from collector.services.courtlistener_counters import get_counters
from collector.services.download_history import record_download
from collector.services.fetch_layer import run_fetch_layer
from collector.services.live_impl import file_map_for_case
from collector.services.orchestrator import run_document_finding
from collector.services.settings_store import (
    cl_tier_status,
    get_settings,
)

log = logging.getLogger(__name__)

SESSION_JOB_KEY = "active_batch_job_id"
_MAX_LOG = 80
_WAIT_SLEEPS = 12
_WAIT_SECONDS = 30

# Worker threads are daemons, so a server restart (autoreload, crash, Ctrl-C)
# kills them while their BatchJob rows still say "running". Jobs last touched
# before this process booted, with no live thread here, are orphans.
_PROCESS_STARTED_AT = datetime.now(timezone.utc)
_LIVE_JOBS: set[str] = set()
_LIVE_LOCK = threading.Lock()


def _mark_live(job_id) -> None:
    with _LIVE_LOCK:
        _LIVE_JOBS.add(str(job_id))


def _mark_not_live(job_id) -> None:
    with _LIVE_LOCK:
        _LIVE_JOBS.discard(str(job_id))


def _is_live(job_id) -> bool:
    with _LIVE_LOCK:
        return str(job_id) in _LIVE_JOBS


def reap_orphaned_jobs() -> int:
    """Close out jobs whose worker thread died with a previous process."""
    close_old_connections()
    orphans = BatchJob.objects.filter(
        status__in=("queued", "running"),
        updated_at__lt=_PROCESS_STARTED_AT,
    )
    count = 0
    for job in orphans:
        if _is_live(job.id):
            continue
        canceled = job.cancel_requested
        job.status = "canceled" if canceled else "failed"
        job.finished_at = dj_tz.now()
        job.current_label = ""
        message = (
            "Canceled — worker stopped before it could finish (server restart)"
            if canceled
            else "Stopped — worker is no longer running (server restart)"
        )
        lines = list(job.log_lines or [])
        lines.append(f"{_utcnow()[:19]}Z · {message}")
        job.log_lines = lines[-_MAX_LOG:]
        job.message = message
        job.save(update_fields=[
            "status", "finished_at", "current_label",
            "log_lines", "message", "updated_at",
        ])
        count += 1
    return count


def snapshot_session(django_session) -> dict:
    """Copy session keys the worker needs (plain dict — safe for threads)."""
    auth = dict(django_session.get("auth") or {})
    return {
        "auth": auth,
        "pacer_password": django_session.get("pacer_password") or "",
        "pacer_client_code": django_session.get("pacer_client_code") or "",
        "pacer_otp": django_session.get("pacer_otp") or "",
        "courtlistener_token": django_session.get("courtlistener_token") or "",
        "skip_courtlistener": bool(django_session.get("skip_courtlistener")),
        "app_settings": dict(get_settings(django_session)),
    }


def _utcnow():
    return datetime.now(timezone.utc).isoformat()


def _append_log(job: BatchJob, line: str) -> None:
    lines = list(job.log_lines or [])
    lines.append(f"{_utcnow()[:19]}Z · {line}")
    job.log_lines = lines[-_MAX_LOG:]
    job.message = line[:500]
    job.save(update_fields=["log_lines", "message", "updated_at"])


def _refresh(job_id) -> BatchJob:
    close_old_connections()
    return BatchJob.objects.get(pk=job_id)


def _cancel_requested(job_id) -> bool:
    close_old_connections()
    return BatchJob.objects.filter(pk=job_id, cancel_requested=True).exists()


def _finish_cancelled(job_id) -> None:
    job = _refresh(job_id)
    if job.status == "canceled" and job.finished_at:
        return
    job.status = "canceled"
    job.current_label = ""
    job.finished_at = dj_tz.now()
    _append_log(job, "Task canceled")
    job.save(update_fields=[
        "status", "current_label", "finished_at", "log_lines", "message", "updated_at",
    ])


def request_job_cancel(job_id, *, force: bool = False) -> tuple[BatchJob, bool]:
    """Request cooperative cancellation; queued jobs are canceled immediately.

    ``force`` stops waiting for the worker and closes the job out now. It is the
    escape hatch for a job whose thread is gone (server restart) or wedged.
    """
    with transaction.atomic():
        job = BatchJob.objects.select_for_update().get(pk=job_id)
        if job.status in ("done", "failed", "canceled"):
            return job, False
        job.cancel_requested = True
        lines = list(job.log_lines or [])
        if force:
            job.status = "canceled"
            job.current_label = ""
            job.finished_at = dj_tz.now()
            message = "Force stopped by user"
            lines.append(f"{_utcnow()[:19]}Z · {message}")
            job.log_lines = lines[-_MAX_LOG:]
            job.message = message
            job.save(update_fields=[
                "cancel_requested", "status", "current_label", "finished_at",
                "log_lines", "message", "updated_at",
            ])
            return job, True
        if job.status == "queued":
            job.status = "canceled"
            job.current_label = ""
            job.finished_at = dj_tz.now()
            message = "Task canceled before it started"
        else:
            message = "Cancellation requested; waiting for the current operation to finish"
        lines.append(f"{_utcnow()[:19]}Z · {message}")
        job.log_lines = lines[-_MAX_LOG:]
        job.message = message
        job.save(update_fields=[
            "cancel_requested", "status", "current_label", "finished_at",
            "log_lines", "message", "updated_at",
        ])
        return job, True


def _cl_locked(session_snap: dict) -> bool:
    st = cl_tier_status(session_snap, get_counters().snapshot())
    return bool(st.get("locked"))


def _wait_for_cl(job_id, session_snap: dict, policy: dict) -> bool:
    """Return True if OK to proceed; False if wait exhausted → caller should error-queue."""
    if (policy.get("api_mode") or "") != "cl_only":
        return True
    if (policy.get("limit_behaviour") or "") != "wait":
        return True
    for i in range(_WAIT_SLEEPS):
        if not _cl_locked(session_snap):
            return True
        job = _refresh(job_id)
        _append_log(
            job,
            f"CL rate limit — waiting {_WAIT_SECONDS}s ({i + 1}/{_WAIT_SLEEPS})",
        )
        job.current_label = "Waiting for CourtListener rate limit…"
        job.save(update_fields=["current_label", "updated_at"])
        for _ in range(_WAIT_SECONDS):
            if _refresh(job_id).cancel_requested:
                return False
            time.sleep(1)
    return not _cl_locked(session_snap)


def _cl_only_gate(policy: dict, run: dict) -> tuple[bool, str]:
    if (policy.get("api_mode") or "") != "cl_only":
        return True, ""
    if policy.get("entries_docket", True):
        if not (run.get("entries_rows") or run.get("files")):
            return False, "cl_only: missing docket entries — no DB write"
    if policy.get("entries_attorneys", True):
        parties = run.get("parties") or []
        if not parties:
            return False, "cl_only: missing attorneys/parties — no DB write"
    if not run.get("found"):
        return False, (run.get("error") or "cl_only: entries not found — no DB write")
    return True, ""


def _pick_downloads(files: list, policy: dict) -> list[str]:
    picks = []
    for f in files or []:
        if not f.get("available"):
            continue
        if policy.get("fetch_free_only", True) and (f.get("source") or "") != "courtlistener":
            continue
        if not doc_matches_filter(
            f.get("doc_type") or "",
            f.get("short_description") or f.get("text") or "",
            policy,
        ):
            continue
        pk = f.get("pick_key") or f.get("no")
        if pk:
            picks.append(str(pk))
    return picks


def _process_row(job_id, row: dict, policy: dict, session_snap: dict) -> dict:
    """Process one case. Returns updated row dict with status/error."""
    from collector.views import _upsert_opened_case

    court = row.get("court_id") or ""
    docket = row.get("docket") or ""
    label = f"{court} · {docket}"
    out = dict(row)
    out["status"] = "running"

    job = _refresh(job_id)
    job.current_label = label
    job.save(update_fields=["current_label", "updated_at"])
    _append_log(job, f"Starting {label}")

    if not _wait_for_cl(job_id, session_snap, policy):
        reason = "cl_only: rate-limit wait exhausted — no DB write"
        out["status"] = "error"
        out["error"] = reason
        _queue_error(job_id, court, docket, reason, "entries")
        return out

    # hard_stop when locked (cl_only)
    if (
        (policy.get("api_mode") or "") == "cl_only"
        and (policy.get("limit_behaviour") or "") == "hard_stop"
        and _cl_locked(session_snap)
    ):
        reason = "cl_only: rate limit hard stop — no DB write"
        out["status"] = "error"
        out["error"] = reason
        _queue_error(job_id, court, docket, reason, "entries")
        return out

    if _cancel_requested(job_id):
        out["status"] = "canceled"
        out["error"] = ""
        return out

    ek = entries_layer_kwargs(policy)
    skip_cl = ek["skip_cl"]
    allow_paid = ek["allow_paid_fallback"]
    mode = policy.get("api_mode") or "cl_then_pacer"
    limit = policy.get("limit_behaviour") or ""

    if mode == "cl_then_pacer" and _cl_locked(session_snap):
        if limit == "hard_stop":
            reason = "cascade: CL rate limit hard stop"
            out["status"] = "error"
            out["error"] = reason
            _queue_error(job_id, court, docket, reason, "entries")
            return out
        # fallback_to_pacer: skip CL, use PACER
        skip_cl = True
        allow_paid = True

    try:
        ck = build_case_key(court, docket)
        run = run_document_finding(
            court,
            docket,
            cl_token=session_snap.get("courtlistener_token") or "",
            case_key=ck,
            session=session_snap,
            skip_cl=skip_cl,
            force=True,
            allow_paid_fallback=allow_paid,
            should_cancel=lambda: _cancel_requested(job_id),
        )
    except Exception as exc:
        log.exception("bulk row failed %s", label)
        reason = f"exception: {exc}"
        out["status"] = "error"
        out["error"] = reason
        _queue_error(job_id, court, docket, reason, "entries")
        return out

    if run.get("canceled") or _cancel_requested(job_id):
        out["status"] = "canceled"
        out["error"] = ""
        _append_log(_refresh(job_id), f"Canceled during entries · {label}")
        return out

    # CL-only + wait: empty result while locked → wait+retry once more
    if (
        mode == "cl_only"
        and limit == "wait"
        and not run.get("found")
        and _cl_locked(session_snap)
    ):
        if _wait_for_cl(job_id, session_snap, policy):
            try:
                run = run_document_finding(
                    court,
                    docket,
                    cl_token=session_snap.get("courtlistener_token") or "",
                    case_key=ck,
                    session=session_snap,
                    skip_cl=False,
                    force=True,
                    allow_paid_fallback=False,
                    should_cancel=lambda: _cancel_requested(job_id),
                )
            except Exception as exc:
                reason = f"exception: {exc}"
                out["status"] = "error"
                out["error"] = reason
                _queue_error(job_id, court, docket, reason, "entries")
                return out
        else:
            reason = "cl_only: rate-limit wait exhausted — no DB write"
            out["status"] = "error"
            out["error"] = reason
            _queue_error(job_id, court, docket, reason, "entries")
            return out

    ok, reason = _cl_only_gate(policy, run)
    if not ok:
        out["status"] = "error"
        out["error"] = reason
        _queue_error(job_id, court, docket, reason, "entries")
        _append_log(_refresh(job_id), f"Failsafe · {label}: {reason}")
        return out

    if not run.get("found"):
        reason = run.get("error") or "entries not found"
        out["status"] = "error"
        out["error"] = reason
        _queue_error(job_id, court, docket, reason, "entries")
        return out

    # Strip payload pieces user turned off before DB write
    run_to_save = dict(run)
    if not policy.get("entries_attorneys", True):
        run_to_save["parties"] = []
    if not policy.get("entries_docket", True):
        run_to_save["entries_rows"] = []
        run_to_save["files"] = []
    if not policy.get("entries_case_detail", True):
        case = dict(run_to_save.get("case") or {})
        run_to_save["case"] = {
            "court_id": case.get("court_id") or court,
            "docket": case.get("docket") or docket,
            "title": "",
            "status": "",
            "nos": "",
            "nature_of_suit": "",
            "filed": "",
            "terminated": "",
        }

    try:
        case_obj = _upsert_opened_case(run_to_save, session_snap)
    except Exception as exc:
        reason = f"DB write failed: {exc}"
        out["status"] = "error"
        out["error"] = reason
        _queue_error(job_id, court, docket, reason, "db")
        return out

    _append_log(_refresh(job_id), f"Saved inventory · {label}")

    if _cancel_requested(job_id):
        out["status"] = "canceled"
        out["error"] = ""
        _append_log(_refresh(job_id), f"Canceled before document fetch · {label}")
        return out

    if policy.get("fetch_enabled"):
        files = run_to_save.get("files") or []
        picks = _pick_downloads(files, policy)
        if picks:
            _append_log(_refresh(job_id), f"Fetch {len(picks)} doc(s) · {label}")
            file_map = file_map_for_case(
                court, docket, case_obj.cached_run, django_session=session_snap,
            )
            fetch = run_fetch_layer(
                court, docket, picks, file_map,
                default_source="cmecf",
                django_session=session_snap,
                should_cancel=lambda: _cancel_requested(job_id),
            )
            for result in fetch.results:
                if not result.get("ok"):
                    continue
                try:
                    record_download(
                        case_obj,
                        pick_key=result.get("pick_key") or "",
                        entry_no=str((result.get("meta") or {}).get("no") or ""),
                        short_description=(result.get("meta") or {}).get("short_description") or "",
                        filename=result.get("filename") or "",
                        filepath=result.get("path") or "",
                        source=result.get("source") or "",
                        pages=int(result.get("pages") or 0),
                        cost=result.get("cost") or 0,
                    )
                except Exception:
                    log.exception("record_download failed")
            if fetch.errors:
                for err in fetch.errors[:5]:
                    _append_log(_refresh(job_id), f"Fetch warn · {err}")
            if fetch.canceled:
                out["status"] = "canceled"
                out["error"] = ""
                _append_log(
                    _refresh(job_id),
                    f"Canceled after {len(fetch.saved)} download(s) · {label}",
                )
                return out

    out["status"] = "done"
    out["error"] = ""
    return out


def _queue_error(job_id, court, docket, reason, stage):
    job = _refresh(job_id)
    eq = list(job.error_queue or [])
    eq.append({
        "court_id": court,
        "docket": docket,
        "reason": reason,
        "stage": stage,
        "at": _utcnow(),
    })
    job.error_queue = eq
    job.error_count = len(eq)
    job.save(update_fields=["error_queue", "error_count", "updated_at"])


def _run_job(job_id, session_snap: dict):
    close_old_connections()
    _mark_live(job_id)
    try:
        job = _refresh(job_id)
        if job.cancel_requested or job.status == "canceled":
            _finish_cancelled(job_id)
            return
        started = BatchJob.objects.filter(
            pk=job_id, status="queued", cancel_requested=False
        ).update(status="running")
        if not started:
            job = _refresh(job_id)
            if job.cancel_requested or job.status == "canceled":
                _finish_cancelled(job_id)
            return
        job = _refresh(job_id)
        policy = job.policy or {}
        mode = policy.get("job_mode") or "batch"

        if mode == "estimate_prefetch":
            _run_estimate_prefetch(job_id, session_snap)
            return
        if mode == "associated_cases":
            _run_associated_cases(job_id, session_snap)
            return
        if mode == "mdl_discovery":
            from collector.services.mdl.jobs import run_discovery_job

            run_discovery_job(job_id, session_snap)
            return
        if mode == "mdl_download":
            from collector.services.mdl.jobs import run_download_job

            run_download_job(job_id, session_snap)
            return

        rows = list(job.rows or [])

        for i, row in enumerate(rows):
            if _refresh(job_id).cancel_requested:
                _finish_cancelled(job_id)
                return
            if (row.get("status") or "") == "done":
                continue
            updated = _process_row(job_id, row, policy, session_snap)
            rows[i] = updated
            job = _refresh(job_id)
            job.rows = rows
            job.done_count = sum(1 for r in rows if r.get("status") in ("done", "error"))
            job.save(update_fields=["rows", "done_count", "updated_at"])
            if updated.get("status") == "canceled" or job.cancel_requested:
                _finish_cancelled(job_id)
                return

        job = _refresh(job_id)
        if job.cancel_requested:
            _finish_cancelled(job_id)
            return
        job.status = "done"
        job.current_label = ""
        job.finished_at = dj_tz.now()
        job.done_count = job.total_count
        label = "Case run" if mode == "single_case" else "Batch"
        _append_log(job, f"{label} complete · {job.error_count} error(s)")
        job.status = "done"
        job.save(update_fields=[
            "status", "current_label", "finished_at", "done_count",
            "log_lines", "message", "updated_at",
        ])
    except Exception as exc:
        log.exception("batch job %s crashed", job_id)
        close_old_connections()
        try:
            job = _refresh(job_id)
            job.status = "failed"
            job.finished_at = dj_tz.now()
            mode = (job.policy or {}).get("job_mode") or "batch"
            label = {
                "single_case": "Case run",
                "estimate_prefetch": "Cost estimates",
                "associated_cases": "Associated Cases",
                "mdl_discovery": "MDL member search",
                "mdl_download": "MDL documents",
            }.get(mode, "Batch")
            if mode == "associated_cases":
                rows = list(job.rows or [])
                if rows:
                    rows[0] = {**rows[0], "status": "error", "error": str(exc)}
                job.rows = rows
                job.error_count = 1
                job.error_queue = [{
                    "court_id": (job.policy or {}).get("court_id") or "",
                    "docket": (job.policy or {}).get("docket") or "",
                    "reason": str(exc),
                    "stage": "associated_cases",
                    "at": _utcnow(),
                }]
            _append_log(job, f"{label} failed: {exc}")
            job.save(update_fields=[
                "status", "finished_at", "rows", "error_count", "error_queue",
                "log_lines", "message", "updated_at",
            ])
        except Exception:
            pass
    finally:
        _mark_not_live(job_id)
        close_old_connections()


def _run_estimate_prefetch(job_id, session_snap: dict):
    """Background PACER confirm-page cost estimates for one case's docs."""
    from decimal import Decimal

    from django.utils import timezone as dj_timezone

    from collector.models import OpenedCase
    from collector.services.live_impl import query_pacer_doc_cost

    job = _refresh(job_id)
    policy = job.policy or {}
    case_key = policy.get("case_key") or ""
    case = OpenedCase.objects.filter(case_key=case_key).first()
    if not case:
        job.status = "failed"
        job.finished_at = dj_tz.now()
        _append_log(job, f"Case not found: {case_key}")
        job.save(update_fields=["status", "finished_at", "log_lines", "message", "updated_at"])
        return

    docs = list(
        case.documents.filter(available=True, source="cmecf").exclude(pacer_doc_id="")
    )
    job.total_count = len(docs)
    job.done_count = 0
    job.error_count = 0
    job.save(update_fields=["total_count", "done_count", "error_count", "updated_at"])
    _append_log(job, f"Estimating {len(docs)} PACER doc(s) · {case_key}")

    updated = 0
    errors = 0
    for i, doc in enumerate(docs):
        if _refresh(job_id).cancel_requested:
            _finish_cancelled(job_id)
            return
        label = f"{doc.entry_no or doc.pick_key} · {doc.pacer_doc_id}"
        job = _refresh(job_id)
        job.current_label = label[:200]
        job.save(update_fields=["current_label", "updated_at"])
        try:
            info = query_pacer_doc_cost(
                case.court_id, doc.pacer_doc_id, django_session=session_snap,
            )
            if info:
                doc.estimated_pages = info["pages"]
                doc.estimated_cost = Decimal(str(info["cost"]))
                doc.cost_estimated_at = dj_timezone.now()
                doc.save(update_fields=["estimated_pages", "estimated_cost", "cost_estimated_at"])
                updated += 1
            else:
                errors += 1
                _append_log(_refresh(job_id), f"No estimate · {label}")
        except Exception as exc:
            errors += 1
            log.exception("estimate prefetch failed for %s", label)
            _append_log(_refresh(job_id), f"Error · {label}: {exc}")
        job = _refresh(job_id)
        job.done_count = i + 1
        job.error_count = errors
        job.save(update_fields=["done_count", "error_count", "updated_at"])

    job = _refresh(job_id)
    if job.cancel_requested:
        _finish_cancelled(job_id)
        return
    job.status = "done"
    job.current_label = ""
    job.finished_at = dj_tz.now()
    job.done_count = job.total_count
    _append_log(job, f"Cost estimates complete · {updated} updated · {errors} miss/err")
    job.save(update_fields=[
        "status", "current_label", "finished_at", "done_count",
        "error_count", "log_lines", "message", "updated_at",
    ])


def _run_associated_cases(job_id, session_snap: dict):
    """Background one-page Associated Cases fetch for an opened case."""
    from collector.services.associated_cases import fetch_and_store_associated_cases

    job = _refresh(job_id)
    if job.cancel_requested:
        _finish_cancelled(job_id)
        return
    policy = job.policy or {}
    court = policy.get("court_id") or ""
    docket = policy.get("docket") or ""
    case_key = policy.get("case_key") or ""
    job.current_label = f"{court} · {docket}"
    job.save(update_fields=["current_label", "updated_at"])
    _append_log(job, f"Fetching Associated Cases · {court} · {docket}")

    payload = fetch_and_store_associated_cases(court, docket, session_snap)
    if _refresh(job_id).cancel_requested:
        _finish_cancelled(job_id)
        return
    count = len(payload.get("links") or [])
    rows = list(job.rows or [])
    if rows:
        rows[0] = {
            **rows[0],
            "status": "done",
            "error": "",
            "associated_count": count,
        }
    job = _refresh(job_id)
    job.rows = rows
    job.status = "done"
    job.current_label = ""
    job.done_count = 1
    job.finished_at = dj_tz.now()
    message = (
        f"Associated Cases complete · {count} link(s)"
        if count
        else "Associated Cases complete · none listed on PACER"
    )
    _append_log(job, message)
    job.save(update_fields=[
        "rows", "status", "current_label", "done_count", "finished_at",
        "log_lines", "message", "updated_at",
    ])


def start_batch_from_draft(django_session, draft: dict) -> BatchJob:
    from collector.services.bulk_draft import final_run_list

    active = active_job_for_session(django_session)
    if active:
        raise ValueError(
            "A background job is already running. Wait for it to finish or dismiss it."
        )

    rows_in = final_run_list(draft)
    if not rows_in:
        raise ValueError("Final run list is empty — include new cases or check Rerun.")

    rows = []
    for r in rows_in:
        rows.append({
            "court_id": r["court_id"],
            "docket": r["docket"],
            "case_key": r.get("case_key") or "",
            "status": "pending",
            "error": "",
        })

    job = BatchJob(
        id=uuid.uuid4(),
        status="queued",
        source_name=(draft.get("source_name") or "")[:200],
        policy=deepcopy(draft.get("policy") or {}),
        rows=rows,
        error_queue=[],
        total_count=len(rows),
        done_count=0,
        error_count=0,
        current_label="",
        message="Queued",
        log_lines=[],
    )
    job.save()

    snap = snapshot_session(django_session)
    django_session[SESSION_JOB_KEY] = str(job.id)
    if hasattr(django_session, "modified"):
        django_session.modified = True

    # Sync draft error_queue clear
    draft["error_queue"] = []

    t = threading.Thread(
        target=_run_job,
        args=(job.id, snap),
        name=f"batch-{job.id}",
        daemon=True,
    )
    t.start()
    return job


def active_job_for_session(django_session) -> BatchJob | None:
    """Return the session's queued/running job, if it still exists."""
    job_id = django_session.get(SESSION_JOB_KEY)
    if not job_id:
        return None
    job = BatchJob.objects.filter(pk=job_id).first()
    if job and job.status in ("queued", "running"):
        return job
    return None


def start_single_case_job(
    django_session,
    court_id: str,
    docket: str,
    *,
    force_cmecf: bool = False,
) -> BatchJob:
    """Start the normal document-finding pipeline as a one-row background job."""
    active = active_job_for_session(django_session)
    if active:
        raise ValueError(
            "A background job is already running. Wait for it to finish or dismiss it."
        )

    court_id = (court_id or "").strip().lower()
    docket = (docket or "").strip()
    if not court_id or not docket:
        raise ValueError("Court ID and docket are required.")

    policy = default_policy()
    policy["job_mode"] = "single_case"
    if force_cmecf:
        policy["api_mode"] = "pacer_only"
        policy["limit_behaviour"] = "hard_stop"

    row = {
        "court_id": court_id,
        "docket": docket,
        "case_key": build_case_key(court_id, docket),
        "status": "pending",
        "error": "",
    }
    job = BatchJob(
        id=uuid.uuid4(),
        status="queued",
        source_name=f"Single · {court_id} {docket}"[:200],
        policy=policy,
        rows=[row],
        error_queue=[],
        total_count=1,
        done_count=0,
        error_count=0,
        current_label=f"{court_id} · {docket}",
        message="Queued",
        log_lines=[],
    )
    job.save()

    snap = snapshot_session(django_session)
    django_session[SESSION_JOB_KEY] = str(job.id)
    if hasattr(django_session, "modified"):
        django_session.modified = True

    thread = threading.Thread(
        target=_run_job,
        args=(job.id, snap),
        name=f"case-{job.id}",
        daemon=True,
    )
    thread.start()
    return job


def start_estimate_prefetch_job(django_session, case_key: str) -> BatchJob:
    """Background PACER cost-estimate refresh for one inventory case."""
    from collector.models import OpenedCase

    active = active_job_for_session(django_session)
    if active:
        raise ValueError(
            "A background job is already running. Wait for it to finish or dismiss it."
        )

    case_key = (case_key or "").strip()
    case = OpenedCase.objects.filter(case_key=case_key).first()
    if not case:
        raise ValueError("Case not found in inventory.")

    docs = case.documents.filter(available=True, source="cmecf").exclude(pacer_doc_id="")
    n = docs.count()
    if n == 0:
        raise ValueError("No PACER documents available to estimate.")

    policy = {
        "job_mode": "estimate_prefetch",
        "case_key": case.case_key,
        "court_id": case.court_id,
        "docket": case.docket,
    }
    job = BatchJob(
        id=uuid.uuid4(),
        status="queued",
        source_name=f"Estimates · {case.case_key}"[:200],
        policy=policy,
        rows=[{
            "case_key": case.case_key,
            "court_id": case.court_id,
            "docket": case.docket,
            "status": "pending",
            "error": "",
        }],
        error_queue=[],
        total_count=n,
        done_count=0,
        error_count=0,
        current_label=case.case_key,
        message="Queued cost estimates",
        log_lines=[],
    )
    job.save()

    snap = snapshot_session(django_session)
    django_session[SESSION_JOB_KEY] = str(job.id)
    if hasattr(django_session, "modified"):
        django_session.modified = True

    thread = threading.Thread(
        target=_run_job,
        args=(job.id, snap),
        name=f"est-{job.id}",
        daemon=True,
    )
    thread.start()
    return job


def start_associated_cases_job(django_session, case_key: str) -> BatchJob:
    """Start a background Associated Cases fetch for an inventory case."""
    from collector.models import OpenedCase

    active = active_job_for_session(django_session)
    if active:
        raise ValueError(
            "A background job is already running. Wait for it to finish or dismiss it."
        )
    case = OpenedCase.objects.filter(case_key=(case_key or "").strip()).first()
    if not case:
        raise ValueError("Case not found in inventory.")

    policy = {
        "job_mode": "associated_cases",
        "case_key": case.case_key,
        "court_id": case.court_id,
        "docket": case.docket,
    }
    job = BatchJob(
        id=uuid.uuid4(),
        status="queued",
        source_name=f"Associated · {case.case_key}"[:200],
        policy=policy,
        rows=[{
            "case_key": case.case_key,
            "court_id": case.court_id,
            "docket": case.docket,
            "status": "pending",
            "error": "",
        }],
        error_queue=[],
        total_count=1,
        done_count=0,
        error_count=0,
        current_label=case.case_key,
        message="Queued Associated Cases",
        log_lines=[],
    )
    job.save()
    snap = snapshot_session(django_session)
    django_session[SESSION_JOB_KEY] = str(job.id)
    if hasattr(django_session, "modified"):
        django_session.modified = True
    thread = threading.Thread(
        target=_run_job,
        args=(job.id, snap),
        name=f"associated-{job.id}",
        daemon=True,
    )
    thread.start()
    return job


def job_status_payload(job: BatchJob) -> dict:
    from django.urls import reverse

    policy = job.policy or {}
    job_mode = policy.get("job_mode") or "batch"
    results_url = reverse("bulk_job_results", args=[job.id])
    if job_mode == "single_case":
        row = (job.rows or [{}])[0]
        if row.get("status") == "done":
            results_url = (
                f"{reverse('case_run')}?"
                + urlencode(
                    {
                        "court": row.get("court_id") or "",
                        "docket": row.get("docket") or "",
                        "cached": "1",
                    }
                )
            )
    elif job_mode == "estimate_prefetch":
        ck = policy.get("case_key") or ""
        if ck:
            results_url = reverse("inventory_detail", args=[ck])
        else:
            results_url = reverse("inventory")
    elif job_mode == "associated_cases" and job.status == "done":
        ck = policy.get("case_key") or ""
        if ck:
            results_url = reverse("inventory_detail", args=[ck]) + "#associated-cases"
    elif job_mode in ("mdl_discovery", "mdl_download"):
        matter_key = policy.get("matter_key") or ""
        if matter_key:
            results_url = reverse("mdl_matter", args=[matter_key])
        else:
            results_url = reverse("mdl_inventory")

    return {
        "active": job.status in ("queued", "running"),
        "id": str(job.id),
        "job_mode": job_mode,
        "status": job.status,
        "source_name": job.source_name,
        "total": job.total_count,
        "done": job.done_count,
        "errors": job.error_count,
        "pct": job.progress_pct,
        "current": job.current_label,
        "message": job.message,
        "log_tail": (job.log_lines or [])[-8:],
        "finished": bool(job.finished_at),
        "results_url": results_url,
        "cancel_requested": bool(job.cancel_requested),
        "cancelable": job.status in ("queued", "running") and not job.cancel_requested,
        "cancel_url": reverse("background_task_cancel", args=[job.id]),
    }
