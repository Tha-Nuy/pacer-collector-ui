"""Map CourtListener RECAP responses to orchestrator file-list shape."""
import re

from .courtlistener_client import RecapClient


def _parse_doc_type(text):
    if not text:
        return ""
    m = re.match(r"^([A-Z][A-Z0-9 \-/]+?)(?:\.|,|\s+against|\s+by|\s+filed|\s+for|\s+to|\s+of|\s+in|\s+on|\s+with|\s+from|\s+the|\s+$)", text.strip(), re.I)
    return m.group(1).strip().upper() if m else text.split(".")[0][:40].upper()


def _rd_to_file(rd):
    available = bool(rd.get("is_available")) and bool(rd.get("filepath_local"))
    desc = (rd.get("description") or "").strip()
    short = desc if len(desc) <= 100 else (_parse_doc_type(desc) or desc.split(".")[0][:80].strip())
    row = {
        "no": str(rd.get("document_number") or ""),
        "date": "",
        "doc_type": _parse_doc_type(short or desc),
        "short_description": short,
        "text": desc,
        "available": available,
        "reason": "" if available else "not in RECAP archive",
        "source": "courtlistener",
        "pages": rd.get("page_count") or 0,
        "cl_rd_id": rd.get("id"),
        "cl_filepath": rd.get("filepath_local") or "",
        "attachment_number": rd.get("attachment_number"),
    }
    from collector.services.case_identity import file_pick_key
    row["pick_key"] = file_pick_key(row)
    return row


def _docket_to_case(dk, court_id, docket):
    return {
        "caseid": str(dk.get("id", "")),
        "court_id": court_id,
        "court_label": court_id.upper(),
        "docket": docket,
        "title": dk.get("case_name") or dk.get("case_name_full") or "",
        "nos": str(dk.get("nature_of_suit") or ""),
        "status": "closed" if dk.get("date_terminated") else "open",
        "filed": str(dk.get("date_filed") or ""),
        "terminated": str(dk.get("date_terminated") or ""),
    }


def live_courtlistener_lookup(court_id, docket, token):
    client = RecapClient(token)
    dockets = client.find_dockets_by_number(docket, court=court_id)
    if not dockets:
        return {"found": False}

    dk = dockets[0]
    from collector.services.case_identity import file_pick_key

    files = []
    seen: set[str] = set()
    for rd in client.iter_recap_documents(dk["id"]):
        row = _rd_to_file(rd)
        pk = file_pick_key(row)
        if pk in seen:
            continue
        seen.add(pk)
        files.append(row)
    has_free = any(f["available"] for f in files)
    if not has_free:
        return {"found": False, "had_docket": True}

    return {
        "found": True,
        "case": _docket_to_case(dk, court_id, docket),
        "files": files,
    }
