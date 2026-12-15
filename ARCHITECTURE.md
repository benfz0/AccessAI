# AccessAI — Technical Architecture (`ARCHITECTURE.md`)

> **Design Philosophy**: Keep the agent architecture simple (one ADK v2 agent, six ordinary Python function tools), isolate all safety-critical accessibility math in pure deterministic Python, enforce strict separation between consented user preferences and live operational facts, and default to 100% offline local execution (`ACCESSAI_ENABLE_GEMINI=false`).

---

## 1. System Architecture

AccessAI exposes two cleanly separated local entrypoints over the **exact same deterministic Python tool and evaluator layer**:
1. **Local WCAG 2.2 AA Web Interface** (`app/web_server.py` on `127.0.0.1:8080`, stdlib `http.server` + HTML/CSS/vanilla JS) for credential-free interactive demos, disruption simulation, SVG schematic visualization, and developer observability.
2. **ADK v2 Agent Runtime** (`app/agent.py`, run locally via `adk web` on `127.0.0.1:8000` when the user opts in to Gemini, or directly via `app/demo.py` offline).

```mermaid
flowchart TB
  subgraph Entry["Local Entrypoints (Strictly Separated)"]
    WebUI["Local Web UI\n(HTML/CSS/Vanilla JS + SVG)\n127.0.0.1:8080"]
    ADKWeb["ADK Web Debugging UI\n(Future Gemini Opt-In)\n127.0.0.1:8000"]
    CLI["Offline Demo & Benchmark CLIs\n(app/demo.py, app/eval_harness.py)"]
  end

  subgraph Core["AccessAI Core (Single ADK v2 Agent + Pure Python Tools)"]
    Agent["access_ai_agent\n(google.adk.agents.Agent)\n+ guard_gemini_disabled callback"]
    Plugin["AccessAILocalObservabilityPlugin\n(ADK BasePlugin + Local OTel)"]
    Tools["6 Python Function Tools\n(app/tools.py)"]
    Eval["Deterministic Evaluator & Ranker\n(app/evaluator.py, app/geo.py, app/models.py)"]
    Protos["Integration Boundaries\n(app/providers.py Protocols)"]
  end

  subgraph LocalState["Local Storage & Telemetry (Gitignored)"]
    OpsDB["SQLite Operational DB\n(data/accessai_ops.db)"]
    PrefsDB["SQLite Consented Prefs DB\n(data/accessai_prefs.db)"]
    ADKDB["ADK SQLite Session & Memory\n(adk_sessions.db, adk_memory.db)"]
    ObsLog["Redacted Local JSONL Log\n(logs/accessai_observability.jsonl)"]
  end

  WebUI --> Tools
  ADKWeb --> Agent
  CLI --> Tools
  Agent --> Plugin
  Agent --> Tools
  Tools --> Eval
  Tools --> Protos
  Protos --> OpsDB
  Protos --> PrefsDB
  Agent --> ADKDB
  Plugin --> ObsLog
  WebUI --> ObsLog
```

---

## 2. Why One Single Agent Suffices

AccessAI intentionally uses **one single ADK v2 `Agent`** (`access_ai_agent` in `app/agent.py`) with six ordinary Python function tools — **no sub-agents, no ambient background processes, and no multi-agent workflow graph**:

- **Low failure surface**: Accessibility guidance requires strict constraint retention across turns. Sub-agent handoffs risk dropping mandatory flags (e.g., forgetting `accessible_washroom_required` when replanning for fatigue) or mis-summarizing `UNKNOWN` verifications.
- **Deterministic tool cohesion**: All complex computation — cross-segment walking accumulation, post-last-bench enforcement, schedule intersection, staleness checks, and transparent ranking — lives inside deterministic Python (`app/evaluator.py`), not inside multi-agent LLM prompts.
- **Lower latency and simpler observability**: One agent keeps tool trajectories inspectable in a single trace (`invocation -> invoke_agent -> execute_tool`).

### Division of Responsibilities: Gemini vs. ADK v2 vs. Python

