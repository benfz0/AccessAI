# AccessAI — Future Cloud Migration & Toronto Pilot Guide (`CLOUD_MIGRATION.md`)

> **Offline-First Scope Notice**: AccessAI remains **100% local, offline, and credential-free by default** (`ACCESSAI_ENABLE_GEMINI=false`, local SQLite databases, and fictional downtown-Toronto-inspired fixtures). No APIs have been enabled, no credentials requested, no cloud resources provisioned, and no live external endpoints queried. Everything below documents **proposed future transitions**, integration boundaries (`app/providers.py`), and configuration templates (`.env.example`).

---

## 1. Architectural Preservation Principle

Across every future cloud transition, AccessAI keeps a strict separation between:
1. **Deterministic Safety & Accessibility Math (`app/evaluator.py`, `app/models.py`)** — Remains pure Python everywhere. Distance accumulation across consecutive segments, post-last-bench limits, slope/doorway/elevator/schedule enforcement, 3-way classification (`INCOMPATIBLE` / `UNKNOWN` / `COMPATIBLE`), transparent ranking, and replan diffs are **never delegated to an LLM or opaque API score**.
2. **Pluggable Data & Infrastructure Boundaries (`app/providers.py`)** — Clean `typing.Protocol` seams (`OperationalDataStore`, `PreferenceMemoryStore`, `DestinationSearchProvider`, `RoutingProvider`, `DisruptionFeedProvider`, `ObservabilitySink`) allow swapping local SQLite/synthetic providers for Google Cloud services and Toronto pilot feeds without rewriting domain rules.
3. **Strict Separation of User Preferences vs. Live Operational Facts** — Consented functional mobility requirements stay strictly isolated from live disruptions, elevator statuses, and opening hours, which must always be refreshed at evaluation time.

```mermaid
flowchart LR
  UI["Web UI (Local stdlib -> Cloud Run)"] --> Agent["ADK v2 Agent (Local -> Agent Runtime / Vertex AI Gemini)"]
  Agent --> Eval["Deterministic Python Evaluator (app/evaluator.py)"]
  Eval --> Ops["OperationalDataStore (SQLite -> Firestore)"]
  Eval --> Prefs["PreferenceMemoryStore (SQLite -> Consented Firestore + Optional Memory Bank)"]
  Eval --> Places["DestinationSearchProvider (Synthetic -> Places API New + Municipal/Community)"]
  Eval --> Routes["RoutingProvider (Synthetic -> Routes API + OSM/PATH/TTC Overlays)"]
  Eval --> Disr["DisruptionFeedProvider (Synthetic -> TTC / Metrolinx / Toronto / ECCC Feeds)"]
  Agent --> Obs["ObservabilitySink (Local trace -> Cloud Observability OTLP)"]
```

---

## 2. Proposed Google Cloud Transitions

Each transition below documents all 11 operational dimensions using official Google Cloud / ADK / Google Maps Platform documentation where accessible. Pricing figures and quotas are based on publicly documented models and **must be verified on official Google Cloud pricing pages prior to provisioning** (flagged where exact rates vary by region/tier).

### 2.1 Local ADK Execution -> Google Cloud Agent Runtime (Vertex AI Agent Engine)

| Dimension | Details |
|---|---|
| **Purpose** | Host `access_ai_agent` (`google-adk>=2.0`) as a managed, scalable agent service with built-in session routing, A2A support, and Vertex AI integration. |
| **Coverage** | Managed container execution (`uvicorn app.fast_api_app:app`), `/run_sse`, `/a2a/{app_name}`, `:query` / `:streamQuery` adapters, Agent Identity (`principal://...`), VPC-SC/PSC networking, and zero-idle scaling. |
| **Missing information** | Does not provide municipal accessibility feeds, pedestrian micro-infrastructure data, or deterministic domain validation (those stay in AccessAI Python tools). |
| **Authentication** | Managed **Agent Identity** (`principal://...`, default in `agents-cli`) or dedicated least-privilege runtime service account (`roles/aiplatform.user`, Secret Manager `roles/secretmanager.secretAccessor` scoped per secret). Callers authenticate via Google Cloud IAM / OIDC or Gemini Enterprise registration. |
| **Environment variables** | **Official**: `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION`, `GOOGLE_CLOUD_AGENT_ENGINE_ID` (runtime-injected), `GOOGLE_CLOUD_AGENT_ENGINE_LOCATION`, `GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY`, `LOGS_BUCKET_NAME`. **App-specific**: `ACCESSAI_ENABLE_GEMINI=true`, `ACCESSAI_GEMINI_MODEL`, `ACCESSAI_OPS_STORE`, `ACCESSAI_PREFS_STORE`. |
| **Data freshness** | Stateless container code refreshed on deployment; operational data freshness depends entirely on downstream data stores/feeds queried per tool invocation. |
| **Update frequency** | On-demand via `agents-cli deploy` or CI/CD pipeline (`agents-cli infra cicd`). |
| **Usage restrictions** | Requires explicit approval & passing evals before deploy; no committed secrets (use Secret Manager); data residency requires setting `GOOGLE_CLOUD_LOCATION` and `GOOGLE_CLOUD_AGENT_ENGINE_LOCATION` consistently (verify Canadian region support for Agent Runtime before production — **UNVERIFIED** for `northamerica-northeast2` vs. `northamerica-northeast1` / `us-central1`). |
| **Potential costs** | Usage-based vCPU-hours and memory GiB-hours (scales to zero when idle unless `--min-instances >= 1`), plus Gemini model token charges. No permanent always-free runtime tier documented beyond standard $300/90-day GCP trial credits; exact regional unit rates **UNVERIFIED** — confirm at Vertex AI pricing page. |
| **Fallback strategy** | Keep local `uv run --no-sync python -m app.demo` and `app/web_server.py` runnable offline; if Agent Runtime is unavailable, the web UI can either surface an honest service-unavailable notice or fall back to deterministic structured planning against cached non-Maps municipal data (never fabricating live transit/elevator availability). |
| **Required code changes** | Add `app/fast_api_app.py` (`get_fast_api_app(...)` + `attach_reasoning_engine_routes(app)`), `Dockerfile`, and `app_utils/services.py` (via `agents-cli scaffold enhance --deployment-target agent_runtime`); keep `root_agent` in `app/agent.py` unchanged. |

### 2.2 Gemini API Configuration -> Gemini on Vertex AI

