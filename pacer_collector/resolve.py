"""Resolve court_id + docket_str to internal pacer_case_id."""

from __future__ import annotations

import re
from dataclasses import dataclass

from juriscraper.lib.exceptions import ParsingException
from juriscraper.pacer.hidden_api import PossibleCaseNumberApi
from juriscraper.pacer.http import PacerSession

from collector.services.case_identity import canonical_docket


@dataclass(frozen=True)
class ResolvedCase:
    court_id: str
    docket_str: str
    pacer_case_id: str
    docket_number: str
    title: str


def normalize_docket_for_query(docket_str: str) -> str:
    """Backward-compatible alias for :func:`canonical_docket`."""
    return canonical_docket(docket_str)


def _docket_hints(docket_str: str) -> tuple[str | None, str | None]:
    """Pull office number and docket letters (cv/cr/...) out of a docket string.

    The office number (the part before the colon, e.g. ``4`` in ``4:14-cv-00092``)
    and the case-type letters (``cv``) let juriscraper pick the right match when
    the endpoint returns several, instead of raising "Multiple results returned".
    """
    office: str | None = None
    rest = (docket_str or "").strip()
    if ":" in rest:
        head, rest = rest.split(":", 1)
        office = head.strip() or None
    match = re.search(r"[A-Za-z]{2}", rest)
    letters = match.group(0).lower() if match else None
    return office, letters


def resolve_case(
    court_id: str,
    docket_str: str,
    session: PacerSession,
    *,
    case_name: str | None = None,
    office_number: str | None = None,
    docket_number_letters: str | None = None,
) -> ResolvedCase:
    """Look up pacer_case_id from a docket number."""
    query_docket = normalize_docket_for_query(docket_str)
    api = PossibleCaseNumberApi(court_id.lower(), session)
    api.query(query_docket)

    hint_office, hint_letters = _docket_hints(query_docket)
    office_number = office_number or hint_office
    docket_number_letters = docket_number_letters or hint_letters

    try:
        row = api.data(
            case_name=case_name,
            office_number=office_number,
            docket_number_letters=docket_number_letters,
        )
    except ParsingException as exc:
        raise ValueError(
            f"Could not resolve case {court_id}/{docket_str}: {exc}"
        ) from exc

    if not row:
        raise ValueError(f"No case found for {court_id}/{docket_str}")

    return ResolvedCase(
        court_id=court_id.lower(),
        docket_str=docket_str,
        pacer_case_id=str(row["pacer_case_id"]),
        docket_number=str(row["docket_number"]),
        title=str(row.get("title", "")),
    )
