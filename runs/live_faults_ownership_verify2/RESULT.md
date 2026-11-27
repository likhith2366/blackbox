# Component ownership: live verification (2026-11-27 UTC, laptop RTX 3060)

Development check, one fresh injection per fault; not held-out accuracy. Model qwen3:4b
(digest `359d7dd4bcda…`, 100 % on the GPU), `configs/dev_v3e.yaml` (sha256 `3e578967…`), synthesis prompt
`d7f971eae3`, BlackBox `33587ee` (clean), unchanged timeout (240 s) and cooling rule (investigate only below 80 C).
Outputs below are copied from the run files without edits.

## Preflight (before any injection)

`preflight_sequence.py` -> `preflight_sequence.json`. Eight back-to-back synthesis-sized calls (4975 prompt tokens
each), no incident. Pass criteria were fixed in the script before the run.

| Check | Result |
|---|---|
| all 8 calls completed, schema-valid | yes; 24, 15, 18, 38, 41, 41, 41, 41 s |
| slowest call <= 120 s | 41.1 s |
| model 100 % on GPU | yes (3.9 GB, VRAM peak 4596 MiB) |
| below 80 C within 10 min after | 80 s |

Under load: 95 C peak, software thermal slowdown in 106 of 126 samples, SM clock down to 210 MHz (max 2100),
no hardware thermal slowdown. Verdict: PASS.

## retry-policy (`retry-policy/`, incident `LIVE-F1A782`)

Truth: commit `9e2b223`, build `b-1280`, deploy `d-825` (checkout-svc). Alert: payment-svc error_rate.
Synthesis completed normally (no model error, not recovered from cut output), 7 model calls, 197 s model time.

- Synthesis top hypothesis: component **checkout-svc**, symptom_service **payment-svc**.
- Mechanism (verbatim): "checkout-svc deployment with new version (1.9.0) caused payment client to retry payments
  with increased retries and reduced timeout, leading to transient failures that were not handled by payment-svc".
- Cause citations: `deploy:d-825`, `build:b-1280`, `commit:9e2b223` (the injected change, with its diff).
- Gate: accepted at rank 1, change = deploy+build+commit, mechanism includes the commit diff, timing consistent.
- Report: **diagnosis** - "Most likely cause: checkout-svc - …" (as above).

Scored **correct** (owner, symptom service, retry/timeout mechanism, change citations). Imprecisions kept as found:
- the runtime-effect citation `log:15840ca611` is the checkout-svc 1.9.0 startup log, not a record of retries; the
  retry count and timeout come from the commit diff;
- "transient failures not handled by payment-svc" is vague; the cited payment-svc errors are duplicate-charge
  IntegrityErrors;
- hypotheses h1 and h3 are identical, so the report lists the same cause twice.

**Infrastructure condition:** at investigation start (01:47:58) the source health check got HTTP 503 from Loki and
Tempo, so `sources.json` records logs and traces as unavailable and the round loop used metrics and change sources
only. Loki answered later, in the pre-synthesis runtime-context fetch (8 log records retrieved). Tempo traces were
not retrieved. The stack had been up for about 13 minutes.

## payment-stop (`payment-stop/`, fresh incident `LIVE-E413A8`; `LIVE-3CBFC7` was not reused)

Truth: payment-svc stopped by operator at 01:57:25. Alert: checkout-svc error_rate. All live sources healthy except
tickets (Jira not configured). Synthesis completed normally, 8 model calls, 192 s model time.

- Synthesis top hypothesis: component **payment-svc**, symptom_service **checkout-svc**.
- Mechanism (verbatim): "payment-svc was shut down by operator, causing checkout-svc to time out on payment calls".
- Cause citations: `log:09ef48cbfd` ("shutdown requested", reason operator request), `log:a38efbf3e5`
  ("payment-svc stopped"); effect: checkout-svc "payment call timed out after 2000ms" logs and error-rate metric.
- The alternative blaming checkout-svc's earlier deploy `d-825` was ranked second, and the model listed the
  shutdown logs as contradicting it.
- Report: **diagnosis** - "Most likely cause: payment-svc - payment-svc was shut down by operator, causing
  checkout-svc to time out on payment calls".

Scored **correct**.

## GPU during the investigations (`_logs/gpu_during_runs.csv`, 5 s samples)

| Run | Temp | SM clock | VRAM peak | SW thermal slowdown |
|---|---|---|---|---|
| retry-policy | 63 -> 94 C | min 210, median 307 MHz | 4581 MiB | 32 of 46 samples |
| payment-stop | 69 -> 95 C | min 307, median 307 MHz | 4549 MiB | 33 of 39 samples |

No hardware thermal slowdown and no model timeout in either run.
