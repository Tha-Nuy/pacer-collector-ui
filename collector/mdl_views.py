"""MDL portal pages. Member cases stay out of collector inventory."""
from __future__ import annotations

import csv
import json

from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from collector.models import MdlMatter, OpenedCase
from collector.services.mdl.discovery import load_member_snapshot
from collector.services.mdl.documents import SelectionError
from collector.services.mdl.identity import matter_key
from collector.services.mdl.jobs import parse_member_ids, start_discovery_job, start_download_job
from collector.views import _chrome, _require_auth

DRAFT_KEY = "mdl_download_draft"
DOC_PRESETS = (
    "COMPLAINT",
    "AMENDED COMPLAINT",
    "MOTION",
    "ORDER",
    "ANSWER",
)


def _guard(request):
    if not _require_auth(request):
        return redirect("auth")
    return None


def _page(request, crumb):
    ctx = _chrome(request, crumb)
    ctx["mdl_nav"] = True
    return ctx


def portal_view(request):
    blocked = _guard(request)
    if blocked:
        return blocked
    matters = list(MdlMatter.objects.all())
    ctx = _page(request, "MDL Portal")
    ctx["matters"] = matters[:3]
    ctx["matter_count"] = len(matters)
    return render(request, "collector/mdl/portal.html", ctx)


def inventory_view(request):
    blocked = _guard(request)
    if blocked:
        return blocked
    ctx = _page(request, "MDL Inventory")
    ctx["matters"] = MdlMatter.objects.all()
    return render(request, "collector/mdl/inventory.html", ctx)


@require_POST
def create_view(request):
    blocked = _guard(request)
    if blocked:
        return blocked
    name = (request.POST.get("name") or "").strip()
    court = (request.POST.get("court_id") or "").strip().lower()
    docket = (request.POST.get("lead_docket") or "").strip()
    number = (request.POST.get("mdl_number") or "").strip()
    if not name or not court or not docket:
        return redirect("mdl_portal")
    key = matter_key(number, court, docket)
    matter, _created = MdlMatter.objects.get_or_create(
        key=key,
        defaults={
            "name": name[:300],
            "court_id": court[:20],
            "lead_docket": docket[:60],
            "mdl_number": number[:40],
        },
    )
    return redirect("mdl_matter", key=matter.key)


def matter_view(request):
    return redirect("mdl_portal")


def matter_detail_view(request, key):
    blocked = _guard(request)
    if blocked:
        return blocked
    matter = get_object_or_404(MdlMatter, key=key)
    members = list(matter.members.filter(active=True))
    ctx = _page(request, matter.name)
    ctx.update({
        "matter": matter,
        "members": members,
        "members_json": [
            {
                "id": member.id,
                "court_id": member.court_id,
                "docket": member.docket,
                "title": member.title,
                "filed": member.filed,
                "closed": member.closed,
                "has_docs": member.has_docs,
                "lawyers": member.lawyers or [],
            }
            for member in members
        ],
        "collector_has_any": OpenedCase.objects.exists(),
        "error": request.GET.get("error") or "",
    })
    return render(request, "collector/mdl/matter.html", ctx)


@require_POST
def discover_view(request, key):
    blocked = _guard(request)
    if blocked:
        return blocked
    matter = get_object_or_404(MdlMatter, key=key)
    upload = request.FILES.get("snapshot")
    if upload:
        try:
            payload = json.loads(upload.read().decode("utf-8"))
            load_member_snapshot(matter, payload)
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
            return redirect(f"/mdl/{matter.key}/?error={exc}")
        return redirect("mdl_matter", key=matter.key)
    allow_paid = request.POST.get("allow_paid") == "1"
    try:
        start_discovery_job(request.session, matter, allow_paid=allow_paid)
    except ValueError as exc:
        return redirect(f"/mdl/{matter.key}/?error={exc}")
    return redirect("mdl_matter", key=matter.key)


