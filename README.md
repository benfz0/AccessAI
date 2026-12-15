# AccessAI — Find a journey that works for you.

**Category**: Agents for Good · **Framework**: Google ADK v2 (`google-adk>=2.0.0,<3.0.0`, Python 3.13) · **Mode**: Offline-first local prototype (fictional downtown-Toronto-inspired data; Gemini disabled by default)

---

## The Human Problem & User Benefit

Standard maps assume that the closest destination and shortest route are the best choice. For someone using a wheelchair, pushing a stroller, managing limited walking endurance, or recovering from surgery, **proximity alone cannot tell you whether you can actually complete the trip**. One stepped entrance, one 350-metre stretch without a bench, or one broken concourse elevator can turn a five-minute errand into a dead end.

**AccessAI** answers one practical question before you leave home:

> *“Can this person complete the whole journey given their mobility needs and the conditions along the way?”*

By evaluating the **entire journey** — first and last walking segments, continuous walking between usable benches (including after the last bench), alternative entrances, slopes, doorway widths, opening hours, transit access, return schedules, and live disruptions — AccessAI helps users choose routes with less guesswork, fewer wasted trips, and greater everyday independence.

- **Nontechnical overview**: [`PROJECT_OVERVIEW.md`](PROJECT_OVERVIEW.md)
- **Technical architecture & Mermaid diagrams**: [`ARCHITECTURE.md`](ARCHITECTURE.md)
- **Evaluation benchmark & WCAG verification**: [`EVALUATION.md`](EVALUATION.md)
- **3-minute competition demo script & elevator pitches**: [`DEMO.md`](DEMO.md)
- **Future Google Cloud & Toronto pilot transition plan**: [`CLOUD_MIGRATION.md`](CLOUD_MIGRATION.md)

---

## Intended Users

AccessAI asks only about **functional requirements** — never medical diagnoses, age, or disability labels — and supports:
- Wheelchair and mobility-device users
- Older adults
- People recovering from injuries or surgery
- People with limited walking endurance or fatigue
- Parents and caregivers using strollers

---

## Key Features

- **Strict 3-Way Deterministic Classification (`app/evaluator.py`)**:
  - `COMPATIBLE` — Fresh, consistent evidence satisfies every mandatory requirement; ranked transparently without opaque model scores.
  - `UNKNOWN` — No confirmed failure, but required evidence is missing, stale (`> 90d` structural / `> 24h` operational), or conflicting; displayed separately with explicit `facts_to_verify`.
  - `INCOMPATIBLE` — At least one mandatory constraint is confirmed to fail; never recommended as compatible.
- **Whole-Journey Math**: Tracks `max_total_walk_m` and `max_continuous_walk_m` separately, accumulates walking continuously across segment boundaries (segment boundaries do **not** count as rests), includes walking after the last usable bench through to the entrance, and optionally evaluates the **return journey** separately.
- **Single Simple ADK v2 Agent (`app/agent.py`)**: One `access_ai_agent` with 6 independently testable Python function tools — no sub-agents, ambient processes, or elaborate workflow graphs. `before_model_callback` (`guard_gemini_disabled`) blocks cloud calls while `ACCESSAI_ENABLE_GEMINI=false`.
- **WCAG 2.2 AA Local Web Interface (`app/web_server.py`, `app/web/`)**: Pure HTML, CSS, vanilla JS, and Python `http.server` with zero external assets or online maps. Includes 5 example presets, live editable constraints, a local simulated SVG schematic paired with an equivalent step-by-step textual itinerary, expandable *"Why was a closer option ruled out?"*, a 6-control disruption & fatigue simulator with side-by-side **Before vs. After** replanning, and a **Reset demo** control.
- **Consent-Gated Local Preference Persistence**: Functional preferences persist across restarts in `data/accessai_prefs.db` only after explicit `consent_granted=True`, kept strictly separate from operational facts in `data/accessai_ops.db`.
- **Privacy-Preserving Local Observability (`app/observability.py`)**: Redacted local JSONL logs (excluded from Git), ADK `BasePlugin` + local in-memory OpenTelemetry spans, 7-stage single-request developer trace, live nearest-first baseline comparison with counts and denominators, and explicit `"unavailable_offline"` marking for model metrics.

