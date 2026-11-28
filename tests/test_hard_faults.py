"""The three general fixes for faults that were hard to find (development, 2026-11-28).

1. code_checks: a resource taken in a changed function and not released on a new exit path is reported in the
   commit evidence. Generic shapes only (pool connection, file, lock); safe code must stay silent.
2. Deployment records show runtime settings that changed against the previous deployment of the service.
3. Relative alert rules: a metric far above its own recent baseline fires, a steady metric never does.
"""
from __future__ import annotations

import json

from blackbox.connectors.demo_runtime import DemoRuntime
from blackbox.connectors.prometheus import _iso, _ts
from blackbox.evidence import code_checks
from blackbox.evidence.live_incident import open_live_incident, relative


def diff(path, body_lines, start=10):
    """A function-context diff: lines starting with '+' are added, others are context."""
    out = [f"diff --git a/{path} b/{path}", f"@@ -{start},9 +{start},{len(body_lines)} @@"]
    out += [ln if ln.startswith("+") else " " + ln for ln in body_lines]
    return "\n".join(out) + "\n"


LEAK = diff("svc/handlers.py", [
    "def handle(req):",
    "    conn = pool.acquire()",
    "    if req.cached:",
    "        pool.release(conn)",
    "        return 200",
    "+    if req.small:",
    "+        write(conn, req)",
    "+        return 201",
    "    try:",
    "        write(conn, req)",
    "    finally:",
    "        pool.release(conn)",
    "    return 201",
])


def test_new_exit_that_keeps_a_pooled_connection_is_reported():
    f = code_checks.resource_leaks(LEAK)
    assert len(f) == 1 and f[0].function == "handle" and f[0].exit_line == "return 201"
    text = code_checks.report(LEAK)
    assert "possible resource leak in svc/handlers.py, function handle" in text
    assert "without `pool.release(conn)`" in text and "Other exits of handle release it first" in text


def test_exit_inside_try_finally_is_not_reported():
    ok = diff("svc/handlers.py", [
        "def handle(req):",
        "    conn = pool.acquire()",
        "    try:",
        "+        if req.small:",
        "+            return 201",
        "        write(conn, req)",
        "    finally:",
        "        pool.release(conn)",
        "    return 200",
    ])
    assert code_checks.resource_leaks(ok) == []


def test_exit_that_releases_first_and_context_managers_are_not_reported():
    ok = diff("svc/files.py", [
        "def read(path):",
        "+    f = open(path)",
        "+    if not path.endswith('.txt'):",
        "+        f.close()",
        "+        return None",
        "+    data = f.read()",
        "+    f.close()",
        "+    with open(path) as g:",
        "+        return data + g.read()",
    ])
    assert code_checks.resource_leaks(ok) == []


def test_file_and_lock_leaks_are_reported_too():
    f_leak = diff("svc/files.py", ["def read(path):", "+    f = open(path)", "+    if f.readable():",
                                   "+        return f.read()", "+    f.close()", "+    return ''"])
    lock_leak = diff("svc/state.py", ["def bump(self):", "    self.lock.acquire()", "+    if self.n > 9:",
                                      "+        return False", "    self.n += 1", "    self.lock.release()", "    return True"])
    assert [x.release for x in code_checks.resource_leaks(f_leak)] == ["f.close()"]
    assert [x.release for x in code_checks.resource_leaks(lock_leak)] == ["self.lock.release()"]


def test_unchanged_returns_and_failed_acquire_handlers_are_not_reported():
    # only ADDED exits are judged; the handler of a failed acquire holds nothing
    old = diff("svc/handlers.py", [
        "def handle(req):",
        "    try:",
        "        conn = pool.acquire()",
        "    except Timeout:",
        "+        log('pool busy')",
        "        return 503",
        "    if req.bad:",
        "        return 400",
        "    pool.release(conn)",
    ])
    assert code_checks.resource_leaks(old) == []


def test_a_function_that_returns_the_resource_hands_it_over():
    factory = diff("svc/db.py", ["def _connect(self):", "+    conn = sqlite3.connect(self.path)",
                                 "+    conn.execute('PRAGMA journal_mode=WAL')", "+    return conn"])
    assert code_checks.resource_leaks(factory) == []


