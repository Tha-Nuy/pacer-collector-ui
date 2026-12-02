"""PACER Collector test UI views."""
from collections import defaultdict
from decimal import Decimal
from urllib.parse import quote, urlencode
import json

from django.db.models import Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from collector.models import BatchJob, OpenedCase, Receipt
from collector.services import (
    authenticate,
    pcl_search,
)
from collector.services import billing
from collector.services.case_identity import (
    canonical_docket,
    case_key,
    case_on_disk,
    find_opened_case,
    normalize_court,
)
from collector.services.document_sync import (
    documents_for_case,
    ensure_case_documents_synced,
    sync_case_documents,
    sync_case_entries,
    sync_case_parties,
)
from collector.services.batch_runner import (
    SESSION_JOB_KEY,
    job_status_payload,
    reap_orphaned_jobs,
    request_job_cancel,
    start_associated_cases_job,
    start_batch_from_draft,
    start_estimate_prefetch_job,
    start_single_case_job,
)
from collector.services.bulk_draft import (
    DOC_TYPE_PRESETS,
    LIMIT_BY_MODE,
    append_rows_to_bulk_draft,
    clear_draft,
    create_draft_from_csv_rows,
    draft_counts,
    final_run_list,
    get_draft,
    update_draft_from_post,
)
from collector.services.fetch_layer import run_fetch_layer
from collector.services.download_history import (
    case_history_events,
    enrich_files_with_estimates,
    record_download,
    sum_available_estimates,
)
from collector.services.file_display import group_files_for_display
from pacer_clients.exceptions import PclApiError
from collector.services.live_impl import (
    _load_pacer_case_id,
    case_storage_info,
    docket_meta_stale,
    file_map_for_case,
    load_files_from_disk,
    load_parties_for_case,
)
from collector.services.pacer_runtime import cases_root
from collector.services.courtlistener_counters import get_counters
from collector.services.settings_store import (
    CL_TIERS,
    PACER_LOCK_OPTIONS,
    cl_tier_info,
    cl_tier_status,
    get_settings,
    pacer_lock_status,
    save_settings,
    should_bypass_cl,
)


def _require_auth(request):
    return bool(request.session.get("auth"))


def _chrome(request, crumb=None):
    cap = billing.billing_cap(request.session)
    total = billing.billing_total(request.session)
    pacer = pacer_lock_status(request.session)
    pct = pacer["pct"] if cap else min(100, (total / 30) * 100)
    return {
        "login_id": request.session.get("auth", {}).get("login_id", ""),
        "billing": total,
        "billing_cap": cap,
        "billing_cap_label": pacer["label"] if cap else "",
        "billing_pct": pct,
        "billing_over": pacer["locked"] if cap else total > 30,
        "pacer_locked": pacer["locked"],
        "background_task_count": BatchJob.objects.filter(
            status__in=("queued", "running")
        ).count(),
        "crumb": crumb,
        "has_cl_token": bool(request.session.get("courtlistener_token")),
        "skip_cl": should_bypass_cl(request.session),
        "cl_tier": cl_tier_info(request.session),
        "cl_tier_status": cl_tier_status(request.session, get_counters().snapshot()),
        "app_settings": get_settings(request.session),
    }


def _refresh_run_files(run, court, docket, django_session, obj=None):
    """Sync docket file rows from disk into DB; keep run metadata updated."""
    if obj is not None:
        db_files = ensure_case_documents_synced(obj, court, docket, django_session)
        if db_files:
            run = {**run, "files": db_files, "found": True}
    else:
        disk_files = load_files_from_disk(court, docket, django_session)
        if not disk_files:
            return run
        run = {**run, "files": disk_files, "found": True}
    case = run.get("case") or {}
    storage = case_storage_info(court, docket, django_session)
    if storage.get("case_dir"):
        run["output_dir"] = storage["case_dir"]
    if case.get("docket") != docket and run.get("files"):
        from collector.services.pacer_runtime import cases_root
        from collector.services.live_impl import _find_case_dir
        import json

        case_dir = _find_case_dir(court, docket, cases_root(django_session))
        if case_dir:
            meta = json.loads((case_dir / "docket_meta.json").read_text(encoding="utf-8"))
            if meta.get("docket_number"):
                case = {**case, "docket": meta["docket_number"]}
                run["case"] = case
    pacer_case_id = _load_pacer_case_id(court, docket, django_session)
    if pacer_case_id:
        run["pacer_case_id"] = pacer_case_id
    if obj is not None:
        obj.cached_run = {
            **obj.cached_run,
            "files": run.get("files", []),
            "found": True,
            "case": case,
            "output_dir": run.get("output_dir", ""),
            "pacer_case_id": pacer_case_id or (obj.cached_run or {}).get("pacer_case_id", ""),
        }
        obj.save(update_fields=["cached_run"])
        parties_info = load_parties_for_case(obj, court, docket, django_session)
        if parties_info["parties"]:
            sync_case_parties(obj, parties_info["parties"])
    return run


def _sync_parties_from_run(obj, run, court, docket, django_session):
    parties = run.get("parties") or []
    if parties:
        sync_case_parties(obj, parties)
        return
    parties_info = load_parties_for_case(obj, court, docket, django_session)
    if parties_info["parties"]:
        sync_case_parties(obj, parties_info["parties"])


