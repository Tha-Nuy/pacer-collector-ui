"""Upsert member cases on canonical docket. One row per docket inside an MDL."""
from __future__ import annotations

from typing import Any

from collector.services.mdl.identity import canonical_docket, normalize_court

_JPML_COURTS = {"jpmld", "jpml"}


def _prefer_court(current: str, incoming: str) -> str:
    if incoming and incoming not in _JPML_COURTS:
        if not current or current in _JPML_COURTS:
            return incoming
    return current or incoming


def merge_member_rows(*groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_docket: dict[str, dict[str, Any]] = {}
    for group in groups:
        for raw in group:
            docket = canonical_docket(raw.get("docket") or "")
            if not docket:
                continue
            court = normalize_court(raw.get("court_id") or "")
            incoming_sources = []
            if raw.get("source"):
                incoming_sources.append(raw["source"])
            incoming_sources.extend(s for s in (raw.get("sources") or []) if s)
            key = docket.lower()
            if key not in by_docket:
                by_docket[key] = {
                    "court_id": court,
                    "courts": [court] if court else [],
                    "docket": docket,
                    "case_link": raw.get("case_link") or "",
                    "title": raw.get("title") or "",
                    "pacer_case_id": raw.get("pacer_case_id") or "",
                    "filed": raw.get("filed") or "",
                    "closed": raw.get("closed") or "",
                    "nature_of_suit": raw.get("nature_of_suit") or "",
                    "lawyers": list(raw.get("lawyers") or []),
                    "sources": list(dict.fromkeys(incoming_sources)),
                }
                continue
            row = by_docket[key]
            if court and court not in row["courts"]:
                row["courts"].append(court)
            row["court_id"] = _prefer_court(row.get("court_id") or "", court)
            for source in incoming_sources:
                if source not in row["sources"]:
                    row["sources"].append(source)
            if raw.get("title") and not row.get("title"):
                row["title"] = raw["title"]
            if raw.get("pacer_case_id") and not row.get("pacer_case_id"):
                row["pacer_case_id"] = raw["pacer_case_id"]
            if raw.get("lawyers") and not row.get("lawyers"):
                row["lawyers"] = list(raw["lawyers"])
            incoming_link = raw.get("case_link") or ""
            if incoming_link and (not row.get("case_link") or "pcl" in incoming_sources):
                row["case_link"] = incoming_link
    return sorted(by_docket.values(), key=lambda r: (r["court_id"], r["docket"]))
