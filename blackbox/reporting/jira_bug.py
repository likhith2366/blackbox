"""File a finished BlackBox investigation to Jira as a Bug (a user action after the run, outside the investigator).

The investigator stays read-only: its tools and the Jira connector in blackbox/connectors/jira.py only read. This
module runs only when a person asks for it (the "File to Jira" button, or `python -m blackbox.reporting.jira_bug`).
It builds the ticket from the saved run alone, so it says nothing the run did not find:

- Problem: the alert and incident window.
- Root cause: the report's top cause (component, mechanism, confidence) and the causal check result.
- Change chain: the cited deployment, build and commit records, with the changed lines of the commit diff.
- Evidence: every record the top cause cites (id, source, service, time, excerpt).
- Related ticket: ticket keys named in the cited commits (for example "DEMO-9: ..."), linked as "Relates".
- Suggested fix: derived from the cited records (roll back the cited deployment to the previous one of that
  service seen in the evidence; revert or correct the cited commit's changed lines; or restore a stopped service),
  plus the model's own suggestion if it made one. Always marked untested.
- Other possibilities and open questions, then provenance (run id, revision, model).

An abstained run is filed as "no reliable root cause", never with a guessed cause. Each run is filed once: the
issue key is kept in runs/jira_filed/<run id>.json (the run directory itself is not touched).
"""
from __future__ import annotations

import base64
import json
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from blackbox.connectors.jira import setting

TIMEOUT_S = 20.0
CHANGE_SOURCES = ("deployments", "builds", "commits", "configs")
TICKET_KEY = re.compile(r"\b([A-Z][A-Z0-9]+-\d+)\b")
STOP_WORDS = re.compile(r"shut ?down|stopp(ed|ing)|exited|killed|terminated", re.I)


# ------------------------------------------------------------------ building the ticket
def _short(s: Any, n: int) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _diff_lines(content: str, limit: int = 14) -> list[str]:
    out = []
    for line in content.splitlines():
        if (line.startswith("+") or line.startswith("-")) and not line.startswith(("+++", "---")):
            out.append(line.rstrip())
            if len(out) >= limit:
                break
    return out


_ASSIGN = re.compile(r"^\s*([A-Za-z_][\w.]*)\s*[=:]\s*(.+?)\s*,?$")


def diff_changes(content: str) -> list[tuple[str, list[str]]]:
    """Per changed file: readable changes. 'NAME = old' / 'NAME = new' pairs become 'NAME: old -> new';
    other changed lines are kept as '- line' / '+ line'. Files that only hold a version number are skipped."""
    files: list[tuple[str, list[str], list[str]]] = []
    for line in content.splitlines():
        if line.startswith("diff --git "):
            files.append((line.split(" b/", 1)[-1], [], []))
        elif files and line.startswith("-") and not line.startswith("---"):
            files[-1][1].append(line[1:].strip())
        elif files and line.startswith("+") and not line.startswith("+++"):
            files[-1][2].append(line[1:].strip())
    out = []
    for path, old, new in files:
        if path.endswith("VERSION"):
            continue
        o = {m.group(1): m.group(2) for m in map(_ASSIGN.match, old) if m}
        n = {m.group(1): m.group(2) for m in map(_ASSIGN.match, new) if m}
        changes = [f"{k}: {o[k]} -> {n[k]}" for k in o if k in n and o[k] != n[k]]
        changes += [f"- {x}" for x in old if not (_ASSIGN.match(x) and _ASSIGN.match(x).group(1) in n)]
        changes += [f"+ {x}" for x in new if not (_ASSIGN.match(x) and _ASSIGN.match(x).group(1) in o)]
        if changes:
            out.append((path, changes[:12]))
    return out


def _excerpt(r: dict) -> str:
    """Title, plus the error/reason field of a structured log line, or a metric's range."""
    title = r.get("title") or ""
    extra = ""
    if r.get("source") == "metrics":
        m = re.search(r"min=([\d.]+) max=([\d.]+)", r.get("content") or "")
        if m:
            extra = f"between {float(m.group(1)):g} and {float(m.group(2)):g} in the window"
    if r.get("source") == "logs":
        try:
            obj = json.loads(r.get("content") or "")
            extra = obj.get("error") or obj.get("reason") or ""
        except (ValueError, AttributeError):
            pass
    return _short(f"{title} — {extra}" if extra else (title or r.get("content")), 160)


