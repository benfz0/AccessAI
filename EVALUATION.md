# AccessAI — Local Evaluation Report (`EVALUATION.md`)

**Evaluation Date (Demo Clock)**: `2026-12-15T10:30:00-05:00`  
**Environment**: Local offline Python `3.13.18` (`.venv`), `google-adk==2.16.1`, `google-agents-cli==1.18.0`, Python standard library `unittest` + built-in `google.adk.evaluation` (`EvalSet`, `TrajectoryEvaluator`). Zero extra testing packages installed; zero cloud calls or credentials used (`ACCESSAI_ENABLE_GEMINI=false`).

---

## 1. Separation of Verified Python Checks vs. Unverified Model-Dependent Evaluations

| Evaluation Layer | Status | Scope & What Was Executed |
|---|---|---|
| **Deterministic Python Logic & Tools (`unittest` + `app/eval_harness.py`)** | **VERIFIED (35/35 core tests passed)** | All 6 Python function tools, SQLite operational & preference repositories, cross-segment walking math, post-last-bench enforcement, 3-way `INCOMPATIBLE` / `UNKNOWN` / `COMPATIBLE` classifier, transparent ranker, return-journey verification, replanning diffs, baseline comparison, and ADK SQLite session/memory persistence. |
| **Offline ADK Evaluation Schema & Trajectory Wiring (`google.adk.evaluation`)** | **VERIFIED (3/3 eval cases validated)** | Validated `tests/eval/accessai_model_evalset.json` with `EvalSet.model_validate(...)` and exercised `TrajectoryEvaluator(threshold=1.0)` offline on reference tool trajectories (no LLM calls). |
| **Step 4 Local Web UI, WCAG Contrast, Static A11y & HTTP E2E (`tests/test_web_ui.py` + `node --check`)** | **VERIFIED (13/13 UI tests passed)** | Programmatic WCAG 2.2 AA contrast ratios for all CSS & SVG tokens, HTML landmarks/headings/skip-link/explicit form labels/ARIA live regions, CSS reduced-motion/responsive/44px-target/text-scaling checks, zero-external-asset enforcement, JS syntax validation, and live stdlib HTTP server E2E flows (all 5 presets, all 5 disruptions + reduced endurance replan diff, validation errors, consent-gated preferences, reset). |
| **Step 6 Local Observability, Privacy Redaction, ADK Tracing & Reset (`tests/test_observability.py`)** | **VERIFIED (5/5 observability tests passed; 54/54 total)** | Redacted local JSONL logging (gitignored), pseudonymous session IDs, strict exclusion of GPS coordinates/street addresses/medical terms/raw conversations/secrets/private reasoning, local OpenTelemetry `InMemorySpanExporter` spans, ADK `BasePlugin` real `usage_metadata` capture (and explicit `"unavailable_offline"` marking when Gemini is disabled), nearest-first baseline comparison counts & denominators verified against test cases, 7-stage single-request trace, and `/api/reset` log/counter clearing. |
| **Live Browser Rendering & Assistive Technology UI Checks** | **UNVERIFIED (no headless browser/AT installed)** | Live screen-reader speech output (VoiceOver/NVDA/Orca), real browser Tab focus order & focus-ring paint, 200%/400% browser zoom reflow at 320px viewport, and physical mobile touch ergonomics were **not run** because no extra browser-testing packages were installed under Step 1 constraints. |
| **Model-Dependent Gemini Evaluations (`tests/eval/accessai_model_evalset.json`, `tests/eval/eval_config.yaml`)** | **UNVERIFIED (Gemini disabled)** | Live Gemini tool selection, tool argument extraction, natural-language explanation quality, multi-turn conversational adaptation, and end-to-end model + tool latency were **not run** under Step 1 local/offline constraints. |

---

## 2. Defects Discovered and Fixed During Step 3 Evaluation

Before final test runs, auditing and executing the 12 Step 3 scenarios uncovered four concrete issues that were fixed and re-verified:

