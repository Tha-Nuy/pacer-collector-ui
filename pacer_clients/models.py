"""Data models for PACER Auth and PCL responses."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class AuthToken:
    token: str
    login_id: str
    raw: dict[str, Any]


@dataclass(frozen=True)
class PclReceipt:
    transaction_date: str | None
    billable_pages: int | None
    cost_usd: float | None
    description: str | None
    search: str | None
    login_id: str | None
    raw: dict[str, Any]

    @classmethod
    def from_api(cls, data: dict[str, Any] | None) -> PclReceipt | None:
        if not data:
            return None
        fee = data.get("searchFee")
        cost = float(fee) if fee is not None else None
        pages = data.get("billablePages")
        return cls(
            transaction_date=data.get("transactionDate"),
            billable_pages=int(pages) if pages is not None else None,
            cost_usd=cost,
            description=data.get("description"),
            search=data.get("search"),
            login_id=data.get("loginId"),
            raw=data,
        )


@dataclass(frozen=True)
class PclCaseHit:
    court_id: str | None
    docket_str: str | None
    title: str | None
    nature_of_suit: str | None
    case_type: str | None
    jurisdiction_type: str | None
    date_filed: str | None
    date_closed: str | None
    case_status: str | None
    party_last_name: str | None
    party_first_name: str | None
    party_role: str | None
    pcl_court_id: str | None
    pcl_case_id: int | None
    case_link: str | None
    raw: dict[str, Any]


@dataclass
class PclSearchResult:
    hits: list[PclCaseHit] = field(default_factory=list)
    receipt: PclReceipt | None = None
    page_info: dict[str, Any] = field(default_factory=dict)
    page: int = 0

    @property
    def has_more(self) -> bool:
        return not self.page_info.get("last", True)

    @property
    def total_elements(self) -> int | None:
        value = self.page_info.get("totalElements")
        return int(value) if value is not None else None
