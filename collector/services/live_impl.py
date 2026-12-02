"""Live PACER, PCL, and CourtListener adapters."""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from .courtlistener_lookup import live_courtlistener_lookup
from .courtlistener_client import RecapClient
from .case_identity import canonical_docket
from .pacer_runtime import auth_client, cases_root, juriscraper_session, pcl_client

logger = logging.getLogger(__name__)


def _parse_doc_type(text: str) -> str:
    if not text:
        return ""
    return (text.split(".")[0] or text)[:40].upper()


def _fmt_date(value) -> str:
    if not value:
        return ""
    return str(value)[:10]


def _hit_to_row(hit) -> dict:
    court = (hit.court_id or "").lower()
    docket = canonical_docket(hit.docket_str or "")
    return {
        "caseid": str(hit.pcl_case_id or ""),
        "court_id": court,
        "court_label": court.upper(),
        "docket": docket,
        "title": hit.title or "",
        "nos": str(hit.nature_of_suit or ""),
        "status": (hit.case_status or "unknown").lower(),
        "filed": _fmt_date(hit.date_filed),
        "terminated": _fmt_date(hit.date_closed),
        "key": f"{court}|{docket}",
    }


def authenticate(pacer_login, pacer_password, otp="", courtlistener_token="", *, django_session=None):
    login = (pacer_login or "").strip()
    password = (pacer_password or "").strip()
    otp = (otp or "").strip()

    if not login:
        return {"ok": False, "error": "Enter a PACER login ID."}
    if not password:
        return {"ok": False, "error": "Enter a PACER password."}
    if django_session is None:
        return {"ok": False, "error": "Session required for live auth."}
    try:
        from pacer_clients.auth import PacerAuthClient
        from pacer_clients.config import ClientConfig

        cfg = ClientConfig(
            username=login,
            password=password,
            otp_code=otp or None,
        )
        client = PacerAuthClient(cfg)
        token = client.login(otp_code=cfg.otp_code)
        django_session["pacer_password"] = password
        if otp:
            django_session["pacer_otp"] = otp
        django_session.modified = True
        return {"ok": True, "login_id": token.login_id, "pacer_token": token.token}
    except Exception as exc:
        logger.exception("PACER auth failed")
        return {"ok": False, "error": str(exc)}