def _gate_text(gate: Optional[str]) -> str:
    if not gate:
        return "not recorded for this run"
    if " supported:" in gate:
        timing = re.search(r"timing=(\S+)", gate)
        change = "change=-" not in gate
        return ("accepted: the cause is backed by " + ("a cited change record, " if change else "")
                + "a record showing the mechanism and a runtime record showing the effect"
                + ("" if change else " (no code or deployment change involved)")
                + (f"; timing {timing.group(1)}" if timing and timing.group(1) != "n/a" else ""))
    return _short(gate, 300)


def _attr(rec: dict, key: str) -> str:
    m = re.search(rf"\b{key}=(\S+)", rec.get("content") or "")
    return m.group(1) if m else ""


def _previous_deployment(seen: list[dict], deploy: dict) -> Optional[dict]:
    """The deployment of the same service immediately before this one (as seen in the evidence)."""
    svc, t = deploy.get("service"), deploy.get("event_time") or ""
    earlier = [r for r in seen if r.get("source") == "deployments" and r.get("service") == svc
               and (r.get("event_time") or "") < t and "status=succeeded" in (r.get("content") or "")]
    return max(earlier, key=lambda r: r.get("event_time") or "") if earlier else None


_SETTINGS = re.compile(r"settings changed vs the previous deployment of this service: (.+)$")


_LEAK = re.compile(r"possible resource leak in (?P<path>\S+), function (?P<fn>\w+): the added line `(?P<exit>[^`]+)` "
                   r"\(line (?P<line>\d+)\) returns after `(?P<acq>[^`]+)` without `(?P<rel>[^`]+)`")


def code_check_findings(cited: list[dict]) -> list[tuple[str, str]]:
    """(commit id, finding) for each automated code-check line carried by a cited commit record."""
    out = []
    for r in cited:
        if r.get("source") != "commits":
            continue
        text = r.get("content") or ""
        if "AUTOMATED CODE CHECK" not in text:
            continue
        block = text.split("AUTOMATED CODE CHECK", 1)[1].split("\n\n", 1)[0]
        out += [(r["evidence_id"], ln[2:].strip()) for ln in block.splitlines() if ln.startswith("- ")]
    return out


def suggested_fix(report: dict, seen: list[dict], cited: list[dict]) -> list[str]:
    """Remedies that follow from the cited records. Nothing here is invented: each line names a cited record."""
    top = (report.get("ranked_causes") or [{}])[0]
    comp = top.get("component", "")
    out = []
    for cid, finding in code_check_findings(cited):
        m = _LEAK.search(finding)
        if m:
            out.append(f"Release the resource on the new exit path: call `{m['rel']}` before `{m['exit']}` in "
                       f"{m['fn']} ({m['path']} line {m['line']}), or move the release into a `finally:` block "
                       f"(from the automated code check on {cid}).")
    for d in [r for r in cited if r.get("source") == "deployments"]:
        settings = _SETTINGS.search(d.get("content") or "")
        if settings:
            undo = [re.sub(r"^(\S+): (.+?) -> .+$", r"\1 back to \2", c.strip()) for c in settings.group(1).split(";")]
            out.append(f"Undo the settings change made by {d['evidence_id']}: set {', '.join(undo)}, then restart "
                       f"{d.get('service')} (same build; no code change is involved).")
            continue
        prev = _previous_deployment(seen, d)
        if prev and prev.get("version") != d.get("version"):
            out.append(f"Roll back {d.get('service')} from {d.get('version')} ({d['evidence_id']}) to "
                       f"{prev.get('version')}, the deployment before it ({prev['evidence_id']}, "
                       f"build {_attr(prev, 'build') or '?'}).")
        elif not prev:
            out.append(f"Roll back {d.get('service')} to the version deployed before {d.get('version')} "
                       f"({d['evidence_id']}).")
    for c in [r for r in cited if r.get("source") == "commits"]:
        files = ", ".join(p for p, _ in diff_changes(c.get("content") or ""))
        out.append(f"Revert or correct commit {c['evidence_id'].split(':', 1)[-1]} (\"{_short(c.get('title'), 90)}\")"
                   + (f" in {files}." if files else "."))
    for c in [r for r in cited if r.get("source") == "configs"]:
        out.append(f"Restore the previous value of the configuration in {c['evidence_id']} ({_short(c.get('title'), 80)}).")
    if not out and any(STOP_WORDS.search((r.get("content") or "") + " " + (r.get("title") or "")) for r in cited
                       if r.get("source") == "logs" and r.get("service") and r.get("service") in comp):
        out.append(f"Restore {comp}: the cited logs show it was stopped. Start it again, then confirm who requested "
                   f"the stop and why before closing.")
    if report.get("suggested_fix"):
        out.append(f"Model suggestion: {report['suggested_fix']}")
    if not out:
        out.append(f"No remedy follows directly from the cited records. Investigate {comp or 'the component'} "
                   f"as described in the root cause.")
    return out


