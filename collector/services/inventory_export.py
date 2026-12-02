"""Export helpers for SQL inventory and graph store."""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime

from collector.models import OpenedCase


def _ts():
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def sql_cases_queryset(query: str = ""):
    from django.db.models import Q

    qs = OpenedCase.objects.all().order_by("-last_opened")
    q = (query or "").strip()
    if q:
        qs = qs.filter(
            Q(title__icontains=q)
            | Q(docket__icontains=q)
            | Q(court_id__icontains=q)
            | Q(case_key__icontains=q)
            | Q(documents__short_description__icontains=q)
            | Q(documents__full_description__icontains=q)
        ).distinct()
    return qs


def build_sql_export_payload(cases) -> dict:
    rows = []
    for obj in cases:
        docs = list(obj.documents.all()[:2000])
        rows.append({
            "case_id": obj.case_key,
            "title": obj.title,
            "court_id": obj.court_id,
            "docket": obj.docket,
            "status": obj.status,
            "nature_of_suit": obj.nature_of_suit,
            "filed": obj.filed,
            "terminated": obj.terminated,
            "first_opened": obj.first_opened.isoformat() if obj.first_opened else "",
            "last_opened": obj.last_opened.isoformat() if obj.last_opened else "",
            "docs_downloaded": obj.docs_downloaded_count,
            "last_source": obj.last_source,
            "entries_source": obj.entries_source,
            "entries_count": len(obj.entries_json or []),
            "parties_count": len(obj.parties_json or []),
            "associated_count": len((obj.associated_json or {}).get("links") or []),
            "associated": obj.associated_json or {},
            "entries": obj.entries_json or [],
            "parties": obj.parties_json or [],
            "documents": [
                {
                    "pick_key": d.pick_key,
                    "entry_no": d.entry_no,
                    "attachment_no": d.attachment_no,
                    "date": d.date,
                    "short_description": d.short_description,
                    "source": d.source,
                    "available": d.available,
                    "pacer_doc_id": d.pacer_doc_id,
                    "pages": d.docket_pages or d.estimated_pages or 0,
                }
                for d in docs
            ],
        })
    return {
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "store": "sql",
        "case_count": len(rows),
        "cases": rows,
    }


def sql_cases_to_csv(cases) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "case_id", "title", "court_id", "docket", "status", "nature_of_suit",
        "filed", "terminated", "first_opened", "last_opened",
        "docs_downloaded", "last_source", "entries_source",
        "entries_count", "parties_count", "associated_count", "documents_count",
    ])
    for obj in cases:
        writer.writerow([
            obj.case_key,
            obj.title,
            obj.court_id,
            obj.docket,
            obj.status,
            obj.nature_of_suit,
            obj.filed,
            obj.terminated,
            obj.first_opened.strftime("%Y-%m-%d %H:%M") if obj.first_opened else "",
            obj.last_opened.strftime("%Y-%m-%d %H:%M") if obj.last_opened else "",
            obj.docs_downloaded_count,
            obj.last_source,
            obj.entries_source,
            len(obj.entries_json or []),
            len(obj.parties_json or []),
            len((obj.associated_json or {}).get("links") or []),
            obj.documents.count(),
        ])
    return buf.getvalue()


def build_graph_export_payload() -> dict:
    from collector.graph import counts, full_graph

    g = full_graph()
    return {
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "store": "graph",
        "counts": counts(),
        "nodes": g.get("nodes") or [],
        "edges": g.get("edges") or [],
    }


def graph_to_csv(payload: dict | None = None) -> str:
    data = payload or build_graph_export_payload()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["section", "id", "label_or_source", "type_or_target", "edge_label", "edge_sub"])
    for n in data.get("nodes") or []:
        writer.writerow(["node", n.get("id", ""), n.get("label", ""), n.get("type", ""), "", ""])
    for e in data.get("edges") or []:
        writer.writerow([
            "edge", "", e.get("source", ""), e.get("target", ""),
            e.get("label", ""), e.get("sub", ""),
        ])
    return buf.getvalue()


def build_case_sql_payload(obj: OpenedCase) -> dict:
    return build_sql_export_payload([obj])


def build_case_graph_payload(case_id: str) -> dict:
    from collector.graph import case_links_for_case, case_network, full_graph

    network = case_network(case_id)
    case_links = case_links_for_case(case_id)
    g = full_graph()
    related_ids = {case_id}
    for p in network:
        lw = p.get("lawyer") or {}
        if lw.get("id"):
            related_ids.add(lw["id"])
        firm = p.get("firm") or {}
        if firm.get("id"):
            related_ids.add(firm["id"])
    for link in case_links:
        related_ids.add(link.get("source"))
        related_ids.add(link.get("target"))
    nodes = [n for n in (g.get("nodes") or []) if n.get("id") in related_ids]
    edges = [
        e for e in (g.get("edges") or [])
        if e.get("source") in related_ids and e.get("target") in related_ids
    ]
    return {
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "store": "graph",
        "case_id": case_id,
        "network": network,
        "case_links": case_links,
        "nodes": nodes,
        "edges": edges,
    }


def filename(prefix: str, ext: str) -> str:
    return f"{prefix}_{_ts()}.{ext}"
