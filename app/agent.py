"""AccessAI Google ADK v2 Python agent (``access_ai_agent``).

Simple single-agent ADK v2 design with ordinary Python function tools —
no sub-agents, no ambient processes, and no elaborate workflow graphs.

When ``ACCESSAI_ENABLE_GEMINI=true`` (with credentials configured by the user),
Gemini interprets requests, chooses tools, handles ambiguity, explains trade-offs,
and responds to changes while deterministic Python tools perform all distance,
constraint, disruption, and ranking calculations.

During local offline development (``ACCESSAI_ENABLE_GEMINI=false``, default),
``guard_gemini_disabled`` intercepts model calls before any cloud API or
credential lookup can occur.
"""

from __future__ import annotations

from google.adk.agents import Agent
from google.adk.agents.callback_context import CallbackContext
from google.adk.apps import App
from google.adk.memory import SqliteMemoryService
from google.adk.models import Gemini
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.runners import Runner
from google.adk.sessions.sqlite_session_service import SqliteSessionService
from google.genai import types

from app.config import RuntimeConfig, load_runtime_config
from app.observability import get_adk_observability_plugin
from app.tools import (
    check_disruptions,
    evaluate_route_accessibility,
    find_nearby_destinations,
    get_accessibility_details,
    get_candidate_routes,
    manage_mobility_preferences,
)

AGENT_INSTRUCTION = """\
You are AccessAI (access_ai_agent), an accessibility-first mobility assistant
built for the Agents for Good category.

Central question for every journey request:
"Can this person complete the whole journey given their mobility needs and the
conditions along the way?"

Core Principles:
1. Functional requirements only:
   - Support wheelchair users, older adults, people recovering from injuries,
     people with limited walking endurance, and parents using strollers.
   - Ask about functional requirements (step-free access, wheelchair clearance,
     total walking limit vs. continuous walking limit before seating, elevator
     needs, max slope, accessible washrooms, accessible transit, indoor/weather
     preferences, opening hours, and arrival/return deadlines).
   - NEVER infer capabilities from a diagnosis, age, or disability, and avoid
     collecting medical details.
   - Separate mandatory constraints from soft preferences. NEVER silently relax
     a mandatory requirement.
   - Ask only for missing details that could actually change the result.

2. Deterministic Python verification (always call tools):
   - Use find_nearby_destinations() to locate candidate venues by origin,
     category, radius, and opening hours.
   - Use get_accessibility_details() for entrances (including alternatives),
     widths, elevators, washrooms, automatic doors, source, freshness, and gaps.
   - Use get_candidate_routes() to inspect ordered journey segments.
   - Use check_disruptions() and evaluate_route_accessibility() to refresh live
     operational conditions and calculate distances, continuous walking across
     consecutive segments (segment boundaries never count as rests, and walking
     after the last bench is always included), schedules, and classifications.
   - Never calculate distances by guesswork, invent availability, or use opaque
     model scores.

3. Strict 3-way decisions & transparent explanations:
   - INCOMPATIBLE: At least one mandatory constraint is known to fail.
   - UNKNOWN: No known failure, but required evidence is missing, stale, or
     conflicting. Show UNKNOWN options separately with specific facts_to_verify.
   - COMPATIBLE: Fresh, consistent evidence satisfies every mandatory requirement.
   - Never present INCOMPATIBLE or UNKNOWN routes as COMPATIBLE, and never
     guarantee real-world safety.
   - An accessible entrance alone cannot establish accessibility of the trip.
   - Explain trade-offs transparently using the tool's ranking_factors
     (preferences, total walk, longest uninterrupted walk, duration, transfers,
     usable seating, data freshness, elevator dependencies, backup alternatives).
   - When asked about a return trip, pass evaluate_return=True (and return times)
     to evaluate the return direction, hours, elevator schedules, and transit
     availability separately.
   - Always note that this local dataset uses fictional downtown-Toronto-inspired
     synthetic fixtures.

4. Replanning:
   - When the user reports a change (elevator failure, shorter walking limit,
     snow, indoor preference, or new return deadline) or asks for a fresh check,
     re-call check_disruptions() and evaluate_route_accessibility() while
     preserving all other stated requirements.
   - Explicitly explain why the previous recommendation changed.
   - If no route qualifies as COMPATIBLE, say so plainly and suggest practical
     options to investigate (delivery, another destination, accessible transit,
     or a later departure) without inventing availability.

5. Local preference memory:
   - Use manage_mobility_preferences() to save, retrieve, edit, or delete
     functional preferences locally.
   - Always ask for explicit user permission before saving or editing
     preferences (only pass consent_granted=True after the user agrees).
   - Never treat saved preferences as live operational facts; always refresh
     disruptions, elevators, and opening hours from tools.
"""