---

## Example Journey (Rehearsed on Local Fictional Fixtures)

1. **Request**: A person recovering from a leg injury searches for a pharmacy within 2 km from *Union Commons Hub (Fictional)*, requiring **step-free access** and a **300 m continuous walking limit**.
2. **Closest pharmacy rejected**: *King Corner Apothecary (Fictional)* (~311 m) is ruled **`INCOMPATIBLE`** on both entrances — 2 front steps and a blocked rear ramp (alley resurfacing).
3. **Compatible route recommended**: *Concourse Health Pharmacy (Fictional)* via `Indoor PATH Concourse via Bay Elevator` (`515 m` total walk, **`190 m` longest uninterrupted walk**, `150 m` final stretch after last bench, `11.8 min`, `100%` indoor, automatic `102 cm` door, usable benches at `190 m` and `140 m`).
4. **Uncertain option separated**: *Queen West Community Pharmacy (Fictional)* is classified **`UNKNOWN`** due to unverified curb cuts and stale verification data (`2026-04-10`).
5. **Elevator outage replan**: Toggling `Elevator outage (Bay Concourse Elevator)` immediately invalidates the indoor PATH route and switches side by side to `Surface Low-Floor Bus 6B to Bay Street Entrance` (`290 m` total walk, **`150 m` longest stretch**, `12.2 min`, **zero elevator dependencies**).

*(No screenshots are embedded because Step 1 rules prohibit installing headless browsers or extra screenshot tools; start the local interface on `http://127.0.0.1:8080` below to view the live working application directly.)*

---

## Architecture & Project Structure

AccessAI uses one ADK v2 `Agent` (`access_ai_agent`) + six Python function tools (`find_nearby_destinations`, `get_accessibility_details`, `get_candidate_routes`, `evaluate_route_accessibility`, `check_disruptions`, `manage_mobility_preferences`) over pure deterministic evaluation logic. See [`ARCHITECTURE.md`](ARCHITECTURE.md) for all 8 Mermaid diagrams.

```text
AccessAI/
├── .agents-cli-spec.md          # Project rules & specification across all 7 steps
├── .env.example                 # Separated official Google vs. AccessAI config template (offline default)
├── .gitignore                   # Excludes .venv, .env, SQLite *.db, logs/, *.jsonl, .adk/, caches
├── ARCHITECTURE.md              # Technical architecture & 8 Mermaid diagrams
├── CLOUD_MIGRATION.md           # Future Google Cloud transitions & Toronto pilot guide
├── DEMO.md                      # Rehearsed 3-minute video script + 15s / 30s / 60s elevator pitches
├── EVALUATION.md                # Step 3 benchmark, Step 4 WCAG/UI & Step 6 observability report
├── GEMINI.md                    # Workspace constraints for coding agents
├── PROJECT_OVERVIEW.md          # Nontechnical overview for everyday users, judges & advocates
├── README.md                    # Project home, setup, verification & limitations
├── agents-cli-manifest.yaml     # Google Agents CLI manifest (root_agent_name: access_ai_agent)
├── pyproject.toml               # Single authorized dependency: google-adk>=2.0.0,<3.0.0
├── uv.lock                      # Locked project-local dependency graph
├── app/
│   ├── __init__.py              # Exports root_agent, app, create_local_runner
│   ├── agent.py                 # Single ADK v2 Agent (`access_ai_agent`), offline guard & SQLite Runner
│   ├── clock.py                 # Controllable DemoClock for reproducible timestamps & tests
│   ├── config.py                # Local RuntimeConfig (stdlib os.environ; ACCESSAI_ENABLE_GEMINI=false)
│   ├── db_cli.py                # Local SQLite seed / reset / status / disrupt CLI
│   ├── demo.py                  # Offline 4-turn direct-tool demo (explicitly non-LLM)
│   ├── eval_harness.py          # 12-scenario Step 3 benchmark & nearest/shortest baseline comparison
│   ├── evaluator.py             # Deterministic walking/bench math, 3-way classifier, ranker & replanner
│   ├── fixtures.py              # 20 fictional destinations, 8 transit points, 15 benches, 26 routes, 10 disruptions
│   ├── geo.py                   # Pure stdlib Haversine distance & travel-time helpers
│   ├── models.py                # Pure stdlib dataclasses & enums (mandatory vs. preferences; 3-way status)
│   ├── observability.py         # Redacted local JSONL logging, ADK BasePlugin & local OTel spans, baseline metrics
│   ├── providers.py             # Stdlib typing.Protocol integration seams for future cloud/Toronto feeds
│   ├── storage.py               # Separate SQLite stores for operational facts vs. consented user preferences
│   ├── tools.py                 # Six independently testable ADK Python function tools
│   ├── web_server.py            # Local Python stdlib HTTP server (`http.server`) reusing the real tools
│   └── web/                     # Local WCAG 2.2 AA UI (index.html, styles.css, app.js — zero external assets)
└── tests/
    ├── eval/                    # ADK EvalSet & eval_config.yaml for future Gemini runs (UNVERIFIED offline)
    ├── test_fixtures_and_storage.py
    ├── test_evaluator_and_rules.py
    ├── test_tools_and_memory.py
    ├── test_demo_and_agent.py
    ├── test_step3_evaluation.py
    ├── test_observability.py
    └── test_web_ui.py
```

