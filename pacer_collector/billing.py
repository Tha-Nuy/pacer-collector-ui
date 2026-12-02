"""Session-level PACER cost tracking."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass
class CostTracker:
    """Accumulate PACER charges across a run."""

    running_total_usd: float = 0.0
    running_pages: int = 0
    cases: list[dict[str, Any]] = field(default_factory=list)
    waiver_limit_usd: float = 30.0

    def add_report_receipt(
        self,
        receipt: dict[str, Any],
        *,
        source: str,
        court_id: str,
        docket_str: str,
    ) -> None:
        """Record a report-level receipt (case query, history, etc.)."""
        self._add_receipt(
            receipt,
            kind="report",
            source=source,
            court_id=court_id,
            docket_str=docket_str,
        )

    def add_document_receipt(
        self,
        receipt: dict[str, Any],
        *,
        court_id: str,
        docket_str: str,
        document_number: str | None = None,
    ) -> None:
        """Record a per-document download receipt."""
        entry = self._add_receipt(
            receipt,
            kind="document",
            source="document_download",
            court_id=court_id,
            docket_str=docket_str,
        )
        if document_number is not None:
            entry["document_number"] = document_number

    def _add_receipt(
        self,
        receipt: dict[str, Any],
        *,
        kind: str,
        source: str,
        court_id: str,
        docket_str: str,
    ) -> dict[str, Any]:
        cost = float(receipt.get("cost_usd") or 0.0)
        pages = int(receipt.get("billable_pages") or 0)
        self.running_total_usd = round(self.running_total_usd + cost, 2)
        self.running_pages += pages

        entry = {
            "kind": kind,
            "source": source,
            "court_id": court_id,
            "docket_str": docket_str,
            "cost_usd": cost,
            "billable_pages": pages,
            "description": receipt.get("description"),
            "estimated": receipt.get("estimated", False),
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }
        self.cases.append(entry)
        return entry

    def warn_if_near_waiver(self) -> str | None:
        if self.running_total_usd >= self.waiver_limit_usd * 0.9:
            return (
                f"Session total ${self.running_total_usd:.2f} is approaching "
                f"the ${self.waiver_limit_usd:.2f} quarterly waiver."
            )
        return None

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "running_total_usd": self.running_total_usd,
            "running_pages": self.running_pages,
            "entries": self.cases,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def summary_line(self, court_id: str, docket_str: str, case_cost: float) -> str:
        return (
            f"Case {court_id}/{docket_str}: ${case_cost:.2f} | "
            f"session total: ${self.running_total_usd:.2f} ({self.running_pages} pages)"
        )