def related_tickets(cited: list[dict], project: Optional[str] = None) -> list[str]:
    """Ticket keys named in the cited change records (and cited tickets). Keys are kept as written: a project whose
    key was renamed still answers to its old keys, and filing resolves each key and drops any that does not exist."""
    keys = []
    for r in cited:
        if r.get("source") == "commits":
            text = (r.get("title") or "") + "\n" + "\n".join((r.get("content") or "").splitlines()[:3])
            keys += TICKET_KEY.findall(text)
        if (r.get("evidence_id") or "").startswith("jira:"):
            keys.append(r["evidence_id"].split(":", 1)[1])
    return list(dict.fromkeys(keys))


# ------------------------------------------------------------------ the title, as an engineer would write it
SYMPTOM = {"error_rate": "requests failing", "latency_p95_ms": "slow responses", "latency_p50_ms": "slow responses",
           "db_query_p95_ms": "slow database queries", "db_pool_wait_p95_ms": "waiting for database connections",
           "error_logs_per_s": "errors in logs"}


def _signal(alert: dict) -> str:
    return alert.get("signal") or (alert.get("condition") or "").split(" ")[0]


def severity(alert: dict, cited: list[dict]) -> str:
    """SEV1: a service is down or most requests fail. SEV2: a share of requests fail. SEV3: slowness only."""
    signal, value = _signal(alert), alert.get("observed_value")
    stopped = any(r.get("source") == "logs" and STOP_WORDS.search((r.get("title") or "") + " " + (r.get("content") or ""))
                  for r in cited)
    if signal == "error_rate":
        return "SEV1" if stopped or (isinstance(value, (int, float)) and value >= 0.5) else "SEV2"
    if signal == "error_logs_per_s":                 # something is failing for users, but requests still answer
        return "SEV2"
    return "SEV3"


def _cause_phrase(top: dict, cited: list[dict], related: list[str]) -> str:
    comp = top.get("component", "")
    for d in [r for r in cited if r.get("source") == "deployments"]:
        m = re.search(r"settings changed vs the previous deployment of this service: (.+)$", d.get("content") or "")
        if m:
            changes = [re.sub(r"^(\S+): \S.* -> (.+)$", r"\1=\2", c.strip()) for c in m.group(1).split(";")]
            return f"{d.get('service')} restarted with {', '.join(changes)}"
    commits = [r for r in cited if r.get("source") == "commits"]
    deploys = [r for r in cited if r.get("source") == "deployments"]
    what = ""
    if commits:
        what = TICKET_KEY.sub("", commits[0].get("title") or "").strip(" :-")
    if deploys:
        d = deploys[0]
        return f"{d.get('service')} {d.get('version')} release" + (f" ({what})" if what else "")
    if commits:
        return f"{comp} change: {what}"
    if any(r.get("source") == "logs" and STOP_WORDS.search((r.get("title") or "") + " " + (r.get("content") or ""))
           for r in cited if r.get("service") and r.get("service") in comp):
        by_op = any("operator" in (r.get("content") or "") for r in cited)
        return f"{comp} stopped" + (" by an operator" if by_op else "")
    return f"{comp}: {_short(top.get('mechanism'), 70)}"