def _upsert_opened_case(run, django_session=None):
    from collector.services.contact_parse import normalize_nos

    case = run.get("case") or {}
    ck = case_key(
        case.get("court_id") or "",
        case.get("docket") or run.get("docket") or "",
    )
    run["case_key"] = ck
    nos = normalize_nos(case.get("nos") or case.get("nature_of_suit") or "")
    obj, _ = OpenedCase.objects.update_or_create(
        case_key=ck,
        defaults={
            "court_id": case.get("court_id", ""),
            "docket": case.get("docket", ""),
            "title": case.get("title", ""),
            "status": case.get("status", ""),
            "nature_of_suit": nos,
            "filed": case.get("filed", ""),
            "terminated": case.get("terminated", ""),
            "case_id": case.get("caseid", ""),
            "last_source": run.get("source", ""),
            "cached_run": {
                "found": True,
                "case": {**case, "nos": nos},
                "files": run.get("files", []),
                "entries_rows": run.get("entries_rows", []),
                "source": run.get("source"),
                "skipped_cl": run.get("skipped_cl"),
                "docket_cost": run.get("docket_cost"),
                "pacer_locked": run.get("pacer_locked"),
                "cl_tier_blocked": run.get("cl_tier_blocked"),
                "output_dir": run.get("output_dir", ""),
                "pacer_case_id": run.get("pacer_case_id", ""),
                "stage": run.get("stage", "entries"),
            },
        },
    )
    sync_case_documents(obj, run.get("files") or [])
    if run.get("entries_rows") is not None:
        sync_case_entries(obj, run.get("entries_rows") or [], source=run.get("source") or "")
    _sync_parties_from_run(
        obj, run, case.get("court_id", ""), case.get("docket", ""), django_session,
    )
    try:
        from collector.graph import upsert_case_node

        upsert_case_node(
            obj.case_key,
            obj.title or obj.case_key,
            status=obj.status or "",
            nature_of_suit=obj.nature_of_suit or "",
            court_id=obj.court_id or "",
            docket=obj.docket or "",
            last_source=obj.last_source or "",
        )
    except Exception:
        pass
    return obj


def _case_run_context(request, run, court, docket, *, from_cache=False, case_obj=None):
    from collector.services.entries_normalize import promote_buy_on_pacer_files

    storage = case_storage_info(court, docket, request.session)
    if case_obj is None:
        case_obj = find_opened_case(court, docket)
    raw_files = ensure_case_documents_synced(case_obj, court, docket, request.session)
    if not raw_files:
        raw_files, _ = promote_buy_on_pacer_files(run.get("files") or [])
    files = enrich_files_with_estimates(raw_files, case_obj)
    run = {**run, "files": files}
    ctx = {
        "run": run,
        "court": court,
        "docket": docket,
        "from_cache": from_cache,
        "download_error": request.GET.get("error", ""),
        "download_saved": request.GET.get("saved", ""),
        "storage": storage,
    }
    ctx.update(_case_files_ui(case_obj, files, run.get("source", "cmecf"), court, docket))
    ctx.update(_parties_ui(case_obj, court, docket, request.session))
    ctx.update(_associated_cases_ui(case_obj))
    entries_rows = []
    if case_obj and case_obj.entries_json:
        entries_rows = case_obj.entries_json
    elif run.get("entries_rows"):
        entries_rows = run.get("entries_rows") or []
    ctx["entries_rows"] = entries_rows
    ctx["entries_source"] = (
        (case_obj.entries_source if case_obj else "") or run.get("source") or ""
    )
    return ctx


def _associated_cases_ui(case_obj):
    payload = dict((case_obj.associated_json if case_obj else {}) or {})
    links = []
    for index, raw in enumerate(payload.get("links") or []):
        link = dict(raw)
        link["selection_index"] = index
        link["enqueueable"] = bool(
            case_obj
            and link.get("kind") in ("cmecf_associated", "cmecf_related")
            and link.get("target_court_id") == case_obj.court_id
            and link.get("target_docket")
            and link.get("target") != case_obj.case_key
        )
        links.append(link)
    return {
        "associated_payload": payload,
        "associated_fetched": bool(payload.get("fetched_at")),
        "associated_links": links,
        "associated_member_links": [
            row for row in links if row.get("kind") == "cmecf_associated"
        ],
        "associated_related_links": [
            row for row in links if row.get("kind") == "cmecf_related"
        ],
        "associated_other_links": [
            row for row in links if row.get("kind") == "cmecf_other_court"
        ],
        "associated_case_key": case_obj.case_key if case_obj else "",
        "associated_court": case_obj.court_id if case_obj else "",
        "associated_docket": case_obj.docket if case_obj else "",
    }


def _parties_ui(case_obj, court, docket, django_session, *, inventory_key=None):
    info = load_parties_for_case(case_obj, court, docket, django_session)
    stale = info["parties_stale"] or (
        not info["parties"] and docket_meta_stale(court, docket, django_session)
    )
    export_href = ""
    if info["parties"]:
        if inventory_key:
            export_href = reverse("inventory_export_attorneys", args=[inventory_key])
        else:
            export_href = f"{reverse('case_export_attorneys')}?{urlencode({'court': court, 'docket': docket})}"
    return {
        "parties": info["parties"],
        "parties_stale": stale,
        "party_count": info["party_count"],
        "attorney_count": info["attorney_count"],
        "parties_export_href": export_href,
        "parties_court": court,
        "parties_docket": docket,
    }


def _case_files_ui(case_obj, files, source, court, docket, *, inventory_key=None):
    # Prefetch whenever any downloadable PACER (paid) docs exist — including CL
    # "Buy on PACER" rows that were promoted to source=cmecf.
    show_prefetch = any(
        f.get("available")
        and (f.get("source") or "") == "cmecf"
        and f.get("pacer_doc_id")
        for f in files
    )
    grouped = group_files_for_display(files)
    if inventory_key:
        form_action = reverse("inventory_download", args=[inventory_key])
        prefetch_url = reverse("inventory_prefetch_estimates", args=[inventory_key])
    else:
        form_action = reverse("case_download")
        prefetch_url = reverse("case_prefetch_estimates")
    return {
        "files": files,
        "files_grouped": grouped,
        "files_source": source,
        "files_court": court,
        "files_docket": docket,
        "files_form_action": form_action,
        "files_prefetch_url": prefetch_url if show_prefetch else "",
        "files_show_prefetch": show_prefetch,
        "files_total_est": sum_available_estimates(files),
        "files_panel_title": (
            "Cached files · uses cached PACER ids" if inventory_key else "Files · click row for full text"
        ),
        "download_records": list(case_obj.downloads.all()[:500]) if case_obj else [],
        "case_history": case_history_events(case_obj) if case_obj else [],
    }