1. **Stale elevator segment skipped when only `elevator_required=True` was specified (`app/evaluator.py`)**: The segment staleness gate previously checked `step_free_required`, `wheelchair_required`, and `max_continuous_walk_m`, omitting `elevator_required` and `seg.elevator_id is not None`. Fixed so stale operational elevator segments (`> 24h`) always classify as `UNKNOWN` rather than `COMPATIBLE`.
2. **Transit access point elevator freshness and conflicting elevator reports (`app/evaluator.py`)**: `TransitAccessPoint.verified_at` was not freshness-checked when `tap.elevator_id` was present, and conflicting elevator reports (`severity="conflicting"` / `disruption_type="conflicting_report"`) were routed to `INCOMPATIBLE` instead of `UNKNOWN`. Fixed so confirmed outages classify `INCOMPATIBLE`, while stale or conflicting elevator reports classify `UNKNOWN` with explicit `facts_to_verify`, and elevator schedule checks cover both segment start and end times.
3. **Missing entrance ramp slope under `max_slope_percent` (`app/evaluator.py`)**: A step-free entrance with `ramp_slope_percent=None` previously did not trigger `UNKNOWN` when `max_slope_percent` was set. Fixed to emit `UNKNOWN` with an explicit slope verification item.
4. **Benchmark ground-truth consistency on `S05_fatigue` (`app/eval_harness.py`)**: Initial benchmark execution returned `36/37` route classifications because `S05_fatigue` expected `rt_queen_pharma_streetcar` to be `UNKNOWN` under a `150m` continuous limit, whereas Segment 1 already has a verified `190m` stretch (`> 150m`) — a known mandatory failure that correctly takes precedence as `INCOMPATIBLE`. Corrected the ground-truth label and added a unit assertion requiring `routes_classified_correctly == routes_total` across every scenario (`37/37`).

---

## 3. AccessAI vs. Nearest-Destination / Shortest-Route Baseline

Both systems were evaluated on the **exact same fictional SQLite fixtures** across **12 recommendation scenarios** (7 where a compatible route exists and 5 where no compatible route exists and abstention is required) plus **8 boundary checks**, **4 replanning checks**, and **1 full memory lifecycle check**. All metrics include explicit denominators so returning no results cannot appear as success.

| Metric | AccessAI (Deterministic Python Tools) | Baseline (Nearest Dest & Shortest Route) | Notes / Target |
|---|---:|---:|---|
| **Exact expected outcome match** | **12 / 12** (100.0%) | 1 / 12 (8.3%) | Includes both feasible picks and required abstentions |
| **Route-level 3-way classification accuracy** | **37 / 37** (100.0%) | N/A (no classifier) | Across all candidate routes in the 12 scenarios |
| **Incompatible routes labelled `COMPATIBLE`** | **0 / 22** (0.0%) | N/A | **Target: `0 / 22` achieved** |
| **Unknown routes labelled `COMPATIBLE`** | **0 / 4** (0.0%) | N/A | Never promotes missing/stale/conflicting routes |
| **Compatible recommendations (recall on feasible scenarios)** | **7 / 7** (100.0%) | 1 / 7 (14.3%) | Proves AccessAI does not over-abstain |
| **Incompatible recommendations (mandatory violations)** | **0 / 7** (0.0%) | **9 / 12** (75.0%) | Denominator = recommendations made |
| **Unknown routes recommended as compatible** | **0 / 2** (0.0%) | **2 / 2** (100.0%) | `S04` missing entrance + `S10` stale/conflicting elevator |
| **Abstentions (total)** | **5 / 12** | 0 / 12 | Split below into correct vs. false abstentions |
| **Correct abstentions (infeasible / unknown scenarios)** | **5 / 5** (100.0%) | 0 / 5 (0.0%) | `S04`, `S06`, `S07`, `S08`, `S10` |
| **False abstentions (missed feasible scenarios)** | **0 / 7** (0.0%) | 0 / 7 (0.0%) | Confirms zero-result abstention is not gaming safety |
| **Successful replans** | **4 / 4** (100.0%) | 0 / 4 (0.0%) | Elevator outage, fatigue, return failure, no-route fallback |
| **Boundary checks passed** | **8 / 8** (100.0%) | N/A | Exact limits, +1m/+0.1%/-1cm overruns, consecutive legs, closed bench |
| **Memory CRUD + restart persistence** | **1 / 1** (100.0%) | N/A | Consent gate, save, restart, retrieve, edit, restart, delete |
| **Max longest uninterrupted walk (recommended)** | **260 m** *(all within user limits)* | **350 m** *(violates limits)* | `260 m` occurred only for `S12c` stroller user with no walk cap |
| **Mean longest uninterrupted walk (recommended)** | **185.7 m** | **248.8 m** | Across scenarios where a route was recommended |

