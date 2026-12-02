"""File-backed in-memory graph store (JSON beside SQLite). Ported shape from DB_Mock."""
from __future__ import annotations

import json
import re
import threading
from contextlib import contextmanager
from pathlib import Path

from django.conf import settings

_LOCK = threading.RLock()
_STORE: dict | None = None
_SAVE_DEPTH = 0
_SAVE_DIRTY = False


def _path() -> Path:
    base = Path(settings.BASE_DIR) / "data"
    base.mkdir(parents=True, exist_ok=True)
    return base / "graph_store.json"


def _empty() -> dict:
    return {
        "case_nodes": [],
        "lawyer_nodes": [],
        "firm_nodes": [],
        "case_roles": [],
        "employment": [],
        "case_links": [],
    }


def _load() -> dict:
    global _STORE
    if _STORE is not None:
        return _STORE
    path = _path()
    if path.is_file():
        try:
            _STORE = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            _STORE = _empty()
    else:
        _STORE = _empty()
    for key in _empty():
        _STORE.setdefault(key, [])
    return _STORE


def _save_now() -> None:
    path = _path()
    path.write_text(json.dumps(_STORE or _empty(), indent=2), encoding="utf-8")


def _save() -> None:
    """Persist store; coalesce to one write while inside deferred_save()."""
    global _SAVE_DIRTY
    if _SAVE_DEPTH > 0:
        _SAVE_DIRTY = True
        return
    _save_now()


@contextmanager
def deferred_save():
    """Batch nested upsert/link mutations into a single disk write."""
    global _SAVE_DEPTH, _SAVE_DIRTY
    with _LOCK:
        _SAVE_DEPTH += 1
    try:
        yield
    finally:
        with _LOCK:
            _SAVE_DEPTH -= 1
            if _SAVE_DEPTH == 0 and _SAVE_DIRTY:
                _SAVE_DIRTY = False
                _save_now()


def slug_id(prefix: str, text: str) -> str:
    body = re.sub(r"[^A-Za-z0-9]+", "_", (text or "").strip()).strip("_").lower()
    body = (body or "unknown")[:48]
    return f"{prefix}_{body}"


def upsert_case_node(case_id: str, label: str = "", **meta) -> None:
    """Thin Case Node: case_id + label; optional filter fields (status, nature_of_suit, …)."""
    case_id = (case_id or "").strip()
    if not case_id:
        return
    allowed = ("status", "nature_of_suit", "court_id", "docket", "last_source")
    with _LOCK:
        g = _load()
        for node in g["case_nodes"]:
            if node["id"] == case_id:
                changed = False
                if label and node.get("label") != label:
                    node["label"] = label
                    changed = True
                for key in allowed:
                    if key in meta and meta[key] is not None:
                        val = str(meta[key])
                        if node.get(key) != val:
                            node[key] = val
                            changed = True
                if changed:
                    _save()
                return
        row = {"id": case_id, "label": label or case_id}
        for key in allowed:
            if key in meta and meta[key] is not None:
                row[key] = str(meta[key])
        g["case_nodes"].append(row)
        _save()


def upsert_lawyer(
    lawyer_id: str,
    *,
    name: str,
    contact: str = "",
    location: str = "",
    affiliation: str = "",
) -> None:
    lawyer_id = (lawyer_id or "").strip()
    if not lawyer_id:
        return
    with _LOCK:
        g = _load()
        for node in g["lawyer_nodes"]:
            if node["id"] == lawyer_id:
                changed = False
                new_name = name or node.get("name") or lawyer_id
                if node.get("name") != new_name:
                    node["name"] = new_name
                    changed = True
                if contact and node.get("contact") != contact:
                    node["contact"] = contact
                    changed = True
                if location and node.get("location") != location:
                    node["location"] = location
                    changed = True
                if affiliation and node.get("affiliation") != affiliation:
                    node["affiliation"] = affiliation
                    changed = True
                if changed:
                    _save()
                return
        g["lawyer_nodes"].append({
            "id": lawyer_id,
            "name": name or lawyer_id,
            "contact": contact,
            "location": location,
            "affiliation": affiliation,
        })
        _save()