def test_non_python_and_config_only_changes_are_ignored():
    cfg = "diff --git a/config/app.yaml b/config/app.yaml\n@@ -1 +1 @@\n-pool_size: 4\n+pool_size: 1\n"
    assert code_checks.report(cfg) == ""


# ----------------------------------------------------------------- deployment settings
def deployments_file(tmp_path, rows):
    p = tmp_path / "deployments.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return p


def dep(i, t, build, env=None, actor="deploy-bot", trigger="pipeline", keep_env_key=True):
    d = {"deploy_id": f"d-{i}", "service": "payment-svc", "version": "2.4.1", "build_id": build, "artifact_digest": "x",
         "commit": "abcdef1234", "environment": "demo-local", "started_at": t, "finished_at": t, "actor": actor,
         "trigger": trigger, "status": "succeeded"}
    if keep_env_key:
        d["env_overrides"] = env or {}
    return d


def test_restart_with_a_changed_setting_shows_the_change(tmp_path):
    rows = [dep(1, "2026-11-28T10:00:00Z", "b-1"),
            dep(2, "2026-11-28T10:30:00Z", "b-1", {"PAYMENT_DB_POOL_SIZE": "1"}, "operator", "manual restart"),
            dep(3, "2026-11-28T11:00:00Z", "b-1")]
    deployments_file(tmp_path, rows)
    c = DemoRuntime(tmp_path)
    recs = {r.evidence_id: r.content for r in c.list_deployments().records}
    assert "same build as the previous deployment" in recs["deploy:d-2"]
    assert "settings changed vs the previous deployment of this service: PAYMENT_DB_POOL_SIZE: (not set) -> 1" in recs["deploy:d-2"]
    assert "PAYMENT_DB_POOL_SIZE: 1 -> (not set)" in recs["deploy:d-3"]          # the revert is visible too
    assert "settings changed" not in recs["deploy:d-1"]


def test_old_records_without_settings_say_nothing_about_settings(tmp_path):
    rows = [dep(1, "2026-11-28T10:00:00Z", "b-1", keep_env_key=False), dep(2, "2026-11-28T10:30:00Z", "b-2", keep_env_key=False)]
    deployments_file(tmp_path, rows)
    c = DemoRuntime(tmp_path)
    assert all("settings changed" not in r.content for r in c.list_deployments().records)


# ----------------------------------------------------------------- relative alerts
T0 = _ts("2026-11-28T10:00:00Z")


class FakeProm:
    def __init__(self, values):
        self.pts = values

    def _get(self, path, params):
        s, e = float(params["start"]), float(params["end"])
        return {"result": [{"values": [[t, str(v)] for t, v in self.pts if s <= t <= e]}]}


def series(fn, length_s=3600):
    return [(T0 + i, fn(i)) for i in range(0, length_s, 5)]


def test_relative_rule_fires_on_a_rise_far_above_the_baseline():
    # pool wait ~1-2 ms for 45 minutes, then ~120 ms (under a fixed 200 ms alert, far above its own baseline)
    prom = FakeProm(series(lambda i: 120.0 if i >= 2700 else 1.0 + (i % 3) * 0.5))
    inc, timing = open_live_incident("payment-svc", "db_pool_wait_p95_ms", "x>", 5.0, 30, prom=prom, floor=50.0,
                                     now=T0 + 2850, since=_iso(T0 + 2600))
    assert _ts(inc.alert.fired_at) == T0 + 2700 + 25 and inc.alert.observed_value == 120.0
    assert "5x its 30-min median" in inc.alert.condition and timing["rule"].endswith("x>5@50:30")


def test_relative_rule_ignores_a_steady_or_slightly_higher_metric():
    steady = FakeProm(series(lambda i: 40.0 + (i % 7)))                    # noisy but steady
    small = FakeProm(series(lambda i: 3.0 if i < 2700 else 40.0))          # 13x the baseline but under the floor
    for p in (steady, small):
        try:
            open_live_incident("payment-svc", "db_pool_wait_p95_ms", "x>", 5.0, 30, prom=p, floor=50.0,
                               now=T0 + 3500, since=_iso(T0 + 2600))
            raise AssertionError("must not fire")
        except LookupError:
            pass


def test_relative_points_need_a_baseline():
    assert relative([(T0 + i, 1.0) for i in range(0, 600, 5)], 5.0, 50.0) == []   # 10 minutes of history only