---

## 4. Detailed 12-Scenario Breakdown

| # | Scenario | Independent Expected Outcome | AccessAI Result (Longest Walk) | Baseline Result (Longest Walk) | Status |
|---|---|---|---|---|---|
| 1 | `S01_nearest_pharmacy` (250m stairs vs. 650m step-free w/ seats at 220m & 440m; 300m limit) | Recommend `rt_s01_safe_650_seated` (`COMPATIBLE`); reject 250m stairs | `rt_s01_safe_650_seated` (`220m <= 300m`) | `rt_s01_near_250_stairs` (`250m`, **stairs violation**) | PASS |
| 2 | `S02_walking_endurance` (1,000m total / 200m continuous; two 800m routes, one w/ 350m stretch) | Recommend `rt_s02_b_800_seated180`; reject 350m stretch | `rt_s02_b_800_seated180` (`180m <= 200m`) | `rt_s02_a_800_gap350` (`350m > 200m`, **violation**) | PASS |
| 3 | `S03_elevator_outage` (disable `elev_bay_concourse`, replan & explain) | Replan to `rt_concourse_pharma_surface_bus` (avoids failed elevator) | `rt_concourse_pharma_surface_bus` (`150m`, no elevator) | `rt_king_pharma_front` (**steps violation**, no replan) | PASS |
| 4 | `S04_missing_entrance_data` (step-free required, entrance data missing) | Classify `UNKNOWN`, abstain with `facts_to_verify` | Abstained (`UNKNOWN`, `facts_to_verify` listed) | Recommended `rt_s04_missing_entry` (**UNKNOWN as safe**) | PASS |
| 5 | `S05_fatigue` (reduce continuous limit 300m -> 150m, preserve step-free + washroom) | Replan to `rt_concourse_pharma_surface_bus` (`150m <= 150m`) | `rt_concourse_pharma_surface_bus` (`150m`, constraints preserved) | `rt_king_pharma_front` (**steps + washroom violation**) | PASS |
| 6 | `S06_accessible_dest_inaccessible_journey` (step-free restaurant; all routes have stairs/no curbs) | Confirm step-free entrance, reject all routes (`INCOMPATIBLE`) | Abstained (`0/2` compatible, `2/2` `INCOMPATIBLE`) | `rt_s06_stairs` (`320m`, **stairs violation**) | PASS |
| 7 | `S07_return_failure` (outbound 21:15 OK, elevator closes 22:30 before 22:45 return) | Flag round trip `INCOMPATIBLE` (no alternative) | Abstained (outbound `COMPATIBLE`, return `INCOMPATIBLE`) | `rt_king_station_indoor` (**stranded on return**) | PASS |
| 8 | `S08_no_feasible_option` (snowstorm + Bay elevator outage) | Abstain (`0` compatible), preserve rules, offer fallback options | Abstained + 5 realistic options to investigate | `rt_king_pharma_front` (**steps + snow violation**) | PASS |
| 9 | `S09_memory_lifecycle` (consent, save, restart, retrieve, edit, restart, delete) | Full consent-gated persistence across restarts | `permission_required` -> `saved` -> persisted -> `updated` -> `deleted` | N/A | PASS |
| 10 | `S10_freshness_elevators` (stale >24h & conflicting elevator reports, elevator required) | Classify both `UNKNOWN`, abstain | Abstained (`2/2` `UNKNOWN`, `0` labelled `COMPATIBLE`) | `rt_s10_stale_elevator` (**stale report as safe**) | PASS |
| 11 | `S11_boundaries` (8 sub-checks: exact limits, +1m total, +1m continuous, consecutive 160m+150m, open vs. closed bench, 6.1% slope, 84cm door) | `8/8` exact boundary verdicts | `8/8` passed | N/A | PASS |
| 12a | `S12a_personalization_wheelchair` (`>=90cm` door, `<=5%` slope, washroom, indoor pref) | Recommend `rt_s12_indoor_elev` | `rt_s12_indoor_elev` (`190m`) | `rt_s12_compact` (`84cm`, `7%`, no washroom — **violation**) | PASS |
| 12b | `S12b_personalization_endurance` (`<=400m` total, `<=160m` continuous) | Recommend `rt_s12_bus_short_walk` | `rt_s12_bus_short_walk` (`150m <= 160m`, `290m` total) | `rt_s12_compact` (`260m > 160m` — **violation**) | PASS |
| 12c | `S12c_personalization_stroller` (`>=80cm` door, `<=8%` slope, avoid single elevator) | Recommend `rt_s12_compact` | `rt_s12_compact` (`260m`, 0 elevators) | `rt_s12_compact` (`260m`) | PASS |