def upsert_firm(
    firm_id: str,
    *,
    name: str,
    contact: str = "",
    location: str = "",
    affiliation: str = "",
) -> None:
    firm_id = (firm_id or "").strip()
    if not firm_id:
        return
    with _LOCK:
        g = _load()
        for node in g["firm_nodes"]:
            if node["id"] == firm_id:
                changed = False
                new_name = name or node.get("name") or firm_id
                if node.get("name") != new_name:
                    node["name"] = new_name
                    changed = True
                if contact and node.get("contact") != contact:
                    node["contact"] = contact
                    changed = True
                if location and node.get("location") != location:
                    node["location"] = location
                    changed = True
                if affiliation and node.get("affiliation") != affiliation:
                    node["affiliation"] = affiliation
                    changed = True
                if changed:
                    _save()
                return
        g["firm_nodes"].append({
            "id": firm_id,
            "name": name or firm_id,
            "contact": contact,
            "location": location,
            "affiliation": affiliation,
        })
        _save()


def _classify_side(role: str) -> str:
    r = (role or "").lower()
    if any(k in r for k in ("plaintiff", "petitioner", "claimant", "movant")):
        return "plaintiff"
    if any(k in r for k in ("defendant", "respondent")):
        return "defendant"
    return "other"


def link_case_role(lawyer_id: str, case_id: str, role: str = "") -> None:
    if not lawyer_id or not case_id:
        return
    side = _classify_side(role)
    with _LOCK:
        g = _load()
        for r in g["case_roles"]:
            if r["lawyer"] == lawyer_id and r["case"] == case_id:
                changed = False
                if role and r.get("role") != role:
                    r["role"] = role
                    changed = True
                if r.get("side") != side:
                    r["side"] = side
                    changed = True
                if changed:
                    _save()
                return
        g["case_roles"].append({
            "lawyer": lawyer_id,
            "case": case_id,
            "role": role or "Counsel",
            "side": side,
        })
        _save()


def link_employment(
    lawyer_id: str, firm_id: str, *, kind: str = "", years: str = "",
) -> None:
    if not lawyer_id or not firm_id:
        return
    with _LOCK:
        g = _load()
        for e in g["employment"]:
            if e["lawyer"] == lawyer_id and e["firm"] == firm_id:
                changed = False
                if kind and e.get("kind") != kind:
                    e["kind"] = kind
                    changed = True
                if years and e.get("years") != years:
                    e["years"] = years
                    changed = True
                if changed:
                    _save()
                return
        g["employment"].append({
            "lawyer": lawyer_id,
            "firm": firm_id,
            "kind": kind or "Counsel",
            "years": years or "",
        })
        _save()


