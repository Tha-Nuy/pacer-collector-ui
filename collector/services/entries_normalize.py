"""Normalize CourtListener docket-entry / party payloads into UI + CaseDocument shapes.

Ported from courtlistener_API/test/cl_test.py flatteners (no tkinter).
"""
from __future__ import annotations

DESC_MAX = 240


def truncate(text, limit=DESC_MAX):
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def _field_str(val):
    return "" if val is None else str(val)


def _parse_doc_type(text):
    if not text:
        return ""
    return (text.split(".")[0] or text)[:40].upper()


def docket_entry_table_rows(entry):
    """Flat table rows for Entries display panel."""
    entry_number = _field_str(entry.get("entry_number"))
    date_filed = _field_str(entry.get("date_filed"))[:10]
    desc_full = (entry.get("description") or "").strip()
    desc = truncate(desc_full)
    docs = entry.get("recap_documents") or []
    if not docs:
        return [{
            "entry_number": entry_number,
            "date_filed": date_filed,
            "document_number": "",
            "attachment_number": "",
            "description": desc,
            "pages": "",
            "availability": "",
            "pacer_doc_id": "",
        }]
    rows = []
    for doc in docs:
        if not isinstance(doc, dict):
            continue
        att = doc.get("attachment_number")
        page = doc.get("page_count")
        available = bool(doc.get("is_available")) and bool(doc.get("filepath_local"))
        rows.append({
            "entry_number": entry_number,
            "date_filed": date_filed,
            "document_number": _field_str(doc.get("document_number")),
            "attachment_number": "" if att is None else str(att),
            "description": desc,
            "pages": "" if page is None else str(page),
            "availability": "Download PDF" if available else "Buy on PACER",
            "pacer_doc_id": _field_str(doc.get("pacer_doc_id")),
        })
    return rows or [{
        "entry_number": entry_number,
        "date_filed": date_filed,
        "document_number": "",
        "attachment_number": "",
        "description": desc,
        "pages": "",
        "availability": "",
        "pacer_doc_id": "",
    }]


def entries_to_case_documents(entries):
    """Map CL docket-entry objects → CaseDocument / files-panel rows."""
    from collector.services.case_identity import file_pick_key

    files = []
    seen: set[str] = set()
    for entry in entries:
        entry_number = entry.get("entry_number")
        date_filed = _field_str(entry.get("date_filed"))[:10]
        desc = (entry.get("description") or "").strip()
        short = truncate(desc, 100) if desc else ""
        docs = [d for d in (entry.get("recap_documents") or []) if isinstance(d, dict)]
        if not docs:
            row = {
                "no": _field_str(entry_number),
                "date": date_filed,
                "doc_type": _parse_doc_type(short or desc),
                "short_description": short,
                "text": desc,
                "available": False,
                "reason": "no RECAP document on entry",
                "source": "courtlistener",
                "pages": 0,
                "cl_rd_id": None,
                "cl_filepath": "",
                "attachment_number": None,
                "pacer_doc_id": None,
            }
            pk = file_pick_key(row)
            if pk and pk not in seen:
                seen.add(pk)
                row["pick_key"] = pk
                files.append(row)
            continue

        for doc in docs:
            att = doc.get("attachment_number")
            if att in (0, "0"):
                att = None
            free_recap = bool(doc.get("is_available")) and bool(doc.get("filepath_local"))
            pacer_doc_id = doc.get("pacer_doc_id")
            # RECAP free → courtlistener download. Else if PACER id exists → paid CM/ECF path.
            if free_recap:
                available = True
                source = "courtlistener"
                reason = ""
            elif pacer_doc_id:
                available = True
                source = "cmecf"
                reason = "Buy on PACER"
            else:
                available = False
                source = "courtlistener"
                reason = "not in RECAP archive"
            doc_desc = (doc.get("description") or "").strip() or desc
            short_doc = truncate(doc_desc, 100) if doc_desc else short
            row = {
                "no": _field_str(doc.get("document_number") or entry_number),
                "date": date_filed,
                "doc_type": _parse_doc_type(short_doc or doc_desc),
                "short_description": short_doc,
                "text": doc_desc,
                "available": available,
                "reason": reason,
                "source": source,
                "pages": int(doc.get("page_count") or 0),
                "cl_rd_id": doc.get("id"),
                "cl_filepath": doc.get("filepath_local") or "",
                "attachment_number": att,
                "pacer_doc_id": pacer_doc_id,
            }
            pk = file_pick_key(row)
            if not pk or pk in seen:
                continue
            seen.add(pk)
            row["pick_key"] = pk
            files.append(row)
    return files


def cl_party_to_ui(party):
    """Convert expanded CL party → parties_panel shape {type,name,attorneys[]}."""
    roles = []
    for pt in party.get("party_types") or []:
        if isinstance(pt, dict) and pt.get("name"):
            roles.append(pt["name"])
    party_type = roles[0] if roles else "Party"
    attorneys = []
    for linkage in party.get("attorneys") or []:
        if not isinstance(linkage, dict):
            continue
        attorney = linkage.get("attorney")
        if not isinstance(attorney, dict):
            attorney = {}
        role = linkage.get("role_str") or linkage.get("role") or ""
        role_list = []
        if role:
            role_list = [str(role)]
        else:
            for role_item in attorney.get("roles") or []:
                if isinstance(role_item, dict) and role_item.get("role"):
                    role_list.append(str(role_item["role"]))
        contact = (attorney.get("contact_raw") or "").strip()
        extras = []
        if attorney.get("email"):
            extras.append(str(attorney["email"]))
        if attorney.get("phone"):
            extras.append(str(attorney["phone"]))
        if extras:
            contact = (contact + "\n" if contact else "") + " · ".join(extras)
        attorneys.append({
            "name": attorney.get("name") or "",
            "roles": role_list,
            "contact": contact,
        })
    return {
        "type": party_type,
        "name": party.get("name") or "",
        "extra_info": " · ".join(roles[1:]) if len(roles) > 1 else "",
        "date_terminated": "",
        "attorneys": attorneys,
    }


def parties_to_ui(parties):
    return [cl_party_to_ui(p) for p in parties if isinstance(p, dict)]


def flatten_entries_for_display(entries):
    rows = []
    for entry in entries:
        rows.extend(docket_entry_table_rows(entry))
    return rows


def promote_buy_on_pacer_files(files):
    """Repair rows stuck as unavailable CL docs that still have a PACER doc id.

    Returns (files, changed). Used for already-synced inventory without a re-run.
    """
    if not files:
        return files or [], False
    out = []
    changed = False
    for row in files:
        f = dict(row)
        has_pacer = bool(f.get("pacer_doc_id"))
        is_free_cl = (
            (f.get("source") or "") == "courtlistener"
            and bool(f.get("cl_filepath") or f.get("filepath_local"))
        )
        if has_pacer and not is_free_cl and (
            not f.get("available") or (f.get("source") or "") == "courtlistener"
        ):
            if not f.get("available") or f.get("source") != "cmecf":
                changed = True
            f["available"] = True
            f["source"] = "cmecf"
            if not f.get("reason") or f.get("reason") in (
                "not in RECAP archive",
                "n/a",
                "",
            ):
                f["reason"] = "Buy on PACER"
        out.append(f)
    return out, changed
