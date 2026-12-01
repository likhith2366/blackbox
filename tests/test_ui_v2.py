"""The simplified UI's backend: plain-language summaries, chat over a saved investigation, /api/v2 endpoints."""
from __future__ import annotations

import json

from blackbox.evidence.saved_run import SavedRunBackend
from blackbox.reporting import summary
from tests.test_jira_bug import INC, SEEN_CALLER, caller_run, run


def write_run(d, output, incident=INC, truth=True):
    d.mkdir(parents=True)
    (d / "output.json").write_text(json.dumps(output), encoding="utf-8")
    (d / "incident.json").write_text(json.dumps({
        "incident_id": "LIVE-X", "window_start": INC["window_start"], "window_end": INC["investigation_cutoff"],
        "investigation_cutoff": INC["investigation_cutoff"], "environment": "demo-local (live)",
        "services": ["checkout-svc", "payment-svc"], "available_sources": ["logs"], "notes": "",
        "alert": {"alert_id": "a", "title": incident["alert"]["title"], "service": incident["alert"]["service"],
                  "signal": "error_rate", "condition": incident["alert"]["condition"], "fired_at": incident["alert"]["fired_at"],
                  "observed_value": 0.3}}), encoding="utf-8")
    if truth:
        (d / "truth.json").write_text(json.dumps({"answer": "SECRET-ANSWER"}), encoding="utf-8")
    return d


def test_diagnosis_summary_has_cause_change_fix_and_evidence(tmp_path):
    d = write_run(tmp_path / "r", caller_run())
    s = summary.summarize("b~r", d)
    assert s["state"] == "cause_found" and s["cause"]["service"] == "checkout-svc"
    assert s["change"]["commit"] == "c0ffee1" and s["change"]["version"] == "1.9.0"
    assert {"file": "libs/httpclient/policy.py", "changes": ["DEFAULT_TIMEOUT_MS: 2000 -> 250", "MAX_RETRIES: 1 -> 4"]} in s["change"]["lines"]
    assert any(f.startswith("Roll back checkout-svc from 1.9.0") for f in s["fix"])
    assert s["what_failed"]["alert"] == "Error rate above 10% for 15 s"
    assert "SECRET-ANSWER" not in json.dumps(s)


def test_no_cause_and_failed_summaries_explain_in_plain_words(tmp_path):
    o = run("insufficient_evidence", [], SEEN_CALLER)
    o["context"] = {"synthesis": {"refused": ["s1: change evidence missing: the hypothesis attributes ..."]}}
    s = summary.summarize("b~n", write_run(tmp_path / "n", o))
    assert s["state"] == "no_cause" and "no deployment, commit or build" in s["why_no_cause"][0]
    f = {"status": "failed", "incident_id": "LIVE-X", "error": 'model HTTP 500: {"error":"CUDA error: out of memory"}',
         "evidence_seen": [], "report": None}
    s = summary.summarize("b~f", write_run(tmp_path / "f", f))
    assert s["state"] == "failed" and "ran out of memory" in s["failure"]


def test_settings_change_is_undone_not_rolled_back(tmp_path):
    seen = [
        {"evidence_id": "deploy:d-1", "source": "deployments", "service": "payment-svc", "event_time": "2026-11-28T10:00:00Z",
         "title": "deployment of payment-svc 2.5.0", "content": "deployment d-1 version 2.5.0 build=b-9 status=succeeded", "version": "2.5.0"},
        {"evidence_id": "deploy:d-2", "source": "deployments", "service": "payment-svc", "event_time": "2026-11-28T11:00:00Z",
         "title": "deployment of payment-svc 2.4.1", "content": "deployment d-2 version 2.4.1 build=b-1 status=succeeded", "version": "2.4.1"},
        {"evidence_id": "deploy:d-3", "source": "deployments", "service": "payment-svc", "event_time": "2026-11-28T11:46:00Z",
         "title": "deployment of payment-svc 2.4.1", "version": "2.4.1",
         "content": "deployment d-3 version 2.4.1 build=b-1 status=succeeded (same build as the previous deployment) settings "
                    "changed vs the previous deployment of this service: PAYMENT_DB_POOL_SIZE: (not set) -> 1"},
    ]
    o = run("diagnosis", [{"rank": 1, "component": "payment-svc", "mechanism": "pool size 1", "confidence": "medium",
                           "evidence_ids": ["deploy:d-3"]}], seen)
    s = summary.summarize("b~p", write_run(tmp_path / "p", o))
    assert s["fix"] == ["Undo the settings change made by deploy:d-3: set PAYMENT_DB_POOL_SIZE back to (not set), then "
                        "restart payment-svc (same build; no code change is involved)."]
    assert s["change"]["settings_changed"] == "PAYMENT_DB_POOL_SIZE: (not set) -> 1"