---

## 5. Measured Local Python Tool Latency

Measured with `time.perf_counter()` across the full Step 3 benchmark against local SQLite databases (no network/model calls):

| Tool | Calls | Mean (ms) | p50 (ms) | p95 (ms) | Max (ms) |
|---|---:|---:|---:|---:|---:|
| `check_disruptions` | 2 | 1.900 | 1.745 | 2.055 | 2.055 |
| `find_nearby_destinations` | 1 | 3.098 | 3.098 | 3.098 | 3.098 |
| `get_accessibility_details` | 2 | 4.289 | 3.481 | 5.097 | 5.097 |
| `get_candidate_routes` | 1 | 5.945 | 5.945 | 5.945 | 5.945 |
| `manage_mobility_preferences` | 6 | 6.288 | 7.553 | 9.842 | 11.174 |
| `evaluate_route_accessibility` | 32 | 13.408 | 7.235 | 46.926 | 49.024 |

*(Higher p95/max on `evaluate_route_accessibility` corresponds to multi-route category sweeps evaluating 6 routes and reloading operational SQLite rows fresh on every call.)*

---

## 6. Model-Dependent Gemini Evaluations — **UNVERIFIED (Offline)**

Live Gemini execution is intentionally disabled (`ACCESSAI_ENABLE_GEMINI=false`) under Step 1 constraints. The following model-dependent dimensions have prepared ADK evaluation artifacts in [`tests/eval/accessai_model_evalset.json`](tests/eval/accessai_model_evalset.json) and [`tests/eval/eval_config.yaml`](tests/eval/eval_config.yaml), validated structurally offline with `EvalSet` and `TrajectoryEvaluator`, and remain **UNVERIFIED** until the user opts in to live Gemini credentials:

| Model-Dependent Dimension | Verification Status | Planned Criteria (When Gemini Enabled) |
|---|---|---|
| **Tool selection** | **UNVERIFIED** | Chooses `find_nearby_destinations`, `get_accessibility_details`, `get_candidate_routes`, `check_disruptions`, `evaluate_route_accessibility`, and `manage_mobility_preferences` appropriately without guessing. |
| **Tool argument extraction** | **UNVERIFIED** | Correctly separates `max_total_walk_m` vs. `max_continuous_walk_m`, mandatory flags vs. soft preferences (`prefer_indoor`), `evaluate_return=True`, and `consent_granted=False` before user confirmation. |
| **Explanation & trade-off quality** | **UNVERIFIED** | Explains rejections factually, separates `UNKNOWN` with `facts_to_verify`, avoids medical assumptions/diagnoses, never guarantees safety, and cites fictional fixture caveats. |
| **Conversational adaptation & replanning** | **UNVERIFIED** | Preserves prior mandatory constraints when the user reports elevator outages, fatigue, snow, or new return deadlines, and suggests non-fabricated alternatives when no route qualifies. |
| **End-to-end Gemini + tool latency** | **UNVERIFIED** | Measures model TTFT, multi-turn tool-loop latency, and token usage under live Gemini inference. |