| Dimension | Details |
|---|---|
| **Purpose** | Move LLM inference from developer API keys (`GEMINI_API_KEY`) to enterprise IAM-authenticated Gemini on Vertex AI with regional data residency, VPC-SC, and Cloud Audit Logs. |
| **Coverage** | Natural-language interpretation of mobility requests, tool selection/arguments, clarifying questions, trade-off explanation, and multi-turn replanning dialogues. |
| **Missing information** | Gemini has **no live awareness** of current elevator outages, sidewalk snow, doorway widths, or walking distances — it must always call AccessAI's Python tools and never invent facts. |
| **Authentication** | Application Default Credentials (ADC) via IAM (`roles/aiplatform.user`) attached to Agent Runtime / Cloud Run identity. Eliminates static `GEMINI_API_KEY` secrets. |
| **Environment variables** | **Official**: `GOOGLE_GENAI_USE_VERTEXAI=true`, `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION` (e.g., `global` or regional endpoint). **App-specific**: `ACCESSAI_ENABLE_GEMINI=true`, `ACCESSAI_GEMINI_MODEL=gemini-2.5-flash`. |
| **Data freshness** | Model weights are static; all journey facts remain freshly retrieved via Python tools at inference time. |
| **Update frequency** | Controlled via explicit pinned model version in `ACCESSAI_GEMINI_MODEL` (avoid unpinned aliases in safety-sensitive accessibility deployments). |
| **Usage restrictions** | Subject to Vertex AI Terms of Service, quota limits (RPM/TPM), and regional model availability (`gemini-2.5-flash` availability in `northamerica-northeast1`/`northamerica-northeast2` vs. `global` must be checked live — **UNVERIFIED** offline). |
| **Potential costs** | Billed per input/output token on Vertex AI (plus optional context caching if enabled). Exact current per-million-token rates vary by model tier and region — **UNVERIFIED** offline; verify on Vertex AI Generative AI pricing page. |
| **Fallback strategy** | Retain `guard_gemini_disabled` in `app/agent.py` plus retry options (`HttpRetryOptions(attempts=3)`). On Vertex AI quota/outage errors, surface an honest retry/degraded message and allow direct structured search via the web UI's deterministic Python tools without LLM interpretation. |
| **Required code changes** | Minimal: `google.adk.models.Gemini` in `app/agent.py` already reads `GOOGLE_GENAI_USE_VERTEXAI`, `GOOGLE_CLOUD_PROJECT`, and `GOOGLE_CLOUD_LOCATION` through `google-genai`. Remove no offline safety guards; enable `ACCESSAI_ENABLE_GEMINI=true` only via cloud environment config. |

### 2.3 SQLite Operational Data -> Google Cloud Firestore

| Dimension | Details |
|---|---|
| **Purpose** | Replace local `data/accessai_ops.db` with a multi-region/regional managed NoSQL document database storing normalized municipal accessibility assets, verified community audits, transit access points, and active operational disruptions. |
| **Coverage** | Destinations (municipal/open-data + `place_id` references only), entrances, rest spots/benches, PATH/pedestrian accessibility overlays, transit access points, and active disruption documents with provenance timestamps (`source`, `verified_at`, `evidence_quality`). |
| **Missing information** | Firestore is a store, not a data producer — completeness depends on upstream Toronto ingestion jobs. **Must NOT store prohibited cached Google Maps Platform fields** (see Sections 2.5 and 2.6). |
| **Authentication** | ADC / IAM (`roles/datastore.user` for ingestion workers; read-only `roles/datastore.viewer` for agent runtime if writes are isolated to ingestion jobs). |
| **Environment variables** | **Official**: `GOOGLE_CLOUD_PROJECT`, `GOOGLE_APPLICATION_CREDENTIALS` (local dev only). **App-specific**: `ACCESSAI_OPS_STORE=firestore`, `ACCESSAI_FIRESTORE_DATABASE=(default)`, `ACCESSAI_FIRESTORE_OPS_COLLECTION=operational_accessibility`. |
| **Data freshness** | Document-level `verified_at` and `ingested_at` timestamps preserved and enforced by `app/evaluator.py` (`STRUCTURAL_STALE_DAYS=90`, `OPERATIONAL_STALE_HOURS=24`). Stale documents automatically degrade evaluations to `UNKNOWN`. |
| **Update frequency** | Driven by Cloud Scheduler / Cloud Run Jobs ingesting municipal feeds (minutes for TTC/road restrictions/weather; weekly/monthly for structural municipal inventories). |
| **Usage restrictions** | 1 MiB max document size, 1 write/sec sustained per document hotspot guidance; regional placement (e.g., `northamerica-northeast1` Montreal or `northamerica-northeast2` Toronto) for Canadian residency; strict compliance with Google Maps Platform no-caching ToS (store only `place_id` foreign keys, never cached Places/Routes payloads). |
| **Potential costs** | Official Firestore always-free daily quota (one database per project): **1 GiB storage, 50,000 reads/day, 20,000 writes/day, 20,000 deletes/day, 10 GiB/month egress**. Pay-as-you-go thereafter per document read/write/delete and GiB stored (verify current regional unit prices on Firestore Pricing page). |
| **Fallback strategy** | If Firestore is unreachable or an ingestion job fails (making operational timestamps stale `> 24h`), `app/evaluator.py` never promotes stale records to `COMPATIBLE` — affected routes automatically classify as `UNKNOWN` with explicit `facts_to_verify`, or the service returns an honest temporary outage error. |
| **Required code changes** | Add `google-cloud-firestore` (project-local when migrating), implement `FirestoreOperationalStore` conforming to `OperationalDataStore` in `app/providers.py`, and wire a store factory in `app/tools.py:_ops_repo()` driven by `ACCESSAI_OPS_STORE`. `app/evaluator.py` requires **zero changes**. |

### 2.4 Local Persistent Preferences -> Managed Preference Store & Optional Memory Bank

| Dimension | Details |
|---|---|
| **Purpose** | Persist explicitly consented functional mobility preferences across sessions/restarts in the cloud while strictly preserving consent enforcement, right-to-delete, and separation from operational facts. |
| **Coverage** | **Recommended hybrid**: (1) **Firestore user-preferences collection** (`user_mobility_preferences/{user_id}`) as the authoritative, deterministic, schema-validated store for exact numeric limits (`max_total_walk_m`, `max_continuous_walk_m`, `min_doorway_width_cm`, `max_slope_percent`) and mandatory boolean flags + consent audit timestamps; (2) **Vertex AI Agent Engine Sessions (`VertexAiSessionService`)** for multi-turn conversation state; (3) Optional **Vertex AI Memory Bank (`VertexAiMemoryBankService`)** strictly for non-medical conversational recall (never as the sole source of hard numeric safety constraints). |
| **Missing information** | Never collects or stores medical diagnoses, age, disability labels, or live operational conditions (elevator status, weather, hours). |
| **Authentication** | End-user identity via Firebase Authentication / Identity Platform (OIDC JWT) mapped to per-user document isolation; backend runtime uses least-privilege IAM (`roles/datastore.user` scoped to preferences database/collection, `roles/aiplatform.user` for Vertex AI Sessions/Memory Bank). |
| **Environment variables** | **Official**: `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_AGENT_ENGINE_ID`, `GOOGLE_CLOUD_AGENT_ENGINE_LOCATION`. **App-specific**: `ACCESSAI_PREFS_STORE=firestore`, `ACCESSAI_FIRESTORE_PREFS_COLLECTION=user_mobility_preferences`, `ACCESSAI_MEMORY_SERVICE_URI`. |
| **Data freshness** | Updated immediately upon explicit user-consented `save`/`edit`/`delete` calls; includes `consent_timestamp` and `updated_at`. |
| **Update frequency** | Event-driven only on explicit user action (never silently mutated). |
| **Usage restrictions** | Privacy-sensitive mobility data: requires explicit user opt-in (`consent_granted=True`), one-click deletion (`action="delete"`), encryption at rest (default Google-managed or optional CMEK), strict retention policy, and exclusion from prompt/trace logs. |
| **Potential costs** | Firestore free tier covers early pilot preference CRUD easily (minimal reads/writes per user); Vertex AI Sessions & Memory Bank are billed under Agent Engine usage (exact per-session/memory storage rates **UNVERIFIED** offline — verify on Vertex AI pricing page). |
| **Fallback strategy** | If preference storage is temporarily unavailable, proceed statelessly using requirements explicitly supplied in the current request/form without failing the whole journey planner, and inform the user that saved defaults could not be loaded. |
| **Required code changes** | Implement `FirestorePreferenceStore` conforming to `PreferenceMemoryStore` in `app/providers.py`; wire factory in `app/tools.py:_prefs_repo()`; swap `SqliteSessionService`/`SqliteMemoryService` in `app/agent.py:create_local_runner` (or `app_utils/services.py`) for `VertexAiSessionService` / optional `VertexAiMemoryBankService`. |

