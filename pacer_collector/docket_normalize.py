"""Normalize DocketReport payloads for compatibility with History-based consumers."""

from __future__ import annotations

from copy import deepcopy
from typing import Any


def normalize_docket_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """Ensure short_description exists (DocketReport often only has description)."""
    row = dict(entry)
    desc = (row.get("description") or "").strip()
    short = (row.get("short_description") or "").strip()
    if not short and desc:
        row["short_description"] = desc.split("\n", 1)[0].strip()[:200]
    if not row.get("description") and short:
        row["description"] = short
    attachments = row.get("attachments")
    if isinstance(attachments, list):
        row["attachments"] = [dict(a) for a in attachments]
    return row


def _file_row(
    *,
    document_number,
    attachment_number,
    pacer_doc_id,
    pacer_seq_no,
    description,
    short_description,
    date_filed,
    page_count=None,
) -> dict[str, Any]:
    desc = (description or "").strip()
    short = (short_description or "").strip() or desc.split("\n", 1)[0].strip()[:200]
    att = attachment_number
    if att is not None and att != "":
        att_val: int | str | None = int(att) if str(att).isdigit() else att
    else:
        att_val = None
    return {
        "document_number": document_number,
        "attachment_number": att_val,
        "pacer_doc_id": pacer_doc_id,
        "pacer_seq_no": pacer_seq_no,
        "description": desc,
        "short_description": short,
        "date_filed": date_filed,
        "page_count": page_count,
        "available": bool(pacer_doc_id),
    }


def flatten_docket_files(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Expand docket entries into one row per downloadable doc (main + attachments)."""
    files: list[dict[str, Any]] = []
    seen: set[tuple] = set()

    def add(row: dict[str, Any]) -> None:
        key = (
            row.get("document_number"),
            row.get("attachment_number"),
            row.get("pacer_doc_id"),
            row.get("pacer_seq_no"),
        )
        if key in seen:
            return
        seen.add(key)
        files.append(row)

    for raw in entries:
        entry = normalize_docket_entry(raw)
        doc_no = entry.get("document_number")
        date_filed = entry.get("date_filed")
        attachments = entry.get("attachments") or []

        if entry.get("pacer_doc_id"):
            add(
                _file_row(
                    document_number=doc_no,
                    attachment_number=0 if attachments else None,
                    pacer_doc_id=entry.get("pacer_doc_id"),
                    pacer_seq_no=entry.get("pacer_seq_no"),
                    description=entry.get("description"),
                    short_description=entry.get("short_description"),
                    date_filed=date_filed,
                    page_count=entry.get("page_count"),
                )
            )

        for att in attachments:
            if not att.get("pacer_doc_id"):
                continue
            add(
                _file_row(
                    document_number=doc_no,
                    attachment_number=att.get("attachment_number"),
                    pacer_doc_id=att.get("pacer_doc_id"),
                    pacer_seq_no=att.get("pacer_seq_no"),
                    description=att.get("description"),
                    short_description=att.get("description"),
                    date_filed=date_filed,
                    page_count=att.get("page_count"),
                )
            )

    return files


def normalize_docket_meta(data: dict[str, Any]) -> dict[str, Any]:
    """Normalize full report.data before writing docket_meta.json."""
    out = deepcopy(data)
    entries = out.get("docket_entries")
    if isinstance(entries, list):
        normalized = [normalize_docket_entry(e) for e in entries]
        out["docket_entries"] = normalized
        out["docket_files"] = flatten_docket_files(normalized)
    else:
        out["docket_files"] = []
    parties = out.get("parties")
    if parties is None:
        out["parties"] = []
    out["report_source"] = "docket_report"
    return out
