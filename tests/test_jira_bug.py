"""Filing a finished run to Jira as a Bug (blackbox/reporting/jira_bug.py and the API endpoints).

No network: the Jira calls are recorded by a fake. The investigator's own Jira connector stays read-only
(tests/test_jira_contract.py); filing is a separate user action.
"""
from __future__ import annotations

import json

from blackbox.reporting import jira_bug

DIFF = ("commit c0ffee1\nDEMO-9: retry transient payment failures in shared client\n"
        "files: M libs/httpclient/policy.py\nM services/checkout/VERSION\n\n"
        "diff --git a/libs/httpclient/policy.py b/libs/httpclient/policy.py\n@@ -1,4 +1,4 @@\n"
        "-DEFAULT_TIMEOUT_MS = 2000\n-MAX_RETRIES = 1\n+DEFAULT_TIMEOUT_MS = 250\n+MAX_RETRIES = 4\n"
        "diff --git a/services/checkout/VERSION b/services/checkout/VERSION\n-1.8.2\n+1.9.0\n")


def rec(eid, source, service, t, title, content="", version=None):
    return {"evidence_id": eid, "source": source, "service": service, "event_time": t, "title": title,
            "content": content or title, "version": version}


SEEN_CALLER = [
    rec("deploy:d-1", "deployments", "checkout-svc", "2026-11-27T01:00:00Z", "deployment of checkout-svc 1.8.2",
        "deployment d-1 of checkout-svc version 1.8.2 build=b-1 commit=aaa status=succeeded", "1.8.2"),
    rec("deploy:d-2", "deployments", "checkout-svc", "2026-11-27T01:47:12Z", "deployment of checkout-svc 1.9.0",
        "deployment d-2 of checkout-svc version 1.9.0 build=b-2 commit=c0ffee1 status=succeeded", "1.9.0"),
    rec("commit:c0ffee1", "commits", "checkout-svc", "2026-11-27T01:47:10Z",
        "DEMO-9: retry transient payment failures in shared client", DIFF),
    rec("log:dup", "logs", "payment-svc", "2026-11-27T01:47:13Z", "ERROR payment-svc: charge failed",
        json.dumps({"msg": "charge failed", "error": "IntegrityError: duplicate order_id"})),
]
GATE_CALLER = ("s1 supported: change=['deploy:d-2', 'commit:c0ffee1'] mechanism=['commit:c0ffee1'] "
               "effect=['log:dup'] timing=consistent")


def run(status, causes, seen, gate=None, **rep):
    return {"incident_id": "LIVE-X", "config": {"model": "qwen3:4b", "code_revision": "abc1234"},
            "evidence_seen": seen, "context": {"synthesis": {"gate": gate}} if gate else {},
            "report": {"status": status, "headline": rep.pop("headline", "h"), "ranked_causes": causes,
                       "claims": [], "unresolved_questions": [], "next_check": "", "suggested_fix": None, **rep}}


INC = {"alert": {"service": "payment-svc", "condition": "error_rate > 0.1 for 15s", "title": "payment-svc error rate high",
                 "fired_at": "2026-11-27T01:47:50Z"}, "window_start": "2026-11-27T01:42:50Z",
       "investigation_cutoff": "2026-11-27T01:47:58Z"}


def caller_run():
    return run("diagnosis", [{"rank": 1, "component": "checkout-svc", "mechanism": "retries with a shorter timeout",
                              "confidence": "medium", "evidence_ids": ["deploy:d-2", "commit:c0ffee1"]}],
               SEEN_CALLER, GATE_CALLER)


def test_diagnosis_ticket_names_owner_change_evidence_fix_and_related_ticket():
    t = jira_bug.build("b~retry", caller_run(), INC, None, "DEMO")
    md = jira_bug.to_markdown(t)
    assert t["diagnosed"] and t["labels"] == ["blackbox", "blackbox-diagnosis", "sev2"]
    assert t["summary"] == ("[SEV2] payment-svc: requests failing — caused by checkout-svc 1.9.0 release "
                            "(retry transient payment failures in shared client)")
    assert "DEFAULT_TIMEOUT_MS: 2000 -> 250" in md and "MAX_RETRIES: 1 -> 4" in md
    assert "VERSION" not in md.split("## Change that caused it")[1].split("##")[0]
    assert "log:dup" in md and "IntegrityError: duplicate order_id" in md      # effect record from the causal check
    assert "Roll back checkout-svc from 1.9.0 (deploy:d-2) to 1.8.2" in md and "deploy:d-1" in md
    assert "Revert or correct commit c0ffee1" in md
    assert t["related"] == ["DEMO-9"]
    assert "a cited change record" in md