def title(alert: dict, top: dict, cited: list[dict], related: list[str], diagnosed: bool) -> str:
    svc = alert.get("service", "?")
    sig = _signal(alert)
    symptom = f"{svc}: {SYMPTOM.get(sig, (sig or 'alert').replace('_', ' ') + ' high')}"
    sev = severity(alert, cited)
    if not diagnosed:
        return f"[{sev}] {symptom} — cause not identified yet"
    return _short(f"[{sev}] {symptom} — caused by {_cause_phrase(top, cited, related)}", 250)


def build(run_id: str, output: dict, incident: Optional[dict], provenance: Optional[dict] = None,
          project: Optional[str] = None) -> dict:
    """The ticket as data: summary, labels, related keys, and sections (title, kind, content) for ADF/markdown."""
    rep = output.get("report") or {}
    seen = output.get("evidence_seen") or []
    by_id = {r.get("evidence_id"): r for r in seen}
    alert = (incident or {}).get("alert") or {}
    diagnosed = rep.get("status") == "diagnosis" and rep.get("ranked_causes")
    top = (rep.get("ranked_causes") or [{}])[0] if diagnosed else {}
    cited = [by_id[i] for i in top.get("evidence_ids", []) if i in by_id]
    gate = ((output.get("context") or {}).get("synthesis") or {}).get("gate") or ""
    if diagnosed and " supported:" in gate:      # records the causal check used for the accepted cause
        for i in re.findall(r"'([^']+)'", gate):
            if i in by_id and by_id[i] not in cited and len(cited) < 12:
                cited.append(by_id[i])
    related_keys = related_tickets(cited)
    summary = title(alert, top, cited, related_keys, bool(diagnosed))
    sections: list[dict] = []
    sections.append({"title": "Problem", "kind": "kv", "content": [
        ("Severity", f"{severity(alert, cited)} (SEV1: service down or most requests failing; SEV2: some requests "
                     f"failing; SEV3: slowness)"),
        ("Alert", f"{alert.get('title', '')} — {alert.get('condition', '')}"),
        ("Service alerting", alert.get("service", "?")),
        ("Fired at", alert.get("fired_at", "?")),
        ("Incident", f"{output.get('incident_id')} (window {(incident or {}).get('window_start', '?')} .. "
                     f"{(incident or {}).get('investigation_cutoff', '?')})"),
    ]})
    if diagnosed:
        sections.append({"title": "Root cause (BlackBox diagnosis)", "kind": "kv", "content": [
            ("Component", top.get("component", "")),
            ("Mechanism", top.get("mechanism", "")),
            ("Confidence", top.get("confidence", "")),
            ("Causal check", _gate_text(gate)),
        ]})
        chain = [r for r in cited if r.get("source") in CHANGE_SOURCES]
        if chain:
            rows = []
            for r in chain:
                line = f"{r['evidence_id']} — {r.get('service') or '?'} — {r.get('event_time', '')} — {_short(r.get('title'), 100)}"
                rows.append(line)
                if r.get("source") == "commits":
                    for path, ch in diff_changes(r.get("content") or ""):
                        rows += [f"    {path}"] + [f"      {x}" for x in ch]
            sections.append({"title": "Change that caused it", "kind": "code", "content": "\n".join(rows)})
        checks = code_check_findings(cited)
        if checks:
            sections.append({"title": "Automated code check on the cited change (static analysis, not the model's conclusion)",
                             "kind": "bullets", "content": [f"{cid}: {f}" for cid, f in checks]})
        sections.append({"title": "Evidence cited", "kind": "table",
                         "content": [["Evidence", "Source", "Service", "Time", "Excerpt"]] + [
                             [r["evidence_id"], r.get("source", ""), r.get("service") or "", r.get("event_time", ""),
                              _excerpt(r)] for r in cited]})
        sections.append({"title": "Suggested fix (untested)", "kind": "bullets", "content": suggested_fix(rep, seen, cited)})
        others = [c for c in (rep.get("ranked_causes") or [])[1:]
                  if (c.get("component"), c.get("mechanism")) != (top.get("component"), top.get("mechanism"))]
        if others:
            sections.append({"title": "Other possibilities listed (not verified)", "kind": "bullets",
                             "content": [f"{c.get('component')}: {c.get('mechanism')}" for c in others]})
    else:
        sections.append({"title": "Result", "kind": "bullets", "content": [
            rep.get("headline") or "No report was produced.",
            "BlackBox did not find enough evidence for a cause it could support, so no cause is stated here.",
        ]})
    open_q = [q for q in rep.get("unresolved_questions") or [] if q] + ([f"Next check: {rep['next_check']}"]
                                                                       if rep.get("next_check") else [])
    if open_q:
        sections.append({"title": "Open questions", "kind": "bullets", "content": open_q})
    related = related_keys
    if related:
        sections.append({"title": "Change ticket", "kind": "bullets",
                         "content": [f"{k} — named in the cited change; linked as \"causes\" this incident" for k in related]})
    prov = provenance or {}
    cfg = output.get("config") or {}
    sections.append({"title": "Provenance", "kind": "kv", "content": [
        ("BlackBox run", run_id),
        ("Code revision", prov.get("blackbox_commit") or cfg.get("code_revision") or "?"),
        ("Model", f"{cfg.get('model', '?')} (digest {str(prov.get('model_digest') or '?')[:12]})"),
        ("Note", "Filed from a BlackBox investigation at a user's request. Automated analysis; review before acting."),
    ]})
    labels = ["blackbox", "blackbox-diagnosis" if diagnosed else "blackbox-inconclusive",
              severity(alert, cited).lower()]
    return {"summary": _short(summary, 250), "labels": labels, "related": related, "sections": sections,
            "diagnosed": bool(diagnosed)}


