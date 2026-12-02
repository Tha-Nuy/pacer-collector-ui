"""Background MDL jobs. They never create OpenedCase or CaseDocument rows."""
from __future__ import annotations

import json
import uuid

from django.utils import timezone as dj_tz

from collector.models import BatchJob, MdlMatter
from collector.services.batch_runner import (
    SESSION_JOB_KEY,
    _append_log,
    _finish_cancelled,
    _refresh,
    active_job_for_session,
    snapshot_session,
)
from collector.services.mdl.discovery import (
    PacerMeterLocked,
    PaidConfirmationRequired,
    apply_member_groups,
    live_member_rows,
)
from collector.services.mdl.documents import (
    SelectionError,
    live_process_member,
    members_for_request,
    plan_documents,
)


def _queue(django_session, *, source_name: str, policy: dict, rows: list[dict], message: str) -> BatchJob:
    active = active_job_for_session(django_session)
    if active:
        raise ValueError("A background job is already running. Wait for it to finish or dismiss it.")
    job = BatchJob(
        id=uuid.uuid4(),
        status="queued",
        source_name=source_name[:200],
        policy=policy,
        rows=rows,
        error_queue=[],
        total_count=len(rows),
        done_count=0,
        error_count=0,
        current_label=source_name[:300],
        message=message[:500],
        log_lines=[],
    )
    job.save()
    django_session[SESSION_JOB_KEY] = str(job.id)
    if hasattr(django_session, "modified"):
        django_session.modified = True
    return job


def start_discovery_job(django_session, matter: MdlMatter, *, allow_paid: bool, member_rows=None) -> BatchJob:
    import threading

    from collector.services.batch_runner import _run_job

    policy = {
        "job_mode": "mdl_discovery",
        "matter_key": matter.key,
        "allow_paid": bool(allow_paid),
        "member_rows": member_rows or [],
    }
    job = _queue(
        django_session,
        source_name=f"MDL members · {matter.name}",
        policy=policy,
        rows=[{"matter_key": matter.key, "status": "pending", "error": ""}],
        message="Queued MDL member search",
    )
    threading.Thread(
        target=_run_job,
        args=(job.id, snapshot_session(django_session)),
        name=f"mdl-discover-{job.id}",
        daemon=True,
    ).start()
    return job


def start_download_job(django_session, matter: MdlMatter, member_ids: list[int], policy: dict) -> BatchJob:
    import threading

    from collector.services.batch_runner import _run_job

    members = members_for_request(matter, member_ids)
    rows = [
        {
            "member_id": member.id,
            "court_id": member.court_id,
            "docket": member.docket,
            "status": "pending",
            "error": "",
        }
        for member in members
    ]
    stored = {
        "job_mode": "mdl_download",
        "matter_key": matter.key,
        "allow_paid": bool(policy.get("allow_paid")),
        "force": bool(policy.get("force")),
        "doc_types": list(policy.get("doc_types") or ["COMPLAINT", "AMENDED COMPLAINT"]),
        "regexes": list(policy.get("regexes") or []),
        "skip_cl": bool(policy.get("skip_cl")),
        "api_mode": policy.get("api_mode") or "cl_then_pacer",
    }
    job = _queue(
        django_session,
        source_name=f"MDL documents · {matter.name}",
        policy=stored,
        rows=rows,
        message="Queued MDL document download",
    )
    threading.Thread(
        target=_run_job,
        args=(job.id, snapshot_session(django_session)),
        name=f"mdl-download-{job.id}",
        daemon=True,
    ).start()
    return job