def _parse_csv(text):
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    if not lines:
        return []
    header = [h.strip().lower() for h in lines[0].split(",")]
    has_header = "court_id" in header or "docket_str" in header
    out = []
    for ln in (lines[1:] if has_header else lines):
        cells = [c.strip().strip('"') for c in ln.split(",")]
        if has_header:
            row = dict(zip(header, cells))
            ci, ds = row.get("court_id"), row.get("docket_str")
        else:
            ci, ds = (cells + ["", ""])[0], (cells + ["", ""])[1]
        if ci and ds:
            out.append({"court_id": ci, "docket_str": ds})
    return out


def _csv_text_from_request(request):
    f = request.FILES.get("csv_file")
    if f:
        return f.read().decode("utf-8-sig", errors="replace")
    return request.POST.get("csv", "")


# ---------------------------------------------------------------- auth
def _auth_error_message(result):
    msg = result.get("error") or "Could not sign in to PACER."
    if msg.strip().lower() == "login failed":
        msg = (
            "PACER rejected the login — check username/password, "
            "or enter your one-time MFA passcode if enabled."
        )
    return msg


def auth_view(request):
    if request.method == "POST":
        login_id = request.POST.get("login_id", "").strip()
        password = request.POST.get("password", "").strip()
        otp = request.POST.get("otp", "").strip()
        cl_token = request.POST.get("courtlistener_token", "").strip()
        result = authenticate(
            login_id, password, otp, cl_token, django_session=request.session,
        )
        if not result.get("ok"):
            ctx = _chrome(request)
            ctx.update({
                "error": _auth_error_message(result),
                "form_login_id": login_id,
                "already_signed_in": _require_auth(request),
            })
            return render(request, "collector/auth.html", ctx)
        request.session["auth"] = {
            "login_id": result["login_id"],
            "pacer_token": result.get("pacer_token"),
        }
        if cl_token:
            request.session["courtlistener_token"] = cl_token
            request.session["skip_courtlistener"] = False
            return redirect("landing")
        request.session.pop("courtlistener_token", None)
        request.session["pending_cl_reminder"] = True
        return redirect("cl_reminder")
    if _require_auth(request):
        return redirect("landing")
    return render(request, "collector/auth.html", _chrome(request))


def cl_reminder_view(request):
    if not _require_auth(request):
        return redirect("auth")
    if request.method == "POST":
        action = request.POST.get("action", "")
        if action == "add_token":
            token = request.POST.get("courtlistener_token", "").strip()
            if token:
                request.session["courtlistener_token"] = token
                request.session["skip_courtlistener"] = False
            request.session.pop("pending_cl_reminder", None)
            return redirect("landing")
        if action == "skip":
            request.session["skip_courtlistener"] = True
            request.session.pop("courtlistener_token", None)
            request.session.pop("pending_cl_reminder", None)
            return redirect("landing")
    return render(request, "collector/auth_cl_reminder.html", _chrome(request))


def logout_view(request):
    request.session.flush()
    return redirect("auth")


def landing_view(request):
    if not _require_auth(request):
        return redirect("auth")
    return render(request, "collector/landing.html", _chrome(request))


# ---------------------------------------------------------------- locator
def _friendly_pcl_error(raw: str) -> str:
    """Translate raw PCL API errors into a readable message for the UI."""
    if "HTTP Status 400" in raw or "HTTP 400" in raw:
        return (
            "PACER rejected the search (HTTP 400). Check that any dates use "
            "YYYY-MM-DD format and that at least one of case title, nature of "
            "suit, or a date range is provided."
        )
    if "HTTP 401" in raw or "Unauthorized" in raw:
        return "PACER session expired. Sign out and sign back in, then retry."
    if "Minimum Case Search criteria" in raw or "HTTP 406" in raw:
        return (
            "Not enough search criteria. Provide at least a case title, nature "
            "of suit, or a date range."
        )
    return f"PCL search failed: {raw[:200]}"


def locator_view(request):
    if not _require_auth(request):
        return redirect("auth")
    ctx = _chrome(request, crumb="Case Locator")
    results = None
    error = None
    crit = {"title": "", "court": "", "nos": "850", "from": "", "to": ""}
    if request.method == "POST":
        crit = {
            "title": request.POST.get("title", ""),
            "court": request.POST.get("court", ""),
            "nos": request.POST.get("nos", ""),
            "from": request.POST.get("from", ""),
            "to": request.POST.get("to", ""),
        }
        try:
            out = pcl_search(crit, django_session=request.session)
            results = out["results"]
            cost = out["cost"]
            billing.record_receipt(
                None, f"PCL search · {len(results)} results", cost, "pcl_search",
                session=request.session,
            )
        except ValueError as exc:
            error = str(exc)
        except PclApiError as exc:
            error = _friendly_pcl_error(str(exc))
        ctx = _chrome(request, crumb="Case Locator")
    ctx.update({"crit": crit, "results": results, "error": error})
    return render(request, "collector/locator.html", ctx)


def locator_bulk_view(request):
    return redirect("cmecf")


# ---------------------------------------------------------------- bulk request (landing only; CSV entry is CM/ECF Import)
def bulk_upload_view(request):
    """No dedicated upload page — CSV import lives on CM/ECF."""
    return redirect("cmecf")


