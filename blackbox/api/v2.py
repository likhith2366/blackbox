"""API for the simplified UI: alerts firing now, investigations in plain language, one-click investigate.

Everything here reuses the existing machinery (live_incident, the job queue, the summary built from saved runs);
it adds no investigation logic.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter(prefix="/api/v2")


def _srv():
    from blackbox.api import server
    return server


def _jira_record(run_id: str) -> Optional[dict]:
    p = _srv()._jira_record_path(run_id)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def _is_eval(rel: tuple[str, ...]) -> bool:
    """Evaluation and experiment batches (snapshot incidents), hidden unless asked for."""
    return not (rel[0].startswith("live_") or rel[0] == "ui_jobs" or rel[0].startswith("rehearsal"))


@router.get("/investigations")
def investigations(all: bool = False) -> list[dict]:
    from blackbox.reporting.summary import summarize
    srv = _srv()
    items = []
    since = srv.history_since()
    for p in srv.RUNS.rglob("output.json"):
        rel = p.relative_to(srv.RUNS).parts
        if rel[0].startswith(("_", "jira_filed")) or "snapshot_root" in rel or (not all and _is_eval(rel)):
            continue
        if p.stat().st_mtime < since:          # saved before the UI history was cleared
            continue
        run_id = srv._run_id(p)
        try:
            s = summarize(run_id, p.parent, srv.SNAPSHOTS, _jira_record(run_id))
        except Exception:                      # an unreadable or partial run is skipped, not shown broken
            continue
        if s.get("hidden"):
            continue
        s["saved_at"] = datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        items.append({k: s.get(k) for k in ("run_id", "state", "title", "severity", "when", "saved_at", "what_failed",
                                            "cause", "line", "live", "jira", "duration_s")})
    return sorted(items, key=lambda s: s.get("when") or s["saved_at"], reverse=True)


@router.get("/investigations/{run_id}")
def investigation(run_id: str) -> dict:
    from blackbox.reporting.summary import summarize
    srv = _srv()
    d = srv._run_dir(run_id)
    out = summarize(run_id, d, srv.SNAPSHOTS, _jira_record(run_id))
    key = out.get("related_ticket")
    if key:                                    # the ticket as Jira knows it now (a renamed project resolves old keys)
        try:
            from blackbox.connectors.jira import JiraConnector
            jc = JiraConnector(timeout=4)
            res = jc.get_ticket(key) if jc.configured else None
            if res and res.records:
                real = res.records[0].evidence_id.split(":", 1)[1]
                out["related_ticket"] = real
                out["related_ticket_url"] = f"{jc.base}/browse/{real}"
        except Exception:
            pass
    return out


CHECK_EVERY_S = 15
_WATCH: dict = {"result": None, "checked_at": 0.0, "thread": None}
_WATCH_LOCK = threading.Lock()


def _watch_loop() -> None:
    """Background checker: evaluates the alert rules every 15 s whether or not anyone has the page open.
    It only detects and remembers what is firing; it never starts an investigation or files anything."""
    while True:
        try:
            r = check_alerts()
            with _WATCH_LOCK:
                _WATCH["result"], _WATCH["checked_at"] = r, time.time()
        except Exception:                      # a failed check is retried on the next tick
            pass
        time.sleep(CHECK_EVERY_S)


def start_alert_watcher() -> None:
    if _WATCH["thread"] is None:
        t = threading.Thread(target=_watch_loop, name="alert-watcher", daemon=True)
        _WATCH["thread"] = t
        t.start()


@router.get("/alerts")
def alerts() -> dict:
    """What the background checker saw on its last check (at most ~15 s old); checks now if it is not running."""
    with _WATCH_LOCK:
        r, at = _WATCH["result"], _WATCH["checked_at"]
    if r is None or time.time() - at > 3 * CHECK_EVERY_S:
        r, at = check_alerts(), time.time()
    return {**r, "checked_at": datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "check_every_s": CHECK_EVERY_S, "watcher": _WATCH["thread"] is not None}


def check_alerts() -> dict:
    """Alert rules that fired in the last 10 minutes on the live stack (nothing is opened or saved)."""
    from blackbox.evidence.alert_rules import UI, rule_string
    from blackbox.evidence.live_incident import open_live_incident
    from blackbox.reporting.jira_bug import SYMPTOM
    from blackbox.connectors.prometheus import PrometheusMetrics
    now = time.time()
    since = datetime.fromtimestamp(now - 600, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    prom = PrometheusMetrics(timeout=3)
    try:                                       # one quick check first: no monitoring, no per-rule timeouts
        prom._get("/api/v1/query", {"query": "up"})
    except OSError:
        return {"monitoring": False, "alerts": []}
    out, reachable = [], True
    for rule in UI:
        svc, metric, op, thr, for_s, *floor = rule
        try:
            inc, timing = open_live_incident(svc, metric, op, thr, for_s, since=since, now=now, prom=prom,
                                             floor=floor[0] if floor else 0.0)
        except LookupError:
            continue
        except OSError:
            reachable = False
            break
        last_end = max((e["end"] for e in timing["episodes"]), default="")
        ended_ago = now - datetime.fromisoformat(last_end.replace("Z", "+00:00")).timestamp() if last_end else 1e9
        same = find_same_case(svc, metric, op, thr, for_s, floor[0] if floor else 0.0,
                              _ts(timing["first_fired_at"]), prom=prom)
        out.append({"rule": rule_string(rule), "service": svc, "symptom": SYMPTOM.get(metric, metric.replace("_", " ") + " high"),
                    "metric": metric, "condition": inc.alert.condition, "value": inc.alert.observed_value,
                    "since": timing["first_fired_at"], "ended": last_end or None, "firing": ended_ago < 30,
                    "investigation": ({k: same.get(k) for k in ("job_id", "status", "run_id")} if same else None)})
    # one alert per service and symptom (fixed and relative rules can both fire on the same metric)
    seen, unique = set(), []
    for a in sorted(out, key=lambda a: a["since"]):
        key = (a["service"], a["symptom"])
        if key not in seen:
            seen.add(key)
            unique.append(a)
    return {"monitoring": reachable, "alerts": unique}


SAME_CASE_S = 60          # two readings of the same alert start may differ by a few seconds (query step alignment)


def _ts(iso: str) -> float:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def _job_case(j: dict) -> Optional[tuple[str, str, float]]:
    """(service, metric, first firing time) of a live investigation that did not fail, else None. A job can finish
    while its investigation failed (e.g. the model connection dropped); that does not count as investigated."""
    import re
    req = j.get("request") or {}
    if req.get("mode") != "live_stack" or j.get("status") in ("failed", "cancelled"):
        return None
    m = re.match(r"([\w.-]+):(\w+)", (req.get("alert") or "").replace(" ", ""))
    timing = Path(j.get("dir") or "") / "incident_timing.json"
    if not m or not timing.exists():
        return None
    try:                                         # the job finished but its investigation ended in an error
        out = json.loads((timing.parent / "output.json").read_text(encoding="utf-8"))
        if out.get("status") == "failed" or (out.get("status") != "completed" and not out.get("report")):
            return None
    except (OSError, ValueError):
        pass                                     # still running: no output yet
    try:
        return m[1], m[2], _ts(json.loads(timing.read_text(encoding="utf-8"))["first_fired_at"])
    except (OSError, ValueError, KeyError):
        return None


def find_same_case(svc: str, metric: str, op: str, thr: float, for_s: int, floor: float, first_fired: float,
                   prom=None) -> Optional[dict]:
    """An earlier investigation of the same case, or None. Same case: same service and metric, and the alert has
    kept firing since the episode that investigation looked at (no quiet gap longer than the 5-minute lookback,
    the same chaining rule that opens live incidents)."""
    from blackbox.evidence.live_incident import open_live_incident
    srv = _srv()
    with srv.JOBS_LOCK:
        jobs = sorted(srv.JOBS.values(), key=lambda j: j["created"], reverse=True)
    for j in jobs:
        case = _job_case(j)
        if not case or case[:2] != (svc, metric):
            continue
        t = case[2]
        if abs(t - first_fired) <= SAME_CASE_S:
            return j
        if t < first_fired:                  # began earlier: same case only if it never stopped in between
            since = datetime.fromtimestamp(t - 120, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            try:
                _, timing = open_live_incident(svc, metric, op, thr, for_s, since=since, prom=prom, floor=floor)
            except (LookupError, OSError):
                continue
            if abs(_ts(timing["first_fired_at"]) - t) <= SAME_CASE_S:
                return j
    return None


class Investigate(BaseModel):
    rule: str                                  # an alert string from /alerts
    again: bool = False                        # investigate even if this case was already investigated


@router.post("/investigate", status_code=202)
def investigate(req: Investigate) -> dict:
    """Start an investigation of a firing alert with the development settings on the live stack. If the same case
    was already investigated (or is being investigated), that investigation is returned instead of a new one."""
    from blackbox.evidence.alert_rules import UI, rule_string
    from blackbox.evidence.live_incident import open_live_incident
    srv = _srv()
    rule = next((r for r in UI if rule_string(r) == req.rule.replace(" ", "")), None)
    if rule is not None and not req.again:
        svc, metric, op, thr, for_s, *floor = rule
        try:
            _, timing = open_live_incident(svc, metric, op, thr, for_s, floor=floor[0] if floor else 0.0)
            same = find_same_case(svc, metric, op, thr, for_s, floor[0] if floor else 0.0, _ts(timing["first_fired_at"]))
        except (LookupError, OSError):
            same = None                        # submit() reports why the alert cannot be opened
        if same:
            return {"job_id": same["job_id"], "status": same["status"], "run_id": same.get("run_id"), "existing": True}
    return srv.submit(srv.InvestigationRequest(mode="live_stack", alert=req.rule, settings="improved"))


@router.get("/jobs/{job_id}")
def job(job_id: str) -> dict:
    """A running investigation in plain steps."""
    srv = _srv()
    j = srv.get_job(job_id)
    words = {"get_metrics": "metrics", "search_logs": "logs", "search_traces": "traces", "get_trace": "traces",
             "list_deployments": "recent deployments", "search_commits": "code changes", "get_commit": "a code change",
             "get_build": "a build", "get_config": "configuration", "search_tickets": "Jira tickets",
             "get_ticket": "a Jira ticket"}
    steps = []
    for e in (srv.JOBS.get(job_id) or {}).get("events", []):
        kind, data = e.get("type"), e.get("data") or {}
        if kind == "round":
            looked = list(dict.fromkeys(words.get((q or {}).get("tool", ""), (q or {}).get("tool", ""))
                                        for q in data.get("tool_requests") or []))
            text = (f"Step {data.get('round')}: looked at " + ", ".join(looked)) if looked else \
                f"Step {data.get('round')}: thinking"
        else:
            text = {"queued": "Waiting to start", "waiting_gpu": "Waiting for the GPU", "started": "Started",
                    "report": "Writing the report", "completed": "Finished", "failed": "Stopped with an error",
                    "cancelled": "Cancelled"}.get(kind)
        if text and (not steps or steps[-1] != text):
            steps.append(text)
    return {"job_id": job_id, "status": j.get("status"), "run_id": j.get("run_id"), "error": j.get("error"),
            "steps": steps}


@router.post("/history/clear")
def clear_history() -> dict:
    """Start the UI clean: hide every investigation and conversation saved before now. Deletes nothing."""
    srv = _srv()
    since = time.time()
    srv.HISTORY_MARK.write_text(json.dumps({"since": since}), encoding="utf-8")
    return {"since": since}


@router.get("/rules")
def rules() -> list[dict]:
    """The alert rules the UI can investigate, in plain words."""
    from blackbox.evidence.alert_rules import UI, rule_string
    from blackbox.reporting.jira_bug import SYMPTOM
    from blackbox.reporting.summary import plain_alert
    out = []
    for rule in UI:
        svc, metric, op, thr, for_s, *floor = rule
        cond = (f"{metric} > {thr:g}x its 30-min median (and > {floor[0]:g}) for {for_s}s" if op == "x>"
                else f"{metric} {op} {thr:g} for {for_s}s")
        out.append({"rule": rule_string(rule), "service": svc, "symptom": SYMPTOM.get(metric, metric.replace("_", " ")),
                    "description": plain_alert(cond)})
    return out
