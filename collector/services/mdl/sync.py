"""Write merged member rows onto MdlMemberCase. Does not touch OpenedCase."""
from __future__ import annotations

from typing import Any

from django.utils import timezone

from collector.models import MdlMatter, MdlMemberCase
from collector.services.mdl.identity import canonical_docket


def sync_members(matter: MdlMatter, rows: list[dict[str, Any]], *, full: bool = True) -> int:
    seen: list[str] = []
    for raw in rows:
        docket = canonical_docket(raw.get("docket") or "")
        if not docket:
            continue
        seen.append(docket)
        MdlMemberCase.objects.update_or_create(
            matter=matter,
            docket=docket,
            defaults={
                "court_id": (raw.get("court_id") or "")[:20],
                "title": (raw.get("title") or "")[:300],
                "pacer_case_id": (raw.get("pacer_case_id") or "")[:40],
                "case_link": (raw.get("case_link") or "")[:400],
                "filed": (raw.get("filed") or "")[:30],
                "closed": (raw.get("closed") or "")[:30],
                "nature_of_suit": (raw.get("nature_of_suit") or "")[:80],
                "sources": list(raw.get("sources") or []),
                "courts": list(raw.get("courts") or []),
                "lawyers": list(raw.get("lawyers") or []),
                "active": True,
            },
        )
    if full:
        matter.members.exclude(docket__in=seen).update(active=False)
    matter.last_discovery_at = timezone.now()
    total = matter.members.filter(active=True).count()
    with_docs = matter.members.filter(active=True, has_docs=True).count()
    matter.progress_pct = int(100 * with_docs / total) if total else 0
    matter.save(update_fields=["last_discovery_at", "progress_pct", "updated_at"])
    return len(seen)