def replace_cmecf_case_links(
    queried_case_key: str,
    links: list[dict],
    source_url: str,
    fetched_at: str,
) -> None:
    """Replace one queried case's CM/ECF observations without dropping shared edges."""
    cmecf_kinds = {"cmecf_associated", "cmecf_related", "cmecf_other_court"}
    observation = {
        "queried_case_key": queried_case_key,
        "source_url": source_url,
        "fetched_at": fetched_at,
    }
    with deferred_save():
        with _LOCK:
            g = _load()
            kept = []
            for row in g["case_links"]:
                if row.get("kind") not in cmecf_kinds:
                    kept.append(row)
                    continue
                observations = [
                    item
                    for item in (row.get("observations") or [])
                    if item.get("queried_case_key") != queried_case_key
                ]
                if observations:
                    row["observations"] = observations
                    kept.append(row)
            g["case_links"] = kept
            _save()

        for link in links or []:
            source = link.get("source") or ""
            target = link.get("target") or ""
            if not source or not target:
                continue
            upsert_case_node(source, source)
            upsert_case_node(
                target,
                link.get("title") or link.get("target_docket") or target,
                court_id=link.get("target_court_id") or "",
                docket=link.get("target_docket") or "",
                last_source=link.get("kind") or "",
            )
            with _LOCK:
                g = _load()
                key = (
                    source,
                    target,
                    link.get("kind") or "",
                    link.get("relation") or "",
                )
                row = next(
                    (
                        item
                        for item in g["case_links"]
                        if (
                            item.get("source"),
                            item.get("target"),
                            item.get("kind"),
                            item.get("relation"),
                        )
                        == key
                    ),
                    None,
                )
                if row is None:
                    row = {
                        "source": source,
                        "target": target,
                        "kind": link.get("kind") or "",
                        "relation": link.get("relation") or "",
                    }
                    g["case_links"].append(row)
                for field in (
                    "directed",
                    "start_date",
                    "end_date",
                    "title",
                    "target_docket",
                    "target_court_id",
                    "pacer_case_id",
                    "court_label",
                    "score",
                    "method_id",
                    "model_version",
                ):
                    if field in link:
                        row[field] = link[field]
                observations = [
                    item
                    for item in (row.get("observations") or [])
                    if item.get("queried_case_key") != queried_case_key
                ]
                row["observations"] = observations + [observation]
                _save()


def case_links_for_case(case_id: str) -> list[dict]:
    """Return all case↔case links touching the requested case."""
    g = _load()
    return [
        dict(row)
        for row in g["case_links"]
        if row.get("source") == case_id or row.get("target") == case_id
    ]


def case_network(case_id: str) -> list[dict]:
    g = _load()
    roles = [r for r in g["case_roles"] if r["case"] == case_id]
    people = []
    for r in roles:
        lw = next((n for n in g["lawyer_nodes"] if n["id"] == r["lawyer"]), None)
        if not lw:
            continue
        emp = next((e for e in g["employment"] if e["lawyer"] == lw["id"]), None)
        firm = None
        if emp:
            firm = next((n for n in g["firm_nodes"] if n["id"] == emp["firm"]), None)
        side = r.get("side") or _classify_side(r.get("role") or "")
        people.append({
            "lawyer": lw,
            "role": r.get("role") or "",
            "side": side,
            "firm": firm,
            "employment": emp,
        })
    return people


def full_graph() -> dict:
    g = _load()
    # Aggregate lawyer side across all case roles (plaintiff / defendant / both / other)
    lawyer_sides: dict[str, set[str]] = {}
    for r in g["case_roles"]:
        side = r.get("side") or _classify_side(r.get("role") or "")
        lawyer_sides.setdefault(r["lawyer"], set()).add(side)

    def lawyer_side_label(lid: str) -> str:
        sides = lawyer_sides.get(lid) or set()
        sides.discard("other")
        if "plaintiff" in sides and "defendant" in sides:
            return "both"
        if "plaintiff" in sides:
            return "plaintiff"
        if "defendant" in sides:
            return "defendant"
        return "other"

    nodes, edges = [], []
    for c in g["case_nodes"]:
        nodes.append({
            "id": c["id"],
            "label": c.get("label") or c["id"],
            "type": "case",
            "status": c.get("status") or "",
            "nature_of_suit": c.get("nature_of_suit") or "",
            "court_id": c.get("court_id") or "",
            "docket": c.get("docket") or "",
            "last_source": c.get("last_source") or "",
        })
    for l in g["lawyer_nodes"]:
        nodes.append({
            "id": l["id"],
            "label": l.get("name") or l["id"],
            "type": "lawyer",
            "side": lawyer_side_label(l["id"]),
            "contact": l.get("contact") or "",
            "affiliation": l.get("affiliation") or "",
            "location": l.get("location") or "",
        })
    for f in g["firm_nodes"]:
        nodes.append({
            "id": f["id"],
            "label": f.get("name") or f["id"],
            "type": "firm",
            "contact": f.get("contact") or "",
            "location": f.get("location") or "",
            "affiliation": f.get("affiliation") or "",
        })
    for r in g["case_roles"]:
        side = r.get("side") or _classify_side(r.get("role") or "")
        edges.append({
            "source": r["lawyer"],
            "target": r["case"],
            "label": "CASE_ROLE",
            "sub": r.get("role") or "",
            "side": side,
        })
    for e in g["employment"]:
        edges.append({
            "source": e["lawyer"],
            "target": e["firm"],
            "label": "EMPLOYED_BY",
            "sub": e.get("kind") or "",
            "side": "",
        })
    labels = {
        "cmecf_associated": "HAS_MEMBER",
        "cmecf_related": "RELATED_TO",
        "cmecf_other_court": "OTHER_COURT",
        "scac_similarity": "SIMILAR_TO",
    }
    for link in g["case_links"]:
        edges.append({
            "source": link["source"],
            "target": link["target"],
            "label": labels.get(link.get("kind"), "CASE_LINK"),
            "sub": link.get("relation") or "",
            "kind": link.get("kind") or "",
            "directed": bool(link.get("directed", True)),
            "start_date": link.get("start_date") or "",
            "end_date": link.get("end_date") or "",
            "score": link.get("score"),
            "side": "",
        })
    return {"nodes": nodes, "edges": edges}


