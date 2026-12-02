"""Fetch per-document attachment pages when the docket report omits attachment links."""

from __future__ import annotations

import logging
from typing import Any

from juriscraper.pacer.attachment_page import AttachmentPage
from juriscraper.pacer.http import PacerSession

from pacer_collector.billing import CostTracker
from pacer_collector.receipt import parse_transaction_receipt

logger = logging.getLogger(__name__)


def _needs_attachment_enrichment(entry: dict[str, Any]) -> bool:
    if entry.get("attachments"):
        return False
    if not entry.get("pacer_doc_id"):
        return False
    text = f"{entry.get('description') or ''} {entry.get('short_description') or ''}"
    return "(Attachments:" in text or "(Attachment:" in text


def enrich_docket_attachments(
    court_id: str,
    entries: list[dict[str, Any]],
    session: PacerSession,
    *,
    billing: CostTracker | None = None,
    should_cancel=None,
) -> list[dict[str, Any]]:
    """Query AttachmentPage for entries that list attachments but lack parsed links.

    This issues one PACER request per enriched entry, so ``should_cancel`` is
    polled between entries to keep cancellation responsive on long dockets.
    """
    out: list[dict[str, Any]] = []
    for index, entry in enumerate(entries):
        if should_cancel is not None and should_cancel():
            out.extend(dict(e) for e in entries[index:])
            return out
        row = dict(entry)
        if not _needs_attachment_enrichment(row):
            out.append(row)
            continue

        pacer_doc_id = str(row["pacer_doc_id"])
        try:
            page = AttachmentPage(court_id, session)
            page.query(pacer_doc_id)
            data = page.data or {}
            attachments = data.get("attachments") or []
            if attachments:
                row["attachments"] = attachments
            if data.get("page_count") is not None:
                row["page_count"] = data.get("page_count")
            if data.get("file_size_str"):
                row["file_size_str"] = data.get("file_size_str")

            if billing and page.response is not None:
                receipt = parse_transaction_receipt(page.response.text, court_id=court_id)
                if receipt:
                    billing.add_report_receipt(
                        receipt,
                        source="attachment_page",
                        court_id=court_id,
                        docket_str=str(row.get("document_number") or ""),
                    )
        except Exception as exc:
            logger.warning("AttachmentPage failed for doc %s: %s", pacer_doc_id, exc)

        out.append(row)
    return out
