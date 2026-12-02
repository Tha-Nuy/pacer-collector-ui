"""Swappable graph inventory accessors (thin Case Node = case_id + label only)."""
from __future__ import annotations

from typing import Protocol


class GraphStore(Protocol):
    def upsert_case_node(self, case_id: str, label: str = "") -> None: ...
    def upsert_lawyer(
        self,
        lawyer_id: str,
        *,
        name: str,
        contact: str = "",
        location: str = "",
        affiliation: str = "",
    ) -> None: ...
    def upsert_firm(
        self,
        firm_id: str,
        *,
        name: str,
        contact: str = "",
        location: str = "",
        affiliation: str = "",
    ) -> None: ...
    def link_case_role(self, lawyer_id: str, case_id: str, role: str = "") -> None: ...
    def link_employment(
        self, lawyer_id: str, firm_id: str, *, kind: str = "", years: str = "",
    ) -> None: ...
    def replace_cmecf_case_links(
        self,
        queried_case_key: str,
        links: list[dict],
        source_url: str,
        fetched_at: str,
    ) -> None: ...
    def case_links_for_case(self, case_id: str) -> list[dict]: ...
    def case_network(self, case_id: str) -> list[dict]: ...
    def full_graph(self) -> dict: ...
    def search_graph(self, query: str) -> dict: ...
    def counts(self) -> dict: ...