def to_markdown(t: dict) -> str:
    out = [f"# {t['summary']}", ""]
    for s in t["sections"]:
        out += [f"## {s['title']}", ""]
        if s["kind"] == "kv":
            out += [f"- **{k}:** {v}" for k, v in s["content"]]
        elif s["kind"] == "bullets":
            out += [f"- {x}" for x in s["content"]]
        elif s["kind"] == "code":
            out += ["```", s["content"], "```"]
        elif s["kind"] == "table":
            head, *rows = s["content"]
            out += ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
            out += ["| " + " | ".join(str(c).replace("|", "/") for c in r) + " |" for r in rows]
        out.append("")
    return "\n".join(out)


def _txt(s: str, bold: bool = False) -> dict:
    n = {"type": "text", "text": str(s) or " "}
    if bold:
        n["marks"] = [{"type": "strong"}]
    return n


def to_adf(t: dict) -> dict:
    content: list[dict] = []
    for s in t["sections"]:
        content.append({"type": "heading", "attrs": {"level": 3}, "content": [_txt(s["title"])]})
        if s["kind"] == "kv":
            content.append({"type": "bulletList", "content": [
                {"type": "listItem", "content": [{"type": "paragraph", "content": [_txt(f"{k}: ", True), _txt(v)]}]}
                for k, v in s["content"]]})
        elif s["kind"] == "bullets":
            content.append({"type": "bulletList", "content": [
                {"type": "listItem", "content": [{"type": "paragraph", "content": [_txt(x)]}]} for x in s["content"]]})
        elif s["kind"] == "code":
            content.append({"type": "codeBlock", "attrs": {}, "content": [_txt(s["content"])]})
        elif s["kind"] == "table":
            head, *rows = s["content"]
            content.append({"type": "table", "attrs": {"isNumberColumnEnabled": False, "layout": "default"},
                            "content": [{"type": "tableRow", "content": [
                                {"type": "tableHeader", "attrs": {}, "content": [{"type": "paragraph", "content": [_txt(h)]}]}
                                for h in head]}] + [
                                {"type": "tableRow", "content": [
                                    {"type": "tableCell", "attrs": {}, "content": [{"type": "paragraph", "content": [_txt(c)]}]}
                                    for c in r]} for r in rows]})
    return {"type": "doc", "version": 1, "content": content}