def search_graph(query: str) -> dict:
    q = (query or "").strip().lower()
    empty = {"query": query, "cases": [], "lawyers": [], "firms": [], "related_case_ids": []}
    if not q:
        return empty
    g = _load()
    cases, lawyers, firms = [], [], []

    def hits(*fields):
        return [name for name, value in fields if q in str(value).lower()]

    for node in g["case_nodes"]:
        matched = hits(("id", node["id"]), ("label", node.get("label", "")))
        if matched:
            cases.append({"node": node, "matched_fields": matched})
    for node in g["lawyer_nodes"]:
        matched = hits(
            ("name", node.get("name", "")),
            ("contact", node.get("contact", "")),
            ("affiliation", node.get("affiliation", "")),
        )
        if matched:
            lawyers.append({"node": node, "matched_fields": matched})
    for node in g["firm_nodes"]:
        matched = hits(
            ("name", node.get("name", "")),
            ("contact", node.get("contact", "")),
            ("location", node.get("location", "")),
        )
        if matched:
            firms.append({"node": node, "matched_fields": matched})

    related = set()
    for row in lawyers:
        lid = row["node"]["id"]
        for r in g["case_roles"]:
            if r["lawyer"] == lid:
                related.add(r["case"])
    for row in firms:
        fid = row["node"]["id"]
        for e in g["employment"]:
            if e["firm"] == fid:
                for r in g["case_roles"]:
                    if r["lawyer"] == e["lawyer"]:
                        related.add(r["case"])
    for row in cases:
        cid = row["node"]["id"]
        related.add(cid)
        for link in g["case_links"]:
            if link.get("source") == cid:
                related.add(link.get("target"))
            elif link.get("target") == cid:
                related.add(link.get("source"))

    return {
        "query": query,
        "cases": cases,
        "lawyers": lawyers,
        "firms": firms,
        "related_case_ids": sorted(related),
    }


def counts() -> dict:
    g = _load()
    return {
        "cases": len(g["case_nodes"]),
        "lawyers": len(g["lawyer_nodes"]),
        "firms": len(g["firm_nodes"]),
        "case_links": len(g["case_links"]),
    }


