"""Parse PACER Transaction Receipt footers from CM/ECF HTML responses."""

from __future__ import annotations

import math
import re
from typing import Any


def _parse_cost(value: str | None) -> float | None:
    if not value:
        return None
    cleaned = value.strip().replace("$", "").replace(",", "")
    try:
        return float(cleaned)
    except ValueError:
        return None


def _parse_int(value: str | None) -> int | None:
    if not value:
        return None
    try:
        return int(value.strip())
    except ValueError:
        return None


def parse_transaction_receipt(html: str, *, court_id: str = "mad") -> dict[str, Any]:
    """Extract billable pages, cost, description, and timestamp from receipt HTML.

    Reuses Juriscraper's DownloadConfirmationPage XPath logic when possible.
    Returns an empty dict when no receipt block is present.
    """
    from juriscraper.pacer.download_confirmation_page import DownloadConfirmationPage

    page = DownloadConfirmationPage(court_id, pacer_session=None)
    page._parse_text(html)

    if page.is_valid is False or not page._is_a_receipt_page():
        return estimate_receipt(html)

    try:
        raw = page.data
    except Exception:
        return estimate_receipt(html)

    if not raw:
        return estimate_receipt(html)

    receipt: dict[str, Any] = {
        "billable_pages": _parse_int(raw.get("billable_pages")),
        "cost_usd": _parse_cost(raw.get("cost")),
        "description": raw.get("document_description"),
        "transaction_at": raw.get("transaction_date"),
        "estimated": False,
    }
    if raw.get("docket_number"):
        receipt["docket_number"] = raw["docket_number"]
    return receipt


def estimate_receipt(html: str, *, max_cost_usd: float = 3.0) -> dict[str, Any]:
    """Estimate PACER cost from HTML byte size when footer is missing."""
    if "Transaction Receipt" not in html:
        return {}

    encoded_len = len(html.encode("utf-8", errors="replace"))
    pages = max(1, math.ceil(encoded_len / 4320))
    cost = min(round(pages * 0.10, 2), max_cost_usd)
    description = None
    match = re.search(r"Description:\s*</th>\s*<td[^>]*>\s*<font[^>]*>([^<]+)", html, re.I)
    if match:
        description = match.group(1).strip()

    return {
        "billable_pages": pages,
        "cost_usd": cost,
        "description": description,
        "transaction_at": None,
        "estimated": True,
    }
