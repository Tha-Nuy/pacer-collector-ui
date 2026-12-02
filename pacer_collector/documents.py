"""Optional PACER PDF downloads (disabled by default)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from juriscraper.pacer.download_confirmation_page import DownloadConfirmationPage
from juriscraper.pacer.docket_report import DocketReport
from juriscraper.pacer.utils import is_pdf

from pacer_collector.billing import CostTracker
from pacer_collector.classify import filter_complaint_entries
from pacer_collector.receipt import parse_transaction_receipt


@dataclass
class DocumentDownloadResult:
    manifest_path: Path
    entries: list[dict[str, Any]]
    total_cost_usd: float


def _doc_filename(document_number: str | None, index: int) -> str:
    if document_number and str(document_number).isdigit():
        return f"doc_{int(document_number):03d}.pdf"
    return f"doc_{index:03d}.pdf"


def _normalize_doc_receipt(raw: dict[str, Any]) -> dict[str, Any]:
    cost_str = raw.get("cost")
    cost_usd = None
    if cost_str:
        cost_usd = float(str(cost_str).replace("$", "").strip())
    pages = raw.get("billable_pages")
    billable_pages = int(pages) if pages is not None else None
    return {
        "billable_pages": billable_pages,
        "cost_usd": cost_usd,
        "description": raw.get("document_description"),
        "transaction_at": raw.get("transaction_date"),
        "estimated": False,
    }


def download_documents(
    *,
    report: DocketReport,
    court_id: str,
    pacer_case_id: str,
    docket_str: str,
    case_dir: Path,
    billing: CostTracker,
    complaint_only: bool = False,
    track_doc_receipts: bool = True,
) -> DocumentDownloadResult:
    """Download PDFs for docket entries that expose a pacer_doc_id."""
    entries = list(report.docket_entries or [])
    if complaint_only:
        entries = filter_complaint_entries(entries)

    downloadable = [e for e in entries if e.get("pacer_doc_id")]
    manifest_entries: list[dict[str, Any]] = []
    total_cost = 0.0

    for index, entry in enumerate(downloadable, start=1):
        doc_number = entry.get("document_number")
        pacer_doc_id = entry.get("pacer_doc_id")
        saved_name = _doc_filename(doc_number, index)
        saved_path = case_dir / saved_name

        record: dict[str, Any] = {
            "document_number": doc_number,
            "pacer_doc_id": pacer_doc_id,
            "pacer_seq_no": entry.get("pacer_seq_no"),
            "short_description": entry.get("short_description"),
            "saved_path": saved_name,
            "status": "pending",
        }

        doc_receipt: dict[str, Any] = {}
        if track_doc_receipts and pacer_doc_id is not None:
            confirm = DownloadConfirmationPage(court_id, report.session)
            confirm.query(str(pacer_doc_id))
            if confirm.data:
                doc_receipt = _normalize_doc_receipt(confirm.data)
            elif confirm.response is not None:
                doc_receipt = parse_transaction_receipt(
                    confirm.response.text, court_id=court_id
                )

        response, error = report.download_pdf(
            pacer_case_id=pacer_case_id,
            pacer_doc_id=pacer_doc_id,
            de_seq_num=entry.get("pacer_seq_no"),
        )

        if error:
            record["status"] = "error"
            record["error"] = error
        elif response is None or not is_pdf(response):
            record["status"] = "unavailable"
            record["error"] = "Response was not a PDF"
        else:
            saved_path.write_bytes(response.content)
            record["status"] = "ok"
            record["bytes"] = len(response.content)

        if doc_receipt:
            record["pacer_receipt"] = doc_receipt
            cost = float(doc_receipt.get("cost_usd") or 0.0)
            total_cost += cost
            billing.add_document_receipt(
                doc_receipt,
                court_id=court_id,
                docket_str=docket_str,
                document_number=str(doc_number) if doc_number else None,
            )

        manifest_entries.append(record)

    manifest_path = case_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "court_id": court_id,
                "docket_str": docket_str,
                "pacer_case_id": pacer_case_id,
                "downloads": manifest_entries,
                "total_cost_usd": round(total_cost, 2),
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    return DocumentDownloadResult(
        manifest_path=manifest_path,
        entries=manifest_entries,
        total_cost_usd=round(total_cost, 2),
    )