### 2.5 Synthetic Destination Search -> Google Places API (New)

| Dimension | Details |
|---|---|
| **Purpose** | Replace the 20 fictional downtown Toronto destinations in `find_nearby_destinations()` and partial venue attributes in `get_accessibility_details()` with live real-world venue discovery (pharmacies, groceries, restaurants, clinics, public buildings, transit hubs) and opening hours. |
| **Coverage** | Live Nearby Search (New), Text Search (New), and Place Details (New): venue name, address, coordinates, business status, `regularOpeningHours`, `place_id`, and `accessibilityOptions` booleans (`wheelchairAccessibleParking`, `wheelchairAccessibleEntrance`, `wheelchairAccessibleRestroom`, `wheelchairAccessibleSeating`) where reported. |
| **Missing information** | **Critical gaps**: Does **NOT** reliably distinguish multiple entrances (e.g., stepped main door vs. step-free side ramp), clear doorway width (cm), entrance ramp slope (%), automatic door working status, building elevator operational status, interior seating spacing, or whether a venue's washroom is unlocked/usable right now. Absence of an attribute does NOT mean accessible or inaccessible. |
| **Authentication** | Google Maps Platform API Key stored in **Google Cloud Secret Manager**, restricted strictly to Places API (New) and server egress IP/service credentials (`X-Goog-Api-Key` header). |
| **Environment variables** | **Official**: None built into ADK (HTTP client header `X-Goog-Api-Key`). **App-specific**: `ACCESSAI_PLACES_PROVIDER=google_places_new`, `ACCESSAI_MAPS_API_KEY` (from Secret Manager), `ACCESSAI_PLACES_FIELD_MASK`. |
| **Data freshness** | Live on-demand query per request; however, crowdsourced/merchant `accessibilityOptions` inside Google Places have **no per-field verification timestamp** exposed to confirm recent physical inspection. |
| **Update frequency** | Continuous merchant/community updates inside Google Maps Platform; exact freshness per accessibility boolean is **UNVERIFIED / opaque** to callers. |
| **Usage restrictions** | **Google Maps Platform Terms of Service (Section 3.2.3)**: Strictly **prohibits caching, storing, indexing, scraping, or pre-fetching** Google Maps Content (`accessibilityOptions`, names, hours, ratings) outside ephemeral response handling. Only `place_id` may be stored indefinitely; lat/lon may be cached up to 30 consecutive calendar days. Mandatory `X-Goog-FieldMask` header required. Cannot train ML models on Google Maps Content. |
| **Potential costs** | Dynamic SKU billing based on highest field tier in `X-Goog-FieldMask`. Requesting `places.accessibilityOptions` triggers the **Pro SKU** tier (avoid Atmosphere/Enterprise fields like `reviews` unless needed). Monthly free-usage thresholds exist per SKU tier; exact current USD per 1,000 requests **UNVERIFIED** offline — verify at Google Maps Platform pricing page. |
| **Fallback strategy** | Apply strict field masks + budget/quota alerts; if Places API fails or omits `accessibilityOptions`, fall back to municipal/OSM open-data venue indices where available, and leave unverified fields as `None` so `app/evaluator.py` classifies as `UNKNOWN` with explicit `facts_to_verify`. |
| **Required code changes** | Implement `GooglePlacesDestinationProvider` conforming to `DestinationSearchProvider` in `app/providers.py`; join live Places responses at request time (in-memory only, never caching Places content into Firestore) with Firestore municipal/verified-community records keyed by `place_id` or geospatial proximity; preserve `None` for every unverified field. |

### 2.6 Synthetic Routes -> Google Maps Routes API

| Dimension | Details |
|---|---|
| **Purpose** | Replace synthetic `CandidateRoute` segments in `get_candidate_routes()` with real-world multi-modal candidate walking and transit journeys (`computeRoutes` with `WALKING` and `TRANSIT` modes). |
| **Coverage** | Ordered legs/steps with distances, estimated durations, polylines, transit lines/stops/schedules, and `TransitPreferences` (`allowedTravelModes`: `BUS`, `SUBWAY`, `LIGHT_RAIL`, `RAIL`; `routingPreference`: `LESS_WALKING`, `FEWER_TRANSFERS`). |
| **Missing information** | **Critical gaps**: Does **NOT** guarantee step-free sidewalk segments, curb-cut presence/quality, sidewalk grade/slope (%), presence or usability of benches along walking segments, continuous walking distances between benches, indoor PATH mezzanine connections, temporary sidewalk scaffolding/snow clearing, or live building/station elevator status (transit wheelchair coverage depends entirely on underlying agency GTFS feeds). |
| **Authentication** | Google Maps Platform API Key stored in **Google Cloud Secret Manager**, restricted to Routes API (`X-Goog-Api-Key` header + `X-Goog-FieldMask`). |
| **Environment variables** | **Official**: None built into ADK (`X-Goog-Api-Key` header). **App-specific**: `ACCESSAI_ROUTES_PROVIDER=google_maps_routes`, `ACCESSAI_MAPS_API_KEY` (Secret Manager), `ACCESSAI_ROUTES_FIELD_MASK`. |
| **Data freshness** | Computed live on demand at request time (departure/arrival timestamps supported). |
| **Update frequency** | Real-time transit schedule/delay integration where agencies publish GTFS-RT; exact pedestrian network update cadence is **UNVERIFIED / proprietary**. |
| **Usage restrictions** | **Google Maps Platform Terms of Service (Section 3.2.3)**: Strictly **prohibits caching, storing, indexing, or redistributing** computed routes, polylines, or turn-by-turn steps. Mandatory `X-Goog-FieldMask`. |
| **Potential costs** | Billed per `computeRoutes` request (Essentials / Pro / Enterprise SKU depending on field mask & traffic/routing options; `computeRouteMatrix` bills per origin × destination element — avoid unnecessary matrix fan-out). Exact current USD/1k rates **UNVERIFIED** offline — verify on Google Maps Platform Routes pricing page. |
| **Fallback strategy** | Bound candidate destinations before calling `computeRoutes` (e.g., top-N nearby venues) to control cost. On Routes API error/quota exhaustion, degrade gracefully to an explicit error or open-source pedestrian/GTFS routing (e.g., OpenTripPlanner over OSM + TTC GTFS — mention-only, not installed). **Never treat a raw Routes API walking route as `COMPATIBLE`** when step-free/curb/slope/bench overlays are missing — `app/evaluator.py` marks unverified required segments `UNKNOWN`. |
| **Required code changes** | Implement `GoogleMapsRoutesProvider` conforming to `RoutingProvider` in `app/providers.py`; decode returned legs/steps in memory into `CandidateRoute` / `RouteSegment` objects; spatially intersect walking steps with Firestore bench/curb-cut/slope/construction overlays and TTC/Metrolinx elevator feeds before passing to `app/evaluator.py`. |