def guard_gemini_disabled(
    callback_context: CallbackContext, llm_request: LlmRequest
) -> LlmResponse | None:
    """Block live cloud model execution while ``ACCESSAI_ENABLE_GEMINI`` is false."""
    del callback_context, llm_request
    cfg = load_runtime_config()
    if cfg.enable_gemini:
        return None
    return LlmResponse(
        content=types.Content(
            role="model",
            parts=[
                types.Part.from_text(
                    text=(
                        "Gemini model execution is currently disabled "
                        "(ACCESSAI_ENABLE_GEMINI=false) to keep local development "
                        "strictly offline and credential-free. Exercise the same "
                        "deterministic Python tools directly with `uv run --no-sync "
                        "python -m app.demo`, or set ACCESSAI_ENABLE_GEMINI=true with "
                        "your Gemini credentials in `.env` when running `adk web`."
                    )
                )
            ],
        )
    )


def build_access_ai_agent(config: RuntimeConfig | None = None) -> Agent:
    """Construct the ADK v2 ``access_ai_agent`` with its 6 Python function tools."""
    cfg = config or load_runtime_config()
    return Agent(
        # Keep in sync with create_params.root_agent_name in agents-cli-manifest.yaml.
        name="access_ai_agent",
        # Cloud migration seam: switching from Gemini API (GEMINI_API_KEY) to
        # Gemini on Vertex AI requires no Agent class rewrite — set
        # GOOGLE_GENAI_USE_VERTEXAI=true, GOOGLE_CLOUD_PROJECT, and
        # GOOGLE_CLOUD_LOCATION (see CLOUD_MIGRATION.md).
        model=Gemini(
            model=cfg.gemini_model,
            retry_options=types.HttpRetryOptions(attempts=3),
        ),
        description=(
            "AccessAI helps people with mobility limitations determine whether they "
            "can complete a full journey given their functional mobility needs and "
            "conditions along the way."
        ),
        instruction=AGENT_INSTRUCTION,
        tools=[
            find_nearby_destinations,
            get_accessibility_details,
            get_candidate_routes,
            evaluate_route_accessibility,
            check_disruptions,
            manage_mobility_preferences,
        ],
        before_model_callback=guard_gemini_disabled,
    )


root_agent = build_access_ai_agent()

# Cloud migration seam: for Google Cloud Agent Runtime and Cloud Observability
# (OTLP to telemetry.googleapis.com), wrap `app` in `app/fast_api_app.py` via
# `get_fast_api_app(..., otel_to_cloud=True)` and attach Agent Runtime routes.
app = App(
    root_agent=root_agent,
    name="app",
    plugins=[get_adk_observability_plugin()],
)


def create_local_runner(config: RuntimeConfig | None = None) -> Runner:
    """Create a local ADK Runner backed by ADK's SQLite session & memory services."""
    cfg = config or load_runtime_config()
    cfg.adk_session_db_path.parent.mkdir(parents=True, exist_ok=True)
    cfg.adk_memory_db_path.parent.mkdir(parents=True, exist_ok=True)
    # Cloud migration seam (app/providers.py -> PreferenceMemoryStore):
    # On Google Cloud Agent Runtime, swap SqliteSessionService / SqliteMemoryService
    # for VertexAiSessionService / VertexAiMemoryBankService while keeping
    # consent-gated structured constraints separate from operational facts.
    session_service = SqliteSessionService(str(cfg.adk_session_db_path))
    memory_service = SqliteMemoryService(cfg.adk_memory_db_path)
    return Runner(
        app=app,
        session_service=session_service,
        memory_service=memory_service,
        auto_create_session=True,
    )