def test_downstream_stop_is_filed_against_the_stopped_service_without_a_rollback():
    seen = [rec("log:stop", "logs", "payment-svc", "2026-11-27T01:57:25Z", "INFO payment-svc: shutdown requested",
                json.dumps({"msg": "shutdown requested", "reason": "operator request"})),
            rec("log:to", "logs", "checkout-svc", "2026-11-27T01:57:28Z", "ERROR checkout-svc: payment call timed out"),
            SEEN_CALLER[0]]
    o = run("diagnosis", [{"rank": 1, "component": "payment-svc", "mechanism": "payment-svc was shut down",
                           "confidence": "medium", "evidence_ids": ["log:stop"]}], seen,
            "s1 supported: change=- mechanism=['log:stop'] effect=['log:stop', 'log:to'] timing=n/a")
    t = jira_bug.build("b~stop", o, INC, None, "DEMO")
    md = jira_bug.to_markdown(t)
    assert t["summary"] == "[SEV1] payment-svc: requests failing — caused by payment-svc stopped by an operator"
    assert "Restore payment-svc" in md and "Roll back" not in md
    assert "no code or deployment change involved" in md
    assert "log:to" in md and t["related"] == []


def test_abstained_run_is_filed_without_a_cause():
    o = run("insufficient_evidence", [], SEEN_CALLER, headline="No reliable root cause identified.",
            next_check="check the pool metrics")
    t = jira_bug.build("b~abst", o, INC, None, "DEMO")
    md = jira_bug.to_markdown(t)
    assert not t["diagnosed"] and t["labels"][1] == "blackbox-inconclusive"
    assert t["summary"] == "[SEV2] payment-svc: requests failing — cause not identified yet"
    assert "Suggested fix" not in md and "Root cause" not in md and "checkout-svc" not in md
    assert "Next check: check the pool metrics" in md and t["related"] == []


def test_related_tickets_keep_keys_as_written():
    # a renamed project still answers to its old keys; filing resolves them and drops keys that do not exist
    cited = [rec("commit:1", "commits", "checkout-svc", "", "OPS-4: bump", "commit 1\nOPS-4: bump"),
             rec("commit:2", "commits", "checkout-svc", "", "DEMO-12: notes", "commit 2\nDEMO-12: notes")]
    assert jira_bug.related_tickets(cited) == ["OPS-4", "DEMO-12"]


def test_a_restart_with_changed_settings_is_named_in_the_title():
    d = rec("deploy:d-9", "deployments", "payment-svc", "2026-11-28T16:46:23Z", "deployment of payment-svc 2.4.1",
            "deployment d-9 ... status=succeeded (same build as the previous deployment) settings changed vs the "
            "previous deployment of this service: PAYMENT_DB_POOL_SIZE: (not set) -> 1", "2.4.1")
    o = run("diagnosis", [{"rank": 1, "component": "payment-svc", "mechanism": "pool size 1", "confidence": "medium",
                           "evidence_ids": ["deploy:d-9"]}], [d])
    inc = {**INC, "alert": {**INC["alert"], "signal": "db_pool_wait_p95_ms"}}
    t = jira_bug.build("b~pool", o, inc, None)
    assert t["summary"] == ("[SEV3] payment-svc: waiting for database connections — caused by payment-svc restarted "
                            "with PAYMENT_DB_POOL_SIZE=1")


def test_adf_is_valid_shape():
    adf = jira_bug.to_adf(jira_bug.build("b~retry", caller_run(), INC, None, "DEMO"))
    kinds = {n["type"] for n in adf["content"]}
    assert adf["type"] == "doc" and {"heading", "bulletList", "codeBlock", "table"} <= kinds

    def texts(n):
        if n.get("type") == "text":
            yield n["text"]
        for c in n.get("content", []) or []:
            yield from texts(c)
    assert all(s for s in texts(adf))                  # Jira rejects empty text nodes


class FakeFiler(jira_bug.JiraFiler):
    def __init__(self, missing=()):
        super().__init__("https://x.atlassian.net", "e@x", "tok-secret", "DEMO")
        self.calls, self.missing = [], set(missing)

    def _req(self, method, path, body=None):
        self.calls.append((method, path, body))
        if path.startswith("/rest/api/3/project/"):
            return {"issueTypes": [{"name": "Task", "id": "1"}, {"name": "Bug", "id": "2"}]}
        if path == "/rest/api/3/issueLinkType":
            return {"issueLinkTypes": [{"name": "Relates"}, {"name": "Causes"}]}
        if path.startswith("/rest/api/3/issue/") and method == "GET":
            k = path.split("/")[-1].split("?")[0]
            if k in self.missing:
                raise RuntimeError("HTTP 404")
            return {"key": k.replace("DEMO-", "SHOP-")}          # a renamed project resolves old keys
        if path == "/rest/api/3/issue":
            return {"key": "DEMO-67"}
        return {}