| Layer | Responsibility | Never Responsible For |
|---|---|---|
| **Gemini (Future Opt-In via `ACCESSAI_ENABLE_GEMINI=true`)** | Natural-language parsing, distinguishing mandatory constraints vs. soft preferences, choosing tools, asking focused clarifying questions, explaining trade-offs and replans in plain language. | Calculating distances, deciding safety compliance, guessing missing/stale data, inventing availability, or scoring routes opaquely. |
| **Google ADK v2 (`google-adk==2.16.1`)** | `Agent` & `App` lifecycle, automatic JSON tool schema generation from Python type hints/docstrings, `before_model_callback` offline safety guard, `SqliteSessionService` & `SqliteMemoryService`, `BasePlugin` tracing hooks, and `google.adk.evaluation` (`EvalSet`, `TrajectoryEvaluator`). | Domain geometry or custom constraint math. |
| **Pure Python (`app/evaluator.py`, `app/tools.py`, `app/storage.py`, `app/observability.py`)** | All Haversine/segment distance math, cross-segment walking accumulation, rest-stop intervals, 3-way classification, transparent lexicographic ranking, replan diffs, consent-gated SQLite persistence, and redacted local observability. | Free-form natural language generation. |

---

## 3. Agent and Tool Call Sequence

```mermaid
sequenceDiagram
  participant U as User / Local Web UI
  participant A as access_ai_agent (or Direct Offline Dispatch)
  participant T as 6 Python Tools (app/tools.py)
  participant E as Evaluator (app/evaluator.py)
  participant O as Operational SQLite (ops.db)
  participant P as Preferences SQLite (prefs.db)

  U->>A: Mobility request (e.g., pharmacy, step-free, max 300 m continuous)
  A->>T: find_nearby_destinations(origin, category, radius_m)
  T->>O: Query fictional venues & coordinates
  O-->>T: Candidate destinations sorted by distance
  A->>T: check_disruptions(active_only=True)
  T->>O: Refresh live simulated outages, closures & weather
  O-->>T: Active disruptions
  A->>T: get_accessibility_details(destination_id)
  T->>O: Read primary & alternative entrances, widths, washrooms, timestamps
  A->>T: get_candidate_routes(destination_id, origin)
  T->>O: Read ordered segments, rest spots, elevators, transit stops
  A->>T: evaluate_route_accessibility(constraints, preferences)
  T->>O: Fresh reload of routes, disruptions, rest spots & transit stops
  T->>E: evaluate_journey() + rank_evaluated_routes()
  E-->>T: Partitioned COMPATIBLE (ranked), UNKNOWN, INCOMPATIBLE
  T-->>A: Structured deterministic result + facts_to_verify + ranking_explanation
  A-->>U: Clear explanation (never mixing UNKNOWN/INCOMPATIBLE into COMPATIBLE)
  opt User explicitly confirms saving preference
    U->>A: "Remember 250 m bench limit" (consent granted)
    A->>T: manage_mobility_preferences(action="save", consent_granted=True)
    T->>P: Persist functional preference separately from ops.db
  end
```

---

## 4. End-to-End Request Flow & Redacted Local Observability

```mermaid
flowchart LR
  Req["HTTP POST /api/plan\n(or Direct Tool Call)"] --> Val["Input Validation\n(radius, positive limits,\nvalid category)"]
  Val -->|Invalid| Err["HTTP 400 / invalid_input\n(role=alert in UI)"]
  Val -->|Valid| Tools["Execute Real Python Tools\n(timed per call)"]
  Tools --> Eval["Deterministic Evaluation\n+ Step-by-Step Itinerary\n+ Local SVG Coordinates"]
  Eval --> Base["Nearest-First Baseline\nComparison on Same Fixtures"]
  Base --> Trace["Build 7-Stage Trace\n& Local OTel Spans\n(InMemorySpanExporter)"]
  Trace --> Redact["Privacy Sanitizer\n(Pseudonymous session_id;\nstrip GPS/medical/chat/secrets)"]
  Redact --> Log["Append JSONL Entry\n(logs/accessai_observability.jsonl)"]
  Eval --> Resp["JSON Response to UI\n(Journey + Collapsible Dev Panel)"]
```

---

## 5. Deterministic Validation & Handling Missing, Stale, or Conflicting Evidence

