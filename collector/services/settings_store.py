"""Session-backed app settings (bypass CL, PACER waiver lock, CL tier caps)."""

CL_TIERS = {
    "free": {
        "label": "Free",
        "limits": "day",
        "queries_day": 100,
        "downloads_day": 20,
        "description": "100 API queries / day · 20 downloads / day",
    },
    "edu": {
        "label": "EDU Membership",
        "limits": "minute_hour",
        "queries_min": 20,
        "queries_hour": 1000,
        "downloads_day": None,
        "description": "Free Law Project EDU — 20 requests/min · 1,000 requests/hour",
        "note": (
            "REST API + MCP access for academic research. "
            "Community support from Free Law Project. No cost."
        ),
    },
    "standard": {
        "label": "Standard",
        "limits": "day",
        "queries_day": 5000,
        "downloads_day": 500,
        "description": "5,000 API queries / day · 500 downloads / day",
    },
    "research": {
        "label": "Research",
        "limits": "day",
        "queries_day": 10000,
        "downloads_day": 2000,
        "description": "10,000 API queries / day · 2,000 downloads / day",
    },
    "unlimited": {
        "label": "Unlimited (dev)",
        "limits": "none",
        "queries_day": None,
        "downloads_day": None,
        "description": "No hard cap (local dev only)",
    },
}

PACER_LOCK_OPTIONS = {
    "none": {"label": "Off", "description": "No hard cap — meter shows all-time total"},
    "quarter": {"label": "$30 / calendar quarter", "description": "Hard stop on PACER charges after $30 in the current quarter"},
    "year": {"label": "$30 / calendar year", "description": "Hard stop on PACER charges after $30 in the current year"},
}

PACER_WAIVER_CAP = 30.0
SESSION_KEY = "app_settings"

DEFAULTS = {
    "bypass_courtlistener": False,
    "pacer_lock": "quarter",
    "cl_tier": "edu",
    "cases_root": "",
    "enrich_attachments": False,
}


def _defaults():
    return dict(DEFAULTS)


def get_settings(session):
    raw = session.get(SESSION_KEY)
    if not isinstance(raw, dict):
        return _defaults()
    out = _defaults()
    out.update({k: raw[k] for k in DEFAULTS if k in raw})
    if out["pacer_lock"] not in PACER_LOCK_OPTIONS:
        out["pacer_lock"] = "none"
    if out["cl_tier"] not in CL_TIERS:
        out["cl_tier"] = "free"
    return out


def save_settings(session, data):
    current = get_settings(session)
    if "bypass_courtlistener" in data:
        current["bypass_courtlistener"] = bool(data["bypass_courtlistener"])
    if data.get("pacer_lock") in PACER_LOCK_OPTIONS:
        current["pacer_lock"] = data["pacer_lock"]
    if data.get("cl_tier") in CL_TIERS:
        current["cl_tier"] = data["cl_tier"]
    if "cases_root" in data:
        current["cases_root"] = (data.get("cases_root") or "").strip()
    if "enrich_attachments" in data:
        current["enrich_attachments"] = bool(data["enrich_attachments"])
    session[SESSION_KEY] = current
    session.modified = True
    return current


def should_bypass_cl(session):
    s = get_settings(session)
    if s["bypass_courtlistener"]:
        return True
    return bool(session.get("skip_courtlistener"))


def cl_tier_info(session):
    return CL_TIERS[get_settings(session)["cl_tier"]]


def cl_tier_limits(session):
    tier = cl_tier_info(session)
    return tier.get("queries_day"), tier.get("downloads_day")


def _tier_block_reason(tier, status):
    if tier.get("limits") == "minute_hour":
        return (
            f"CourtListener EDU rate limit reached "
            f"({status['queries_min']}/{status['queries_min_limit']} req/min, "
            f"{status['queries_hour']}/{status['queries_hour_limit']} req/hour)"
        )
    if status.get("queries_limit"):
        return (
            f"CourtListener tier daily limit reached "
            f"({status['queries_day']}/{status['queries_limit']} queries, "
            f"{status['downloads_day']}/{status['downloads_limit']} downloads)"
        )
    return "CourtListener tier limit reached"


def cl_tier_status(session, counters_snapshot):
    tier = cl_tier_info(session)
    q_min, q_hour, q_day = counters_snapshot["queries"]
    d_min, d_hour, d_day = counters_snapshot["downloads"]

    status = {
        "locked": False,
        "limit_mode": tier.get("limits", "day"),
        "tier_note": tier.get("note", ""),
        "queries_min": q_min,
        "queries_hour": q_hour,
        "queries_day": q_day,
        "downloads_min": d_min,
        "downloads_hour": d_hour,
        "downloads_day": d_day,
        "queries_limit": None,
        "queries_min_limit": None,
        "queries_hour_limit": None,
        "downloads_limit": None,
    }

    mode = tier.get("limits", "day")
    if mode == "none":
        return status
    if mode == "minute_hour":
        qml, qhl = tier["queries_min"], tier["queries_hour"]
        status["queries_min_limit"] = qml
        status["queries_hour_limit"] = qhl
        status["locked"] = q_min >= qml or q_hour >= qhl
        return status

    q_lim, d_lim = tier.get("queries_day"), tier.get("downloads_day")
    status["queries_limit"] = q_lim
    status["downloads_limit"] = d_lim
    if q_lim is not None:
        status["locked"] = q_day >= q_lim or (d_lim is not None and d_day >= d_lim)
    return status


def _period_bounds(pacer_lock):
    from datetime import datetime
    from django.utils import timezone

    now = timezone.now()
    if pacer_lock == "year":
        start = now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        label = f"calendar year {now.year}"
    elif pacer_lock == "quarter":
        q = (now.month - 1) // 3
        start_month = q * 3 + 1
        start = now.replace(month=start_month, day=1, hour=0, minute=0, second=0, microsecond=0)
        label = f"Q{q + 1} {now.year}"
    else:
        return None, None
    return start, label


def pacer_period_total(pacer_lock):
    from decimal import Decimal
    from django.db.models import Sum

    from collector.models import Receipt

    if pacer_lock not in ("quarter", "year"):
        agg = Receipt.objects.exclude(kind="courtlistener").aggregate(t=Sum("amount"))
        return float(agg["t"] or 0), "all time", None

    start, label = _period_bounds(pacer_lock)
    agg = (
        Receipt.objects.filter(timestamp__gte=start)
        .exclude(kind="courtlistener")
        .aggregate(t=Sum("amount"))
    )
    return float(agg["t"] or 0), label, start


def pacer_lock_status(session):
    lock = get_settings(session)["pacer_lock"]
    total, label, _ = pacer_period_total(lock)
    locked = lock in ("quarter", "year") and total >= PACER_WAIVER_CAP
    return {
        "mode": lock,
        "total": total,
        "cap": PACER_WAIVER_CAP,
        "label": label,
        "locked": locked,
        "pct": min(100, (total / PACER_WAIVER_CAP) * 100) if lock != "none" else 0,
    }