---

## Reproducible Local Setup & Commands

### What Works Without Any Credentials or Cloud Accounts
Everything needed to inspect, run, demonstrate, and test AccessAI works **100% locally and offline**:
- Seeding, inspecting, disrupting, and resetting the fictional SQLite databases
- All 6 Python function tools, deterministic evaluator, replanner, and consent-gated local preference storage
- The 4-turn offline direct-tool CLI demonstration (`app.demo`)
- The complete WCAG 2.2 AA local web interface with simulated SVG schematic, disruption toggles, and collapsible developer/impact observability panel (`app.web_server`)
- All **54** automated unit, accessibility/contrast, observability, and HTTP E2E tests plus the 12-scenario baseline benchmark (`app.eval_harness`)

### 1. Create Isolated Environment & Install Authorized Dependencies
Uses `uv` with the locked `pyproject.toml` / `uv.lock` (installs only `google-adk>=2.0.0,<3.0.0` and its required dependencies into project-local `.venv`):
```bash
cd /usr/local/google/home/benzaidfoued/work/AccessAI
uv sync --frozen
```
*(In offline/sandboxed shells where `.venv` is already synced, add `--no-sync` to `uv run` commands so `uv` makes zero network calls.)*

### 2. Configuration (`.env.example`)
No `.env` file is required for offline execution (`ACCESSAI_ENABLE_GEMINI=false` by default). Review [`.env.example`](.env.example), which cleanly separates:
- **Section A**: Active offline defaults (`ACCESSAI_*` paths, demo clock, local provider defaults)
- **Section B**: Official Google Cloud / GenAI / ADK / OpenTelemetry settings (commented out)
- **Section C**: Proposed future cloud & Toronto pilot variables (commented out)

### 3. Seed, Inspect, Disrupt, and Reset Local Fixtures
```bash
uv run --no-sync python -m app.db_cli seed
uv run --no-sync python -m app.db_cli status
uv run --no-sync python -m app.db_cli disrupt disr_bay_elevator_outage --active
uv run --no-sync python -m app.db_cli reset
```

### 4. Start the Local Accessible Web Interface (Offline, Port `8080`)
```bash
uv run --no-sync python -m app.web_server --host 127.0.0.1 --port 8080
```
Open `http://127.0.0.1:8080` in your browser. Click **Reset demo** between presentations.

### 5. Run the Offline 4-Turn Direct-Tool Demo & Full Test/Benchmark Suite
```bash
# Offline 4-turn direct-tool conversation demo (non-LLM)
uv run --no-sync python -m app.demo

# Full 54-test local unittest suite (core, Step 3 scenarios, WCAG/E2E UI, observability)
uv run --no-sync python -m unittest discover -s tests -v

# Standalone 12-scenario evaluation & nearest/shortest baseline JSON report
uv run --no-sync python -m app.eval_harness
```