def test_plain_alert_wording():
    assert summary.plain_alert("latency_p95_ms > 1500 for 15s") == "Response time (p95) above 1500 ms for 15 s"
    assert summary.plain_alert("db_query_p95_ms > 5x its 30-min median (and > 50) for 30s") == \
        "Database query time (p95) more than 5× its normal level (and above 50 ms) for 30 s"


def test_saved_run_backend_searches_only_saved_records(tmp_path):
    b = SavedRunBackend(write_run(tmp_path / "s", caller_run()))
    assert b.incident().incident_id == "LIVE-X" and "nothing new is fetched" in b.incident().notes
    assert [r.evidence_id for r in b.list_deployments().records] == ["deploy:d-1", "deploy:d-2"]
    assert b.get_commit("c0ffee1").records[0].evidence_id == "commit:c0ffee1"
    assert b.search_logs(query="IntegrityError").records[0].evidence_id == "log:dup"
    assert b.search_traces().status == "empty"
    assert {s.source for s in b.source_status() if s.available} == {"deployments", "commits", "logs"}


def test_v2_endpoints_list_detail_and_chat_on_a_saved_run(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from blackbox.api import server
    runs = tmp_path / "runs"
    write_run(runs / "live_x" / "retry", caller_run())
    write_run(runs / "eval_v1" / "INC-1", caller_run())
    (runs / "live_x" / "quiet").mkdir()
    (runs / "live_x" / "quiet" / "output.json").write_text(json.dumps({"status": "no_alert"}), encoding="utf-8")
    monkeypatch.setattr(server, "RUNS", runs)
    monkeypatch.setattr(server, "JIRA_FILED", runs / "jira_filed")
    monkeypatch.setattr(server, "CHAT_DIR", tmp_path / "chat")        # never write into the real chat history
    c = TestClient(server.app)
    items = c.get("/api/v2/investigations").json()
    assert [i["run_id"] for i in items] == ["live_x~retry"]                 # evaluation runs and no-alert hidden
    assert len(c.get("/api/v2/investigations?all=true").json()) == 2
    d = c.get("/api/v2/investigations/live_x~retry").json()
    assert d["state"] == "cause_found" and d["fix"]
    sess = c.post("/api/chat/sessions", json={"mode": "run", "run_id": "live_x~retry"}).json()
    assert sess["mode"] == "saved" and sess["turns"] == []


def test_a_saved_conversation_can_be_continued_after_a_restart(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from blackbox.api import server
    runs = tmp_path / "runs"
    write_run(runs / "live_x" / "retry", caller_run())
    monkeypatch.setattr(server, "RUNS", runs)
    monkeypatch.setattr(server, "CHAT_DIR", tmp_path / "chat")
    c = TestClient(server.app)
    sid = c.post("/api/chat/sessions", json={"mode": "run", "run_id": "live_x~retry"}).json()["session_id"]
    saved = json.loads((tmp_path / "chat" / f"{sid}.json").read_text(encoding="utf-8"))
    saved["turns"] = [{"role": "user", "text": "what broke?", "at": 1.0, "citations": [], "confidence": None,
                       "verification": None, "tools": [], "seconds": 0.0}]
    (tmp_path / "chat" / f"{sid}.json").write_text(json.dumps(saved), encoding="utf-8")
    server.CHATS.pop(sid, None)                                          # as after an API restart
    sess = server._chat_reopen(sid)
    assert sess.id == sid and [t.text for t in sess.turns] == ["what broke?"]
    assert sess.source == {"mode": "run", "run_id": "live_x~retry", "incident_id": None}
    listed = {x["session_id"]: x for x in c.get("/api/chat/sessions").json()}
    assert listed[sid]["can_continue"] and listed[sid]["run_id"] == "live_x~retry"


def test_clearing_history_hides_older_runs_and_chats_without_deleting(tmp_path, monkeypatch):
    import os
    from fastapi.testclient import TestClient
    from blackbox.api import server
    runs = tmp_path / "runs"
    old = write_run(runs / "live_x" / "old", caller_run())
    monkeypatch.setattr(server, "RUNS", runs)
    monkeypatch.setattr(server, "CHAT_DIR", tmp_path / "chat")
    monkeypatch.setattr(server, "HISTORY_MARK", runs / "_ui_history_since.json")
    c = TestClient(server.app)
    sid = c.post("/api/chat/sessions", json={"mode": "run", "run_id": "live_x~old"}).json()["session_id"]
    for f in [old / "output.json", tmp_path / "chat" / f"{sid}.json"]:
        os.utime(f, (1000.0, 1000.0))                                    # saved long ago
    assert len(c.get("/api/v2/investigations").json()) == 1
    c.post("/api/v2/history/clear")
    assert c.get("/api/v2/investigations").json() == []
    assert c.get("/api/chat/sessions").json() == []
    assert (old / "output.json").exists()                                # nothing deleted
    assert c.get("/api/v2/investigations/live_x~old").json()["state"] == "cause_found"
    write_run(runs / "live_x" / "new", caller_run())
    assert [i["run_id"] for i in c.get("/api/v2/investigations").json()] == ["live_x~new"]


def test_alerts_come_from_the_background_checker(monkeypatch):
    from blackbox.api import v2
    calls = []
    monkeypatch.setattr(v2, "check_alerts", lambda: calls.append(1) or {"monitoring": True, "alerts": []})
    monkeypatch.setitem(v2._WATCH, "result", {"monitoring": True, "alerts": [{"service": "payment-svc"}]})
    monkeypatch.setitem(v2._WATCH, "checked_at", __import__("time").time())
    r = v2.alerts()
    assert r["alerts"] == [{"service": "payment-svc"}] and r["check_every_s"] == 15 and calls == []
    monkeypatch.setitem(v2._WATCH, "checked_at", 0.0)                     # stale: checks directly instead
    assert v2.alerts()["alerts"] == [] and calls == [1]


def test_errors_in_logs_rule_is_watched_and_worded():
    from blackbox.evidence.alert_rules import UI, rule_string
    from blackbox.reporting.jira_bug import severity, title
    assert "checkout-svc:error_logs_per_s>0.2:30" in [rule_string(r) for r in UI]
    assert summary.plain_alert("error_logs_per_s > 0.2 for 30s") == "Errors written to the logs above 12 per minute for 30 s"
    alert = {"service": "checkout-svc", "signal": "error_logs_per_s", "observed_value": 1.6}
    assert severity(alert, []) == "SEV2"
    assert title(alert, {}, [], [], False) == "[SEV2] checkout-svc: errors in logs — cause not identified yet"


def test_the_same_case_is_not_investigated_twice(tmp_path, monkeypatch):
    from blackbox.api import server, v2
    from blackbox.evidence import live_incident

    def job(jid, fired, status="completed", alert="checkout-svc:error_logs_per_s>0.2:30"):
        d = tmp_path / jid
        d.mkdir()
        (d / "incident_timing.json").write_text(json.dumps({"first_fired_at": fired}), encoding="utf-8")
        return {"job_id": jid, "status": status, "run_id": f"ui_jobs~{jid}", "created": jid, "dir": str(d),
                "request": {"mode": "live_stack", "alert": alert}}
    jobs = {j["job_id"]: j for j in [job("a", "2026-11-30T00:43:59Z"), job("f", "2026-11-30T01:30:00Z", "failed")]}
    monkeypatch.setattr(server, "JOBS", jobs)
    args = ("checkout-svc", "error_logs_per_s", ">", 0.2, 30, 0.0)
    t = v2._ts
    # a re-reading of the same start (a few seconds apart) is the same case
    assert v2.find_same_case(*args, t("2026-11-30T00:44:01Z"))["job_id"] == "a"
    # later start: same case only if the alert kept firing since job a's episode
    monkeypatch.setattr(live_incident, "open_live_incident",
                        lambda *a, **k: (None, {"first_fired_at": "2026-11-30T00:43:58Z"}))
    assert v2.find_same_case(*args, t("2026-11-30T00:55:00Z"))["job_id"] == "a"
    monkeypatch.setattr(live_incident, "open_live_incident",
                        lambda *a, **k: (None, {"first_fired_at": "2026-11-30T00:55:00Z"}))   # it stopped in between
    assert v2.find_same_case(*args, t("2026-11-30T00:55:00Z")) is None
    # a failed investigation does not count, and another metric is another case
    assert v2.find_same_case(*args, t("2026-11-30T01:30:01Z")) is None
    assert v2.find_same_case("checkout-svc", "error_rate", ">", 0.1, 15, 0.0, t("2026-11-30T00:44:00Z")) is None
    # a job that finished but whose investigation failed (model connection dropped) does not count either
    jobs["g"] = job("g", "2026-11-30T02:00:00Z")
    (tmp_path / "g" / "output.json").write_text(json.dumps({"status": "failed", "report": {}}), encoding="utf-8")
    assert v2.find_same_case(*args, t("2026-11-30T02:00:01Z")) is None
    (tmp_path / "g" / "output.json").write_text(json.dumps({"status": "completed", "report": {"x": 1}}),
                                                encoding="utf-8")
    assert v2.find_same_case(*args, t("2026-11-30T02:00:01Z"))["job_id"] == "g"
