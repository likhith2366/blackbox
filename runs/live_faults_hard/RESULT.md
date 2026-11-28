# Hard faults after three general fixes (2026-11-28, laptop RTX 3060, development)

One live injection per change, dev_v3e (qwen3:4b, digest `359d7dd4bcda…`), `--alerts relative`. Not held-out
accuracy; the 47 formal eval_v1 runs are untouched. Outputs are copied from the run files without edits.

## Fixes under test (BlackBox `37e843f`; the pool-fastpath rerun also has `025d61e`)

1. **Static resource-leak check** (`blackbox/evidence/code_checks.py`): a changed function that takes a pooled
   connection, file or lock and has a new `return` that skips the release is reported at the top of the commit
   record. On all 82 demo-shop commits it flags only the DEMO-41 fast path (12 copies), nothing else.
2. **Deployment records show changed runtime settings** (`demo/deploy.py`, `connectors/demo_runtime.py`):
   "same build as the previous deployment; settings changed: PAYMENT_DB_POOL_SIZE: (not set) -> 1".
3. **Baseline-relative alerts** (`--alerts relative`): latency and DB metrics fire at > 5x their own 30-minute
   median and above a floor (300 ms latency, 50 ms DB), held 30 s. Factor and floors were chosen before the first
   test. The fixed DB thresholds of `--alerts extended` are not used here.
4. (found during this sweep, `025d61e`) **Change check covers every incident service**: deployments count as
   checked only when every incident service was looked at.

## Preflight (before any injection)

`preflight_sequence.json`: PASS. 8 calls of 61-98 s (limit 120 s, timeout 240 s), 100 % GPU, back below 80 C in
144 s. Peak 97 C, software thermal slowdown in every sample.

## Results

| Change | Alert | Result | Verdict |
|---|---|---|---|
| pool-override (operator restart, `PAYMENT_DB_POOL_SIZE=1`) | **relative**: db_pool_wait_p95_ms > 5x median, fired 1 min after the restart | "payment-svc deployment d-837 (2.4.1) set PAYMENT_DB_POOL_SIZE to 1, causing db pool to become exhausted"; cites `deploy:d-837` (shows the setting change) and pool-wait metrics (1 ms -> 730 ms) | **correct** (first time; before: no alert or abstained) |
| index-migration (DEMO-52 drops an index) | **relative**: db_query_p95_ms > 5x median, fired 35 s after deploy | "payment-svc database index drop caused increased write overhead and slower queries"; cites commit `8a647dd` and query-time metrics (1.5 ms -> 767 ms) | **correct**, one wrong detail ("write overhead" copied from the commit message; dropping an index lowers write cost) |
| pool-fastpath (DEMO-41 leak), run 1 | fixed: checkout error_rate | "payment-svc database pool timeout caused checkout-svc to fail"; no change cited | **partially correct**. The investigation only listed checkout-svc deployments, so payment-svc's deploy `d-834` and the leak commit were never retrieved and the leak check never ran (fixed in `025d61e`) |
| pool-fastpath, rerun with `025d61e` (`runs/live_faults_hard_r2`) | fixed: checkout error_rate | failed in round 5: model HTTP 500 "CUDA error: out of memory"; at the same second the telemetry bridge died with MemoryError | **infrastructure failure** (machine memory exhausted by other applications: 31.2 of 39 GB committed, 3.5 GB free); not scored |
| ops-analyze (harmless DB maintenance) | none in 4 min | – | **correct: no false alarm** |
| h-payment-currency-log (harmless DEMO-61 log change) | none in 4 min | – | **correct: no false alarm** |

GPU during the sweep (`_logs/gpu_during_runs.csv`): 57-97 C, software thermal slowdown in 194 of 729 samples, VRAM
peak 4256 MiB. No model timeout in the sweep.

## pool-fastpath, final rerun (`runs/live_faults_hard_r3`, BlackBox `025d61e`, after closing Oracle XE, WhatsApp, Slack)

- Incident `LIVE-5DFE6F` (checkout error_rate). The change check now refused to conclude until every incident
  service's deployments were listed; the investigation then listed all deployments, change expansion followed
  payment-svc deploy `d-857` to build `b-1285` and commit `81883a7`, and that commit record carried the automated
  leak warning.
- Synthesis completed normally. Top hypothesis: "payment-svc db pool acquisition timeout causing 503 errors from
  payment-svc to checkout-svc", citing `commit:81883a7` (the injected change). Causal gate accepted it.
- **Verdict: partially correct, improved.** Right component and the exact injected commit; the mechanism names the
  pool timeouts, not the missing release. The model had the leak warning in front of it and did not use it.
- The Jira ticket for this run shows the static check as its own labelled section and derives the fix from it
  ("call `POOL.release(conn)` before `return 201` in _charge, services/payment/app.py line 100"). The model's
  mechanism is kept as written.
- Memory during the run reached 38.8 of 39.9 GB committed (`_logs/memory.log`); it completed, but with little margin.

## Summary

| Fault | Before these fixes | Now |
|---|---|---|
| pool-override | no alert / abstained | correct |
| index-migration | correct only with hand-picked DB thresholds | correct with general relative alerts (one wrong detail) |
| pool-fastpath | partially correct (right change, no leak) | partially correct: right change and component; leak stated by the static check and in the Jira fix, not by the model |
| harmless changes (2) | – | no false alarms |