def bulk_landing_view(request):
    if not _require_auth(request):
        return redirect("auth")
    draft = get_draft(request.session)
    if not draft:
        return redirect(f"{reverse('cmecf')}?error=Import a CSV first.")

    errors = []
    saved = False
    if request.method == "POST":
        action = request.POST.get("action", "save")
        if action == "clear":
            clear_draft(request.session)
            return redirect("cmecf")
        draft, errors = update_draft_from_post(request.session, request.POST)
        if draft and not errors:
            saved = True
            draft = get_draft(request.session)

    policy = (draft or {}).get("policy") or {}
    api_mode = policy.get("api_mode", "cl_then_pacer")
    regex_text = ""
    if draft and draft.get("_regex_text") is not None:
        regex_text = draft.get("_regex_text") or ""
    elif policy.get("fetch_doc_regexes"):
        regex_text = "\n".join(policy.get("fetch_doc_regexes") or [])
    ctx = _chrome(request, crumb="CM/ECF · Request")
    ctx.update({
        "draft": draft,
        "policy": policy,
        "regex_text": regex_text,
        "counts": draft_counts(draft),
        "final_rows": final_run_list(draft),
        "doc_type_presets": DOC_TYPE_PRESETS,
        "limit_options": LIMIT_BY_MODE.get(api_mode, ("hard_stop",)),
        "limit_by_mode": {k: list(v) for k, v in LIMIT_BY_MODE.items()},
        "errors": errors,
        "saved": saved,
        "error_queue": (draft or {}).get("error_queue") or [],
    })
    return render(request, "collector/bulk_landing.html", ctx)


@require_POST
def bulk_start_view(request):
    if not _require_auth(request):
        return redirect("auth")
    draft = get_draft(request.session)
    if not draft:
        return redirect(f"{reverse('cmecf')}?error=Import a CSV first.")

    draft, errors = update_draft_from_post(request.session, request.POST)
    if errors:
        policy = (draft or {}).get("policy") or {}
        api_mode = policy.get("api_mode", "cl_then_pacer")
        regex_text = request.POST.get("fetch_doc_regex_text", "")
        ctx = _chrome(request, crumb="CM/ECF · Request")
        ctx.update({
            "draft": draft,
            "policy": policy,
            "regex_text": regex_text,
            "counts": draft_counts(draft),
            "final_rows": final_run_list(draft),
            "doc_type_presets": DOC_TYPE_PRESETS,
            "limit_options": LIMIT_BY_MODE.get(api_mode, ("hard_stop",)),
            "limit_by_mode": {k: list(v) for k, v in LIMIT_BY_MODE.items()},
            "errors": errors,
            "saved": False,
            "error_queue": (draft or {}).get("error_queue") or [],
        })
        return render(request, "collector/bulk_landing.html", ctx)

    draft = get_draft(request.session)
    try:
        job = start_batch_from_draft(request.session, draft)
    except ValueError as exc:
        return redirect(f"{reverse('bulk_landing')}?error={quote(str(exc))}")
    except Exception as exc:
        return redirect(f"{reverse('bulk_landing')}?error={quote(str(exc))}")

    # Sync error queue cleared on draft
    if draft is not None:
        draft["error_queue"] = []
        request.session["bulk_draft"] = draft
        request.session.modified = True

    return redirect(f"{reverse('inventory')}?batch={job.id}")


@require_GET
def bulk_job_status_view(request, job_id):
    if not _require_auth(request):
        return JsonResponse({"error": "auth"}, status=401)
    job = get_object_or_404(BatchJob, pk=job_id)
    return JsonResponse(job_status_payload(job))


def bulk_job_results_view(request, job_id):
    if not _require_auth(request):
        return redirect("auth")
    job = get_object_or_404(BatchJob, pk=job_id)
    rows = []
    for r in job.rows or []:
        row = dict(r)
        ck = row.get("case_key") or ""
        if not ck and row.get("court_id") and row.get("docket"):
            ck = case_key(row["court_id"], row["docket"])
            row["case_key"] = ck
        row["in_inventory"] = bool(
            ck and OpenedCase.objects.filter(case_key=ck).exists()
        )
        rows.append(row)
    ok_n = sum(1 for r in rows if r.get("status") == "done")
    err_n = sum(1 for r in rows if r.get("status") == "error")
    ctx = _chrome(request, crumb="Batch results")
    ctx.update({
        "job": job,
        "rows": rows,
        "ok_count": ok_n,
        "err_count": err_n,
        "error_queue": job.error_queue or [],
    })
    return render(request, "collector/bulk_results.html", ctx)


@require_GET
def bulk_job_active_view(request):
    if not _require_auth(request):
        return JsonResponse({"active": False})
    reap_orphaned_jobs()
    jid = request.session.get(SESSION_JOB_KEY)
    if not jid:
        return JsonResponse({"active": False})
    job = BatchJob.objects.filter(pk=jid).first()
    if not job:
        return JsonResponse({"active": False})
    return JsonResponse(job_status_payload(job))


@require_POST
def bulk_job_dismiss_view(request):
    if not _require_auth(request):
        return JsonResponse({"ok": False}, status=401)
    if SESSION_JOB_KEY in request.session:
        del request.session[SESSION_JOB_KEY]
        request.session.modified = True
    return JsonResponse({"ok": True})


def _background_task_row(job):
    payload = job_status_payload(job)
    labels = {
        "batch": "Bulk run",
        "single_case": "Case run",
        "estimate_prefetch": "Cost estimates",
        "associated_cases": "Associated Cases",
    }
    return {
        "job": job,
        "mode_label": labels.get(payload["job_mode"], payload["job_mode"]),
        "results_url": payload["results_url"],
        "pct": payload["pct"],
        "current": payload["current"],
        "log_tail": payload["log_tail"],
    }


