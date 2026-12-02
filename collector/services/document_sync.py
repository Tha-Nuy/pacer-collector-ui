"""Sync file rows and parties from runs into OpenedCase records."""
from __future__ import annotations

from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from collector.models import CaseDocument, OpenedCase
from collector.services import billing
from collector.services.case_identity import file_pick_key


def _apply_docket_pages(doc: CaseDocument, pages: int) -> None:
    """Persist page count from docket fetch; do not overwrite PACER-confirmed estimates."""
    doc.docket_pages = pages
    fields = ["docket_pages"]
    if doc.cost_estimated_at is None:
        doc.estimated_pages = pages
        doc.estimated_cost = Decimal(str(billing.doc_cost(pages)))
        fields.extend(["estimated_pages", "estimated_cost"])
    doc.save(update_fields=fields)


def sync_case_documents(opened_case: OpenedCase, files: list[dict]) -> None:
    if not files:
        return
    seen: set[str] = set()
    # One transaction for the whole sync — fewer lock round-trips vs 400+ writes.
    with transaction.atomic():
        for row in files:
            pick = file_pick_key(row)
            seen.add(pick)
            att = row.get("attachment_number")
            pages = int(row.get("pages") or 0)
            defaults = {
                "entry_no": str(row.get("no") or ""),
                "attachment_no": str(att) if att not in (None, "") else "",
                "date": str(row.get("date") or ""),
                "short_description": row.get("short_description") or "",
                "full_description": row.get("text") or "",
                "doc_type": row.get("doc_type") or "",
                "source": row.get("source") or "",
                "available": bool(row.get("available")),
                "pacer_doc_id": str(row.get("pacer_doc_id") or ""),
                "pacer_seq_no": str(row.get("pacer_seq_no") or ""),
                "cl_rd_id": row.get("cl_rd_id"),
            }
            doc, _created = CaseDocument.objects.update_or_create(
                case=opened_case,
                pick_key=pick,
                defaults=defaults,
            )
            if pages > 0:
                _apply_docket_pages(doc, pages)
        CaseDocument.objects.filter(case=opened_case).exclude(pick_key__in=seen).delete()


def ensure_case_documents_synced(
    opened_case: OpenedCase | None,
    court_id: str,
    docket: str,
    django_session=None,
) -> list[dict]:
    """Load docket_files from disk once, sync to DB, return file rows from DB."""
    from collector.services.entries_normalize import promote_buy_on_pacer_files
    from collector.services.live_impl import load_files_from_disk

    if opened_case is not None:
        disk_files = load_files_from_disk(court_id, docket, django_session)
        if disk_files:
            disk_files, _ = promote_buy_on_pacer_files(disk_files)
            sync_case_documents(opened_case, disk_files)
        db_files = documents_for_case(opened_case)
        if db_files:
            fixed, changed = promote_buy_on_pacer_files(db_files)
            if changed:
                sync_case_documents(opened_case, fixed)
                return documents_for_case(opened_case)
            return db_files
    disk = load_files_from_disk(court_id, docket, django_session) or []
    fixed, _ = promote_buy_on_pacer_files(disk)
    return fixed


def documents_for_case(opened_case: OpenedCase) -> list[dict]:
    rows = opened_case.documents.order_by("entry_no", "attachment_no", "pick_key")
    if not rows.exists():
        return []
    out = []
    for doc in rows:
        pages = doc.docket_pages if doc.docket_pages is not None else (doc.estimated_pages or 0)
        out.append({
            "no": doc.entry_no,
            "pick_key": doc.pick_key,
            "date": doc.date,
            "doc_type": doc.doc_type,
            "short_description": doc.short_description,
            "text": doc.full_description,
            "available": doc.available,
            "source": doc.source,
            "pacer_doc_id": doc.pacer_doc_id or None,
            "pacer_seq_no": doc.pacer_seq_no or None,
            "cl_rd_id": doc.cl_rd_id,
            "attachment_number": doc.attachment_no or None,
            "pages": int(pages or 0),
            "docket_pages": doc.docket_pages,
        })
    return out


def sync_case_parties(opened_case: OpenedCase, parties: list[dict]) -> None:
    opened_case.parties_json = parties or []
    opened_case.parties_fetched_at = timezone.now()
    opened_case.save(update_fields=["parties_json", "parties_fetched_at"])
    try:
        from collector.graph import sync_parties_to_graph

        sync_parties_to_graph(
            opened_case.case_key,
            opened_case.title or opened_case.case_key,
            parties or [],
            status=opened_case.status or "",
            nature_of_suit=opened_case.nature_of_suit or "",
            court_id=opened_case.court_id or "",
            docket=opened_case.docket or "",
            last_source=opened_case.last_source or "",
        )
    except Exception:
        pass


def sync_case_entries(
    opened_case: OpenedCase,
    entries_rows: list[dict],
    *,
    source: str = "",
) -> None:
    opened_case.entries_json = entries_rows or []
    opened_case.entries_fetched_at = timezone.now()
    if source:
        opened_case.entries_source = source
        opened_case.save(
            update_fields=["entries_json", "entries_fetched_at", "entries_source"]
        )
    else:
        opened_case.save(update_fields=["entries_json", "entries_fetched_at"])
