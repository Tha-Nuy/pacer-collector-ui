"""Fetch, parse, cache, and project CM/ECF Associated Cases."""
from __future__ import annotations

import json
import os
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from django.db import transaction
from django.utils import timezone as dj_tz
from juriscraper.pacer.hidden_api import PossibleCaseNumberApi
from lxml import html as lxml_html

from collector.models import CaseLink, OpenedCase
from collector.services import billing
from collector.services.case_identity import (
    canonical_docket,
    case_key,
    find_opened_case,
    normalize_court,
)
from collector.services.live_impl import _case_dir, _find_case_dir, _load_pacer_case_id
from collector.services.pacer_runtime import cases_root, juriscraper_session
from collector.services.settings_store import pacer_lock_status
from pacer_collector.receipt import parse_transaction_receipt

_ASC_URL = "https://ecf.{court}.uscourts.gov/cgi-bin/qryAscCases.pl?{case_id}"
_DOCKET_RE = re.compile(
    r"\b\d{1,2}:\d{2,4}-[a-z]{2,4}-\d{1,7}(?:-[A-Za-z0-9]+)?\b",
    re.I,
)
_DOCKET_PARTS_RE = re.compile(
    r"^(\d{1,2}):(\d{2,4})-([a-z]{2,4})-0*(\d+)(?:-[A-Za-z0-9]+)?$",
    re.I,
)
_DKTRPT_ID_RE = re.compile(r"DktRpt\.pl\?(\d+)", re.I)
_DATE_RE = re.compile(r"^\d{1,2}/\d{1,2}/\d{2,4}$")
_CMECF_KINDS = {"cmecf_associated", "cmecf_related", "cmecf_other_court"}


class AssociatedCasesPageError(ValueError):
    """The response is not a valid CM/ECF Associated Cases page."""


def _clean(text: str) -> str:
    text = (text or "").replace("\xa0", " ")
    return re.sub(r"\s+", " ", re.sub(r"&nbsp;?", "", text, flags=re.I)).strip()


def _text(node) -> str:
    return _clean(node.text_content() if node is not None else "")


def _base_docket(raw: str) -> str:
    """Canonical local docket without a trailing judge suffix."""
    value = _clean(raw)
    match = _DOCKET_PARTS_RE.match(value)
    if not match:
        return canonical_docket(value)
    office, year, kind, number = match.groups()
    if len(year) == 4:
        year = year[-2:]
    return f"{office}:{year}-{kind.lower()}-{number.zfill(5)}"


def _split_docket_title(text: str) -> tuple[str, str]:
    cleaned = _clean(text)
    match = _DOCKET_RE.search(cleaned)
    if not match:
        return "", cleaned
    return match.group(0), cleaned[match.end() :].strip(" -|:")


def _pacer_id(cell) -> str:
    for link in cell.xpath(".//a[@href]"):
        match = _DKTRPT_ID_RE.search(link.get("href") or "")
        if match:
            return match.group(1)
    return ""


def _date(text: str) -> str:
    value = _clean(text)
    return value if _DATE_RE.match(value) else ""


def _external_court_id(label: str) -> str:
    match = re.search(r"(\d+)(?:st|nd|rd|th)\s+Circuit", label or "", re.I)
    if match:
        return f"ca{int(match.group(1))}"
    return "external"


def _table_headers(table) -> list[str]:
    cells = table.xpath(".//th")
    if not cells:
        cells = table.xpath(".//tr[position()<=2]/*")
    return [_text(cell).lower() for cell in cells]


