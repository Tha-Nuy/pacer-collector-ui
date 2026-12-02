"""Export parties / attorneys from DocketReport JSON to CSV."""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from typing import Any

CSV_FIELDS = [
    "court_id",
    "docket_number",
    "case_name",
    "party_type",
    "party_name",
    "party_extra_info",
    "party_date_terminated",
    "attorney_name",
    "attorney_roles",
    "attorney_email",
    "attorney_phone",
    "attorney_fax",
    "attorney_contact",
]


def _parse_contact(contact: str) -> dict[str, str]:
    """Best-effort parse of PACER contact block."""
    text = (contact or "").strip()
    out = {"email": "", "phone": "", "fax": ""}
    if not text:
        return out
    email = re.search(r"Email:\s*(\S+)", text, re.I)
    if email:
        out["email"] = email.group(1).strip()
    fax = re.search(r"Fax:\s*([^\n]+)", text, re.I)
    if fax:
        out["fax"] = fax.group(1).strip()
    phone = re.search(r"(?<![Ff]ax:)\b(\d{3}[-.\s]?\d{3}[-.\s]?\d{4})\b", text)
    if phone:
        out["phone"] = phone.group(1).strip()
    return out


def parties_to_rows(
    parties: list[dict[str, Any]],
    *,
    court_id: str = "",
    docket_number: str = "",
    case_name: str = "",
) -> list[dict[str, str]]:
    """One CSV row per attorney; parties with no counsel get one row each."""
    rows: list[dict[str, str]] = []
    for party in parties:
        base = {
            "court_id": court_id,
            "docket_number": docket_number,
            "case_name": case_name,
            "party_type": party.get("type") or "",
            "party_name": party.get("name") or "",
            "party_extra_info": (party.get("extra_info") or "").replace("\n", " ").strip(),
            "party_date_terminated": str(party.get("date_terminated") or ""),
        }
        attorneys = party.get("attorneys") or []
        if not attorneys:
            rows.append(
                {
                    **base,
                    "attorney_name": "",
                    "attorney_roles": "",
                    "attorney_email": "",
                    "attorney_phone": "",
                    "attorney_fax": "",
                    "attorney_contact": "",
                }
            )
            continue
        for atty in attorneys:
            contact = (atty.get("contact") or "").strip()
            parsed = _parse_contact(contact)
            roles = atty.get("roles") or []
            rows.append(
                {
                    **base,
                    "attorney_name": atty.get("name") or "",
                    "attorney_roles": "; ".join(roles) if isinstance(roles, list) else str(roles),
                    "attorney_email": parsed["email"],
                    "attorney_phone": parsed["phone"],
                    "attorney_fax": parsed["fax"],
                    "attorney_contact": contact.replace("\n", " | "),
                }
            )
    return rows


def attorneys_csv_text(
    parties: list[dict[str, Any]],
    *,
    court_id: str = "",
    docket_number: str = "",
    case_name: str = "",
) -> str:
    """Render attorneys CSV as a string."""
    rows = parties_to_rows(
        parties,
        court_id=court_id,
        docket_number=docket_number,
        case_name=case_name,
    )
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_FIELDS)
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()


def load_parties_payload(path: Path) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Load from parties.json or docket_meta.json."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if "parties" in data and isinstance(data["parties"], list):
        meta = {
            "court_id": data.get("court_id") or (data.get("input") or {}).get("court_id", ""),
            "docket_number": data.get("docket_number") or "",
            "case_name": data.get("case_name") or "",
        }
        return data["parties"], meta
    parties = data.get("parties")
    if not isinstance(parties, list):
        raise ValueError(f"No parties list in {path}")
    meta = {
        "court_id": data.get("court_id") or (data.get("input") or {}).get("court_id", ""),
        "docket_number": data.get("docket_number") or "",
        "case_name": data.get("case_name") or "",
    }
    return parties, meta


def export_attorneys_csv(
    source: Path,
    output: Path | None = None,
) -> Path:
    """Write attorneys.csv from parties.json or docket_meta.json. Returns output path."""
    source = Path(source)
    if output is None:
        output = source.parent / "attorneys.csv"
    else:
        output = Path(output)

    parties, meta = load_parties_payload(source)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        attorneys_csv_text(
            parties,
            court_id=meta.get("court_id", ""),
            docket_number=meta.get("docket_number", ""),
            case_name=meta.get("case_name", ""),
        ),
        encoding="utf-8",
    )
    return output
