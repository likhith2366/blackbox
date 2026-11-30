"""Plain-language summary of one investigation, for the UI: what failed, why, how to fix it, and what to look at.

Built only from the saved run files (output.json, incident.json, provenance.json), never from answer files
(truth.json). The cause and mechanism are the model's words, unchanged; the title, the fix and the explanations
of failures are derived deterministically (the same rules as the Jira ticket).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

from blackbox.reporting import jira_bug

FAILURE_TEXT = [
    (re.compile(r"cuda error: out of memory|out of memory", re.I),
     "The computer ran out of memory while the model was answering. Close other applications and investigate again."),
    (re.compile(r"model timeout", re.I),
     "The model took too long to answer (the GPU was probably too hot or busy). Let it cool down and try again."),
    (re.compile(r"connection refused|not reachable|max retries exceeded", re.I),
     "The model server (Ollama) was not reachable. Start Ollama and try again."),
    (re.compile(r"cancel", re.I), "The investigation was cancelled."),
]
SOURCE_LABEL = {"logs": "Log", "metrics": "Metric", "traces": "Trace", "deployments": "Deployment", "builds": "Build",
                "commits": "Commit", "configs": "Config", "tickets": "Ticket"}


METRIC_WORDS = {"error_rate": "Error rate", "latency_p95_ms": "Response time (p95)", "latency_p50_ms": "Response time",
                "db_query_p95_ms": "Database query time (p95)", "db_pool_wait_p95_ms": "Wait for a database connection (p95)",
                "error_logs_per_s": "Errors written to the logs"}


def plain_alert(condition: str) -> str:
    """'error_rate > 0.1 for 15s' -> 'Error rate above 10% for 15 s'; relative rules in words."""
    c = condition or ""
    m = re.match(r"(\w+) > ([\d.]+)x its 30-min median \(and > ([\d.]+)\) for (\d+)s", c)
    if m:
        what = METRIC_WORDS.get(m.group(1), m.group(1).replace("_", " "))
        unit = " ms" if m.group(1).endswith("_ms") else ""
        return f"{what} more than {m.group(2)}× its normal level (and above {m.group(3)}{unit}) for {m.group(4)} s"
    m = re.match(r"(\w+) ([<>]) ([\d.]+) for (\d+)s", c)
    if m:
        what = METRIC_WORDS.get(m.group(1), m.group(1).replace("_", " "))
        val = f"{float(m.group(3)) * 100:g}%" if m.group(1) == "error_rate" else \
            (f"{m.group(3)} ms" if m.group(1).endswith("_ms") else
             f"{float(m.group(3)) * 60:g} per minute" if m.group(1).endswith("_per_s") else m.group(3))
        return f"{what} {'above' if m.group(2) == '>' else 'below'} {val} for {m.group(4)} s"
    return c


def _plain_failure(error: str) -> str:
    for pat, text in FAILURE_TEXT:
        if pat.search(error or ""):
            return text
    return "The investigation stopped with an error before it could report. Technical details below."


def _why_no_cause(output: dict) -> list[str]:
    """Why no cause was reported, from the gate's refusals (worded for people)."""
    syn = (output.get("context") or {}).get("synthesis") or {}
    reasons = [str(r) for r in syn.get("refused") or []]
    if syn.get("error"):
        reasons.insert(0, f"the final analysis step failed: {syn['error']}")
    out = []
    for r in reasons:
        r = re.sub(r"^s\d+: ", "", r)
        if "change evidence missing" in r:
            out.append("A hypothesis blamed a change, but no deployment, commit or build of that service was found.")
        elif "mechanism evidence missing" in r:
            out.append("A hypothesis had no record showing how the fault works (a diff, a config, or a specific log).")
        elif "runtime effect missing" in r:
            out.append("A hypothesis had no log, trace or metric showing the failure it claimed.")
        elif "outside the incident window" in r:
            out.append("A hypothesis blamed a change that happened before this incident started.")
        elif "component ambiguous" in r:
            out.append("A hypothesis did not say which single service caused the fault.")
        elif "model timeout" in r:
            out.append("The final analysis step took too long (the GPU was busy or hot).")
        else:
            out.append(r[:200])
    return list(dict.fromkeys(out)) or ["BlackBox did not find enough evidence to name a cause it could support."]


def _evidence(cited: list[dict]) -> list[dict]:
    out, seen = [], set()
    for r in cited:
        text = jira_bug._excerpt(r)
        if (r.get("source"), r.get("service"), text) in seen:
            continue                           # the same series or line cited twice
        seen.add((r.get("source"), r.get("service"), text))
        if len(out) >= 8:
            break
        out.append({"id": r.get("evidence_id"), "kind": SOURCE_LABEL.get(r.get("source", ""), r.get("source", "")),
                    "service": r.get("service") or "", "time": r.get("event_time") or "", "text": text})
    return out