def background_tasks_view(request):
    if not _require_auth(request):
        return redirect("auth")
    reaped = reap_orphaned_jobs()
    running = [
        _background_task_row(job)
        for job in BatchJob.objects.filter(status="running").order_by("created_at")
    ]
    queued = [
        _background_task_row(job)
        for job in BatchJob.objects.filter(status="queued").order_by("created_at")
    ]
    recent = [
        _background_task_row(job)
        for job in BatchJob.objects.filter(
            status__in=("done", "failed", "canceled")
        )[:20]
    ]
    ctx = _chrome(request, crumb="Tasks")
    ctx.update({
        "running_tasks": running,
        "queued_tasks": queued,
        "recent_tasks": recent,
        "has_active_tasks": bool(running or queued),
        "reaped_count": reaped,
        "wide": True,
    })
    return render(request, "collector/background_tasks.html", ctx)


@require_POST
def background_task_cancel_view(request, job_id):
    wants_json = "application/json" in request.headers.get("Accept", "")
    if not _require_auth(request):
        if wants_json:
            return JsonResponse({"ok": False}, status=401)
        return redirect("auth")
    job = get_object_or_404(BatchJob, pk=job_id)
    force = request.POST.get("force") == "1"
    job, changed = request_job_cancel(job.id, force=force)
    if wants_json:
        return JsonResponse({"ok": changed, **job_status_payload(job)})
    return redirect("background_tasks")


# ---------------------------------------------------------------- cmecf entry
def cmecf_lookup_view(request):
    if not _require_auth(request):
        return redirect("auth")
    ctx = _chrome(request, crumb="CM/ECF")
    ctx["error"] = request.GET.get("error", "")

    if request.method == "POST":
        action = request.POST.get("action", "run")
        if action == "import" or request.FILES.get("csv_file"):
            parsed = _parse_csv(_csv_text_from_request(request))
            if not parsed:
                ctx["error"] = "No valid rows in CSV (need court_id and docket_str)."
            else:
                fname = ""
                f = request.FILES.get("csv_file")
                if f:
                    fname = getattr(f, "name", "") or "upload.csv"
                create_draft_from_csv_rows(
                    request.session, parsed, source_name=fname or "cmecf.csv",
                )
                return redirect("bulk_landing")
        else:
            court = normalize_court(request.POST.get("court", ""))
            docket = canonical_docket(request.POST.get("docket", ""))
            if court and docket:
                return redirect(f"{reverse('case_run')}?court={court}&docket={docket}")
            ctx["error"] = "Enter court ID and docket number."
            ctx["court"] = court
            ctx["docket"] = docket
    return render(request, "collector/cmecf_lookup.html", ctx)


def cmecf_bulk_view(request):
    return redirect("cmecf")


# ---------------------------------------------------------------- document-finding run
def case_run_view(request):
    if not _require_auth(request):
        return redirect("auth")

    court = normalize_court(request.GET.get("court") or request.POST.get("court") or "")
    docket = canonical_docket(request.GET.get("docket") or request.POST.get("docket") or "")
    use_cache = request.GET.get("cached") == "1"
    confirm_rerun = request.GET.get("confirm_rerun") == "1"
    force_cmecf = request.GET.get("force_cmecf") == "1"

    if not court or not docket:
        return redirect("landing")

    existing = find_opened_case(court, docket)

    if use_cache:
        obj = existing or OpenedCase.objects.filter(case_key=case_key(court, docket)).first()
        if obj and obj.cached_run:
            ck = obj.case_key
            run = {**obj.cached_run, "case_key": ck, "from_cache": True}
            if run.get("case") and not run.get("found"):
                run["found"] = True
            run = _refresh_run_files(run, obj.court_id, obj.docket, request.session, obj)
            ctx = _chrome(request, crumb="Case run")
            ctx.update(_case_run_context(
                request, run, obj.court_id, obj.docket, from_cache=True, case_obj=obj,
            ))
            return render(request, "collector/case_run.html", ctx)

    if not use_cache and not confirm_rerun:
        on_disk = case_on_disk(court, docket, request.session)
        if existing or on_disk:
            ctx = _chrome(request, crumb="Case run")
            ctx.update({
                "court": court,
                "docket": docket,
                "existing_case": existing,
                "on_disk_only": on_disk and not existing,
                "inventory_key": existing.case_key if existing else case_key(court, docket),
            })
            return render(request, "collector/case_run_gate.html", ctx)

    try:
        job = start_single_case_job(
            request.session,
            court,
            docket,
            force_cmecf=force_cmecf,
        )
    except ValueError as exc:
        return redirect(f"{reverse('inventory')}?job_error={quote(str(exc))}")
    return redirect(f"{reverse('inventory')}?case_job={job.id}")


def case_rerun_view(request):
    if not _require_auth(request):
        return redirect("auth")
    court = request.POST.get("court", "").strip()
    docket = request.POST.get("docket", "").strip()
    if court and docket:
        q = urlencode({"court": court, "docket": docket, "confirm_rerun": "1"})
        return redirect(f"{reverse('case_run')}?{q}")
    return redirect("inventory")


@require_POST
def case_associated_start_view(request):
    if not _require_auth(request):
        return redirect("auth")
    case_key_value = request.POST.get("case_key", "").strip()
    obj = get_object_or_404(OpenedCase, case_key=case_key_value)
    if request.POST.get("confirm_billable") != "1":
        return redirect(
            f"{reverse('inventory_detail', args=[obj.case_key])}"
            "?job_error=Confirm+the+billable+Associated+Cases+request."
        )
    try:
        job = start_associated_cases_job(request.session, obj.case_key)
    except ValueError as exc:
        return redirect(
            f"{reverse('inventory_detail', args=[obj.case_key])}"
            f"?job_error={quote(str(exc))}#associated-cases"
        )
    return redirect(
        f"{reverse('inventory_detail', args=[obj.case_key])}"
        f"?associated_job={job.id}#associated-cases"
    )


