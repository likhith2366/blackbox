"""Preflight before injecting any fault: an investigation-sized sequence of model calls on the laptop GPU.

No incident, no fault. qwen3:4b with configs/dev_v3e.yaml options (num_ctx 8192, model_timeout_s 240, unchanged).
Eight back-to-back synthesis-sized calls (current synthesis prompt + schema, ~5k prompt tokens, up to 1600 output
tokens) on evidence from the saved runs/live_faults_windowfix/retry-policy run. A live investigation makes ~8 calls,
mostly smaller round calls, so this is at least as heavy. The GPU is sampled every 2 s throughout and during a
cool-down afterwards.

PASS requires all of (decided before the run):
  1. every call completes without a model error (timeout stays 240 s);
  2. the slowest call takes at most 120 s (half the timeout: the real synthesis comes last, on the hottest GPU);
  3. the model runs 100 % on the GPU (ollama ps), no layers on the CPU;
  4. after the sequence the GPU falls below 80 C within 10 minutes (the sweep's rule to start an investigation).
Usage: python preflight_sequence.py OUT.json
"""
import json, subprocess, sys, threading, time
sys.path.insert(0, "A:/subjects/genAI/final_project/blackbox")
from blackbox.cli import load_config
from blackbox.investigator import synthesis as synth
from blackbox.investigator.common import render_incident, render_record
from blackbox.model.adapter import ModelError, OllamaAdapter, model_digest
from blackbox.schemas import EvidenceRecord, Incident

N_CALLS, MAX_CALL_S, COOL_C, COOL_WAIT_S = 8, 120, 80, 600
cfg = load_config("A:/subjects/genAI/final_project/blackbox/configs/dev_v3e.yaml")
run = "A:/subjects/genAI/final_project/blackbox/runs/live_faults_windowfix/retry-policy"
inc = Incident.model_validate(json.load(open(f"{run}/incident.json", encoding="utf-8")))
recs = [EvidenceRecord.model_validate(r) for r in json.load(open(f"{run}/output.json", encoding="utf-8"))["evidence_seen"]]
code = {"commits", "configs", "builds"}
ev = "\n".join(render_record(r, full=r.source in code, max_chars=5000 if r.source in code else 600) for r in recs)
user = f"INCIDENT\n{render_incident(inc)}\n\nEVIDENCE\n{ev}\n\nReply with the JSON object."
Q = ("temperature.gpu,utilization.gpu,memory.used,memory.total,power.draw,clocks.sm,clocks.max.sm,"
     "clocks_throttle_reasons.active,clocks_throttle_reasons.hw_thermal_slowdown,clocks_throttle_reasons.sw_thermal_slowdown,"
     "clocks_throttle_reasons.sw_power_cap")
KEYS = ["t", "temp_c", "util_pct", "mem_used_mib", "mem_total_mib", "power_w", "sm_mhz", "sm_max_mhz", "throttle_mask",
        "hw_thermal", "sw_thermal", "sw_power_cap", "phase"]
samples, stop, phase = [], threading.Event(), ["idle"]


def gpu():
    out = subprocess.run(["nvidia-smi", f"--query-gpu={Q}", "--format=csv,noheader,nounits"], capture_output=True,
                         text=True).stdout.strip()
    return dict(zip(KEYS, [round(time.time(), 1)] + [x.strip() for x in out.split(",")] + [phase[0]]))


def sampler():
    while not stop.is_set():
        samples.append(gpu())
        stop.wait(2)


threading.Thread(target=sampler, daemon=True).start()
time.sleep(10)
adapter, calls = OllamaAdapter(cfg), []
for n in range(1, N_CALLS + 1):
    phase[0] = f"call {n}"
    t0 = time.time()
    try:
        r = adapter.chat([{"role": "system", "content": synth.PROMPT}, {"role": "user", "content": user}],
                         schema=synth.SCHEMA, num_predict=max(cfg.num_predict, synth.OUTPUT_TOKENS))
        calls.append({"n": n, "status": "completed", "seconds": round(r.seconds, 1), "prompt_tokens": r.prompt_tokens,
                      "completion_tokens": r.completion_tokens, "schema_valid": r.parsed is not None})
    except ModelError as e:
        calls.append({"n": n, "status": "model_error", "error": str(e), "seconds": round(time.time() - t0, 1)})
    print(calls[-1], "temp", samples[-1]["temp_c"], flush=True)
    if n == 1:
        ps = subprocess.run(["ollama", "ps"], capture_output=True, text=True).stdout
    if calls[-1]["status"] != "completed":
        break
phase[0] = "cool-down"
t_end, cooled_after = time.time(), None
while time.time() - t_end < COOL_WAIT_S:
    time.sleep(4)
    if samples and int(samples[-1]["temp_c"]) < COOL_C:
        cooled_after = round(time.time() - t_end)
        break
stop.set()
load = [s for s in samples if s["phase"].startswith("call")]
done = [c for c in calls if c["status"] == "completed"]
checks = {
    "all_calls_completed": len(done) == N_CALLS,
    f"slowest_call_le_{MAX_CALL_S}s": bool(done) and max(c["seconds"] for c in done) <= MAX_CALL_S,
    "model_100pct_gpu": "100% GPU" in ps,
    f"below_{COOL_C}C_within_{COOL_WAIT_S}s": cooled_after is not None,
}
res = {
    "verdict": "PASS" if all(checks.values()) else "FAIL", "checks": checks, "calls": calls,
    "cooled_below_80c_after_s": cooled_after, "ollama_ps_after_call_1": ps.strip(),
    "model": cfg.model, "model_digest": model_digest(cfg), "num_ctx": cfg.num_ctx, "model_timeout_s": cfg.model_timeout_s,
    "prompt_version": synth.PROMPT_VERSION,
    "under_load": {"temp_max_c": max(int(s["temp_c"]) for s in load) if load else None,
                   "sm_mhz_min": min(int(s["sm_mhz"]) for s in load) if load else None,
                   "sm_max_mhz": load[0]["sm_max_mhz"] if load else None,
                   "vram_max_mib": max(int(s["mem_used_mib"]) for s in load) if load else None,
                   "samples": len(load),
                   "sw_thermal_active_samples": sum(s["sw_thermal"] == "Active" for s in load),
                   "hw_thermal_active_samples": sum(s["hw_thermal"] == "Active" for s in load)},
    "samples": samples,
}
json.dump(res, open(sys.argv[1], "w"), indent=1)
print(json.dumps({k: v for k, v in res.items() if k != "samples"}, indent=1))