### 2.7 Local Logs and Traces -> Google Cloud Observability

| Dimension | Details |
|---|---|
| **Purpose** | Replace the in-memory `tool_trace` list in `app/web_server.py` with centralized OpenTelemetry traces, structured logs, tool-latency metrics, and alerting in Google Cloud Trace, Cloud Logging, and Cloud Monitoring. |
| **Coverage** | ADK Python `get_fast_api_app(..., otel_to_cloud=True)` exports OTLP spans (`invoke_agent`, `call_llm`/`generate_content`, `execute_tool`), duration/token histograms (`gen_ai.invoke_agent.duration`, `gen_ai.execute_tool.duration`, `gen_ai.client.token.usage`), and structured logs to `telemetry.googleapis.com`. |
| **Missing information** | Does not replace domain evaluation benchmarks (`app/eval_harness.py` / `tests/test_step3_evaluation.py`); telemetry monitors runtime health, latency, error rates, and safety invariants (e.g., alerting if any tool error rate spikes or feed staleness climbs). |
| **Authentication** | Runtime identity (Agent Identity or service account) granted `roles/cloudtrace.agent` (or `roles/telemetry.tracesWriter`), `roles/logging.logWriter`, and `roles/monitoring.metricWriter`. |
| **Environment variables** | **Official**: `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY=true`, `OTEL_SERVICE_NAME=accessai-agent`, `OTEL_RESOURCE_ATTRIBUTES=service.version=<commit>`, `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=NO_CONTENT`, `ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS=false`, `OTEL_EXPORTER_OTLP_ENDPOINT=https://telemetry.googleapis.com`. |
| **Data freshness** | Near real-time ingestion (typically seconds for Cloud Logging/Trace; up to ~5 minutes if optional BigQuery sink is provisioned). |
| **Update frequency** | Continuous batched OTLP export per request. |
| **Usage restrictions** | **Privacy guardrail**: Set `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=NO_CONTENT` and `ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS=false` by default so user mobility needs, origins, and destinations are NOT stored in raw traces or `_Default` log buckets. Configure explicit log retention (e.g., 30 days) before enabling optional transcript offload. |
| **Potential costs** | Official Google Cloud Observability free allotments: **Cloud Trace**: first **2.5M spans/month free**, then **$0.20 per million spans**; **Cloud Logging**: first **50 GiB/project/month free**, then **$0.50/GiB** (30-day default retention, $0.01/GiB/month extended); **Cloud Monitoring (OTLP metrics)**: native GCP metrics free, OTLP custom samples billed per million samples (e.g., ~$0.06/million initial tier — verify live pricing page). |
| **Fallback strategy** | OTLP exporters fail soft so telemetry outages never block accessibility route evaluation; retain structured local stdout JSON logging (without PII) as backup. |
| **Required code changes** | Enable `otel_to_cloud=True` in future `app/fast_api_app.py`; optionally implement an `OtelObservabilitySink` conforming to `ObservabilitySink` in `app/providers.py` to emit custom span attributes (`accessai.compatible_count`, `accessai.unknown_count`, `accessai.stale_feed_hit`) without logging user PII. |

#### Mapping Local Observability (`app/observability.py`) -> Future Google Cloud Observability (Not Enabled Locally)
| Local Signal (`app/observability.py`) | Future Google Cloud Target | Proposed Connection Path (Future Only) |
|---|---|---|
| Redacted structured JSONL entries (`logs/accessai_observability.jsonl`) | **Cloud Logging** | Emit the exact same `sanitize_payload()` JSON lines to container `stdout` on Cloud Run / Agent Runtime (auto-ingested as structured `jsonPayload`) or via OTLP logs, keeping exact locations, medical terms, raw conversations, secrets, and private reasoning redacted. |
| Local `InMemorySpanExporter` spans (`accessai.request`, `accessai.tool.*`, `accessai.replan`) + ADK `BasePlugin` hooks | **Cloud Trace** | Replace `InMemorySpanExporter` with ADK's built-in OTLP exporter (`otel_to_cloud=True` -> `telemetry.googleapis.com/v1/traces`) while retaining `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=NO_CONTENT` and `ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS=false`. |
| Aggregated counts, tool latency, barrier buckets, feed staleness, failures/retries, and baseline comparison ratios | **Cloud Monitoring** | Export non-PII OTLP metrics/counters (`accessai.searches`, `accessai.tool.duration`, `accessai.elevator_disruptions`, `accessai.failures`) to `telemetry.googleapis.com/v1/metrics` to drive latency SLOs, feed-staleness alerts, and error-rate dashboards without claiming real-world clinical/safety outcomes. |

### 2.8 Local Web Interface -> Google Cloud Run

| Dimension | Details |
|---|---|
| **Purpose** | Host the accessible WCAG 2.2 AA web interface (`app/web/`) and its lightweight backend API facade on a managed, auto-scaling HTTPS service decoupled from ADK Web debugging. |
| **Coverage** | Serves static local assets (`index.html`, `styles.css`, `app.js` — zero external CDNs), handles HTTPS/TLS termination, custom domains, scale-to-zero or low-latency `--min-instances`, and proxies `/api/*` requests to deterministic tools and/or the deployed Agent Runtime backend. |
| **Missing information** | Cloud Run does not provide built-in persistent local SQLite storage across container instances (ephemeral filesystem) — all state must move to Firestore / Agent Runtime Sessions. |
| **Authentication** | **Ingress**: Public HTTPS with optional Identity-Aware Proxy (IAP) or Firebase Auth/Identity Platform for saving per-user preferences. **Egress**: Cloud Run service account / Agent Identity calling Agent Runtime, Firestore, and Secret Manager via Google-managed OIDC/ADC tokens (no static JSON keys). |
| **Environment variables** | **Official**: `PORT` (injected by Cloud Run, default `8080`), `GOOGLE_CLOUD_PROJECT`. **App-specific**: `ACCESSAI_AGENT_BACKEND_URL`, `ACCESSAI_WEB_HOST=0.0.0.0`, `ACCESSAI_OPS_STORE=firestore`, `ACCESSAI_PREFS_STORE=firestore`, plus Secret Manager mounts for API keys. |
| **Data freshness** | Stateless container; static HTML/CSS/JS updated per container revision, dynamic responses fetched live per request (`Cache-Control: no-store` on `/api/*`). |
| **Update frequency** | On-demand container build & rollout (`agents-cli deploy` or Cloud Build/GitHub Actions CI/CD) with instant traffic-split rollback. |
| **Usage restrictions** | Default request timeout 300s (configurable up to 3600s for streaming); read-only/ephemeral disk (never write SQLite files in production); bind to `0.0.0.0:$PORT`; enforce CORS, CSP headers (`default-src 'self'`), and rate limiting (Cloud Armor / Cloud Run concurrency caps). |
| **Potential costs** | Official Cloud Run monthly always-free tier (billing-account aggregate): **2 million requests/month, 180,000 vCPU-seconds, 360,000 GiB-seconds, 1 GiB/month North America egress**. Pay-as-you-go per 100ms active compute thereafter (scales to zero when idle). Verify regional pricing tiers on Cloud Run Pricing page. |
| **Fallback strategy** | Keep multi-revision instant rollback on Cloud Run; maintain strict CSP and server-side error responses (`role="alert"`); preserve the text-only itinerary mode so low-bandwidth/assistive-tech users get full functionality even on constrained mobile connections. |
| **Required code changes** | Replace stdlib `ThreadingHTTPServer` in `app/web_server.py` (dev-only) with a production ASGI/WSGI entrypoint (e.g., FastAPI/Uvicorn already bundled with `google-adk`), read `PORT` env var and bind `0.0.0.0`, add security headers (`Content-Security-Policy: default-src 'self'`), remove `/api/disrupt` demo mutation endpoints in production builds (or gate behind admin-only staging flags), and connect `/api/*` to the cloud provider implementations. |