def _change(cited: list[dict]) -> Optional[dict]:
    deploy = next((r for r in cited if r.get("source") == "deployments"), None)
    build = next((r for r in cited if r.get("source") == "builds"), None)
    commit = next((r for r in cited if r.get("source") == "commits"), None)
    if not (deploy or build or commit):
        return None
    settings = None
    if deploy:
        m = re.search(r"settings changed vs the previous deployment of this service: (.+)$", deploy.get("content") or "")
        settings = m.group(1) if m else None
    return {
        "service": (deploy or commit or build).get("service"),
        "version": deploy.get("version") if deploy else None,
        "deploy": deploy.get("evidence_id").split(":", 1)[1] if deploy else None,
        "build": build.get("evidence_id").split(":", 1)[1] if build else None,
        "commit": commit.get("evidence_id").split(":", 1)[1] if commit else None,
        "commit_title": commit.get("title") if commit else None,
        "settings_changed": settings,
        "lines": [{"file": p, "changes": ch} for p, ch in jira_bug.diff_changes(commit.get("content") or "")] if commit else [],
        "code_check": [f for _, f in jira_bug.code_check_findings([commit])] if commit else [],
    }


def summarize(run_id: str, run_dir: Path, snapshots: Optional[Path] = None,
              jira_record: Optional[dict] = None) -> dict:
    out = json.loads((run_dir / "output.json").read_text(encoding="utf-8"))
    status = out.get("status")
    if status in ("no_alert", "no_traffic"):
        return {"run_id": run_id, "state": "no_alert", "title": "No alert fired", "hidden": True}
    output, incident, prov = jira_bug.load_run(run_dir, snapshots)
    alert = (incident or {}).get("alert") or {}
    rep = output.get("report") or {}
    t = jira_bug.build(run_id, output, incident, prov)
    seen = output.get("evidence_seen") or []
    by_id = {r.get("evidence_id"): r for r in seen}
    diagnosed = t["diagnosed"]
    top = (rep.get("ranked_causes") or [{}])[0] if diagnosed else {}
    cited = [by_id[i] for i in top.get("evidence_ids", []) if i in by_id]
    gate = ((output.get("context") or {}).get("synthesis") or {}).get("gate") or ""
    for i in re.findall(r"'([^']+)'", gate) if diagnosed and " supported:" in gate else []:
        if i in by_id and by_id[i] not in cited and len(cited) < 12:
            cited.append(by_id[i])
    if status == "failed" or (status != "completed" and not rep):
        state = "failed"
    elif diagnosed:
        state = "cause_found"
    else:
        state = "no_cause"
    sig = jira_bug._signal(alert)
    result = {
        "run_id": run_id,
        "state": state,
        "title": t["summary"] if state != "failed" else
        f"[{jira_bug.severity(alert, cited)}] {alert.get('service', '?')}: "
        f"{jira_bug.SYMPTOM.get(sig, 'alert')} — investigation failed",
        "severity": jira_bug.severity(alert, cited),
        "incident_id": output.get("incident_id"),
        "when": alert.get("fired_at"),
        "what_failed": {
            "service": alert.get("service"),
            "symptom": jira_bug.SYMPTOM.get(sig, (sig or "alert").replace("_", " ") + " high"),
            "alert": plain_alert(alert.get("condition") or ""),
            "rule": alert.get("condition"),
            "value": alert.get("observed_value"),
            "fired_at": alert.get("fired_at"),
        },
        "duration_s": output.get("wall_seconds"),
        "live": (incident or {}).get("environment", "").endswith("(live)") or str(output.get("incident_id", "")).startswith("LIVE-"),
        "jira": jira_record,
    }
    result["line"] = None
    if state == "cause_found":
        result["cause"] = {"service": top.get("component"), "explanation": top.get("mechanism"),
                           "confidence": top.get("confidence")}
        result["change"] = _change(cited)
        result["fix"] = jira_bug.suggested_fix(rep, seen, cited)
        result["evidence"] = _evidence(cited)
        result["related_ticket"] = t["related"][0] if t["related"] else None
    elif state == "no_cause":
        result["why_no_cause"] = _why_no_cause(output)
        result["line"] = "BlackBox could not support a cause with the evidence: " + result["why_no_cause"][0][0].lower() + result["why_no_cause"][0][1:]
        result["next_step"] = rep.get("next_check") or None
    else:
        result["failure"] = _plain_failure(output.get("error") or "")
        result["line"] = result["failure"]
        result["error"] = (output.get("error") or "")[:400]
    return result