### 6. Future Opt-In: Enabling & Evaluating Gemini via Separate ADK Web (`:8000`)
Only when you intentionally choose to supply credentials (never required for local development):
1. Copy `.env.example` to `.env` (gitignored), set `ACCESSAI_ENABLE_GEMINI=true`, and configure either `GEMINI_API_KEY` (Developer API) or `GOOGLE_GENAI_USE_VERTEXAI=true` + `GOOGLE_CLOUD_PROJECT` + `GOOGLE_CLOUD_LOCATION` (Vertex AI via ADC).
2. Start ADK Web separately from the custom local UI:
   ```bash
   uv run --no-sync adk web \
     --host 127.0.0.1 \
     --port 8000 \
     --session_service_uri sqlite:///data/adk_sessions.db \
     --memory_service_uri sqlite:///data/adk_memory.db \
     .
   ```
3. Run the prepared ADK model-dependent evaluation set (`tests/eval/accessai_model_evalset.json` + `tests/eval/eval_config.yaml`):
   ```bash
   uv run --no-sync adk eval app tests/eval/accessai_model_evalset.json \
     --config_file_path tests/eval/eval_config.yaml
   ```

---

## Measured Results (Simulated Offline Fixtures)

All metrics below are verified offline over synthetic fixtures (full breakdown in [`EVALUATION.md`](EVALUATION.md)). They represent **simulated outcomes only** and make no claims of real-world safety, injuries prevented, trips completed, or time saved.

| Verification Area | Measured Result |
|---|---|
| **Automated test suite (`unittest`)** | **54 / 54 passed** (core, Step 3 benchmark, Step 4 WCAG/UI E2E, Step 5 boundaries, Step 6 observability) |
| **Step 3 exact scenario match (AccessAI vs. Nearest-First baseline)** | **12 / 12** (100.0%) vs. **1 / 12** (8.3%) |
| **Route-level 3-way classification accuracy** | **37 / 37** (100.0%) |
| **Incompatible routes labelled `COMPATIBLE`** | **0 / 22** (0.0% — target zero achieved) |
| **Mandatory violations (AccessAI vs. Nearest-First baseline)** | **0 / 7** (0.0%) vs. **9 / 12** (75.0%) |
| **Correct abstentions / False abstentions** | **5 / 5** (100.0%) correct · **0 / 7** (0.0%) false |
| **Successful replans** | **4 / 4** (100.0%) |
| **WCAG 2.2 AA measured color contrast (`styles.css` & SVG)** | All text **7.54:1 – 14.64:1** (`>= 4.5:1`); focus ring **5.02:1**, input borders **4.28:1** (`>= 3.0:1`) |

---

## Honest Limitations & Future Opportunities

- **Simulated fictional dataset**: All 20 destinations, 8 transit points, 15 benches, 26 routes, and 10 disruptions are synthetic downtown-Toronto-inspired fixtures; AccessAI never guarantees real-world safety.
- **Unverified live Gemini layer**: Live Gemini tool selection, argument extraction, natural-language explanation quality, and LLM latency remain **UNVERIFIED** while `ACCESSAI_ENABLE_GEMINI=false`.
- **Unverified live browser & assistive-tech rendering**: Programmatic HTML, label, contrast, and HTTP E2E checks passed, but live screen-reader speech (NVDA/VoiceOver/Orca), real browser Tab focus order, 200%/400% zoom reflow at 320px, and physical mobile touch testing remain **UNVERIFIED** (no browser automation packages installed per Step 1 rules; tools like Playwright, axe-core, Lighthouse, pytest, or ruff could assist in another environment).
- **Future Toronto pilot & Google Cloud path**: See [`CLOUD_MIGRATION.md`](CLOUD_MIGRATION.md) for proposed transitions to Google Cloud Agent Runtime, Vertex AI Gemini, Firestore, Cloud Run, Cloud Observability, Google Places/Routes APIs (with strict ToS compliance), and Toronto open data / TTC / Metrolinx / ECCC / verified community partnerships.