---

## 3. Toronto First-Pilot Data Sources & Feeds

Downtown Toronto is the target first pilot (matching the coordinate neighborhood of AccessAI's fictional fixtures). Below is an assessment of real-world municipal, transit, weather, and community sources across all 11 operational dimensions, explicitly flagging gaps and unverified items.

### 3.1 City of Toronto Open Data Portal (CKAN) — Municipal Assets & PATH Context

| Dimension | Details |
|---|---|
| **Purpose** | Baseline municipal GIS datasets: facility inventories, accessible parking, Privately-Owned Publicly Accessible Spaces (POPS), pedestrian/intersection layers, and CKAN metadata (`refresh_rate`, `metadata_modified`). |
| **Coverage** | City of Toronto municipal assets across downtown and citywide wards via CKAN Action API (`open.toronto.ca/api/3/action/package_show`, `datastore_search`) in CSV/JSON/GeoJSON. |
| **Missing information** | **PATH underground network** interior accessibility (doorway widths, mezzanine elevator linkages, weekend/evening building-door lock schedules across privately owned office towers) is **NOT** comprehensively covered as a live step-free routing graph in standard public municipal feeds — requires direct property-manager partnerships or verified audits. Private retail entrances are also outside municipal asset tables. |
| **Authentication** | Public read-only access (no API key required). |
| **Environment variables** | **App-specific**: `ACCESSAI_TORONTO_CKAN_BASE_URL=https://open.toronto.ca/api/3/action`, dataset slug variables (see `.env.example`). |
| **Data freshness** | Exposed per dataset via CKAN `metadata_modified` and `refresh_rate`; varies widely from real-time (road restrictions) to annual/as-needed (static inventories). |
| **Update frequency** | Per-dataset (`Real-time`, `Daily`, `Monthly`, `Annually`, or `As needed`); exact current resource IDs & refresh dates for every package must be queried live at pilot onboarding (**UNVERIFIED** offline). |
| **Usage restrictions** | **Open Government Licence – Toronto**: free, worldwide, royalty-free use, modification, and redistribution with required attribution (*"Contains information licensed under the Open Government Licence – Toronto"*). |
| **Potential costs** | Free ($0 feed cost); only GCP Cloud Scheduler/Cloud Run ingestion & Firestore storage costs apply. |
| **Fallback strategy** | Retain last-synced Firestore snapshot with original `verified_at` timestamp; if older than `STRUCTURAL_STALE_DAYS` (90 days), `app/evaluator.py` classifies dependent mandatory checks as `UNKNOWN` rather than `COMPATIBLE`. |
| **Required code changes** | Add an offline-testable ingestion job (`ingestion/toronto_ckan.py` in future pilot phase) writing normalized documents to Firestore (`OperationalDataStore`) with explicit `source` and `verified_at` fields. |

### 3.2 Transit Accessibility Datasets — TTC Static GTFS & Metrolinx (GO Transit / UP Express)

| Dimension | Details |
|---|---|
| **Purpose** | Authoritative transit stops, routes, operating hours, low-floor/level-boarding indicators (`wheelchair_boarding`, `wheelchair_accessible`), and regional rail/bus station connections (Union Station, GO, UP Express). |
| **Coverage** | TTC subway, streetcar, and bus network (via City of Toronto Open Data GTFS) plus Metrolinx GO Transit & UP Express (via `api.openmetrolinx.com` / GTFS). |
| **Missing information** | Static GTFS `wheelchair_boarding` flags reflect **planned/design accessibility**, NOT live elevator outages, temporary boarding ramp malfunctions, construction detours at streetcar islands, or interior platform-to-street walking distances/seating. Exact completeness of `wheelchair_boarding` across all TTC bus/streetcar stops is **UNVERIFIED** offline. |
| **Authentication** | TTC static GTFS via Toronto Open Data: public (no key). Metrolinx Open Data API: requires free registered developer **API Access Key** (store in Secret Manager). |
| **Environment variables** | **App-specific**: `ACCESSAI_METROLINX_API_BASE_URL=https://api.openmetrolinx.com/OpenDataAPI`, `ACCESSAI_METROLINX_API_KEY` (Secret Manager). |
| **Data freshness** | Schedule-cycle freshness (static GTFS published per board period; Metrolinx live endpoints updated continuously). |
| **Update frequency** | TTC GTFS: typically each transit board period / schedule change (~every 4–6 weeks, exact cadence **UNVERIFIED** offline). Metrolinx live endpoints: near real-time (rate-limited for abusive volumes). |
| **Usage restrictions** | TTC via Open Government Licence – Toronto; Metrolinx via **Open Government Licence – Ontario – Metrolinx** (attribution required, provided "as-is" with no uptime SLA; excessive traffic may trigger Metrolinx key suspension). |
| **Potential costs** | Free ($0 feed cost); compute/storage costs only for periodic GTFS ingestion into Firestore. |
| **Fallback strategy** | If a stop lacks verified `wheelchair_boarding` or schedule sync is stale, treat transit leg accessibility as `UNKNOWN` when `accessible_transit_required=True` and surface `facts_to_verify` (plus TTC customer info links). |
| **Required code changes** | Build scheduled GTFS normalizer mapping stops/stations to `TransitAccessPoint` documents in Firestore (`OperationalDataStore`), including `service_start`/`service_end` and `verified_at`. |

### 3.3 Elevator & Escalator Outage Feeds (TTC & Metrolinx)

| Dimension | Details |
|---|---|
| **Purpose** | Live operational status of station/concourse elevators and escalators so AccessAI immediately marks affected step-free/elevator routes `INCOMPATIBLE` and replans around outages. |
| **Coverage** | **TTC GTFS-Realtime (GTFS-RT) Service Disruptions** feed (hosted via Toronto Open Data) publishes `Alert` entities with `ACCESSIBILITY_ISSUE` covering planned & unplanned TTC elevator/escalator outages mapped to `stop_id`. **Metrolinx Open Data Service Alerts** (REST/JSON/GTFS-RT) publishes GO/UP Express station elevator outages and accessible travel workarounds. |
| **Missing information** | **Critical gaps**: (1) Private commercial building elevators and privately operated **PATH mezzanine elevators** (outside TTC/Metrolinx property) are **NOT** in transit feeds; (2) GTFS-RT `stop_id` mapping may flag a station without cleanly identifying *which* specific entrance/mezzanine elevator out of several is down — granularity needs live schema inspection (**UNVERIFIED** offline); (3) Short unreported breakdowns before dispatch confirmation. |
| **Authentication** | TTC GTFS-RT via Toronto Open Data: public. Metrolinx Service Alerts: Metrolinx API Access Key (Secret Manager). |
| **Environment variables** | **App-specific**: `ACCESSAI_TTC_GTFS_RT_ALERTS_URL`, `ACCESSAI_METROLINX_API_BASE_URL`, `ACCESSAI_METROLINX_API_KEY`. |
| **Data freshness** | Operational (`OPERATIONAL_STALE_HOURS = 24`; in production pilot, tighten elevator-feed staleness threshold to **<= 15–30 minutes** before marking live elevator status `UNKNOWN`). |
| **Update frequency** | Event-driven / near real-time polling (recommended 60–120 second polling job writing to Firestore; respect Metrolinx traffic fairness). Exact TTC GTFS-RT publish lag is **UNVERIFIED** offline. |
| **Usage restrictions** | Open Government Licence – Toronto (TTC) and Open Government Licence – Ontario – Metrolinx; attribution required; no warranty of 100% real-time completeness. |
| **Potential costs** | Free ($0 API cost); modest Cloud Scheduler + Firestore writes (write only on alert diff/heartbeat to stay inside or near free tier). |
| **Fallback strategy** | If the TTC/Metrolinx feed fails or goes stale past threshold, **never assume elevators are working**: mark elevator-dependent routes `UNKNOWN`, list specific elevator verification items, and surface official fallback confirmation channels (e.g., TTC 24/7 LIFT phone line `416-539-5438` and `ttc.ca` live alerts). |
| **Required code changes** | Implement `TorontoLiveDisruptionProvider` conforming to `DisruptionFeedProvider` in `app/providers.py` parsing GTFS-RT protobuf/JSON alerts into `Disruption(disruption_type="elevator_outage", target_type="elevator", ...)` and storing a feed-heartbeat timestamp checked by `app/evaluator.py`. |

### 3.4 Construction & Sidewalk Closures (City of Toronto Road Restrictions)

| Dimension | Details |
|---|---|
| **Purpose** | Detect active construction zones, utility excavations, and blocked pedestrian approaches that break step-free continuity or narrow sidewalks below wheelchair clearance. |
| **Coverage** | City of Toronto Open Data **Road Restrictions** live feed (road closures, lane restrictions, RESCU traffic incidents). |
| **Missing information** | **Major accessibility gap**: Municipal road-restriction feeds are primarily roadway/traffic-oriented and frequently **omit sidewalk-only closures**, pedestrian hoarding/scaffolding clear-width reductions (`< 90 cm`), unannounced utility barriers, and whether a temporary pedestrian detour has compliant curb ramps. Exact sidewalk-field coverage in current Road Restrictions records is **UNVERIFIED** offline. |
| **Authentication** | Public (City of Toronto Open Data CKAN). |
| **Environment variables** | **App-specific**: `ACCESSAI_TORONTO_CKAN_BASE_URL`, `ACCESSAI_TORONTO_ROAD_RESTRICTIONS_DATASET`. |
| **Data freshness** | Live operational feed; requires feed-heartbeat timestamp verification. |
| **Update frequency** | Real-time / continuous municipal updates (recommended 5–15 minute ingestion poll). |
| **Usage restrictions** | Open Government Licence – Toronto (attribution required). |
| **Potential costs** | Free ($0 feed cost); low Cloud Run Job + Firestore diff-write cost. |
| **Fallback strategy** | Treat road-restriction matches near a route segment conservatively: confirmed sidewalk closure -> `INCOMPATIBLE` (`construction`/`blocked_sidewalk`); roadway-adjacent construction without verified pedestrian clearance -> `UNKNOWN` with warning to verify sidewalk width/detour ramps. Pair with moderated community barrier reports to catch unmapped hoarding. |
| **Required code changes** | Add geospatial corridor matching (segment buffer intersection) in the future Toronto ingestion pipeline to emit `Disruption(disruption_type="construction", target_type="segment", severity="blocking"|"conflicting")` records into Firestore. |

### 3.5 Accessible Washrooms (City of Toronto Parks Washrooms + Places API)

| Dimension | Details |
|---|---|
| **Purpose** | Identify destinations and public facilities with verified accessible washrooms when `accessible_washroom_required=True`. |
| **Coverage** | **City of Toronto Park Washroom Facilities** dataset (parks, community centres, seasonal municipal washrooms) + **Google Places API (New)** `accessibilityOptions.wheelchairAccessibleRestroom` for commercial venues (pharmacies, restaurants, groceries). |
| **Missing information** | Municipal dataset covers Parks/Recreation only (not private cafes, PATH concourses, or retail stores) and may lag temporary maintenance closures or winter lockouts. Neither source reliably specifies **interior turning radius, grab-bar configuration, power door opener, adult changing table, gender-neutral companion access, or whether a key/code is required**. |
| **Authentication** | Toronto Open Data: public. Places API (New): Secret Manager API key. |
| **Environment variables** | **App-specific**: `ACCESSAI_TORONTO_WASHROOMS_DATASET`, `ACCESSAI_MAPS_API_KEY`. |
| **Data freshness** | Municipal washrooms: structural/seasonal (`As needed` / `Monthly` / `Annually`). Places API: live query with unverified field age. |
| **Update frequency** | Seasonal & administrative updates for City Parks; exact current seasonal status accuracy is **UNVERIFIED** offline. |
| **Usage restrictions** | Open Government Licence – Toronto (municipal dataset); Google Maps Platform strict no-caching ToS (Places API `wheelchairAccessibleRestroom`). |
| **Potential costs** | Municipal feed: $0. Places API: bundled in Pro SKU field mask (no extra SKU beyond `accessibilityOptions`). |
| **Fallback strategy** | If `accessible_washroom_required=True` and washroom data is missing, seasonal-closed, or unverified -> never guess: classify `UNKNOWN` (or `INCOMPATIBLE` if confirmed absent/closed) and explicitly state what to confirm with the venue. |
| **Required code changes** | Ingest Toronto municipal washroom dataset into Firestore (`OperationalDataStore`); merge in memory with live Places `accessibilityOptions` inside `GooglePlacesDestinationProvider` while tagging provenance and preserving `None` for missing attributes. |

### 3.6 Public Seating & Benches (City of Toronto Street Furniture + OpenStreetMap)

| Dimension | Details |
|---|---|
| **Purpose** | Supply verified resting locations (`RestSpot`) along pedestrian segments so `app/evaluator.py` can accurately enforce `max_continuous_walk_m` and distance after the last usable bench. |
| **Coverage** | **City of Toronto Coordinated Street Furniture / Parks Amenities** datasets (transit shelters, municipal park benches) supplemented by **OpenStreetMap** (`amenity=bench`, `backrest=*`, `armrest=*`, `shelter=*`). |
| **Missing information** | **Major gap**: Municipal bench inventories rarely cover **privately owned indoor concourse seating (PATH)**, temporary bench removal for construction/events, broken/wet/snow-covered benches, seat height, or presence of armrests/backrests needed by older adults or people recovering from injury. OSM coverage varies sharply block-by-block. |
| **Authentication** | Toronto Open Data: public. OpenStreetMap Overpass API: public (production apps MUST use a dedicated/self-hosted or managed Overpass mirror rather than hammering public Overpass instances). |
| **Environment variables** | **App-specific**: `ACCESSAI_TORONTO_STREET_FURNITURE_DATASET`, `ACCESSAI_OSM_OVERPASS_URL`. |
| **Data freshness** | Static/semi-static asset inventories; must carry per-record `verified_at` and `evidence_quality` (`verified` vs. `unverified` vs. `stale`). |
| **Update frequency** | City of Toronto street furniture: **As needed / Annually**; OSM: continuous community edits (batch sync weekly/monthly into Firestore). |
| **Usage restrictions** | City of Toronto: Open Government Licence – Toronto. OpenStreetMap: **ODbL (Open Database Licence)** — requires attribution (*"© OpenStreetMap contributors"*) and **share-alike** obligations for derivative databases (keep OSM-derived geospatial tables cleanly separated from proprietary data to respect ODbL licensing boundaries!). |
| **Potential costs** | Datasets are $0; hosting/mirroring OSM extract (Geofabrik Ontario PBF + Cloud Run Job) incurs small GCP compute/storage fees. |
| **Fallback strategy** | Existing `app/evaluator.py` logic already handles unverified benches safely: unverified benches are **never counted as confirmed rests** (`verified_longest_stretch_m` vs. `optimistic_longest_stretch_m`) — if a route only passes `max_continuous_walk_m` by relying on an unverified bench, it automatically classifies as `UNKNOWN` with the exact bench name to verify! |
| **Required code changes** | Build spatial projection step inside `GoogleMapsRoutesProvider` (or route-enrichment pipeline) projecting nearby Firestore `RestSpot` records onto walking segment polylines (`offset_m`), marking unverified/seasonal benches with `verified_at`/`evidence_quality` and invalidating unsheltered benches during snow alerts. |

### 3.7 Weather & Winter Accessibility Alerts (Environment and Climate Change Canada — ECCC)

| Dimension | Details |
|---|---|
| **Purpose** | Detect winter storms, freezing rain, heavy snow, extreme cold, and flooding alerts in Toronto so outdoor curb-cut/sidewalk/bench barriers are automatically flagged when `avoid_severe_weather_barriers=True` or indoor/sheltered routes are preferred. |
| **Coverage** | Official federal meteorological alerts (warnings, watches, advisories, CAP-XML / OGC API Features) and local Toronto observations via **ECCC MSC GeoMet** (`api.weather.gc.ca`). |
| **Missing information** | **Critical micro-level gap**: Citywide meteorological alerts report atmospheric conditions, **NOT block-by-block sidewalk plowing, salting, slush pooling at curb cuts, or wind-row snowbanks blocking wheelchair ramps** hours or days after a storm ends. |
| **Authentication** | Public read-only access (no API key required). |
| **Environment variables** | **App-specific**: `ACCESSAI_ECCC_GEOMET_BASE_URL=https://api.weather.gc.ca`. |
| **Data freshness** | Live event-driven alerting (warnings typically issued 6–24h ahead; rapid severe alerts < 30 min). |
| **Update frequency** | Continuously / event-driven upon meteorological issuance or cancellation (poll every 5–10 minutes via Cloud Scheduler). |
| **Usage restrictions** | **Open Government Licence – Canada** (and ECCC Data Server End-use Licence): free commercial & non-commercial reuse with attribution to Environment and Climate Change Canada. |
| **Potential costs** | Free ($0 API cost); negligible Cloud Scheduler / Firestore write cost. |
| **Fallback strategy** | If ECCC GeoMet is unreachable during winter months, surface a non-blocking warning that live weather barriers could not be refreshed (and if `avoid_severe_weather_barriers=True`, classify outdoor-exposed routes as `UNKNOWN` with weather verification guidance). |
| **Required code changes** | Add ECCC CAP-XML/OGC-JSON poller to `TorontoLiveDisruptionProvider` mapping active snow/freezing-rain/blizzard alerts in Toronto forecast zones into `Disruption(disruption_type="weather_barrier", target_type="area", target_id="downtown_outdoor", affects_outdoor=True, blocks_step_free=True, blocks_wheelchair=True, blocks_bench=True)`. |

### 3.8 Verified Community Contributions (OpenStreetMap, AccessNow, Civic Audits)

| Dimension | Details |
|---|---|
| **Purpose** | Fill the crucial "last 10 metres" gaps left by commercial APIs and municipal feeds: exact entrance doorway widths, ramp slopes, automatic door push-buttons, curb-cut quality, indoor PATH benches, and temporary unreported barriers. |
| **Coverage** | **OpenStreetMap** (`wheelchair=*`, `kerb=*`, `incline=*`, `width=*`, `surface=*`, `automatic_door=*`, `amenity=bench`), **AccessNow** (Canadian crowdsourced accessibility platform with Toronto MapMission data), **Wheelmap**, and future AccessAI moderated community/disability-advocacy audit submissions. |
| **Missing information** | Uneven geographic density; potential staleness after renovations; subjective ratings (e.g., "accessible" star ratings without objective measurements like doorway cm or slope %). **AccessNow public API availability, schema, rate limits, and commercial/pilot redistribution licensing could NOT be verified from official public developer documentation (`UNVERIFIED`)** — requires direct partnership agreement before any integration. |
| **Authentication** | OSM Overpass: public/self-hosted mirror. AccessNow/partner feeds: partner-issued OAuth/API credentials in Secret Manager (**UNVERIFIED**). First-party community reports: authenticated users + moderator review queue. |
| **Environment variables** | **App-specific**: `ACCESSAI_OSM_OVERPASS_URL`, `ACCESSAI_COMMUNITY_FEED_ENABLED=false`, `ACCESSAI_COMMUNITY_MIN_TRUST_LEVEL=verified_auditor`. |
| **Data freshness** | Highly variable; every community attribute MUST carry `source`, `verified_at`, `trust_tier` (e.g., `verified_auditor` vs. `single_crowd_report`), and `evidence_quality`. |
| **Update frequency** | Continuous/asynchronous as contributors submit updates or audits. |
| **Usage restrictions** | OSM: **ODbL** (attribution + share-alike for derivative databases). AccessNow/Wheelmap: partner/platform Terms of Service (**UNVERIFIED** — must obtain legal clearance prior to ingestion). First-party user reports: require Terms of Use, content moderation, anti-abuse limits, and zero collection of medical/personal health data. |
| **Potential costs** | OSM data: $0 (mirror hosting cost only). Partner APIs (e.g., AccessNow): **UNVERIFIED** (may require data partnership/licensing). Moderation workflow: operational staffing + Firestore/Cloud Run costs. |
| **Fallback strategy** | **Never let an unverified or conflicting single crowd report mark a route `COMPATIBLE`**. Uncorroborated single-user barrier reports trigger `conflict_note` / `evidence_quality="conflicting"` -> deterministic `UNKNOWN` with explicit `facts_to_verify` until corroborated or resolved by a verified auditor or official feed. |
| **Required code changes** | Extend `OperationalDataStore` ingestion pipeline with provenance & conflict reconciliation rules (if two fresh sources disagree on `step_free`, `doorway_width_cm`, or elevator status, write `evidence_quality="conflicting"` + `conflict_note`, which `app/evaluator.py` already routes directly to `UNKNOWN`). |

---

## 4. Information Requiring Independent Verification

> **Core Safety Rule**: Do **NOT** assume that Google Places API (New), Google Maps Routes API, or any general-purpose mapping service provides accurate step-free paths, continuous walking intervals, usable seating, sidewalk conditions, or live elevator status.

| Mobility Requirement | What Places / Routes APIs Supply | Why Independent Verification Is Mandatory | How AccessAI Handles Missing / Conflicting Data |
|---|---|---|---|
| **Step-free & alternative entrances** | Single boolean `wheelchairAccessibleEntrance` (no per-entrance breakdown). | Many Toronto buildings have a stepped front entrance and a step-free rear/side/PATH entrance with different hours or buzzer access. | Models multiple `Entrance` records per venue; unverified `step_free=None` -> `UNKNOWN` with `facts_to_verify`. |
| **Doorway width (cm) & entry slope (%)** | Not provided by Places API or Routes API. | Power wheelchairs, mobility scooters, and wide strollers fail narrow historic doorways (`< 85–90 cm`) or steep portable ramps (`> 6–8%`). | Requires municipal/audit/OSM measurements; missing width or slope when constrained -> `UNKNOWN`. |
| **Continuous walking limits & seating** | Routes API provides segment lengths, **zero bench/rest-stop data**. | Total distance alone hides dangerous 350 m+ uninterrupted stretches without seating; segment boundaries are NOT rests. | Pure-Python cross-segment accumulator in `app/evaluator.py` + independent bench overlay; unverified benches never qualify as confirmed rests. |
| **Sidewalk surface, curb cuts & snow clearing** | Routes API assumes standard walkable sidewalks; ECCC alerts are citywide only. | Broken pavement, missing tactile/curb cuts, scaffolding hoarding, and post-storm snowbanks at intersections frequently block wheeled travel. | Requires Toronto Road Restrictions + OSM `kerb`/`surface` + ECCC weather + moderated community barrier reports; uncertainty -> `UNKNOWN`. |
| **Current elevator status & hours** | Not reliably reflected in Places/Routes APIs for mezzanines or buildings. | A single out-of-service elevator or early-closing PATH corridor can strand a rider on outbound or return legs. | Live TTC GTFS-RT + Metrolinx alerts + independent building elevator feeds; stale (`> operational threshold`) or conflicting reports -> `UNKNOWN` (confirmed outage -> `INCOMPATIBLE`). |
| **Usable accessible washrooms** | Places API boolean `wheelchairAccessibleRestroom` (no operational detail). | Does not confirm turning radius, grab bars, unlocked access, or seasonal/maintenance closure. | Combines municipal Parks dataset + Places API + verified audits; missing when required -> `UNKNOWN`. |
| **Return journey feasibility** | Outbound search never checks return-time closures automatically. | Evening return trips often hit closed PATH doors, out-of-hours station elevators, or ended transit windows. | `evaluate_route_accessibility(..., evaluate_return=True)` checks reversed segments, return hours, and elevator schedules separately. |

---

## 5. Master Implementation & Verification Inventory

| Component / Capability | Status | Details & Evidence |
|---|---|---|
| **ADK v2 single agent (`access_ai_agent`) & 6 Python function tools** | **IMPLEMENTED LOCALLY** | `app/agent.py`, `app/tools.py`; Gemini guarded off by `before_model_callback` (`ACCESSAI_ENABLE_GEMINI=false`). |
| **Deterministic accessibility evaluator, 3-way classifier, ranker & replanner** | **IMPLEMENTED LOCALLY** | `app/evaluator.py`, `app/models.py`, `app/geo.py`, `app/clock.py`; verified by 48/48 offline unit/E2E tests (`0/22` incompatible routes labelled compatible). |
| **Separate local SQLite stores (operational vs. consented preferences) & ADK SQLite session/memory** | **IMPLEMENTED LOCALLY** | `app/storage.py`, `app/db_cli.py`, `app/agent.py`; verified restart persistence and consent gate. |
| **WCAG 2.2 AA local web UI (`http.server`, HTML/CSS/vanilla JS, local SVG schematic, dev panel)** | **IMPLEMENTED LOCALLY** | `app/web_server.py`, `app/web/index.html`, `styles.css`, `app.js`; contrast (`>= 7.54:1` text, `>= 5.02:1` focus), static a11y, zero external assets, and HTTP E2E flows verified. |
| **Integration boundary protocols & provider seam comments** | **IMPLEMENTED LOCALLY** | `app/providers.py` (`typing.Protocol` boundaries), seam comments in `app/config.py`, `agent.py`, `storage.py`, `tools.py`, `web_server.py`, and separated `.env.example`. |
| **Downtown Toronto destinations (20), transit points (8), rest spots (15), routes (26), disruptions (10)** | **SIMULATED** | `app/fixtures.py`; explicitly labeled fictional synthetic data with controllable `DemoClock`. |
| **Offline 4-turn direct-tool demo & interactive UI disruption toggles** | **SIMULATED** | `app/demo.py` and UI disruption controls mutate local SQLite fictional records to exercise real Python replanning. |
| **Google Cloud Agent Runtime, Vertex AI Gemini, Firestore, Cloud Run, Cloud Observability** | **PROPOSED** | Documented in Section 2 and `.env.example` (commented placeholders); zero cloud APIs enabled or deployed. |
| **Google Places API (New), Google Maps Routes API, Toronto Open Data / TTC / Metrolinx / ECCC / OSM / Community integrations** | **PROPOSED** | Documented in Sections 2–3 and `app/providers.py`; zero live HTTP calls or credentials configured. |
| **Live Gemini tool selection, argument extraction, explanations & end-to-end LLM latency** | **UNVERIFIED** | ADK evalset (`tests/eval/accessai_model_evalset.json`) schema-validated offline, but live Gemini runs are disabled under Step 1 rules. |
| **Live browser rendering, screen-reader speech, 200%/400% zoom reflow & mobile touch testing** | **UNVERIFIED** | No headless browser or assistive-tech test harness installed under Step 1 rules (see `EVALUATION.md` Section 7). |
| **Items flagged UNVERIFIED in cloud/pilot documentation** | **UNVERIFIED** | Exact current per-SKU/per-token USD pricing (Places Pro SKU, Routes SKUs, Vertex AI Gemini tokens, Agent Runtime vCPU/GiB-hour, Memory Bank); exact `northamerica-northeast1`/`northamerica-northeast2` regional availability for Agent Runtime & `gemini-2.5-flash`; exact live Toronto Open Data CKAN resource IDs & sidewalk-closure field coverage; TTC GTFS-RT `stop_id`-to-individual-elevator granularity & publish latency; TTC GTFS `wheelchair_boarding` completeness; AccessNow developer API availability, schema, and redistribution licensing. |