# ------------------------------------------------------------------ filing
class JiraFiler:
    """Creates one Bug and its "Relates" links. Separate from the read-only connector the investigator uses."""

    def __init__(self, base_url: Optional[str] = None, email: Optional[str] = None, token: Optional[str] = None,
                 project: Optional[str] = None):
        self.base = (base_url or setting("JIRA_BASE_URL")).rstrip("/")
        self._email, self._token = email or setting("JIRA_EMAIL"), token or setting("JIRA_API_TOKEN")
        # incidents go to their own project (JIRA_INCIDENT_PROJECT), like an incident queue separate from feature work
        self.project = project or setting("JIRA_INCIDENT_PROJECT") or setting("JIRA_PROJECT") or None

    @property
    def configured(self) -> bool:
        return bool(self.base and self._email and self._token and self.project)

    def _req(self, method: str, path: str, body: Optional[dict] = None) -> Any:
        auth = base64.b64encode(f"{self._email}:{self._token}".encode()).decode()
        req = urllib.request.Request(self.base + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": f"Basic {auth}", "Accept": "application/json",
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
                raw = r.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace")[:300].replace(self._token, "***")
            raise RuntimeError(f"Jira {method} {path.split('?')[0]} -> HTTP {e.code}: {text}") from None
        except urllib.error.URLError as e:
            raise RuntimeError(f"Jira not reachable: {e.reason}") from None

    def file(self, t: dict) -> dict:
        if not self.configured:
            raise RuntimeError("Jira is not configured (JIRA_BASE_URL, JIRA_EMAIL, JIRA_API_TOKEN, JIRA_PROJECT)")
        types = {x["name"]: x["id"] for x in self._req("GET", f"/rest/api/3/project/{self.project}")["issueTypes"]}
        issue_type = types.get("Bug") or types.get("Task")
        created = self._req("POST", "/rest/api/3/issue", {"fields": {
            "project": {"key": self.project}, "issuetype": {"id": issue_type}, "summary": t["summary"],
            "description": to_adf(t), "labels": t["labels"]}})
        key, linked = created["key"], []
        try:
            names = {x["name"] for x in self._req("GET", "/rest/api/3/issueLinkType").get("issueLinkTypes", [])}
        except RuntimeError:
            names = set()
        link_type = "Causes" if "Causes" in names else "Relates"
        for k in t["related"]:
            try:
                real = self._req("GET", f"/rest/api/3/issue/{k}?fields=summary")["key"]   # an old key resolves to its new one
                # Jira reads a link as "<inwardIssue> <outward phrase> <outwardIssue>": "SHOP-9 causes INC-1"
                self._req("POST", "/rest/api/3/issueLink", {"type": {"name": link_type},
                                                             "inwardIssue": {"key": real}, "outwardIssue": {"key": key}})
                linked.append(real)
            except RuntimeError:
                pass                         # a named ticket that does not exist is left unlinked
        return {"key": key, "url": f"{self.base}/browse/{key}", "linked": linked,
                "filed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "summary": t["summary"]}


# ------------------------------------------------------------------ run files
def load_run(run_dir: Path, snapshots: Optional[Path] = None) -> tuple[dict, Optional[dict], Optional[dict]]:
    """output.json, the incident (live: incident.json next to it; snapshot: the snapshot's), provenance.json.
    Answer files (truth.json, scores) are never read."""
    out = json.loads((run_dir / "output.json").read_text(encoding="utf-8"))
    inc = None
    for p in [run_dir / "incident.json"] + ([snapshots / str(out.get("incident_id")) / "incident.json"] if snapshots else []):
        if p.is_file():
            inc = json.loads(p.read_text(encoding="utf-8"))
            break
    prov = json.loads((run_dir / "provenance.json").read_text(encoding="utf-8")) if (run_dir / "provenance.json").is_file() else None
    return out, inc, prov


if __name__ == "__main__":                   # preview only: python -m blackbox.reporting.jira_bug <run dir>
    import sys
    o, i, p = load_run(Path(sys.argv[1]))
    print(to_markdown(build(Path(sys.argv[1]).name, o, i, p, setting("JIRA_PROJECT") or None)))