def sync_parties_to_graph(
    case_id: str,
    case_label: str,
    parties: list[dict],
    *,
    status: str = "",
    nature_of_suit: str = "",
    court_id: str = "",
    docket: str = "",
    last_source: str = "",
) -> None:
    """Upsert thin case node + lawyer/firm links from parties_panel-shaped data."""
    from collector.services.contact_parse import firm_from_contact, normalize_nos

    with deferred_save():
        upsert_case_node(
            case_id,
            case_label or case_id,
            status=status,
            nature_of_suit=normalize_nos(nature_of_suit),
            court_id=court_id,
            docket=docket,
            last_source=last_source,
        )
        for party in parties or []:
            party_role = party.get("type") or "Party"
            for atty in party.get("attorneys") or []:
                name = (atty.get("name") or "").strip()
                if not name:
                    continue
                contact = (atty.get("contact") or "")[:500]
                firm_name = firm_from_contact(contact)
                lid = slug_id("L", name)
                roles = atty.get("roles") or []
                role_str = " · ".join(str(r) for r in roles if r) or party_role
                upsert_lawyer(
                    lid,
                    name=name,
                    contact=contact[:300],
                    affiliation=firm_name,
                )
                link_case_role(lid, case_id, role=f"{party_role}: {role_str}"[:120])
                if firm_name:
                    fid = slug_id("F", firm_name)
                    # Keep street/phone lines after firm as firm contact
                    firm_contact = contact
                    if contact.upper().startswith(firm_name.upper()):
                        firm_contact = contact[len(firm_name):].lstrip("\n").strip()
                    upsert_firm(
                        fid,
                        name=firm_name,
                        contact=firm_contact[:300],
                        location="",
                        affiliation="",
                    )
                    link_employment(lid, fid, kind="Counsel", years="")


def hydrate_from_opened_cases(opened_cases) -> None:
    """Full backfill from SQL into the graph (recovery only — not every page load)."""
    from collector.models import CaseLink
    from collector.services.contact_parse import normalize_nos

    with deferred_save():
        # Backfill side on existing roles
        with _LOCK:
            g = _load()
            changed = False
            for r in g["case_roles"]:
                side = _classify_side(r.get("role") or "")
                if r.get("side") != side:
                    r["side"] = side
                    changed = True
            if changed:
                _save()

        for obj in opened_cases:
            nos = normalize_nos(obj.nature_of_suit)
            if nos != (obj.nature_of_suit or ""):
                obj.nature_of_suit = nos
                obj.save(update_fields=["nature_of_suit"])
            meta = dict(
                status=obj.status or "",
                nature_of_suit=nos,
                court_id=obj.court_id or "",
                docket=obj.docket or "",
                last_source=obj.last_source or "",
            )
            upsert_case_node(obj.case_key, obj.title or obj.case_key, **meta)
            if obj.parties_json:
                sync_parties_to_graph(
                    obj.case_key,
                    obj.title or obj.case_key,
                    obj.parties_json,
                    **meta,
                )
        sql_links = list(CaseLink.objects.all())
        with _LOCK:
            g = _load()
            g["case_links"] = [
                {
                    "source": row.source_key,
                    "target": row.target_key,
                    "kind": row.kind,
                    "relation": row.relation,
                    "directed": row.directed,
                    "start_date": row.start_date,
                    "end_date": row.end_date,
                    "title": row.title,
                    "target_docket": row.target_docket,
                    "target_court_id": row.target_court_id,
                    "pacer_case_id": row.pacer_case_id,
                    "observations": row.observations or [],
                    **(row.metadata or {}),
                }
                for row in sql_links
            ]
            _save()
        for row in sql_links:
            upsert_case_node(row.source_key, row.source_key)
            upsert_case_node(
                row.target_key,
                row.title or row.target_docket or row.target_key,
                court_id=row.target_court_id,
                docket=row.target_docket,
                last_source=row.kind,
            )


def ensure_graph_hydrated(opened_cases) -> None:
    """Hydrate only when the graph store has no case nodes (empty/missing recovery)."""
    g = _load()
    if g["case_nodes"]:
        return
    hydrate_from_opened_cases(opened_cases)
