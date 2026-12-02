"""PACER billing math + Receipt persistence."""
import math
from decimal import Decimal

from collector.models import Receipt


def pages_from_bytes(b):
    return max(1, math.ceil(b / 4320))


def report_cost(b):
    return round(min(pages_from_bytes(b), 30) * 0.10, 2)


def estimate_docket_bytes(entry_count):
    return 5200 + entry_count * 900


def search_cost(n_results):
    return round(max(1, math.ceil(n_results / 54)) * 0.10, 2)


def doc_cost(pages=12):
    return min(3.0, round(pages * 0.10, 2))


def record_receipt(case_key, label, amount, kind, *, session=None, force=False):
    """Record a charge. PACER kinds respect waiver hard-lock when session is passed."""
    from .settings_store import pacer_lock_status

    amt = float(amount)
    note = None
    if session and kind != "courtlistener" and not force:
        status = pacer_lock_status(session)
        if status["locked"]:
            label = f"{label} (waiver locked — $0)"
            amt = 0.0
            note = "pacer_locked"
        elif status["mode"] in ("quarter", "year"):
            remaining = status["cap"] - status["total"]
            if amt > remaining > 0:
                label = f"{label} (capped at ${remaining:.2f} waiver remaining)"
                amt = round(remaining, 2)
            elif remaining <= 0:
                label = f"{label} (waiver locked — $0)"
                amt = 0.0
                note = "pacer_locked"

    receipt = Receipt.objects.create(
        case_key=case_key or None,
        label=label,
        amount=Decimal(str(amt)),
        kind=kind,
    )
    return {"amount": amt, "note": note, "receipt": receipt}


def billing_total(session=None):
    from django.db.models import Sum

    from .settings_store import get_settings, pacer_period_total

    if session:
        lock = get_settings(session)["pacer_lock"]
        total, _, _ = pacer_period_total(lock)
        return total
    agg = Receipt.objects.aggregate(total=Sum("amount"))
    return float(agg["total"] or 0)


def billing_cap(session):
    from .settings_store import PACER_WAIVER_CAP, get_settings

    if get_settings(session)["pacer_lock"] == "none":
        return None
    return PACER_WAIVER_CAP
