"""One-case PACER fetch pipeline."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from juriscraper.pacer.case_query import CaseQuery
from juriscraper.pacer.docket_report import DocketReport
from juriscraper.pacer.http import PacerSession

from pacer_collector.auth import create_session
from pacer_collector.billing import CostTracker
from pacer_collector.config import PacerConfig, load_config
from pacer_collector.docket_attachments import enrich_docket_attachments
from pacer_collector.docket_normalize import normalize_docket_meta
from pacer_collector.documents import download_documents
from pacer_collector.exceptions import CaseFetchCanceled
from pacer_collector.parties_export import export_attorneys_csv
from pacer_collector.paths import case_output_dir
from pacer_collector.receipt import parse_transaction_receipt
from pacer_collector.resolve import resolve_case

logger = logging.getLogger(__name__)


def _json_default(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    raise TypeError(f"Object of type {type(value)!r} is not JSON serializable")


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(payload, indent=2, default=_json_default),
        encoding="utf-8",
    )


@dataclass
class CaseResult:
    court_id: str
    docket_str: str
    output_dir: Path
    case_summary_path: Path
    docket_meta_path: Path
    manifest_path: Path | None
    skipped: bool
    case_cost_usd: float


def fetch_case(
    court_id: str,
    docket_str: str,
    *,
    output_root: Path,
    session: PacerSession | None = None,
    config: PacerConfig | None = None,
    billing: CostTracker | None = None,
    download_documents_flag: bool = False,
    complaint_only: bool = False,
    force: bool = False,
    case_name: str | None = None,
    passthrough: dict[str, str] | None = None,
    enrich_attachments: bool = False,
    should_cancel=None,
) -> CaseResult:
    """Fetch case summary and docket report; optionally download PDFs.

    ``should_cancel`` is polled between network stages and raises
    ``CaseFetchCanceled`` before any docket metadata is written, so a canceled
    fetch never leaves partial output that later looks like a complete cache.
    """

    def _check_cancel() -> None:
        if should_cancel is not None and should_cancel():
            raise CaseFetchCanceled("Case fetch canceled")

    court_id = court_id.lower()
    case_dir = case_output_dir(output_root, court_id, docket_str)
    summary_path = case_dir / "case_summary.json"
    meta_path = case_dir / "docket_meta.json"
    parties_path = case_dir / "parties.json"
    files_path = case_dir / "docket_files.json"

    if not force and meta_path.exists() and summary_path.exists():
        logger.info("Skipping existing case output at %s", case_dir)
        return CaseResult(
            court_id=court_id,
            docket_str=docket_str,
            output_dir=case_dir,
            case_summary_path=summary_path,
            docket_meta_path=meta_path,
            manifest_path=case_dir / "manifest.json" if (case_dir / "manifest.json").exists() else None,
            skipped=True,
            case_cost_usd=0.0,
        )

    owns_session = session is None
    if session is None:
        config = config or load_config()
        session = create_session(config)

    billing = billing or CostTracker()
    case_dir.mkdir(parents=True, exist_ok=True)
    case_cost = 0.0

    try:
        _check_cancel()
        resolved = resolve_case(
            court_id,
            docket_str,
            session,
            case_name=case_name or (passthrough or {}).get("case_name"),
        )

        _check_cancel()
        query = CaseQuery(court_id, session)
        query.query(pacer_case_id=resolved.pacer_case_id)
        summary_data = dict(query.data or {})
        summary_receipt = {}
        if query.response is not None:
            summary_receipt = parse_transaction_receipt(
                query.response.text, court_id=court_id
            )
        if summary_receipt:
            billing.add_report_receipt(
                summary_receipt,
                source="case_query",
                court_id=court_id,
                docket_str=docket_str,
            )
            case_cost += float(summary_receipt.get("cost_usd") or 0.0)

        summary_payload = {
            **summary_data,
            "input": {
                "court_id": court_id,
                "docket_str": docket_str,
                "pacer_case_id": resolved.pacer_case_id,
                "resolved_title": resolved.title,
            },
            "passthrough": passthrough or {},
            "pacer_receipt": summary_receipt or None,
        }
        _write_json(summary_path, summary_payload)

        _check_cancel()
        report = DocketReport(court_id, session)
        report.query(
            pacer_case_id=resolved.pacer_case_id,
            show_parties_and_counsel=True,
            show_multiple_docs=True,
            output_format="html",
            order_by="date",
        )
        report_data_raw = dict(report.data or {})
        entries = list(report_data_raw.get("docket_entries") or [])
        if enrich_attachments:
            entries = enrich_docket_attachments(
                court_id, entries, session, billing=billing,
                should_cancel=should_cancel,
            )
            report_data_raw["docket_entries"] = entries
        _check_cancel()
        report_data = normalize_docket_meta(report_data_raw)

        report_receipt = {}
        if report.response is not None:
            report_receipt = parse_transaction_receipt(
                report.response.text, court_id=court_id
            )
        if report_receipt:
            billing.add_report_receipt(
                report_receipt,
                source="docket_report",
                court_id=court_id,
                docket_str=docket_str,
            )
            case_cost += float(report_receipt.get("cost_usd") or 0.0)

        meta_payload = {
            **report_data,
            "input": summary_payload["input"],
            "passthrough": passthrough or {},
            "pacer_receipt": report_receipt or None,
            "fetch_options": {
                "enrich_attachments": enrich_attachments,
                "show_parties_and_counsel": True,
                "show_multiple_docs": True,
            },
        }
        _write_json(meta_path, meta_payload)

        file_rows = report_data.get("docket_files") or []
        _write_json(files_path, {"files": file_rows, "input": summary_payload["input"]})

        parties = report_data.get("parties") or []
        _write_json(
            parties_path,
            {
                "court_id": court_id,
                "docket_number": report_data.get("docket_number"),
                "case_name": report_data.get("case_name"),
                "parties": parties,
                "input": summary_payload["input"],
            },
        )
        if parties:
            export_attorneys_csv(parties_path)

        manifest_path: Path | None = None
        if download_documents_flag:
            doc_result = download_documents(
                report=report,
                court_id=court_id,
                pacer_case_id=resolved.pacer_case_id,
                docket_str=docket_str,
                case_dir=case_dir,
                billing=billing,
                complaint_only=complaint_only,
            )
            manifest_path = doc_result.manifest_path
            case_cost += doc_result.total_cost_usd

        logger.info(
            billing.summary_line(court_id, docket_str, round(case_cost, 2))
        )
        warning = billing.warn_if_near_waiver()
        if warning:
            logger.warning(warning)

        return CaseResult(
            court_id=court_id,
            docket_str=docket_str,
            output_dir=case_dir,
            case_summary_path=summary_path,
            docket_meta_path=meta_path,
            manifest_path=manifest_path,
            skipped=False,
            case_cost_usd=round(case_cost, 2),
        )
    finally:
        if owns_session:
            session.close()
