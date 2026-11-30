"""The alert rules for the live demo shop, shared by the fault sweep and the UI.

Each rule is (service, metric, op, threshold, for_s[, floor]). op '>'/'<' is a fixed threshold; 'x>' is relative:
above `threshold` times the metric's own 30-minute median and above `floor` (see live_incident.relative).
"""
from __future__ import annotations

# what users feel: checkout errors and slowness
STANDARD = [("checkout-svc", "error_rate", ">", 0.10, 15), ("checkout-svc", "latency_p95_ms", ">", 1500.0, 15)]
# --alerts extended: fixed latency SLOs of both services and fixed database thresholds (added after observing faults)
EXTENDED = STANDARD + [("payment-svc", "latency_p95_ms", ">", 1000.0, 30), ("checkout-svc", "latency_p95_ms", ">", 1000.0, 30),
                       ("payment-svc", "error_rate", ">", 0.10, 15),
                       ("payment-svc", "db_query_p95_ms", ">", 200.0, 30),
                       ("payment-svc", "db_pool_wait_p95_ms", ">", 200.0, 30)]
# --alerts relative: standard alerts plus every latency and database metric at > 5x its own baseline (and a floor)
RELATIVE = STANDARD + [(svc, m, "x>", 5.0, 30, floor) for svc in ("checkout-svc", "payment-svc")
                       for m, floor in (("latency_p95_ms", 300.0), ("db_query_p95_ms", 50.0),
                                        ("db_pool_wait_p95_ms", 50.0)) if svc == "payment-svc" or m == "latency_p95_ms"]
# errors written to the logs (each service publishes the rate of its ERROR log lines as error_logs_per_s): catches
# failures that never show in the request metrics above, e.g. a broken cart action or problems the web shop reports
LOGS = [(svc, "error_logs_per_s", ">", 0.2, 30) for svc in ("checkout-svc", "payment-svc")]
# the UI watches the relative set, payment-svc errors (a failing payment service is worth a page by itself) and
# errors in the logs
UI = RELATIVE + [("payment-svc", "error_rate", ">", 0.10, 15)] + LOGS


def rule_string(rule: tuple) -> str:
    """The alert string the API accepts: 'svc:metric>0.1:15' or 'svc:metric>5x@50:30'."""
    svc, metric, op, thr, for_s, *floor = rule
    if op == "x>":
        return f"{svc}:{metric}>{thr:g}x@{(floor[0] if floor else 0):g}:{for_s}"
    return f"{svc}:{metric}{op}{thr:g}:{for_s}"