def _parse_lead_member(table, court_id: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    lead_docket = ""
    lead_pacer_id = ""
    for tr in table.xpath(".//tr[position()>1]"):
        cells = tr.xpath("./td")
        if len(cells) < 2:
            continue
        lead_text = _text(cells[0])
        if lead_text:
            parsed_lead, _ = _split_docket_title(lead_text)
            if parsed_lead:
                lead_docket = _base_docket(parsed_lead)
                lead_pacer_id = _pacer_id(cells[0])
        member_raw, title = _split_docket_title(_text(cells[1]))
        if not lead_docket or not member_raw:
            continue
        member_docket = _base_docket(member_raw)
        rows.append(
            {
                "source": case_key(court_id, lead_docket),
                "target": case_key(court_id, member_docket),
                "kind": "cmecf_associated",
                "relation": "member",
                "directed": True,
                "lead_docket": lead_docket,
                "lead_pacer_case_id": lead_pacer_id,
                "target_docket": member_docket,
                "target_court_id": court_id,
                "pacer_case_id": _pacer_id(cells[1]),
                "title": title,
                "start_date": _date(_text(cells[2])) if len(cells) > 2 else "",
                "end_date": _date(_text(cells[3])) if len(cells) > 3 else "",
            }
        )
    return rows


def _parse_related(table, court_id: str, queried_key: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for tr in table.xpath(".//tr[position()>1]"):
        cells = tr.xpath("./td")
        if not cells:
            continue
        docket_raw, title = _split_docket_title(_text(cells[0]))
        if not docket_raw:
            continue
        docket = _base_docket(docket_raw)
        related_key = case_key(court_id, docket)
        source, target = sorted((queried_key, related_key))
        rows.append(
            {
                "source": source,
                "target": target,
                "kind": "cmecf_related",
                "relation": "related",
                "directed": False,
                "target_docket": docket,
                "target_court_id": court_id,
                "pacer_case_id": _pacer_id(cells[0]),
                "title": title,
                "start_date": _date(_text(cells[1])) if len(cells) > 1 else "",
                "end_date": _date(_text(cells[2])) if len(cells) > 2 else "",
            }
        )
    return rows


def _parse_other_court(table, queried_key: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for tr in table.xpath(".//tr[position()>1]"):
        cells = tr.xpath("./td")
        if len(cells) < 2:
            continue
        court_label = _text(cells[0])
        docket = _text(cells[1])
        if (
            not court_label
            or not docket
            or court_label.lower() in {"court", "court name", "other court information"}
            or docket.lower() in {"case", "case number", "docket"}
        ):
            continue
        court_id = _external_court_id(court_label)
        target = case_key(court_id, docket)
        rows.append(
            {
                "source": queried_key,
                "target": target,
                "kind": "cmecf_other_court",
                "relation": "appellate" if court_id.startswith("ca") else "other",
                "directed": True,
                "target_docket": docket,
                "target_court_id": court_id,
                "court_label": court_label,
                "title": court_label,
                "start_date": _date(_text(cells[2])) if len(cells) > 2 else "",
                "end_date": _date(_text(cells[3])) if len(cells) > 3 else "",
            }
        )
    return rows


def parse_associated_cases_html(
    html: str,
    *,
    court_id: str,
    docket: str,
) -> list[dict[str, Any]]:
    """Parse all association tables; a valid header-only page returns []."""
    if not html or not html.strip():
        raise AssociatedCasesPageError("Associated Cases returned an empty response.")
    lower = html.lower()
    if "case not found" in lower or "pacer login" in lower:
        raise AssociatedCasesPageError("PACER returned a login or case-not-found page.")

    tree = lxml_html.fromstring(html)
    queried_key = case_key(court_id, _base_docket(docket))
    heading_ok = any(
        _text(node).lower() == "associated cases"
        for node in tree.xpath("//h1|//h2|//h3")
    )
    recognized = 0
    links: list[dict[str, Any]] = []
    for table in tree.xpath("//table"):
        header = " ".join(_table_headers(table))
        if "lead case" in header and "member case" in header:
            recognized += 1
            links.extend(_parse_lead_member(table, court_id))
        elif "related cases" in header or (
            "related case" in header and "member case" not in header
        ):
            recognized += 1
            links.extend(_parse_related(table, court_id, queried_key))
        elif "other court information" in header or (
            "court name" in header and "case number" in header
        ):
            recognized += 1
            links.extend(_parse_other_court(table, queried_key))

    if not heading_ok and not recognized:
        raise AssociatedCasesPageError(
            "PACER response was not an Associated Cases page; cached data was kept."
        )

    seen: set[tuple] = set()
    out: list[dict[str, Any]] = []
    for link in links:
        key = (
            link["source"],
            link["target"],
            link["kind"],
            link["relation"],
        )
        if key in seen:
            continue
        seen.add(key)
        out.append({k: v for k, v in link.items() if v not in (None, "")})
    return out


def load_associated_payload(opened_case: OpenedCase | None) -> dict:
    if opened_case and opened_case.associated_json:
        return dict(opened_case.associated_json)
    return {}


def _case_folder(court_id: str, docket: str, django_session) -> Path:
    root = cases_root(django_session)
    folder = _find_case_dir(court_id, docket, root) or _case_dir(court_id, docket, root)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _observation(queried_key: str, source_url: str, fetched_at: str) -> dict:
    return {
        "queried_case_key": queried_key,
        "source_url": source_url,
        "fetched_at": fetched_at,
    }


def _replace_sql_projection(
    opened_case: OpenedCase,
    payload: dict,
) -> None:
    queried_key = opened_case.case_key
    observation = _observation(
        queried_key, payload.get("source_url", ""), payload.get("fetched_at", "")
    )
    with transaction.atomic():
        for row in list(CaseLink.objects.filter(kind__in=_CMECF_KINDS)):
            observations = [
                item
                for item in (row.observations or [])
                if item.get("queried_case_key") != queried_key
            ]
            if observations:
                row.observations = observations
                row.save(update_fields=["observations", "updated_at"])
            elif any(
                item.get("queried_case_key") == queried_key
                for item in (row.observations or [])
            ):
                row.delete()

        for link in payload.get("links") or []:
            row, _ = CaseLink.objects.get_or_create(
                source_key=link["source"],
                target_key=link["target"],
                kind=link["kind"],
                relation=link["relation"],
                defaults={"directed": bool(link.get("directed", True))},
            )
            row.directed = bool(link.get("directed", True))
            row.start_date = link.get("start_date") or ""
            row.end_date = link.get("end_date") or ""
            row.title = (link.get("title") or "")[:300]
            row.target_docket = (link.get("target_docket") or "")[:80]
            row.target_court_id = (link.get("target_court_id") or "")[:40]
            row.pacer_case_id = (link.get("pacer_case_id") or "")[:40]
            row.metadata = {
                k: v
                for k, v in link.items()
                if k
                not in {
                    "source",
                    "target",
                    "kind",
                    "relation",
                    "directed",
                    "start_date",
                    "end_date",
                    "title",
                    "target_docket",
                    "target_court_id",
                    "pacer_case_id",
                }
            }
            observations = [
                item
                for item in (row.observations or [])
                if item.get("queried_case_key") != queried_key
            ]
            row.observations = observations + [observation]
            row.save()

        opened_case.associated_json = payload
        opened_case.associated_fetched_at = dj_tz.now()
        opened_case.save(
            update_fields=["associated_json", "associated_fetched_at", "last_opened"]
        )


def fetch_and_store_associated_cases(
    court_id: str,
    docket: str,
    django_session,
) -> dict:
    """Fetch a billable Associated Cases page and persist disk/SQL/graph projections."""
    court_id = normalize_court(court_id)
    docket = _base_docket(docket)
    opened_case = find_opened_case(court_id, docket)
    if not opened_case:
        raise ValueError("Open the case in inventory before fetching Associated Cases.")
    if pacer_lock_status(django_session).get("locked"):
        raise ValueError("PACER waiver hard lock is active; Associated Cases was not fetched.")

    session = juriscraper_session(django_session)
    try:
        pacer_case_id = _load_pacer_case_id(court_id, docket, django_session)
        if not pacer_case_id:
            api = PossibleCaseNumberApi(court_id, session)
            api.query(docket)
            office = docket.split(":", 1)[0] if ":" in docket else None
            kind_match = re.search(r"[A-Za-z]{2}", docket.split(":", 1)[-1])
            row = api.data(
                office_number=office,
                docket_number_letters=kind_match.group(0).lower()
                if kind_match
                else None,
            )
            if not row:
                raise ValueError(f"No PACER case found for {court_id}/{docket}.")
            pacer_case_id = str(row["pacer_case_id"])
        url = _ASC_URL.format(court=court_id, case_id=pacer_case_id)
        response = session.get(url, timeout=60)
        response.raise_for_status()
        html = response.text or ""
    finally:
        session.close()

    links = parse_associated_cases_html(html, court_id=court_id, docket=docket)
    try:
        receipt = parse_transaction_receipt(html, court_id=court_id) or {}
    except Exception:
        receipt = {}
    fetched_at = datetime.now(timezone.utc).isoformat()
    counts = Counter(link["kind"] for link in links)
    payload = {
        "fetched_at": fetched_at,
        "source_url": url,
        "pacer_case_id": pacer_case_id,
        "pacer_receipt": receipt,
        "links": links,
        "counts": {
            "cmecf_associated": counts.get("cmecf_associated", 0),
            "cmecf_related": counts.get("cmecf_related", 0),
            "cmecf_other_court": counts.get("cmecf_other_court", 0),
        },
    }

    folder = _case_folder(court_id, docket, django_session)
    target = folder / "associated_cases.json"
    temp = target.with_suffix(".json.tmp")
    temp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(temp, target)

    _replace_sql_projection(opened_case, payload)
    from collector.graph import replace_cmecf_case_links

    replace_cmecf_case_links(opened_case.case_key, links, url, fetched_at)

    cost = float(receipt.get("cost_usd") or 0)
    billing.record_receipt(
        opened_case.case_key,
        f"Associated Cases · {docket}",
        cost,
        "associated_cases",
        session=django_session,
        force=True,
    )
    return payload