AccessAI enforces a strict, deterministic **3-way classification hierarchy** inside `app/evaluator.py`:
1. **`INCOMPATIBLE` takes precedence over `UNKNOWN`**: If *any* mandatory constraint is confirmed to fail (e.g., stairs when step-free required, an active elevator outage, an interrupted walk that exceeds `max_continuous_walk_m` even optimistically, a closed entrance, or a return-leg elevator closure), the journey is **always `INCOMPATIBLE`**.
2. **`UNKNOWN` protects against unverified assumptions**: If no mandatory constraint is known to fail, but required evidence is **missing** (`None` doorway width, `None` step-free status, `None` washroom, unverified bench needed to stay under continuous walking limit), **stale** (`> 90 days` for structural attributes via `STRUCTURAL_STALE_DAYS`, `> 24 hours` for operational attributes such as elevators/segments via `OPERATIONAL_STALE_HOURS`), or **conflicting** (`evidence_quality == "conflicting"` or conflicting outage reports), the journey is classified **`UNKNOWN`** with explicit `facts_to_verify`.
3. **`COMPATIBLE` requires fresh, consistent satisfaction of every mandatory rule**: Only `COMPATIBLE` routes enter transparent lexicographic ranking (indoor/shelter preferences, elevator avoidance, transfers, transit legs, duration, longest uninterrupted walk, total walk, usable seating count, data freshness, elevator dependencies, backup alternatives).

```mermaid
flowchart TD
  Start["Evaluate Candidate Journey\n(Outbound + Optional Separate Return)"] --> Accum["Accumulate Walking Across\nConsecutive Segments\n(Segment boundary != rest;\ninclude final walk after last bench)"]
  Accum --> CheckFail{"Any Confirmed Mandatory\nFailure?\n(Stairs, blocked entrance/segment,\nelevator outage, slope/width fail,\noptimistic stretch > limit,\nhours/deadline miss)"}
  CheckFail -->|Yes| Incompat["INCOMPATIBLE\n(Record blocking_reasons;\nNEVER recommend)"]
  CheckFail -->|No| CheckUnk{"Required Evidence\nMissing, Stale, or Conflicting?\n(structural > 90d, operational > 24h,\nmissing width/step-free/washroom,\nunverified bench needed for limit,\nconflicting report)"}
  CheckUnk -->|Yes| Unknown["UNKNOWN\n(Record unknown_reasons &\nspecific facts_to_verify;\ndisplay separately)"]
  CheckUnk -->|No| Compat["COMPATIBLE\n(Transparent deterministic\nlexicographic ranking;\nzero opaque scores)"]
```

### Walking Continuity Rule (Critical Invariant)
- Walking segments accumulate continuously across segment boundaries (`seg_1` + `seg_2`). A segment boundary **never** resets the uninterrupted walk counter.
- Only **verified, usable, non-disrupted** rest stops (`RestSpot`) or accessible transit boarding with verified seating reset the verified continuous walk counter.
- Walking **after the last usable bench** through the final segment **plus** `entrance.approach_walk_m` is always included in `longest_uninterrupted_walk_m` and reported as `final_stretch_after_last_bench_m`.
- Unverified benches are tracked separately (`optimistic_longest_walk_m`): if a route passes only by assuming an unverified bench is usable, it classifies `UNKNOWN` rather than `COMPATIBLE` or `INCOMPATIBLE`.

---

## 6. Persistent Consented Preferences vs. Operational Facts

```mermaid
flowchart LR
  User["User Functional Request"] --> Gate{"Explicit Permission\n(consent_granted=True)?"}
  Gate -->|No| Ask["Return permission_required\n(Write blocked)"]
  Gate -->|Yes| Filter["Functional-Only Schema\n(Limits & toggles only;\nNO medical diagnoses/age)"]
  Filter --> PrefsDB["Preferences SQLite DB\n(data/accessai_prefs.db)\nPersists across restarts;\nSave / Get / Edit / Delete"]

  OpsDB["Operational SQLite DB\n(data/accessai_ops.db)\nDisruptions, elevators,\nhours, benches, routes"] --> Refresh["Always Refreshed Fresh\nat Every Evaluation"]
  PrefsDB --> Merge["Merge Defaults Without\nSilently Relaxing Explicit\nMandatory Constraints"]
  Merge --> Eval["evaluate_route_accessibility()"]
  Refresh --> Eval
```

---

## 7. Replanning Flow

