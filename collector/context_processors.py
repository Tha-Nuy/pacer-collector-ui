from collector.services.courtlistener_counters import get_counters


def recap_counters(request):
    snap = get_counters().snapshot()
    qm, qh, qd = snap["queries"]
    dm, dh, dd = snap["downloads"]
    from datetime import datetime
    as_of = datetime.fromtimestamp(snap["as_of"])
    return {
        "cl_q_min": qm, "cl_q_hour": qh, "cl_q_day": qd,
        "cl_d_min": dm, "cl_d_hour": dh, "cl_d_day": dd,
        "cl_counters_as_of": as_of,
    }