@require_POST
def case_associated_enqueue_view(request):
    if not _require_auth(request):
        return redirect("auth")
    case_key_value = request.POST.get("case_key", "").strip()
    obj = get_object_or_404(OpenedCase, case_key=case_key_value)
    links = (obj.associated_json or {}).get("links") or []
    selected = set()
    for value in request.POST.getlist("selected"):
        try:
            selected.add(int(value))
        except (TypeError, ValueError):
            continue
    rows = []
    for index, link in enumerate(links):
        if index not in selected:
            continue
        if link.get("kind") not in ("cmecf_associated", "cmecf_related"):
            continue
        court_id = link.get("target_court_id") or ""
        docket = link.get("target_docket") or ""
        if (
            court_id != obj.court_id
            or not docket
            or link.get("target") == obj.case_key
        ):
            continue
        rows.append({"court_id": court_id, "docket_str": docket})
    if not rows:
        return redirect(
            f"{reverse('inventory_detail', args=[obj.case_key])}"
            "?job_error=Select+at+least+one+same-court+associated+case."
            "#associated-cases"
        )
    _, added = append_rows_to_bulk_draft(
        request.session,
        rows,
        source_name=f"Associated · {obj.court_id} {obj.docket}",
    )
    if not added:
        return redirect(
            f"{reverse('inventory_detail', args=[obj.case_key])}"
            "?job_error=Selected+cases+are+already+in+the+bulk+draft."
            "#associated-cases"
        )
    return redirect("bulk_landing")


def _execute_downloads(request, court, docket, picks, source, *, redirect_name, redirect_args=None):
    run_obj = find_opened_case(court, docket)
    ck = run_obj.case_key if run_obj else case_key(court, docket)
    cached = run_obj.cached_run if run_obj else None
    file_map = file_map_for_case(court, docket, cached, django_session=request.session)

    fetch = run_fetch_layer(
        court, docket, picks, file_map,
        default_source=source,
        django_session=request.session,
    )
    saved = list(fetch.saved)
    errors = list(fetch.errors)

    for result in fetch.results:
        if not result.get("ok"):
            continue
        meta = result.get("meta") or {}
        src = result.get("source") or source
        pick = result.get("pick_key") or ""
        kind = "courtlistener" if src == "courtlistener" else "document"
        label_no = meta.get("no") or pick
        charge = billing.record_receipt(
            ck, f"doc · {docket} #{label_no}", result.get("cost") or 0, kind,
            session=request.session,
        )
        if run_obj:
            record_download(
                run_obj,
                pick_key=pick,
                entry_no=str(meta.get("no") or ""),
                short_description=meta.get("short_description") or meta.get("text") or "",
                filename=result.get("filename") or "",
                filepath=result.get("path") or "",
                source=src,
                pages=int(result.get("pages") or 0),
                cost=float(result.get("cost") or 0),
                receipt=charge.get("receipt"),
            )

    if run_obj and saved:
        run_obj.docs_downloaded_count += len(saved)
        run_obj.save(update_fields=["docs_downloaded_count"])

    if redirect_name == "case_run":
        url = f"{reverse('case_run')}?court={court}&docket={docket}&cached=1"
    else:
        url = reverse("inventory_detail", args=redirect_args or [ck])
    if saved:
        url += ("&" if "?" in url else "?") + "saved=" + quote(saved[-1][:300])
    if errors:
        url += ("&" if "?" in url else "?") + "error=" + quote(errors[0][:200])
    return redirect(url)


def case_download_view(request):
    if not _require_auth(request):
        return redirect("auth")
    court = request.POST.get("court", "").strip()
    docket = request.POST.get("docket", "").strip()
    source = request.POST.get("source", "cmecf")
    if request.POST.get("action") == "download_all":
        run_obj = find_opened_case(court, docket)
        cached = run_obj.cached_run if run_obj else None
        file_map = file_map_for_case(court, docket, cached, django_session=request.session)
        picks = [pk for pk, meta in file_map.items() if meta.get("available")]
    else:
        picks = request.POST.getlist("entries")
    if not court or not docket or not picks:
        return redirect("landing")
    return _execute_downloads(
        request, court, docket, picks, source, redirect_name="case_run",
    )


def case_prefetch_estimates_view(request):
    if not _require_auth(request):
        return redirect("auth")
    court = request.POST.get("court", "").strip()
    docket = request.POST.get("docket", "").strip()
    obj = find_opened_case(court, docket)
    if not obj:
        q = urlencode({"court": court, "docket": docket, "cached": "1"})
        return redirect(f"{reverse('case_run')}?{q}")
    try:
        start_estimate_prefetch_job(request.session, obj.case_key)
    except ValueError as exc:
        return redirect(
            f"{reverse('inventory_detail', args=[obj.case_key])}?job_error={quote(str(exc))}"
        )
    return redirect(f"{reverse('inventory_detail', args=[obj.case_key])}?est_job=1")


def inventory_prefetch_estimates_view(request, case_key):
    if not _require_auth(request):
        return redirect("auth")
    obj = get_object_or_404(OpenedCase, case_key=case_key)
    try:
        start_estimate_prefetch_job(request.session, obj.case_key)
    except ValueError as exc:
        return redirect(
            f"{reverse('inventory_detail', args=[case_key])}?job_error={quote(str(exc))}"
        )
    return redirect(f"{reverse('inventory_detail', args=[case_key])}?est_job=1")


