# BlackBox: evidence-grounded incident investigation

BlackBox investigates production incidents with a small local language model. It does not guess from
an alert alone. It collects evidence from the systems a team already uses (logs, metrics, traces, code
changes, builds and tickets), forms hypotheses about the cause, and writes a report in which every
claim cites the records that support it. If the evidence does not support a diagnosis, it abstains.

The whole system runs on one machine: the model is `qwen3:4b` served by Ollama, and the demo company
it investigates runs locally with a Grafana/Loki/Prometheus/Tempo stack, Jenkins, GitHub and Jira.

| Repository | What it holds |
|---|---|
| [likhith2366/blackbox](https://github.com/likhith2366/blackbox) | this repository: the investigator, API, web UI, evaluation harness, scenarios and results |
| [likhith2366/blackbox-demo-shop](https://github.com/likhith2366/blackbox-demo-shop) | the demo company's application code (checkout and payment services, shop UI); BlackBox investigates its commits |

**Team.** Likhith Vardhan Goruputi built BlackBox (investigator, synthesis, causal gate, evaluation).
Praneeth Kadem built the demo application. Bhavana built the integrations (observability stack,
Jenkins, GitHub and Jira connectors).

---

## Contents
1. [How it works](#how-it-works)
2. [Repository layout](#repository-layout)
3. [Requirements](#requirements)
4. [Quick start: tests and one investigation](#quick-start-tests-and-one-investigation)
5. [Running the live demo](#running-the-live-demo)
6. [Evaluation and results](#evaluation-and-results)
7. [Configuration and secrets](#configuration-and-secrets)
8. [Data honesty and known limits](#data-honesty-and-known-limits)
9. [Further documentation](#further-documentation)

---

## How it works

```
 alert / incident ──► Coordinator ──► evidence connectors ──► Investigator (LLM, tool calls)
                         │               Loki, Prometheus,          │
                         │               Tempo, git/GitHub,         ▼
                         │               Jenkins, Jira, config   Synthesis: hypotheses with
                         │                                       cited evidence ids
                         ▼                                          │
                   evidence ledger ◄────────────────────────────────┘
                         │
                         ▼
                   Causal gate (deterministic) ──► report: diagnosis or abstention
                         │                               │
                         ▼                               ▼
                   web UI / API                    Jira bug (optional)
```

1. **Incident in.** An incident is either a frozen snapshot (`scenarios/snapshots/INC-*`) or a live
   alert from the demo stack.
2. **Coordinator.** Before the model runs, the coordinator fetches the context every investigation
   needs: the alert window, recent deployments and the changes between the faulty deployment and the
   previous one.
3. **Investigator.** The model (`qwen3:4b`, temperature 0, seed 7, 8,192-token context) asks for more
   evidence through a fixed set of read-only tools (`blackbox/investigator/tools.py`). Every record it
   receives gets a stable evidence id. Budgets cap model calls, tool calls per round and evidence
   after the incident cutoff.
4. **Synthesis.** A fresh synthesis call ranks hypotheses. Each hypothesis names the owning
   component, the change, the mechanism and the effect, and cites evidence ids.
5. **Causal gate.** `blackbox/investigator/causal_gate.py` checks, without the model, that the cited
   records cover the change, mechanism, effect and timing roles and that every citation exists. If
   no hypothesis passes, BlackBox abstains instead of guessing.
6. **Report.** The report is shown in the web UI with clickable citations. You can ask follow-up
   questions (grounded in the same evidence) and file the result to Jira as a bug.

The final configuration is `configs/dev_v3e.yaml`.

---

## Repository layout

| Path | Contents |
|---|---|
| `blackbox/` | the system: `investigator/` (coordinator, tools, synthesis, causal gate, chat), `connectors/` (Loki, Prometheus, Tempo, local git, GitHub, Jenkins, Jira), `evidence/` (snapshot and live backends), `model/` (Ollama adapter), `reporting/` (summaries, Jira bug), `api/` (FastAPI server), `baselines/` (B0, B1), `cli.py` |
| `ui/blackbox-web/` | BlackBox web UI (React + Vite, port 5173) |
| `demo/` | demo runtime: fault controller and control API, telemetry bridge, load generator, deploy and workspace tooling; `demo/web/` is the shop UI (port 5174) |
| `tools/observability/` | Docker Compose for Grafana, Loki, Prometheus, Tempo, Alloy and Jenkins, with the provisioned dashboard |
| `scenarios/` | frozen incident snapshots and the code that builds and verifies them |
| `evaluator_private/` | answer keys and the fault manifest; never read by `blackbox/` |
| `eval/` | evaluation harness, scoring, metrics, worksheets and reports |
| `configs/` | run configurations; `frozen_v1.yaml` is the formal evaluation, `dev_v3e.yaml` the final system |
| `scripts/` | experiment runners, scoring scripts, `start_demo.py`, `verify_live_stack.py`, `seed_jira.py` |
| `runs/` | raw outputs of every run (`output.json`, traces, `provenance.json`) |
| `results/` | scored results and reports |
| `docs/` | design, experiments, known defects and reproduction notes |
| `tests/` | unit, contract and integration tests |

---

## Requirements

- Python 3.11
- [Ollama](https://ollama.com) with `qwen3:4b` (Q4_K_M). Results were produced on an RTX 3060 (6 GB)
  and an A100.
- For the live demo: Docker Desktop, Node.js 18+ with npm, and a clone of
  [blackbox-demo-shop](https://github.com/likhith2366/blackbox-demo-shop) next to this repository.
- Optional: a free Jira Cloud site, a GitHub token and the local Jenkins container, for those
  connectors.

```
git clone https://github.com/likhith2366/blackbox.git
git clone https://github.com/likhith2366/blackbox-demo-shop.git
cd blackbox
pip install -r requirements.txt
ollama pull qwen3:4b
```

---

## Quick start: tests and one investigation

```
python -m pytest -q
```
The tests need no model and no network. They check software behaviour, not diagnosis accuracy.
Strict `xfail` tests are open defects listed in `docs/KNOWN_DEFECTS.md`.

Investigate a frozen incident (needs Ollama running):
```
python -m blackbox.cli investigate --incident INC-3172 --system blackbox --config configs/dev_v3e.yaml --out runs/_manual/bb
python -m blackbox.cli show runs/_manual/bb/output.json
```
Baselines on the same incident:
```
python -m blackbox.cli investigate --incident INC-3172 --system b1 --b1-from runs/_manual/bb/output.json --config configs/dev_v3e.yaml --out runs/_manual/b1
python -m blackbox.cli investigate --incident INC-3172 --system b0 --config configs/dev_v3e.yaml --out runs/_manual/b0
```
B0 is a single model call on the alert. B1 is a single call given the evidence BlackBox retrieved.

---

## Running the live demo

All services run locally. Start them from this repository's root.

```
# 1. observability stack and Jenkins (Docker Desktop must be running)
docker compose -f tools/observability/docker-compose.yml up -d

# 2. demo telemetry and fault controller
python -m demo.telemetry_bridge
DEMO_TELEMETRY=stack python -m demo.control_api        # http://127.0.0.1:8710

# 3. BlackBox API and both web UIs
python scripts/start_demo.py                           # API :8700, BlackBox UI :5173, shop UI :5174

# 4. shopper traffic
python -m demo.loadgen --duration 10800 --rps 3

# check everything is up
python scripts/verify_live_stack.py
```

| Service | Address |
|---|---|
| BlackBox UI | http://127.0.0.1:5173 |
| BlackBox API | http://127.0.0.1:8700/api/health |
| Demo shop | http://127.0.0.1:5174 (fault controls at `#/controls`) |
| Demo control API | http://127.0.0.1:8710/api/state |
| Grafana | http://127.0.0.1:3000 (dashboard `blackbox-incident`) |
| Prometheus | http://127.0.0.1:9090 |
| Loki | http://127.0.0.1:3100 |
| Tempo | http://127.0.0.1:3200 |
| Jenkins | http://127.0.0.1:8080 (job `demo-shop-ci`) |

**Demo flow.**
1. Open the shop and place a few orders; the Grafana dashboard shows healthy traffic.
2. Ship a faulty change to the demo shop, for example the cart "remove" button that does nothing
   (fault `cart-remove-noop`), either from the shop's `#/controls` page or by pushing the commit to
   the demo-shop repository and building it in Jenkins.
3. Errors appear in Loki and the error-rate panels in Prometheus/Grafana, and an alert fires.
4. In the BlackBox UI, start an investigation of the alert. The report names the owning component and
   the change, and cites the log, metric, trace and commit records.
5. Ask follow-up questions in **Ask BlackBox**, then use **File to Jira** to open a bug.
6. Reset the shop to its healthy baseline: `curl -X POST http://127.0.0.1:8710/api/reset`.

Stop the UIs and API with `python scripts/start_demo.py --stop` and the stack with
`docker compose -f tools/observability/docker-compose.yml down`.

More detail: `docs/LIVE_INTEGRATION.md`, `docs/DEMO_WALKTHROUGH.md`, `docs/CHAT.md`.

---

## Evaluation and results

**Formal evaluation (`eval_v1`).** Nine frozen scenarios, three systems (BlackBox, B0, B1), plus
repeats and source ablations: 47 runs with frozen code and `configs/frozen_v1.yaml`. The original
system abstained correctly on both non-diagnosable cases and on the healthy case, but diagnosed none
of the four diagnosable cases. The main reason was that it never queried change sources. Full
results: `docs/EVAL_V1_RESULTS.md` and `results/eval_v1/`.

**Targeted changes after the evaluation.** Each change was tested on its own, on development
incidents or live faults, never on the frozen evaluation cases:

| Problem | Change | Write-up |
|---|---|---|
| Change sources never queried | change check, refused repeats, prompt example | `docs/V2_DEV_EXPERIMENT.md` |
| Citation count accepted wrong diagnoses | deterministic causal gate | `docs/CAUSAL_GATE_EXPERIMENT.md` |
| Ledger not revised after gate refusals | change expansion, fresh synthesis, gate ranking | `docs/LIVE_FAULT_SWEEP.md` |
| Older deployed change shown as new | compare with the previous deployment | `docs/CONFIG_PROVENANCE_FIX.md` |
| Alerting service named as owner | separate owner and symptom fields | `docs/LIVE_FAULT_SWEEP.md` |
| Rationale written before hypotheses (rejected) | reverted | `docs/RATIONALE_FIRST_EXPERIMENT.md` |

**Final configuration, live faults.** Nine live investigations ran with `configs/dev_v3e.yaml`: seven
completed and two failed on infrastructure. In all seven, the fault's change was retrieved and the
owning component named. The top hypothesis cited the fault's change in four. Two gave the complete
mechanism, three were partial, one was wrong and one repeated a static checker's wording. Run
directories are in `runs/ui_jobs/` and `runs/live_faults_*`.

**Reliability.** Across the saved BlackBox runs, no evidence after the incident cutoff reached the
model and no run exceeded its call budget. Of 1,342 citations in 156 reports, 4 were invalid.

These are small samples on one demo system. Treat them as case studies, not benchmark accuracy.

---

## Configuration and secrets

Live connectors read settings from environment variables or a git-ignored `.env.local` file in the
repository root. `.env.example` lists every variable name, with no values:

- Jira: `JIRA_BASE_URL`, `JIRA_EMAIL`, `JIRA_API_TOKEN`, `JIRA_PROJECT`, `JIRA_INCIDENT_PROJECT`
- Jenkins: `JENKINS_URL`, `JENKINS_USER`, `JENKINS_API_TOKEN`, `JENKINS_JOB`
- GitHub: `GITHUB_TOKEN` (or the `gh` CLI), `BLACKBOX_GITHUB_REPO`
- Demo repository: `BLACKBOX_GIT_REPO_DIR`, `BLACKBOX_COMPANY_REPO` (default `../blackbox-demo-shop`)
- Observability: `BLACKBOX_LOKI_URL`, `BLACKBOX_PROMETHEUS_URL`, `BLACKBOX_TEMPO_URL`

Never commit `.env.local`. All connectors are read-only, except filing a Jira bug, which happens only
when you click **File to Jira**.

---

## Data honesty and known limits

- Logs, metrics and traces come from actually running the demo services. Jira history, older builds
  and older commit history in the frozen snapshots are team-written fixtures marked `fixture: true`.
- The evaluation reads only frozen snapshots; the harness refuses live backends. Answer keys live in
  `evaluator_private/`, and a test checks that `blackbox/` never reads them.
- The model is small. Running at temperature 0 with a fixed seed still gave different answers on some
  repeats, because of the serving stack.
- Open defects are listed, with their tests, in `docs/KNOWN_DEFECTS.md`.

---

## Further documentation

| Document | Topic |
|---|---|
| `docs/REPRODUCE.md` | every command, in dependency order |
| `docs/milestone2.md` | original design and metric definitions |
| `CONTRACT.md` | data contracts and schemas |
| `docs/EVAL_V1_RESULTS.md` | formal evaluation results |
| `docs/LIVE_FAULT_SWEEP.md` | live fault experiments |
| `docs/LIVE_INTEGRATION.md` | live connectors and their guarantees |
| `docs/KNOWN_DEFECTS.md` | open and fixed defects |
| `docs/PROVENANCE.md` | how runs record code revision, config hash and model digest |
| `docs/COMMIT_MAP.md` | mapping between development and published commits |