```mermaid
flowchart TD
  Prior["Previous Ranked Assessment\n(e.g., Indoor PATH Elevator #1)"] --> Change["Change Reported or Simulated\n(Elevator outage, closed entrance,\nconstruction, closed bench,\nsnow, fatigue 300m -> 150m,\nor new return deadline)"]
  Change --> Preserve["Preserve ALL Unchanged\nMandatory Requirements"]
  Preserve --> Reload["Fresh Query of Operational SQLite\n(check_disruptions + evaluate)"]
  Reload --> Diff["compare_replan(previous, updated)\nLocate prior top route &\nextract exact blocking/unknown cause"]
  Diff --> HasCompat{"Any COMPATIBLE\nRoute Remaining?"}
  HasCompat -->|Yes| ShowDiff["Display Side-by-Side\nBefore vs. After + Reason\n(Avoid failed dependency)"]
  HasCompat -->|No| Abstain["Abstain Honestly (0 Compatible)\n+ Suggest Non-Fabricated\nOptions to Investigate\n(Delivery, transit, later time)"]
```

---

## 8. Local Storage Layout

```mermaid
flowchart TB
  subgraph DataDir["./data/ (Gitignored Project-Local SQLite)"]
    Ops["accessai_ops.db\n- origins (3)\n- destinations (20)\n- entrances (25)\n- transit_access_points (8)\n- rest_spots (15)\n- routes (26) & segments (68)\n- disruptions (10: 3 active, 7 toggleable)"]
    Prefs["accessai_prefs.db\n- user_preferences\n  (consent_granted, consent_timestamp,\n  functional preferences JSON)"]
    Sess["adk_sessions.db\n(ADK SqliteSessionService)"]
    Mem["adk_memory.db\n(ADK SqliteMemoryService)"]
  end

  subgraph LogsDir["./logs/ (Gitignored Local Telemetry)"]
    Obs["accessai_observability.jsonl\n(Redacted structured JSONL;\ncleared on /api/reset)"]
  end

  Clock["app/clock.py (DemoClock)\nDefault: 2026-12-15T10:30:00-05:00"] --> Ops
  Clock --> Obs
```

---

## 9. Potential Future Cloud & Toronto Pilot Architecture (Proposed Only)

Not provisioned, authenticated, or enabled locally. See [`CLOUD_MIGRATION.md`](CLOUD_MIGRATION.md) and [`app/providers.py`](app/providers.py) for full details, Terms of Service caching constraints, costs, and unverified items.

```mermaid
flowchart TB
  User["Rider / Web Browser"] --> CR["Google Cloud Run\n(Accessible WCAG Web UI\n+ HTTPS / IAP / Auth)"]
  CR --> AR["Google Cloud Agent Runtime\n(ADK v2 access_ai_agent\n+ Vertex AI Gemini)"]
  AR --> Eval["Deterministic Python Evaluator\n(Unchanged Pure Python Logic)"]
  AR --> Obs["Google Cloud Observability\n(Cloud Trace, Logging, Monitoring\nvia OTLP; NO_CONTENT privacy)"]

  Eval --> FS_Ops["Cloud Firestore\n(Municipal Assets, Benches,\nVerified Audits, Live Disruptions;\nNO prohibited Maps caching)"]
  Eval --> FS_Prefs["Cloud Firestore + Optional\nVertex AI Sessions & Memory Bank\n(Consented Functional Preferences)"]
  Eval --> Places["Google Places API (New)\n(Live On-Demand Queries;\nStrict FieldMask)"]
  Eval --> Routes["Google Maps Routes API\n(Live computeRoutes On-Demand;\nEnriched with Bench/Curb Overlays)"]

  subgraph Toronto["Toronto Pilot Ingestion Jobs (Cloud Scheduler / Cloud Run Jobs)"]
    CKAN["City of Toronto Open Data\n(Road Restrictions, Washrooms,\nStreet Furniture — OGL Toronto)"]
    TTC["TTC GTFS & GTFS-RT\n(Elevator/Escalator Alerts)"]
    ML["Metrolinx Open Data\n(GO / UP Express Alerts)"]
    ECCC["ECCC MSC GeoMet\n(Toronto Weather Alerts)"]
    Comm["OpenStreetMap (ODbL) &\nModerated Community Audits"]
  end

  CKAN --> FS_Ops
  TTC --> FS_Ops
  ML --> FS_Ops
  ECCC --> FS_Ops
  Comm --> FS_Ops
```