def _normalize_pcl_date(value, label: str = "date"):
    """PCL requires ISO YYYY-MM-DD dates; anything else yields an HTTP 400.

    Accepts common US formats and normalizes to ISO. Raises ValueError with a
    user-friendly message when the value cannot be parsed.
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    from datetime import datetime

    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m-%d-%Y", "%Y/%m/%d", "%m/%d/%y"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    raise ValueError(f"Invalid {label} '{value}'. Use YYYY-MM-DD (e.g. 2014-07-01).")


def pcl_search(criteria, *, django_session=None) -> dict:
    from pacer_clients.courts import ecf_court_id_to_pcl
    from pacer_clients.search_criteria import (
        CourtCaseCriteria,
        PclCaseSearchCriteria,
        PclSearchCriteria,
    )

    title = (criteria.get("title") or "").strip()
    court = (criteria.get("court") or "").strip().lower()
    nos = (criteria.get("nos") or "").strip()
    filed_from = _normalize_pcl_date(criteria.get("from"), "'filed from' date")
    filed_to = _normalize_pcl_date(criteria.get("to"), "'filed to' date")
    last_name = (criteria.get("last_name") or criteria.get("party") or "").strip()

    court_ids = [ecf_court_id_to_pcl(court)] if court else []
    client = pcl_client(django_session)

    if last_name:
        # Party search: name is required by the PCL /parties/find endpoint.
        cc = CourtCaseCriteria(
            case_title=title or None,
            nature_of_suit=[nos] if nos else [],
            court_ids=court_ids,
            date_filed_from=filed_from,
            date_filed_to=filed_to,
        )
        search = PclSearchCriteria(
            last_name=last_name,
            first_name=(criteria.get("first_name") or "").strip() or None,
            court_ids=court_ids,
            jurisdiction_type="cv",
            court_case=cc,
        )
        result = client.find_parties(search)
    else:
        # Case search by title / nature-of-suit / court / date -> /cases/find.
        case_criteria = PclCaseSearchCriteria(
            case_title=title or None,
            nature_of_suit=[nos] if nos else [],
            court_ids=court_ids,
            date_filed_from=filed_from,
            date_filed_to=filed_to,
            jurisdiction_type="cv",
        )
        result = client.find_cases(case_criteria)

    rows = [_hit_to_row(h) for h in result.hits if h.court_id and h.docket_str]
    cost = float(result.receipt.cost_usd) if result.receipt and result.receipt.cost_usd is not None else 0.0
    if not cost and rows:
        from . import billing
        cost = billing.search_cost(len(rows))
    return {"results": rows, "cost": cost}


def courtlistener_lookup(court_id, docket, token, session=None, django_session=None):
    """Prefer Entries Layer (docket-entries + parties); legacy RECAP-docs is fallback only."""
    if not token:
        return {"found": False}
    from .entries_layer import _fetch_cl_entries

    entries = _fetch_cl_entries(court_id, docket, token)
    if entries and entries.found:
        return entries.as_run_dict()
    # Fallback: old recap-documents path (no entry dates) if entries endpoint empty
    return live_courtlistener_lookup(court_id, docket, token)


def _entry_to_file(entry: dict) -> dict:
    from collector.services.case_identity import file_pick_key
    doc_no = entry.get("document_number")
    short = (entry.get("short_description") or "").strip()
    long = (entry.get("description") or "").strip()
    if not long:
        long = short
    if not short:
        short = _parse_doc_type(long) if long else ""
    has_doc = bool(entry.get("pacer_doc_id"))
    row = {
        "no": str(doc_no) if doc_no is not None else "",
        "date": _fmt_date(entry.get("date_filed")),
        "doc_type": _parse_doc_type(short or long),
        "short_description": short,
        "text": long,
        "available": has_doc,
        "reason": "" if has_doc else "no image in CM/ECF",
        "source": "cmecf",
        "pages": 0,
        "pacer_doc_id": entry.get("pacer_doc_id"),
        "pacer_seq_no": entry.get("pacer_seq_no"),
        "attachment_number": None,
    }
    row["pick_key"] = file_pick_key(row)
    return row


def _flat_file_to_row(flat: dict) -> dict:
    from collector.services.case_identity import file_pick_key

    doc_no = flat.get("document_number")
    short = (flat.get("short_description") or "").strip()
    long = (flat.get("description") or "").strip()
    if not long:
        long = short
    if not short:
        short = _parse_doc_type(long) if long else ""
    att = flat.get("attachment_number")
    if att in (0, "0"):
        att = None
    has_doc = bool(flat.get("pacer_doc_id"))
    row = {
        "no": str(doc_no) if doc_no is not None else "",
        "date": _fmt_date(flat.get("date_filed")),
        "doc_type": _parse_doc_type(short or long),
        "short_description": short,
        "text": long,
        "available": has_doc,
        "reason": "" if has_doc else "no image in CM/ECF",
        "source": "cmecf",
        "pages": int(flat.get("page_count") or 0),
        "pacer_doc_id": flat.get("pacer_doc_id"),
        "pacer_seq_no": flat.get("pacer_seq_no"),
        "attachment_number": att,
    }
    row["pick_key"] = file_pick_key(row)
    return row


def _entries_to_files(entries: list[dict]) -> list[dict]:
    from pacer_collector.docket_normalize import flatten_docket_files

    return [_flat_file_to_row(f) for f in flatten_docket_files(entries)]


def _case_dir(court_id: str, docket: str, root: Path) -> Path:
    from pacer_collector.paths import case_output_dir

    return case_output_dir(root, court_id, docket)


def _find_case_dir(court_id: str, docket: str, root: Path) -> Path | None:
    """Locate saved case output; tolerates docket formatting differences."""
    court_id = court_id.lower().strip()
    docket = docket.strip()
    primary = _case_dir(court_id, docket, root)
    if (primary / "docket_meta.json").is_file():
        return primary

    if not root.is_dir():
        return None

    prefix = f"{court_id}_"
    matches: list[Path] = []
    for path in root.iterdir():
        if not path.is_dir() or not path.name.startswith(prefix):
            continue
        meta_path = path / "docket_meta.json"
        if not meta_path.is_file():
            continue
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        canonical = meta.get("docket_number") or ""
        requested = (meta.get("input") or {}).get("docket_str") or ""
        from collector.services.case_identity import dockets_match, normalize_docket

        nd = normalize_docket(docket)
        if dockets_match(canonical, docket) or dockets_match(requested, docket):
            matches.append(path)
        elif normalize_docket(canonical) == nd or normalize_docket(requested) == nd:
            matches.append(path)

    if len(matches) == 1:
        return matches[0]
    if matches:
        if primary in matches:
            return primary
        return matches[0]
    return None


def _load_pacer_case_id(court_id: str, docket: str, django_session=None) -> str | None:
    root = cases_root(django_session)
    case_dir = _find_case_dir(court_id, docket, root)
    if case_dir is None:
        return None
    summary_path = case_dir / "case_summary.json"
    if not summary_path.is_file():
        return None
    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    pacer_case_id = (summary.get("input") or {}).get("pacer_case_id")
    return str(pacer_case_id) if pacer_case_id else None


def _download_filename(
    entry_no: str,
    *,
    short_description: str = "",
    doc_type: str = "",
    cl: bool = False,
    attachment_number=None,
) -> str:
    from pacer_collector.paths import sanitize_label

    label = (short_description or doc_type or "document").strip()
    slug = sanitize_label(label)
    doc = str(entry_no).strip() if entry_no not in (None, "") else "0"
    parts = [doc, slug]
    if attachment_number not in (None, ""):
        parts.append(f"att{attachment_number}")
    if cl:
        parts.insert(0, "cl")
    return "_".join(parts) + ".pdf"


def case_download_dir(court_id: str, docket: str, django_session=None) -> Path | None:
    root = cases_root(django_session)
    case_dir = _find_case_dir(court_id, docket, root)
    if case_dir is None:
        case_dir = _case_dir(court_id, docket, root)
    download_dir = case_dir / "download"
    download_dir.mkdir(parents=True, exist_ok=True)
    return download_dir


def case_storage_info(court_id: str, docket: str, django_session=None) -> dict:
    root = cases_root(django_session)
    case_dir = _find_case_dir(court_id, docket, root)
    download_dir = (case_dir / "download") if case_dir else None
    downloaded = []
    if download_dir and download_dir.is_dir():
        downloaded = sorted(p.name for p in download_dir.glob("*.pdf"))
    return {
        "cases_root": str(root),
        "case_dir": str(case_dir) if case_dir else "",
        "download_dir": str(download_dir) if download_dir else "",
        "downloaded_files": downloaded,
    }


def load_files_from_disk(court_id: str, docket: str, django_session=None) -> list[dict] | None:
    """Load docket file list from saved case output, if present."""
    root = cases_root(django_session)
    case_dir = _find_case_dir(court_id, docket, root)
    if case_dir is None:
        return None

    files_path = case_dir / "docket_files.json"
    if files_path.is_file():
        try:
            payload = json.loads(files_path.read_text(encoding="utf-8"))
            flat_rows = payload.get("files") or []
            if flat_rows:
                return [_flat_file_to_row(f) for f in flat_rows]
        except (OSError, json.JSONDecodeError):
            pass

    meta_path = case_dir / "docket_meta.json"
    if not meta_path.is_file():
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None

    if meta.get("docket_files"):
        return [_flat_file_to_row(f) for f in meta["docket_files"]]

    entries = meta.get("docket_entries") or []
    if meta.get("report_source") == "docket_report" and entries:
        return _entries_to_files(entries)
    return [_entry_to_file(entry) for entry in entries]


def load_parties_from_disk(court_id: str, docket: str, django_session=None) -> tuple[list[dict], dict]:
    """Load parties from parties.json or docket_meta.json. Returns (parties, meta)."""
    root = cases_root(django_session)
    case_dir = _find_case_dir(court_id, docket, root)
    if case_dir is None:
        return [], {}

    parties_path = case_dir / "parties.json"
    if parties_path.is_file():
        try:
            from pacer_collector.parties_export import load_parties_payload

            return load_parties_payload(parties_path)
        except (OSError, json.JSONDecodeError, ValueError):
            pass

    meta_path = case_dir / "docket_meta.json"
    if not meta_path.is_file():
        return [], {}
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return [], {}

    parties = meta.get("parties") or []
    info = {
        "court_id": meta.get("court_id") or (meta.get("input") or {}).get("court_id", ""),
        "docket_number": meta.get("docket_number") or "",
        "case_name": meta.get("case_name") or "",
        "report_source": meta.get("report_source") or "",
        "fetch_options": meta.get("fetch_options") or {},
    }
    return parties, info


def load_parties_for_case(opened_case, court_id: str, docket: str, django_session=None) -> dict:
    """DB-first parties load with disk fallback and stale detection."""
    from collector.models import OpenedCase

    parties: list[dict] = []
    meta: dict = {}
    if opened_case and isinstance(opened_case, OpenedCase) and opened_case.parties_json:
        parties = opened_case.parties_json
        meta = {
            "court_id": opened_case.court_id,
            "docket_number": opened_case.docket,
            "case_name": opened_case.title,
            "report_source": "docket_report",
        }
    else:
        parties, meta = load_parties_from_disk(court_id, docket, django_session)
        if parties and opened_case and isinstance(opened_case, OpenedCase):
            from collector.services.document_sync import sync_case_parties

            sync_case_parties(opened_case, parties)

    stale = not parties and meta.get("report_source") != "docket_report"
    return {
        "parties": parties,
        "parties_meta": meta,
        "parties_stale": stale,
        "party_count": len(parties),
        "attorney_count": sum(len(p.get("attorneys") or []) for p in parties),
    }


def docket_meta_stale(court_id: str, docket: str, django_session=None) -> bool:
    """True when on-disk meta lacks DocketReport parties/files."""
    _, meta = load_parties_from_disk(court_id, docket, django_session)
    if not meta:
        return True
    return meta.get("report_source") != "docket_report"


def file_map_for_case(
    court_id: str, docket: str, cached_run: dict | None = None, django_session=None,
) -> dict[str, dict]:
    """Merge cached file rows with on-disk docket meta (disk wins for PACER ids)."""
    from collector.services.case_identity import file_pick_key

    disk_files = load_files_from_disk(court_id, docket, django_session) or []
    disk_by_key = {file_pick_key(f): f for f in disk_files}

    pacer_case_id = (cached_run or {}).get("pacer_case_id") or _load_pacer_case_id(
        court_id, docket, django_session,
    )

    file_map: dict[str, dict] = {}
    for f in (cached_run or {}).get("files", []):
        pk = file_pick_key(f)
        if pk:
            file_map[pk] = dict(f)

    for pk, disk_row in disk_by_key.items():
        cached = file_map.get(pk, {})
        merged = {**cached, **disk_row}
        if pacer_case_id:
            merged["pacer_case_id"] = pacer_case_id
        file_map[pk] = merged

    if pacer_case_id:
        for row in file_map.values():
            row.setdefault("pacer_case_id", pacer_case_id)

    return file_map


def _map_fetch_to_run(summary: dict, meta: dict, court_id: str, docket: str, *, case_cost: float) -> dict:
    pacer_case_id = (summary.get("input") or {}).get("pacer_case_id", "")
    if meta.get("docket_files"):
        files = [_flat_file_to_row(f) for f in meta["docket_files"]]
    elif meta.get("report_source") == "docket_report":
        files = _entries_to_files(meta.get("docket_entries") or [])
    else:
        files = [_entry_to_file(entry) for entry in meta.get("docket_entries") or []]

    status = "closed" if meta.get("date_terminated") else "open"
    return {
        "found": True,
        "case": {
            "caseid": str(pacer_case_id),
            "court_id": court_id.lower(),
            "court_label": court_id.lower(),
            "docket": meta.get("docket_number") or docket,
            "title": meta.get("case_name") or summary.get("case_name") or "",
            "nos": "",
            "status": status,
            "filed": _fmt_date(meta.get("date_filed") or summary.get("date_filed")),
            "terminated": _fmt_date(meta.get("date_terminated") or summary.get("date_terminated")),
        },
        "files": files,
        "parties": meta.get("parties") or [],
        "docket_cost": case_cost,
        "pacer_case_id": str(pacer_case_id),
        "output_dir": str(meta.get("_output_dir", "")),
    }


def cmecf_scrape(
    court_id, docket, *, django_session=None, force=False, should_cancel=None,
) -> dict:
    from collector.services.case_identity import canonical_docket
    from collector.services.settings_store import get_settings
    from pacer_collector.exceptions import CaseFetchCanceled
    from pacer_collector.fetch_case import fetch_case

    court_id = court_id.lower().strip()
    docket = canonical_docket(docket.strip())
    root = cases_root(django_session)
    root.mkdir(parents=True, exist_ok=True)

    settings = get_settings(django_session or {})
    session = juriscraper_session(django_session)
    try:
        result = fetch_case(
            court_id,
            docket,
            output_root=root,
            session=session,
            download_documents_flag=False,
            force=force,
            enrich_attachments=bool(settings.get("enrich_attachments", False)),
            should_cancel=should_cancel,
        )
        summary = json.loads(result.case_summary_path.read_text(encoding="utf-8"))
        meta = json.loads(result.docket_meta_path.read_text(encoding="utf-8"))
        meta["_output_dir"] = str(result.output_dir)
        return _map_fetch_to_run(summary, meta, court_id, docket, case_cost=result.case_cost_usd)
    except CaseFetchCanceled:
        return {"found": False, "canceled": True, "error": "Canceled"}
    except Exception as exc:
        logger.exception("CM/ECF fetch failed for %s/%s", court_id, docket)
        return {"found": False, "error": str(exc)}
    finally:
        session.close()


def query_pacer_doc_cost(court_id: str, pacer_doc_id: str, *, django_session=None) -> dict | None:
    """Read billable pages/cost from PACER download confirmation (no PDF pull)."""
    from juriscraper.pacer.download_confirmation_page import DownloadConfirmationPage

    from pacer_collector.receipt import parse_transaction_receipt

    court_id = court_id.lower().strip()
    session = juriscraper_session(django_session)
    try:
        confirm = DownloadConfirmationPage(court_id, session)
        confirm.query(str(pacer_doc_id))
        pages = 0
        cost = 0.0
        if confirm.data:
            pages = int(confirm.data.get("billable_pages") or 0)
            cost_str = confirm.data.get("cost")
            if cost_str:
                cost = float(str(cost_str).replace("$", "").strip())
        elif confirm.response is not None:
            receipt = parse_transaction_receipt(confirm.response.text, court_id=court_id)
            cost = float(receipt.get("cost_usd") or 0)
            pages = int(receipt.get("billable_pages") or 0)
        else:
            return None
        return {"pages": pages, "cost": cost}
    except Exception as exc:
        logger.warning("PACER cost query failed for doc %s: %s", pacer_doc_id, exc)
        return None
    finally:
        session.close()


def download_document(
    court_id,
    docket,
    entry_no,
    source,
    file_meta=None,
    *,
    django_session=None,
):
    file_meta = file_meta or {}
    doc_no = file_meta.get("no") or entry_no

    def _name(**extra):
        return _download_filename(
            str(doc_no),
            short_description=file_meta.get("short_description", ""),
            doc_type=file_meta.get("doc_type", ""),
            **extra,
        )

    if source == "courtlistener":
        fp = file_meta.get("cl_filepath", "")
        token = (django_session or {}).get("courtlistener_token", "")
        if fp and token:
            _, raw = RecapClient(token).download_binary(fp)
            if raw:
                dest_dir = case_download_dir(court_id, docket, django_session)
                if dest_dir is None:
                    return {"ok": False, "error": "Case folder not found"}
                name = _name(
                    cl=True,
                    attachment_number=file_meta.get("attachment_number"),
                )
                saved = dest_dir / name
                saved.write_bytes(raw)
                return {
                    "ok": True,
                    "pages": file_meta.get("pages", 0),
                    "cost": 0.0,
                    "path": str(saved),
                    "filename": name,
                }
        return {"ok": False, "error": "CourtListener download failed"}

    from juriscraper.pacer.docket_report import DocketReport
    from juriscraper.pacer.utils import is_pdf

    from pacer_collector.resolve import resolve_case

    pick = file_meta.get("pick_key") or str(entry_no)
    pacer_doc_id = file_meta.get("pacer_doc_id")
    pacer_seq_no = file_meta.get("pacer_seq_no")
    pacer_case_id = file_meta.get("pacer_case_id")
    if not pacer_doc_id or not pacer_case_id:
        disk_row = file_map_for_case(court_id, docket, django_session=django_session).get(pick, {})
        pacer_doc_id = pacer_doc_id or disk_row.get("pacer_doc_id")
        pacer_seq_no = pacer_seq_no or disk_row.get("pacer_seq_no")
        pacer_case_id = pacer_case_id or disk_row.get("pacer_case_id")
    if not pacer_doc_id:
        return {"ok": False, "error": "No PACER document id for this entry"}
    if not pacer_case_id:
        pacer_case_id = _load_pacer_case_id(court_id, docket, django_session)

    court_id = court_id.lower()
    session = juriscraper_session(django_session)
    cost = 0.0
    pages = 0
    try:
        if not pacer_case_id:
            resolved = resolve_case(court_id, docket, session)
            pacer_case_id = resolved.pacer_case_id

        report = DocketReport(court_id, session)
        cost_info = query_pacer_doc_cost(court_id, str(pacer_doc_id), django_session=django_session)
        pages = cost_info["pages"] if cost_info else 0
        cost = cost_info["cost"] if cost_info else 0.0

        response, error = report.download_pdf(
            pacer_case_id=pacer_case_id,
            pacer_doc_id=pacer_doc_id,
            de_seq_num=pacer_seq_no,
        )
        if error:
            return {"ok": False, "error": error}
        if response is None or not is_pdf(response):
            return {"ok": False, "error": "Response was not a PDF"}

        dest_dir = case_download_dir(court_id, docket, django_session)
        if dest_dir is None:
            return {"ok": False, "error": "Case folder not found"}
        fname = _name(attachment_number=file_meta.get("attachment_number"))
        saved = dest_dir / fname
        saved.write_bytes(response.content)
        return {
            "ok": True,
            "pages": pages,
            "cost": cost,
            "path": str(saved),
            "filename": fname,
        }
    except Exception as exc:
        logger.exception("Document download failed")
        return {"ok": False, "error": str(exc)}
    finally:
        session.close()