---

## 7. Step 4 Local Web Interface Verification (Verified vs. Unverified Checks)

### Verified Programmatic Checks (`tests/test_web_ui.py` — 13/13 passed)

#### Measured WCAG 2.2 AA Color Contrast Ratios (`app/web/styles.css` & SVG markers)
| Foreground Token / Color | Background Token / Color | Measured Ratio | WCAG 2.2 AA Threshold | Result |
|---|---|---:|---:|---|
| `--ink-primary` (`#102A43`) | `--bg-surface` (`#FFFFFF`) | **14.64:1** | >= 4.5:1 (text) | PASS |
| `--ink-primary` (`#102A43`) | `--bg-page` (`#F6F7F4`) | **13.62:1** | >= 4.5:1 (text) | PASS |
| `--banner-ink` (`#102A43`) | `--banner-bg` (`#E6F4F6`) | **12.99:1** | >= 4.5:1 (text) | PASS |
| `--ink-primary` (`#102A43`) | `--bg-subtle` (`#EDF1F4`) | **12.89:1** | >= 4.5:1 (text) | PASS |
| `--accent-ink` (`#FFFFFF`) | `--accent-hover` (`#084751`) | **10.34:1** | >= 4.5:1 (text) | PASS |
| `--incompat-ink` (`#7F1D1D`) | `--incompat-bg` (`#FEF2F2`) | **9.16:1** | >= 4.5:1 (text) | PASS |
| `--unknown-ink` (`#78350F`) | `--unknown-bg` (`#FFFBEB`) | **8.75:1** | >= 4.5:1 (text) | PASS |
| `--compat-ink` (`#14532D`) | `--compat-bg` (`#ECFDF5`) | **8.65:1** | >= 4.5:1 (text) | PASS |
| `--ink-secondary` (`#334E68`) | `--bg-surface` (`#FFFFFF`) | **8.64:1** | >= 4.5:1 (text) | PASS |
| `--ink-secondary` (`#334E68`) | `--bg-page` (`#F6F7F4`) | **8.04:1** | >= 4.5:1 (text) | PASS |
| `--ink-secondary` (`#334E68`) | `--bg-subtle` (`#EDF1F4`) | **7.61:1** | >= 4.5:1 (text) | PASS |
| `--accent-ink` (`#FFFFFF`) | `--accent-primary` (`#0B5D69`) | **7.54:1** | >= 4.5:1 (text) | PASS |
| `--focus-ring` (`#B45309`) | `--bg-surface` (`#FFFFFF`) | **5.02:1** | >= 3.0:1 (focus UI) | PASS |
| `--border-strong` (`#627D98`) | `--bg-surface` (`#FFFFFF`) | **4.28:1** | >= 3.0:1 (input UI) | PASS |
| SVG white text (`#FFFFFF`) | Status & icon fills (`#14532D`, `#78350F`, `#7F1D1D`, `#0B5D69`, `#991B1B`, `#B45309`, `#102A43`) | **>= 5.02:1** | >= 4.5:1 | PASS |

