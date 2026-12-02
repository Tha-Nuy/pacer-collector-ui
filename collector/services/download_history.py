"""Download history, cost estimates, and case timeline helpers."""
from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from collector.models import CaseDocument, DownloadRecord, OpenedCase, Receipt
from collector.services import billing
from collector.services.case_identity import file_pick_key


def record_download(
    case: OpenedCase,
    *,
    pick_key: str,
    entry_no: str,
    short_description: str,
    filename: str,
    filepath: str,
    source: str,
    pages: int,
    cost: float,
    receipt=None,
) -> DownloadRecord:
    doc = CaseDocument.objects.filter(case=case, pick_key=pick_key).first()
    if doc:
        doc.downloaded_path = filepath
        doc.estimated_pages = pages
        doc.estimated_cost = Decimal(str(cost))
        doc.cost_estimated_at = timezone.now()
        doc.save(update_fields=[
            "downloaded_path", "estimated_pages", "estimated_cost", "cost_estimated_at",
        ])
    return DownloadRecord.objects.create(
        case=case,
        pick_key=pick_key,
        entry_no=entry_no,
        short_description=short_description,
        filename=filename,
        filepath=filepath,
        source=source,
        pages=pages,
        cost=Decimal(str(cost)),
        receipt=receipt,
    )


def _latest_download_by_pick(case: OpenedCase) -> dict[str, DownloadRecord]:
    out: dict[str, DownloadRecord] = {}
    for row in case.downloads.order_by("-timestamp"):
        if row.pick_key and row.pick_key not in out:
            out[row.pick_key] = row
    return out


def enrich_files_with_estimates(files: list[dict], case: OpenedCase | None) -> list[dict]:
    if not files:
        return files
    doc_by_pick: dict[str, CaseDocument] = {}
    dl_by_pick: dict[str, DownloadRecord] = {}
    if case is not None:
        doc_by_pick = {d.pick_key: d for d in case.documents.all()}
        dl_by_pick = _latest_download_by_pick(case)

    enriched = []
    for row in files:
        f = dict(row)
        pk = file_pick_key(f)
        f.setdefault("pick_key", pk)
        est_exact = False
        est_pages = 0
        est_cost = Decimal("0")

        if not f.get("available"):
            f.update(est_pages=0, est_cost=Decimal("0"), est_exact=True, est_placeholder=False)
            enriched.append(f)
            continue

        dl = dl_by_pick.get(pk)
        if dl:
            est_pages = dl.pages
            est_cost = dl.cost
            est_exact = True
        else:
            doc = doc_by_pick.get(pk)
            if doc and doc.estimated_cost is not None and doc.cost_estimated_at is not None:
                est_pages = doc.estimated_pages or 0
                est_cost = doc.estimated_cost
                est_exact = True
            elif doc and doc.estimated_cost is not None:
                est_pages = doc.estimated_pages or 0
                est_cost = doc.estimated_cost
                est_exact = False
            elif f.get("source") == "courtlistener":
                est_pages = int(f.get("pages") or 0)
                est_cost = Decimal("0")
                est_exact = True
            elif doc and doc.docket_pages:
                est_pages = int(doc.docket_pages)
                est_cost = Decimal(str(billing.doc_cost(est_pages)))
                est_exact = False
            elif int(f.get("pages") or 0) > 0:
                est_pages = int(f["pages"])
                est_cost = Decimal(str(billing.doc_cost(est_pages)))
                est_exact = False
            elif doc and int(doc.estimated_pages or 0) > 0:
                est_pages = int(doc.estimated_pages)
                est_cost = Decimal(str(billing.doc_cost(est_pages)))
                est_exact = False
            else:
                est_pages = 1
                est_cost = Decimal(str(billing.doc_cost(1)))
                est_exact = False

        f.update(
            est_pages=est_pages,
            est_cost=est_cost,
            est_exact=est_exact,
            est_placeholder=not est_exact and f.get("source") != "courtlistener",
        )
        enriched.append(f)
    return enriched


def sum_available_estimates(files: list[dict]) -> Decimal:
    total = Decimal("0")
    for f in files:
        if f.get("available"):
            total += Decimal(str(f.get("est_cost") or 0))
    return total


def case_history_events(case: OpenedCase) -> list[dict]:
    events: list[dict] = []
    events.append({
        "timestamp": case.first_opened,
        "kind": "opened",
        "label": "Case first opened in inventory",
        "amount": Decimal("0"),
        "detail": case.case_key,
    })
    if case.last_opened != case.first_opened:
        events.append({
            "timestamp": case.last_opened,
            "kind": "opened",
            "label": "Case last opened / refreshed",
            "amount": Decimal("0"),
            "detail": case.last_source or "",
        })
    for r in Receipt.objects.filter(case_key=case.case_key):
        events.append({
            "timestamp": r.timestamp,
            "kind": r.kind,
            "label": r.label,
            "amount": r.amount,
            "detail": "",
        })
    for d in case.downloads.all():
        events.append({
            "timestamp": d.timestamp,
            "kind": "download",
            "label": f"Downloaded #{d.entry_no or '—'} · {d.short_description or d.filename}",
            "amount": d.cost,
            "detail": d.filename,
        })
    events.sort(key=lambda e: e["timestamp"], reverse=True)
    return events


def prefetch_pacer_cost_estimates(case: OpenedCase, django_session) -> int:
    """Query PACER confirm page for docs missing exact estimates. Returns count updated."""
    from collector.services.live_impl import query_pacer_doc_cost

    updated = 0
    for doc in case.documents.filter(available=True, source="cmecf").exclude(pacer_doc_id=""):
        info = query_pacer_doc_cost(case.court_id, doc.pacer_doc_id, django_session=django_session)
        if not info:
            continue
        doc.estimated_pages = info["pages"]
        doc.estimated_cost = Decimal(str(info["cost"]))
        doc.cost_estimated_at = timezone.now()
        doc.save(update_fields=["estimated_pages", "estimated_cost", "cost_estimated_at"])
        updated += 1
    return updated