def export_view(request, key):
    blocked = _guard(request)
    if blocked:
        return blocked
    matter = get_object_or_404(MdlMatter, key=key)
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="{matter.key}-members.csv"'
    writer = csv.writer(response)
    writer.writerow(["court_id", "docket", "title", "filed", "closed", "has_docs", "sources"])
    for member in matter.members.filter(active=True):
        writer.writerow([
            member.court_id,
            member.docket,
            member.title,
            member.filed,
            member.closed,
            "yes" if member.has_docs else "no",
            "|".join(member.sources or []),
        ])
    return response


def download_view(request, key):
    blocked = _guard(request)
    if blocked:
        return blocked
    matter = get_object_or_404(MdlMatter, key=key)
    raw_ids = parse_member_ids(request.GET.get("cases") or "")
    try:
        members = list(matter.members.filter(id__in=raw_ids, active=True))
        if raw_ids and len(members) != len(set(raw_ids)):
            raise SelectionError("A selected case is not a member of this MDL.")
    except (SelectionError, ValueError) as exc:
        return redirect(f"/mdl/{matter.key}/?error={exc}")
    draft = request.session.get(DRAFT_KEY) or {}
    if draft.get("matter_key") != matter.key:
        draft = {}
    ctx = _page(request, "Document request")
    ctx.update({
        "matter": matter,
        "members": members,
        "case_ids": ",".join(str(member.id) for member in members),
        "presets": DOC_PRESETS,
        "draft": draft,
    })
    return render(request, "collector/mdl/download.html", ctx)


@require_POST
def download_save_view(request, key):
    blocked = _guard(request)
    if blocked:
        return blocked
    matter = get_object_or_404(MdlMatter, key=key)
    request.session[DRAFT_KEY] = {
        "matter_key": matter.key,
        "cases": request.POST.get("cases") or "",
        "api_mode": request.POST.get("api_mode") or "cl_then_pacer",
        "doc_types": request.POST.getlist("doc_types"),
        "regexes": request.POST.get("regexes") or "",
        "allow_paid": request.POST.get("allow_paid") == "1",
        "force": request.POST.get("force") == "1",
    }
    request.session.modified = True
    return redirect(f"/mdl/{matter.key}/download/?cases={request.POST.get('cases') or ''}")


@require_POST
def download_clear_view(request, key):
    blocked = _guard(request)
    if blocked:
        return blocked
    request.session.pop(DRAFT_KEY, None)
    request.session.modified = True
    matter = get_object_or_404(MdlMatter, key=key)
    return redirect(f"/mdl/{matter.key}/download/?cases={request.POST.get('cases') or ''}")


@require_POST
def download_start_view(request, key):
    blocked = _guard(request)
    if blocked:
        return blocked
    matter = get_object_or_404(MdlMatter, key=key)
    try:
        ids = parse_member_ids(request.POST.get("cases") or "")
        start_download_job(
            request.session,
            matter,
            ids,
            {
                "allow_paid": request.POST.get("allow_paid") == "1",
                "force": request.POST.get("force") == "1",
                "doc_types": request.POST.getlist("doc_types") or ["COMPLAINT", "AMENDED COMPLAINT"],
                "regexes": [line.strip() for line in (request.POST.get("regexes") or "").splitlines() if line.strip()],
                "skip_cl": request.POST.get("api_mode") == "pacer_only",
                "api_mode": request.POST.get("api_mode") or "cl_then_pacer",
            },
        )
    except (SelectionError, ValueError) as exc:
        return redirect(f"/mdl/{matter.key}/?error={exc}")
    return redirect("mdl_matter", key=matter.key)


def graph_json_view(request, key):
    blocked = _guard(request)
    if blocked:
        return JsonResponse({"error": "Sign in required."}, status=401)
    matter = get_object_or_404(MdlMatter, key=key)
    return JsonResponse({
        "matter": matter.key,
        "cases": [
            {
                "id": member.id,
                "docket": member.docket,
                "title": member.title,
                "lawyers": member.lawyers or [],
            }
            for member in matter.members.filter(active=True)
        ],
    })