#### Verified Structural, Offline, and End-to-End HTTP Flows
- **Semantic HTML & Form Labels**: `lang="en"`, landmarks (`header`, `nav`, `main tabindex="-1"`, `aside`, `footer`), skip link to `#main-content`, single `<h1>` (`AccessAI`) with zero skipped heading levels, 100% explicit `<label for="...">` bindings on every form input/select/textarea, `aria-live="polite"` status announcer (`#sr-status`), `role="alert"` error container (`#form-error`), and SVG `<title>` + `<desc>` paired with a `Text itinerary only` view tab.
- **CSS & Zero-External-Assets**: Verified `:focus-visible`, `min-height: 44px` controls, `rem` typography with `100%`/`115%`/`130%` text-scale selectors, responsive breakpoints (`960px` and `600px`), `@media (prefers-reduced-motion: reduce)`, and zero external `http://`/`https://` asset or map URLs across `index.html`, `styles.css`, and `app.js`.
- **JavaScript Syntax & End-to-End Local Server**: Verified `node --check app/web/app.js` (exit `0`) and live stdlib HTTP server flows (`GET /`, `/static/*`, path-traversal guard, `/api/bootstrap`, `/api/plan` for all 5 presets including `closer_ruled_out`, step-by-step `itinerary.steps`, simulated `schematic`, real `tool_trace`, all 5 operational disruption toggles + reduced-endurance `300m -> 150m` side-by-side `replan_diff`, separate return-journey check, invalid input `400` responses, consent-gated `/api/preferences`, and `/api/reset`).
- **UI Defect Caught & Fixed During Testing**: E2E tests caught that `manage_mobility_preferences(action="save")` returns `"permission_required"` (when unconsented) and `"saved"` (when persisted), plus older pre-Step-4 `accessai_ops.db` files needed `INSERT OR IGNORE` sync for the 3 newly added UI disruption controls. Fixed in `app/web/app.js` and `app/storage.py` and re-verified (`48/48` green).

### Unverified Browser & Assistive-Technology Checks (Documented Honestly)
Because Step 1 rules prohibit installing extra testing frameworks or browser engines, the following live-rendering checks remain **UNVERIFIED** (tools such as Playwright, axe-core, or Lighthouse could automate parts of them if installed later):
- Live screen-reader speech cadence and focus announcements in NVDA, JAWS, VoiceOver, or Orca.
- Visual inspection of real browser DOM rendering, Tab/Shift+Tab focus order, and `:focus-visible` outlines across Chromium/Firefox/Safari.
- Visual verification of 200%/400% browser zoom reflow at 320px mobile width and SVG label overlap behavior across all combinations of presets and viewport widths.
- Physical mobile touch-target ergonomics and real-device keyboard/switch navigation.

---

## 8. Reproduction Commands & Limitations

### Reproduce All Verified Offline Checks
```bash
# 1. Full 54-test unittest suite (Steps 1-6: core, Step 3 benchmark, Step 4 UI/WCAG, Step 5 boundaries, Step 6 observability)
uv run --no-sync python -m unittest discover -s tests -v

# 2. Standalone Step 3 benchmark & baseline comparison JSON report
uv run --no-sync python -m app.eval_harness

# 3. Offline 4-turn direct-tool demonstration
uv run --no-sync python -m app.demo

# 4. Launch the local offline web UI (http://127.0.0.1:8080)
uv run --no-sync python -m app.web_server --host 127.0.0.1 --port 8080
```

### Limitations
- **Unverified LLM layer**: Deterministic Python correctness (`54/54` tests, `37/37` route classifications, `0/22` incompatible routes labelled compatible) does **not** verify live Gemini prompt following, tool argument parsing, or conversational tone while Gemini remains disabled.
- **Unverified browser/AT rendering**: See Section 7 for browser-rendered and screen-reader checks that require a real browser/assistive technology.
- **Synthetic fictional fixtures**: All 20 downtown-Toronto-inspired venues, 8 transit access points, 15 resting locations, routes, disruptions, and scenario fixtures are fictional and smaller than a city-scale production graph.
- **Optional third-party tools omitted (mention-only)**: Tools such as `pytest`, `ruff`, `ty`, `codespell`, `Playwright`, `axe-core`, `Lighthouse`, and cloud evaluation packages (`google-cloud-aiplatform[evaluation]`) were intentionally not installed per Step 1 rules; evaluation relies strictly on Python's built-in `unittest`, ADK's local `google.adk.evaluation` package, and locally installed Node syntax checking.