def test_filer_creates_a_bug_and_links_the_related_ticket():
    f = FakeFiler()
    res = f.file(jira_bug.build("b~retry", caller_run(), INC, None, "DEMO"))
    create = next(b for m, p, b in f.calls if p == "/rest/api/3/issue")
    assert create["fields"]["issuetype"] == {"id": "2"} and create["fields"]["labels"][0] == "blackbox"
    assert res["key"] == "DEMO-67" and res["linked"] == ["SHOP-9"] and res["url"].endswith("/browse/DEMO-67")
    link = next(b for m, p, b in f.calls if p == "/rest/api/3/issueLink")
    assert link["type"]["name"] == "Causes" and link["inwardIssue"]["key"] == "SHOP-9" and link["outwardIssue"]["key"] == "DEMO-67"
    assert all(m in ("GET", "POST") for m, _, _ in f.calls)


def test_a_missing_related_ticket_is_left_unlinked():
    res = FakeFiler(missing={"DEMO-9"}).file(jira_bug.build("b~retry", caller_run(), INC, None, "DEMO"))
    assert res["key"] == "DEMO-67" and res["linked"] == []


def test_api_files_each_run_once_and_never_touches_the_run_directory(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from blackbox.api import server
    d = tmp_path / "runs" / "batch" / "retry"
    d.mkdir(parents=True)
    (d / "output.json").write_text(json.dumps(caller_run()), encoding="utf-8")
    (d / "incident.json").write_text(json.dumps(INC), encoding="utf-8")
    (d / "truth.json").write_text(json.dumps({"answer": "never read"}), encoding="utf-8")
    before = sorted(p.name for p in d.iterdir())
    monkeypatch.setattr(server, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(server, "JIRA_FILED", tmp_path / "runs" / "jira_filed")
    made = []
    monkeypatch.setattr(jira_bug, "JiraFiler", lambda: made.append(FakeFiler()) or made[-1])
    c = TestClient(server.app)
    pv = c.get("/api/runs/batch~retry/jira").json()
    assert pv["configured"] and pv["filed"] is None and "caused by checkout-svc 1.9.0 release" in pv["summary"]
    assert "never read" not in json.dumps(pv)
    first = c.post("/api/runs/batch~retry/jira").json()
    second = c.post("/api/runs/batch~retry/jira").json()
    assert first["key"] == second["key"] == "DEMO-67" and not first["already_filed"] and second["already_filed"]
    assert sum(p == "/rest/api/3/issue" for f in made for _, p, _ in f.calls) == 1
    assert sorted(p.name for p in d.iterdir()) == before
    assert c.get("/api/runs/batch~retry/jira").json()["filed"]["key"] == "DEMO-67"
    assert "tok-secret" not in json.dumps(first)


def test_api_refuses_to_file_when_jira_is_not_configured(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from blackbox.api import server
    d = tmp_path / "runs" / "b" / "r"
    d.mkdir(parents=True)
    (d / "output.json").write_text(json.dumps(caller_run()), encoding="utf-8")
    monkeypatch.setattr(server, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(server, "JIRA_FILED", tmp_path / "runs" / "jira_filed")
    real = jira_bug.JiraFiler
    monkeypatch.setattr(jira_bug, "setting", lambda name: "")                 # no token anywhere
    monkeypatch.setattr(jira_bug, "JiraFiler", lambda: real("https://x.atlassian.net", "e@x", "", "DEMO"))
    r = TestClient(server.app).post("/api/runs/b~r/jira")
    assert r.status_code == 400 and "not configured" in r.json()["detail"]


def test_a_code_check_on_the_cited_commit_is_shown_and_turned_into_a_fix():
    leak = ("commit 81883a7\nDEMO-41: fast path\nfiles: M services/payment/app.py\n\n"
            "AUTOMATED CODE CHECK (static analysis of this diff, not a test result):\n"
            "- possible resource leak in services/payment/app.py, function _charge: the added line `return 201` "
            "(line 100) returns after `conn = POOL.acquire()` without `POOL.release(conn)` on that path, and no "
            "`finally:` releases it.\n\ndiff --git a/services/payment/app.py b/services/payment/app.py\n")
    seen = [rec("commit:81883a7", "commits", "payment-svc", "2026-11-28T17:54:09Z", "DEMO-41: fast path", leak)]
    o = run("diagnosis", [{"rank": 1, "component": "payment-svc", "mechanism": "db pool acquisition timeout",
                           "confidence": "medium", "evidence_ids": ["commit:81883a7"]}], seen)
    md = jira_bug.to_markdown(jira_bug.build("b~leak", o, INC, None, "DEMO"))
    assert "Automated code check on the cited change" in md and "possible resource leak" in md
    assert "call `POOL.release(conn)` before `return 201` in _charge (services/payment/app.py line 100)" in md
    assert "db pool acquisition timeout" in md          # the model's own mechanism is kept as it was


def test_no_code_check_section_without_a_finding():
    md = jira_bug.to_markdown(jira_bug.build("b~retry", caller_run(), INC, None, "DEMO"))
    assert "Automated code check" not in md and "Release the resource" not in md