def run_discovery_job(job_id, session_snap: dict) -> None:
    job = _refresh(job_id)
    policy = job.policy or {}
    matter = MdlMatter.objects.filter(key=policy.get("matter_key") or "").first()
    rows = list(job.rows or [])
    if not matter:
        raise ValueError("MDL was not found.")
    try:
        supplied = policy.get("member_rows") or []
        if supplied:
            count = apply_member_groups(matter, [supplied])
            note = f"Loaded {count} member case(s) from the supplied list."
        else:
            found = live_member_rows(matter, session_snap, allow_paid=bool(policy.get("allow_paid")))
            count = apply_member_groups(matter, [found])
            note = f"Member search stored {count} case(s)."
        if rows:
            rows[0] = {**rows[0], "status": "done", "error": ""}
        job.rows = rows
        job.status = "done"
        job.message = note
        job.done_count = 1
        job.current_label = ""
        job.finished_at = dj_tz.now()
        _append_log(job, note)
        job.save()
    except (PaidConfirmationRequired, PacerMeterLocked, ValueError) as exc:
        if rows:
            rows[0] = {**rows[0], "status": "error", "error": str(exc)}
        job.rows = rows
        job.status = "failed"
        job.error_count = 1
        job.error_queue = [{"stage": "discovery", "error": str(exc)}]
        job.message = str(exc)[:500]
        job.finished_at = dj_tz.now()
        _append_log(job, str(exc))
        job.save()


def run_download_job(job_id, session_snap: dict) -> None:
    job = _refresh(job_id)
    policy = job.policy or {}
    matter = MdlMatter.objects.filter(key=policy.get("matter_key") or "").first()
    if not matter:
        raise ValueError("MDL was not found.")
    rows = list(job.rows or [])
    allow_paid = bool(policy.get("allow_paid"))
    if allow_paid:
        from collector.services.settings_store import pacer_lock_status

        if pacer_lock_status(session_snap or {}).get("locked"):
            job.status = "failed"
            job.message = "PACER meter is locked. Document download was not started."
            job.finished_at = dj_tz.now()
            job.error_count = len(rows)
            _append_log(job, job.message)
            job.save()
            return
    for index, row in enumerate(rows):
        if _refresh(job_id).cancel_requested:
            _finish_cancelled(job_id)
            return
        member = matter.members.filter(id=row.get("member_id"), active=True).first()
        if not member:
            rows[index] = {**row, "status": "error", "error": "Member is not in this MDL."}
            continue
        job = _refresh(job_id)
        job.current_label = member.docket
        job.save(update_fields=["current_label", "updated_at"])
        try:
            if allow_paid:
                result = live_process_member(member, matter, policy, session_snap)
                member.has_docs = result.get("status") != "error"
                member.save(update_fields=["has_docs", "updated_at"])
                rows[index] = {**row, "status": "done" if member.has_docs else "error", "error": result.get("error") or ""}
            else:
                planned = plan_documents(
                    member,
                    [],
                    list(policy.get("doc_types") or []),
                    list(policy.get("regexes") or []),
                )
                from collector.services.mdl.store import member_dir

                folder = member_dir(matter.key, member.court_id, member.docket)
                (folder / "status.json").write_text(
                    json.dumps(
                        {
                            "status": "skipped_paid",
                            "planned": planned,
                            "note": "Paid CM/ECF and PDF buys were not run.",
                        },
                        indent=2,
                    ),
                    encoding="utf-8",
                )
                rows[index] = {**row, "status": "done", "error": ""}
        except Exception as exc:
            rows[index] = {**row, "status": "error", "error": str(exc)}
        job = _refresh(job_id)
        job.rows = rows
        job.done_count = sum(1 for item in rows if item.get("status") in ("done", "error"))
        job.error_count = sum(1 for item in rows if item.get("status") == "error")
        job.save(update_fields=["rows", "done_count", "error_count", "updated_at"])
    job = _refresh(job_id)
    if job.cancel_requested:
        _finish_cancelled(job_id)
        return
    job.status = "done"
    job.current_label = ""
    job.finished_at = dj_tz.now()
    job.message = "MDL document batch finished. Paid buys ran only where confirmed."
    _append_log(job, job.message)
    job.save()


def parse_member_ids(raw: str) -> list[int]:
    ids = []
    for part in (raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        ids.append(int(part))
    return ids


def reject_foreign_ids(matter, raw_ids: list[int]) -> None:
    members_for_request(matter, raw_ids)
