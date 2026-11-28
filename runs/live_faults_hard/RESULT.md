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

## Not yet shown

The leak check has not reached a live diagnosis: in run 1 the change was not retrieved, and the rerun was stopped by
the memory failure. It needs one more pool-fastpath run with enough free memory.
