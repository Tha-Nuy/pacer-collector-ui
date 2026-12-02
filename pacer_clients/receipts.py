"""Parse PCL receipt blocks from API JSON responses."""

from __future__ import annotations

from typing import Any

from pacer_clients.models import PclReceipt


def parse_pcl_receipt(payload: dict[str, Any]) -> PclReceipt | None:
    return PclReceipt.from_api(payload.get("receipt"))
