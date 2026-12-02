"""Group flat file rows for nested attachment display in the UI."""

from __future__ import annotations


def _is_attachment(f: dict) -> bool:
    att = f.get("attachment_number")
    return att not in (None, "", 0, "0")


def _att_sort_key(f: dict):
    att = f.get("attachment_number")
    try:
        return int(att)
    except (TypeError, ValueError):
        return str(att or "")


def group_files_for_display(files: list[dict]) -> list[dict]:
    """One group per docket entry number; attachments nest under main row."""
    groups: dict[str, dict] = {}
    order: list[str] = []

    for f in files:
        no = str(f.get("no") or "")
        if no not in groups:
            groups[no] = {"no": no, "main": None, "attachments": []}
            order.append(no)
        if _is_attachment(f):
            groups[no]["attachments"].append(f)
        elif groups[no]["main"] is None:
            groups[no]["main"] = f
        else:
            groups[no]["attachments"].append(f)

    out: list[dict] = []
    for no in order:
        g = groups[no]
        main = g["main"]
        attachments = sorted(g["attachments"], key=_att_sort_key)
        if main is None and attachments:
            main = attachments[0]
            attachments = attachments[1:]
        if main is None:
            continue
        out.append({"no": no, "main": main, "attachments": attachments})
    return out