def _attorneys_csv_response(opened_case, court, docket, django_session):
    from django.http import HttpResponse

    from pacer_collector.parties_export import attorneys_csv_text

    info = load_parties_for_case(opened_case, court, docket, django_session)
    parties = info["parties"]
    if not parties:
        return None
    meta = info.get("parties_meta") or {}
    text = attorneys_csv_text(
        parties,
        court_id=meta.get("court_id") or court,
        docket_number=meta.get("docket_number") or docket,
        case_name=meta.get("case_name") or (opened_case.title if opened_case else ""),
    )
    slug = (meta.get("docket_number") or docket or "case").replace(":", "-").replace("/", "-")
    response = HttpResponse(text, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="attorneys_{slug}.csv"'
    return response


def case_export_attorneys_view(request):
    if not _require_auth(request):
        return redirect("auth")
    court = (request.GET.get("court") or request.POST.get("court") or "").strip()
    docket = (request.GET.get("docket") or request.POST.get("docket") or "").strip()
    obj = find_opened_case(court, docket)
    response = _attorneys_csv_response(obj, court, docket, request.session)
    if response is None:
        q = urlencode({"court": court, "docket": docket, "cached": "1", "error": "No parties cached"})
        return redirect(f"{reverse('case_run')}?{q}")
    return response


def inventory_export_attorneys_view(request, case_key):
    if not _require_auth(request):
        return redirect("auth")
    obj = get_object_or_404(OpenedCase, case_key=case_key)
    response = _attorneys_csv_response(obj, obj.court_id, obj.docket, request.session)
    if response is None:
        return redirect("inventory_detail", case_key=case_key)
    return response


def _download_text(filename: str, body: str, *, content_type: str):
    from django.http import HttpResponse

    resp = HttpResponse(body, content_type=content_type)
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp


def inventory_export_sql_view(request):
    """Export SQL store (OpenedCase inventory). Default CSV; ?format=json for full dump."""
    if not _require_auth(request):
        return redirect("auth")
    from collector.services.inventory_export import (
        build_sql_export_payload,
        filename,
        sql_cases_queryset,
        sql_cases_to_csv,
    )

    q = request.GET.get("q", "").strip()
    cases = list(sql_cases_queryset(q))
    fmt = (request.GET.get("format") or "csv").lower()
    if fmt == "json":
        payload = build_sql_export_payload(cases)
        return _download_text(
            filename("inventory_sql", "json"),
            json.dumps(payload, indent=2, default=str),
            content_type="application/json; charset=utf-8",
        )
    return _download_text(
        filename("inventory_sql", "csv"),
        sql_cases_to_csv(cases),
        content_type="text/csv; charset=utf-8",
    )


def inventory_export_graph_view(request):
    """Export graph store. Default JSON; ?format=csv for nodes+edges flat table."""
    if not _require_auth(request):
        return redirect("auth")
    from collector.services.inventory_export import (
        build_graph_export_payload,
        filename,
        graph_to_csv,
    )

    payload = build_graph_export_payload()
    fmt = (request.GET.get("format") or "json").lower()
    if fmt == "csv":
        return _download_text(
            filename("inventory_graph", "csv"),
            graph_to_csv(payload),
            content_type="text/csv; charset=utf-8",
        )
    return _download_text(
        filename("inventory_graph", "json"),
        json.dumps(payload, indent=2, default=str),
        content_type="application/json; charset=utf-8",
    )


def inventory_case_export_sql_view(request, case_key):
    if not _require_auth(request):
        return redirect("auth")
    from collector.services.inventory_export import build_case_sql_payload, filename

    obj = get_object_or_404(OpenedCase, case_key=case_key)
    payload = build_case_sql_payload(obj)
    slug = case_key.replace("|", "_").replace(":", "-")[:80]
    return _download_text(
        filename(f"case_sql_{slug}", "json"),
        json.dumps(payload, indent=2, default=str),
        content_type="application/json; charset=utf-8",
    )


def inventory_case_export_graph_view(request, case_key):
    if not _require_auth(request):
        return redirect("auth")
    from collector.services.inventory_export import build_case_graph_payload, filename

    get_object_or_404(OpenedCase, case_key=case_key)
    payload = build_case_graph_payload(case_key)
    slug = case_key.replace("|", "_").replace(":", "-")[:80]
    return _download_text(
        filename(f"case_graph_{slug}", "json"),
        json.dumps(payload, indent=2, default=str),
        content_type="application/json; charset=utf-8",
    )


# ---------------------------------------------------------------- inventory + receipts
def _case_sql_row(obj: OpenedCase) -> dict:
    """Shape OpenedCase like the mock inventory SQL row for dual-store templates."""
    return {
        "case_id": obj.case_key,
        "case_key": obj.case_key,
        "title": obj.title or obj.case_key,
        "court_id": obj.court_id,
        "court_label": (obj.court_id or "").upper(),
        "docket": obj.docket,
        "status": (obj.status or "unknown").lower(),
        "nature_of_suit": obj.nature_of_suit,
        "filed": obj.filed,
        "terminated": obj.terminated,
        "location": "",
        "first_opened": obj.first_opened.strftime("%Y-%m-%d %H:%M") if obj.first_opened else "",
        "last_opened": obj.last_opened.strftime("%Y-%m-%d %H:%M") if obj.last_opened else "",
        "docs_downloaded": obj.docs_downloaded_count,
        "associated_count": len((obj.associated_json or {}).get("links") or []),
        "last_source": obj.last_source,
        "docket_entries": [
            {
                "no": e.get("entry_number") or e.get("document_number") or "",
                "date": (e.get("date_filed") or "")[:10],
                "text": e.get("description") or "",
            }
            for e in (obj.entries_json or [])[:40]
        ],
    }


def inventory_view(request):
    if not _require_auth(request):
        return redirect("auth")
    from collector.graph import counts, ensure_graph_hydrated, full_graph, search_graph

    q = request.GET.get("q", "").strip()
    all_cases = list(OpenedCase.objects.all())
    # Graph is write-through on CM/ECF upsert; only rebuild if store is empty.
    ensure_graph_hydrated(all_cases)

    cases_qs = OpenedCase.objects.all()
    if q:
        cases_qs = cases_qs.filter(
            Q(title__icontains=q)
            | Q(docket__icontains=q)
            | Q(court_id__icontains=q)
            | Q(case_key__icontains=q)
            | Q(documents__short_description__icontains=q)
            | Q(documents__full_description__icontains=q)
        ).distinct()
    cases = [_case_sql_row(c) for c in cases_qs]
    gsearch = search_graph(q) if q else None
    linked_cases = []
    if gsearch and gsearch.get("related_case_ids"):
        sql_keys = {c["case_key"] for c in cases}
        by_key = {c.case_key: c for c in all_cases}
        for cid in gsearch["related_case_ids"]:
            if cid in sql_keys:
                continue
            obj = by_key.get(cid)
            if obj:
                linked_cases.append(_case_sql_row(obj))

    ctx = _chrome(request, crumb="Inventory")
    graph_payload = full_graph()
    statuses = sorted({
        (c.status or "").strip().lower()
        for c in all_cases if (c.status or "").strip()
    })
    nos_values = sorted({
        (c.nature_of_suit or "").strip()
        for c in all_cases if (c.nature_of_suit or "").strip()
    })
    ctx.update({
        "cases": cases,
        "query": q,
        "search_q": q,
        "search": {"sql": [{"case": c, "matched_fields": ["search"]} for c in cases], "linked_cases": linked_cases, "graph": gsearch} if q else None,
        "graph": graph_payload,
        "graph_filter_statuses": statuses,
        "graph_filter_nos": nos_values,
        "counts": counts(),
        "case_job_started": bool(request.GET.get("case_job")),
        "job_error": request.GET.get("job_error", ""),
        "wide": True,
    })
    return render(request, "collector/inventory.html", ctx)


def inventory_detail_view(request, case_key):
    if not _require_auth(request):
        return redirect("auth")
    from collector.graph import case_links_for_case, case_network

    obj = get_object_or_404(OpenedCase, case_key=case_key)

    run = {**(obj.cached_run or {}), "case_key": case_key}
    run = _refresh_run_files(run, obj.court_id, obj.docket, request.session, obj)
    files = enrich_files_with_estimates(
        documents_for_case(obj) or run.get("files") or [], obj,
    )
    storage = case_storage_info(obj.court_id, obj.docket, request.session)
    case_row = _case_sql_row(obj)
    if not case_row["docket_entries"] and files:
        case_row["docket_entries"] = [
            {
                "no": f.get("no") or "",
                "date": (f.get("date") or "")[:10],
                "text": f.get("short_description") or f.get("text") or "",
            }
            for f in files[:40]
        ]

    ctx = _chrome(request, crumb="Inventory")
    ctx.update({
        "case_obj": obj,
        "case": case_row,
        "network": case_network(obj.case_key),
        "network_case_links": case_links_for_case(obj.case_key),
        "source": run.get("source", "cmecf"),
        "storage": storage,
        "download_error": request.GET.get("error", ""),
        "download_saved": request.GET.get("saved", ""),
        "job_error": request.GET.get("job_error", ""),
        "est_job_started": bool(request.GET.get("est_job")),
        "associated_job_started": bool(request.GET.get("associated_job")),
        "wide": True,
    })
    ctx.update(_case_files_ui(
        obj, files, run.get("source", "cmecf"), obj.court_id, obj.docket,
        inventory_key=case_key,
    ))
    ctx.update(_parties_ui(obj, obj.court_id, obj.docket, request.session, inventory_key=case_key))
    ctx.update(_associated_cases_ui(obj))
    ctx["entries_rows"] = obj.entries_json or run.get("entries_rows") or []
    ctx["entries_source"] = obj.entries_source or run.get("source") or ""
    return render(request, "collector/inventory_detail.html", ctx)


def inventory_download_view(request, case_key):
    if not _require_auth(request):
        return redirect("auth")
    obj = get_object_or_404(OpenedCase, case_key=case_key)
    source = request.POST.get("source") or (obj.cached_run or {}).get("source", "cmecf")
    if request.POST.get("action") == "download_all":
        file_map = file_map_for_case(
            obj.court_id, obj.docket, obj.cached_run, django_session=request.session,
        )
        picks = [pk for pk, meta in file_map.items() if meta.get("available")]
    else:
        picks = request.POST.getlist("entries")
    if not picks:
        return redirect("inventory_detail", case_key=case_key)
    return _execute_downloads(
        request, obj.court_id, obj.docket, picks, source,
        redirect_name="inventory_detail", redirect_args=[case_key],
    )


def usage_view(request):
    if not _require_auth(request):
        return redirect("auth")
    receipts = Receipt.objects.all()
    grouped = defaultdict(lambda: {"items": [], "subtotal": Decimal("0")})
    for r in receipts:
        key = r.case_key or "(PCL / other)"
        grouped[key]["items"].append(r)
        grouped[key]["subtotal"] += r.amount
    grand = receipts.aggregate(t=Sum("amount"))["t"] or Decimal("0")
    ctx = _chrome(request, crumb="Usage")
    ctx.update({"grouped": dict(grouped), "grand_total": grand})
    return render(request, "collector/usage.html", ctx)


def settings_view(request):
    if not _require_auth(request):
        return redirect("auth")
    saved = False
    if request.method == "POST":
        save_settings(request.session, {
            "bypass_courtlistener": request.POST.get("bypass_courtlistener") == "on",
            "pacer_lock": request.POST.get("pacer_lock", "none"),
            "cl_tier": request.POST.get("cl_tier", "free"),
            "cases_root": request.POST.get("cases_root", ""),
            "enrich_attachments": request.POST.get("enrich_attachments") == "on",
        })
        saved = True
    ctx = _chrome(request, crumb="Settings")
    ctx.update({
        "saved": saved,
        "cl_tiers": CL_TIERS,
        "pacer_lock_options": PACER_LOCK_OPTIONS,
        "pacer_status": pacer_lock_status(request.session),
        "cases_root_resolved": str(cases_root(request.session)),
        "cases_root_default": str(cases_root(None)),
    })
    return render(request, "collector/settings.html", ctx)


def receipts_view(request):
    return redirect("usage")
