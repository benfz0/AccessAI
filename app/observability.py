"""Lightweight local observability for AccessAI using Python logging & ADK v2 tracing.

Zero external monitoring services and zero additional packages. Uses:
- Python stdlib ``logging`` writing redacted JSONL entries to a local gitignored file
  (``logs/accessai_observability.jsonl`` by default).
- Existing ``google.adk`` ``BasePlugin`` hooks and bundled OpenTelemetry local
  ``InMemorySpanExporter`` (never exports over the network).

Strict privacy guarantees:
- Excludes exact user locations (lat/lon, street addresses), medical conditions,
  raw user conversations, private model reasoning, secrets, and raw user IDs.
- Pseudonymizes session/user identifiers with a one-way salted SHA-256 hash.
- Captures model calls, latency, and token usage ONLY when genuinely returned by
  an enabled model call; marks unavailable metrics explicitly offline.
- Reports simulated offline fixture outcomes separately from real-world impact
  and makes no claims of injuries prevented, trips completed, or time saved.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
import threading
import time
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins import BasePlugin
from google.adk.tools import BaseTool, ToolContext
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.clock import get_demo_clock
from app.config import load_runtime_config
from app.providers import describe_active_providers

SIMULATED_IMPACT_DISCLAIMER = (
    "Simulated offline fixture outcomes only — NOT real-world impact. "
    "AccessAI makes no claims of injuries prevented, trips completed, or time saved."
)

# Keys whose values must NEVER be written to local logs or traces.
_REDACTED_KEY_SUBSTRINGS = (
    "lat",
    "lon",
    "coord",
    "address",
    "gps",
    "prompt",
    "nl_input",
    "conversation",
    "transcript",
    "raw_text",
    "thought",
    "reasoning",
    "diagnosis",
    "medical",
    "disability",
    "health",
    "email",
    "phone",
    "secret",
    "api_key",
    "token",
    "password",
    "authorization",
    "credential",
)

# Exact keys allowed even if a substring overlaps (e.g. "token" metrics are numeric counters, not secrets).
_ALLOWED_METRIC_KEYS = frozenset(
    {
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "prompt_token_count",
        "candidates_token_count",
        "total_token_count",
    }
)

_COORD_PATTERN = re.compile(r"-?\d{1,3}\.\d{4,}")
_EMAIL_PATTERN = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_PATTERN = re.compile(r"(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}")
_SECRET_PATTERN = re.compile(
    r"(?:AIza[0-9A-Za-z_-]{16,}|Bearer\s+[A-Za-z0-9._~+/=-]+|sk-[A-Za-z0-9]{12,})",
    re.IGNORECASE,
)
_MEDICAL_PATTERN = re.compile(
    r"\b(?:arthritis|multiple\s+sclerosis|parkinson(?:'s)?|cerebral\s+palsy|"
    r"stroke|amputation|parapleg(?:ia|ic)|quadripleg(?:ia|ic)|fibromyalgia|"
    r"neuropathy|diagnosis|diagnos(?:ed|is)|surgery|fracture|copd|asthma|"
    r"pregnant|pregnancy|wheelchair-bound)\b",
    re.IGNORECASE,
)


def _new_salt() -> str:
    return secrets.token_hex(16)


def pseudonymize_id(raw_value: str | None, *, prefix: str = "sess", salt: str) -> str:
    """Convert any raw user/session identifier into a non-reversible pseudonymous ID."""
    cleaned = (raw_value or "anonymous").strip() or "anonymous"
    digest = hashlib.sha256(f"{salt}:{cleaned}".encode("utf-8")).hexdigest()[:12]
    return f"{prefix}_{digest}"


def sanitize_text(value: str) -> str:
    """Scrub coordinates, secrets, contact PII, and medical condition terms from strings."""
    cleaned = _SECRET_PATTERN.sub("[REDACTED_SECRET]", value)
    cleaned = _EMAIL_PATTERN.sub("[REDACTED_EMAIL]", cleaned)
    cleaned = _PHONE_PATTERN.sub("[REDACTED_PHONE]", cleaned)
    cleaned = _COORD_PATTERN.sub("[REDACTED_COORD]", cleaned)
    cleaned = _MEDICAL_PATTERN.sub("[REDACTED_MEDICAL]", cleaned)
    return cleaned


def sanitize_payload(obj: Any) -> Any:
    """Recursively redact sensitive keys and values before writing logs or trace fields."""
    if obj is None or isinstance(obj, (bool, int, float)):
        return obj
    if isinstance(obj, str):
        return sanitize_text(obj)
    if isinstance(obj, (list, tuple)):
        return [sanitize_payload(item) for item in obj]
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for raw_key, val in obj.items():
            key = str(raw_key)
            key_lower = key.lower()
            if key_lower in _ALLOWED_METRIC_KEYS:
                out[key] = val
                continue
            if any(sub in key_lower for sub in _REDACTED_KEY_SUBSTRINGS):
                out[key] = "[REDACTED]"
                continue
            if key_lower in {"user_id", "raw_session_id"}:
                out[key] = "[PSEUDONYMIZED]"
                continue
            if key_lower == "origin" and isinstance(val, str) and not val.startswith("origin_"):
                out[key] = "[REDACTED_LOCATION]"
                continue
            out[key] = sanitize_payload(val)
        return out
    return sanitize_text(str(obj))


def _classify_barrier_reason(reason: str) -> str:
    """Map an observable blocking/unknown reason string to a deterministic barrier bucket."""
    low = reason.lower()
    if "elevator" in low and ("out of service" in low or "conflicting" in low or "stale" in low):
        return "elevator_outage_or_unverified"
    if "elevator" in low and ("closed" in low or "hours" in low or "schedule" in low or "does not have" in low):
        return "elevator_unavailable_or_schedule"
    if "stairs" in low or "not step-free" in low or "steps" in low:
        return "stairs_or_steps"
    if "uninterrupted walking" in low or "continuous" in low:
        return "continuous_walk_limit"
    if "total walking distance" in low:
        return "total_walk_limit"
    if "closed/blocked" in low or "entrance" in low and "closed" in low:
        return "closed_entrance"
    if "construction" in low or "excavation" in low or "scaffolding" in low or "blocked" in low:
        return "construction_or_blocked_path"
    if "curb" in low or "crossing" in low:
        return "inaccessible_curb_or_crossing"
    if "slope" in low:
        return "excessive_slope"
    if "doorway" in low or "width" in low:
        return "narrow_doorway"
    if "snow" in low or "weather" in low:
        return "weather_barrier"
    if "bench" in low or "seating" in low:
        return "bench_unavailable_or_unverified"
    if "washroom" in low:
        return "washroom_unavailable_or_unverified"
    if "transit" in low or "boarding" in low:
        return "transit_inaccessible_or_disrupted"
    if "closed at" in low or "deadline" in low or "operating hours" in low:
        return "hours_or_deadline"
    if "stale" in low or "unverified" in low or "missing" in low or "conflicting" in low:
        return "missing_or_stale_evidence"
    return "other_barrier"


def compute_nearest_first_comparison(
    *,
    evaluated: dict[str, Any],
    nearby_destinations: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compare AccessAI vs. nearest-destination / shortest-route baseline on identical inputs."""
    compatible = evaluated.get("compatible", [])
    unknown = evaluated.get("unknown", [])
    incompatible = evaluated.get("incompatible", [])
    all_routes = compatible + unknown + incompatible

    if not all_routes:
        return {
            "has_candidates": False,
            "nearest_destination_id": None,
            "nearest_destination_name": None,
            "baseline_route_id": None,
            "baseline_route_status": None,
            "baseline_mandatory_violation": False,
            "nearest_unsuitable": False,
            "accessai_top_route_id": None,
            "accessai_top_status": "ABSTAINED",
            "accessai_found_compatible_alternative": False,
            "accessai_reported_uncertainty_or_infeasible": True,
            "accessai_mandatory_violation": False,
            "baseline_blocking_reasons": [],
            "baseline_unknown_reasons": [],
        }

    dist_by_dest = {
        d["destination_id"]: d.get("straight_line_distance_m")
        for d in nearby_destinations
    }
    routes_by_dest: dict[str, list[dict[str, Any]]] = {}
    for route in all_routes:
        routes_by_dest.setdefault(route["destination_id"], []).append(route)

    # Nearest destination that has at least one candidate route
    nearest_dest_id = min(
        routes_by_dest.keys(),
        key=lambda did: (
            dist_by_dest.get(did) if dist_by_dest.get(did) is not None else 999999,
            did,
        ),
    )
    nearest_routes = routes_by_dest[nearest_dest_id]
    # Shortest route to that nearest destination (same baseline rule as Step 3 eval_harness)
    baseline_route = min(
        nearest_routes,
        key=lambda ev: (
            ev["outbound"]["metrics"]["total_walk_m"],
            ev["outbound"]["metrics"]["total_duration_min"],
            ev["route_id"],
        ),
    )

    baseline_status = baseline_route["status"]
    nearest_unsuitable = baseline_status != "COMPATIBLE"
    baseline_violation = baseline_status == "INCOMPATIBLE"

    top_compat = compatible[0] if compatible else None
    accessai_found_alt = bool(nearest_unsuitable and top_compat is not None)
    accessai_abstained = top_compat is None
    # Verify invariant directly from actual evaluated output
    accessai_violation = any(ev.get("status") != "COMPATIBLE" for ev in compatible)

    baseline_blocking = list(baseline_route["outbound"].get("blocking_reasons", []))
    if baseline_route.get("return_journey"):
        baseline_blocking.extend(
            baseline_route["return_journey"].get("blocking_reasons", [])
        )
    baseline_unknown = list(baseline_route["outbound"].get("unknown_reasons", []))
    if baseline_route.get("return_journey"):
        baseline_unknown.extend(
            baseline_route["return_journey"].get("unknown_reasons", [])
        )

    return {
        "has_candidates": True,
        "nearest_destination_id": nearest_dest_id,
        "nearest_destination_name": baseline_route["destination_name"],
        "nearest_straight_line_m": dist_by_dest.get(nearest_dest_id),
        "baseline_route_id": baseline_route["route_id"],
        "baseline_route_label": baseline_route["outbound"].get("route_label"),
        "baseline_route_status": baseline_status,
        "baseline_longest_walk_m": baseline_route["outbound"]["metrics"][
            "longest_uninterrupted_walk_m"
        ],
        "baseline_mandatory_violation": baseline_violation,
        "nearest_unsuitable": nearest_unsuitable,
        "accessai_top_route_id": top_compat["route_id"] if top_compat else None,
        "accessai_top_destination_name": (
            top_compat["destination_name"] if top_compat else None
        ),
        "accessai_top_status": top_compat["status"] if top_compat else "ABSTAINED",
        "accessai_top_longest_walk_m": (
            top_compat["outbound"]["metrics"]["longest_uninterrupted_walk_m"]
            if top_compat
            else None
        ),
        "accessai_found_compatible_alternative": accessai_found_alt,
        "accessai_reported_uncertainty_or_infeasible": accessai_abstained,
        "accessai_mandatory_violation": accessai_violation,
        "baseline_blocking_reasons": baseline_blocking,
        "baseline_unknown_reasons": baseline_unknown,
    }


def _build_constraint_check_ledger(
    ev: dict[str, Any], constraints_applied: dict[str, Any]
) -> dict[str, Any]:
    """Summarize observable per-constraint checks for one route candidate."""
    mandatory = (constraints_applied or {}).get("mandatory", {})
    out = ev["outbound"]
    blocking = out.get("blocking_reasons", [])
    unknowns = out.get("unknown_reasons", [])
    if ev.get("return_journey"):
        blocking = blocking + ev["return_journey"].get("blocking_reasons", [])
        unknowns = unknowns + ev["return_journey"].get("unknown_reasons", [])

    def _status_for(enabled: bool, keywords: tuple[str, ...]) -> str:
        if not enabled:
            return "NOT_REQUIRED"
        if any(any(k in r.lower() for k in keywords) for r in blocking):
            return "FAIL"
        if any(any(k in r.lower() for k in keywords) for r in unknowns):
            return "UNKNOWN"
        return "PASS"

    checks = {
        "step_free": _status_for(
            bool(mandatory.get("step_free_required") or mandatory.get("wheelchair_required")),
            ("stairs", "step-free", "steps", "curb", "closed/blocked", "construction"),
        ),
        "wheelchair_and_doorway": _status_for(
            bool(mandatory.get("wheelchair_required") or mandatory.get("min_doorway_width_cm")),
            ("wheelchair", "doorway", "width"),
        ),
        "continuous_walk_limit": _status_for(
            mandatory.get("max_continuous_walk_m") is not None,
            ("uninterrupted walking", "continuous", "seating", "bench"),
        ),
        "total_walk_limit": _status_for(
            mandatory.get("max_total_walk_m") is not None,
            ("total walking",),
        ),
        "slope_limit": _status_for(
            mandatory.get("max_slope_percent") is not None,
            ("slope",),
        ),
        "elevator_availability": _status_for(
            bool(mandatory.get("elevator_required"))
            or bool(out["metrics"].get("elevator_dependencies")),
            ("elevator",),
        ),
        "accessible_washroom": _status_for(
            bool(mandatory.get("accessible_washroom_required")),
            ("washroom",),
        ),
        "accessible_transit": _status_for(
            bool(mandatory.get("accessible_transit_required")),
            ("transit", "boarding"),
        ),
        "weather_barriers": _status_for(
            bool(mandatory.get("avoid_severe_weather_barriers")),
            ("weather", "snow"),
        ),
        "hours_and_deadlines": _status_for(
            True,
            ("closed at", "deadline", "operating hours"),
        ),
        "data_freshness": (
            "UNKNOWN"
            if any(
                "stale" in r.lower() or "conflicting" in r.lower()
                for r in unknowns
            )
            else "PASS"
        ),
    }
    return {
        "route_id": ev["route_id"],
        "destination_name": ev["destination_name"],
        "entrance_label": ev["entrance_label"],
        "status": ev["status"],
        "checks": checks,
    }


def _configure_local_otel() -> tuple[trace.Tracer, InMemorySpanExporter]:
    """Attach a strictly local in-memory OpenTelemetry span exporter (zero cloud export)."""
    exporter = InMemorySpanExporter()
    provider = trace.get_tracer_provider()
    if isinstance(provider, TracerProvider):
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        return provider.get_tracer("accessai.local"), exporter
    local_provider = TracerProvider()
    local_provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(local_provider)
    return local_provider.get_tracer("accessai.local"), exporter


class LocalObservabilityStore:
    """Thread-safe local observability, metrics, tracing, and redacted JSONL logging store.

    Implements ``app.providers.ObservabilitySink``. All data remains strictly local.
    """

    def __init__(self, *, max_traces: int = 25) -> None:
        self._lock = threading.Lock()
        self._max_traces = max_traces
        self._salt = _new_salt()
        self._tracer, self._span_exporter = _configure_local_otel()
        self._logger = logging.getLogger("accessai.observability")
        self._logger.setLevel(logging.INFO)
        self._logger.propagate = False
        self._log_handler: logging.FileHandler | None = None
        self._log_path: Path | None = None
        self._reset_counters_unlocked()

    def _reset_counters_unlocked(self) -> None:
        self._searches = 0
        self._searches_with_candidates = 0
        self._journeys_evaluated = 0
        self._compatible_options = 0
        self._incompatible_options = 0
        self._unknown_options = 0
        self._barriers_detected: Counter[str] = Counter()
        self._unsuitable_nearest_destinations = 0
        self._alternative_routes_found = 0
        self._uncertainty_or_no_feasible_reported = 0
        self._baseline_mandatory_violations = 0
        self._accessai_mandatory_violations = 0
        self._replan_events_total = 0
        self._successful_replans = 0
        self._elevator_disruptions = 0
        self._tool_calls_total = 0
        self._tool_failures = 0
        self._retries_total = 0
        # Real model telemetry — None/uncollected while Gemini is disabled offline
        self._model_calls = 0
        self._model_latency_ms_total = 0.0
        self._input_tokens_total = 0
        self._output_tokens_total = 0
        self._total_tokens_total = 0
        self._model_metrics_observed = False
        self._traces: list[dict[str, Any]] = []

    def _ensure_file_handler_unlocked(self) -> Path:
        target = load_runtime_config().observability_log_path
        if self._log_path != target or self._log_handler is None:
            if self._log_handler is not None:
                self._logger.removeHandler(self._log_handler)
                self._log_handler.close()
                self._log_handler = None
            target.parent.mkdir(parents=True, exist_ok=True)
            handler = logging.FileHandler(target, encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(message)s"))
            self._logger.addHandler(handler)
            self._log_handler = handler
            self._log_path = target
        return target

    def _write_log_unlocked(self, event_type: str, payload: dict[str, Any]) -> None:
        self._ensure_file_handler_unlocked()
        entry = {
            "timestamp": get_demo_clock().now_iso(),
            "event_type": event_type,
            **sanitize_payload(payload),
        }
        self._logger.info(json.dumps(entry, sort_keys=True))

    def provider_availability(self) -> dict[str, str]:
        cfg = load_runtime_config()
        active = describe_active_providers()
        return {
            "operational_store": f"{active.operational_store}:available",
            "preference_store": f"{active.preference_store}:available",
            "destination_search": f"{active.destination_search}:available",
            "routing": f"{active.routing}:available",
            "disruptions": f"{active.disruptions}:available",
            "gemini_model": "enabled" if cfg.enable_gemini else "disabled_offline",
            "cloud_logging_trace_monitoring": "disabled_offline",
        }

    def model_metrics_snapshot(self) -> dict[str, Any]:
        """Return model latency/token usage ONLY when genuinely observed; otherwise mark unavailable."""
        with self._lock:
            return self._model_metrics_unlocked()

    def _model_metrics_unlocked(self) -> dict[str, Any]:
        cfg = load_runtime_config()
        if not self._model_metrics_observed:
            return {
                "status": "unavailable_offline" if not cfg.enable_gemini else "no_model_calls_yet",
                "model_calls": None,
                "mean_latency_ms": None,
                "input_tokens": None,
                "output_tokens": None,
                "total_tokens": None,
                "note": (
                    "Unavailable while ACCESSAI_ENABLE_GEMINI=false (no live model calls executed)."
                    if not cfg.enable_gemini
                    else "No live Gemini calls observed in this session yet."
                ),
            }
        mean_ms = round(self._model_latency_ms_total / max(1, self._model_calls), 2)
        return {
            "status": "available",
            "model_calls": self._model_calls,
            "mean_latency_ms": mean_ms,
            "input_tokens": self._input_tokens_total,
            "output_tokens": self._output_tokens_total,
            "total_tokens": self._total_tokens_total,
            "note": "Measured from actual ADK LlmResponse.usage_metadata (no private reasoning logged).",
        }

    def record_tool_call(
        self,
        *,
        tool_name: str,
        elapsed_ms: float,
        result_summary: str,
        attributes: dict[str, Any] | None = None,
    ) -> None:
        """Record a single tool execution (conforms to ``app.providers.ObservabilitySink``)."""
        with self._lock:
            self._tool_calls_total += 1
            with self._tracer.start_as_current_span(f"accessai.tool.{tool_name}") as span:
                span.set_attribute("accessai.tool_name", tool_name)
                span.set_attribute("accessai.elapsed_ms", round(float(elapsed_ms), 2))
                span.set_attribute("accessai.result_summary", sanitize_text(result_summary))
            self._write_log_unlocked(
                "tool_call",
                {
                    "tool": tool_name,
                    "elapsed_ms": round(float(elapsed_ms), 2),
                    "result_summary": result_summary,
                    "attributes": attributes or {},
                },
            )

    def record_tool_failure(
        self,
        *,
        tool_name: str,
        error_type: str,
        retries: int = 0,
        request_id: str | None = None,
    ) -> None:
        with self._lock:
            self._tool_failures += 1
            self._retries_total += max(0, int(retries))
            self._write_log_unlocked(
                "tool_error",
                {
                    "request_id": request_id,
                    "tool": tool_name,
                    "error_type": error_type,
                    "retries": max(0, int(retries)),
                },
            )

    def record_model_call(
        self,
        *,
        model_name: str,
        latency_ms: float,
        input_tokens: int | None,
        output_tokens: int | None,
        total_tokens: int | None,
        session_id: str | None = None,
    ) -> None:
        """Record actual model call metrics when live Gemini usage_metadata is returned."""
        with self._lock:
            self._model_metrics_observed = True
            self._model_calls += 1
            self._model_latency_ms_total += max(0.0, float(latency_ms))
            if input_tokens is not None:
                self._input_tokens_total += int(input_tokens)
            if output_tokens is not None:
                self._output_tokens_total += int(output_tokens)
            if total_tokens is not None:
                self._total_tokens_total += int(total_tokens)
            pseudo_sess = pseudonymize_id(session_id, prefix="sess", salt=self._salt)
            with self._tracer.start_as_current_span("accessai.model_call") as span:
                span.set_attribute("gen_ai.request.model", model_name)
                span.set_attribute("accessai.session_id", pseudo_sess)
                span.set_attribute("accessai.model_latency_ms", round(float(latency_ms), 2))
                if input_tokens is not None:
                    span.set_attribute("gen_ai.usage.input_tokens", int(input_tokens))
                if output_tokens is not None:
                    span.set_attribute("gen_ai.usage.output_tokens", int(output_tokens))
            self._write_log_unlocked(
                "model_call",
                {
                    "session_id": pseudo_sess,
                    "model": model_name,
                    "latency_ms": round(float(latency_ms), 2),
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "total_tokens": total_tokens,
                },
            )

    def record_plan_execution(
        self,
        *,
        raw_session_id: str | None,
        execution_time_ms: float,
        evaluated: dict[str, Any],
        nearby_destinations: list[dict[str, Any]],
        tool_trace: list[dict[str, Any]],
        active_disruptions: list[dict[str, Any]],
        replan_diff: dict[str, Any] | None,
        trigger_label: str | None = None,
        failures: int = 0,
        retries: int = 0,
    ) -> dict[str, Any]:
        """Record one complete synthetic planning request, baseline comparison, and 7-stage trace."""
        request_id = f"req_{uuid.uuid4().hex[:10]}"
        compatible = evaluated.get("compatible", [])
        unknown = evaluated.get("unknown", [])
        incompatible = evaluated.get("incompatible", [])
        all_routes = compatible + unknown + incompatible

        baseline_cmp = compute_nearest_first_comparison(
            evaluated=evaluated,
            nearby_destinations=nearby_destinations,
        )

        # Extract observable barrier categories detected in this request
        req_barriers: Counter[str] = Counter()
        elevator_disruption_seen = False
        for ev in all_routes:
            reasons = list(ev["outbound"].get("blocking_reasons", [])) + list(
                ev["outbound"].get("unknown_reasons", [])
            )
            if ev.get("return_journey"):
                reasons.extend(ev["return_journey"].get("blocking_reasons", []))
                reasons.extend(ev["return_journey"].get("unknown_reasons", []))
            for reason in reasons:
                bucket = _classify_barrier_reason(reason)
                req_barriers[bucket] += 1
                if bucket == "elevator_outage_or_unverified":
                    elevator_disruption_seen = True

        if not elevator_disruption_seen:
            elevator_disruption_seen = any(
                d.get("disruption_type") in ("elevator_outage", "conflicting_report")
                and d.get("target_type") == "elevator"
                and d.get("active", True)
                for d in active_disruptions
            )

        with self._lock:
            pseudo_sess = pseudonymize_id(raw_session_id, prefix="sess", salt=self._salt)
            self._searches += 1
            if baseline_cmp["has_candidates"]:
                self._searches_with_candidates += 1
                if baseline_cmp["nearest_unsuitable"]:
                    self._unsuitable_nearest_destinations += 1
                if baseline_cmp["accessai_found_compatible_alternative"]:
                    self._alternative_routes_found += 1
                if baseline_cmp["accessai_reported_uncertainty_or_infeasible"]:
                    self._uncertainty_or_no_feasible_reported += 1
                if baseline_cmp["baseline_mandatory_violation"]:
                    self._baseline_mandatory_violations += 1
                if baseline_cmp["accessai_mandatory_violation"]:
                    self._accessai_mandatory_violations += 1

            self._journeys_evaluated += len(all_routes)
            self._compatible_options += len(compatible)
            self._incompatible_options += len(incompatible)
            self._unknown_options += len(unknown)
            self._barriers_detected.update(req_barriers)
            self._tool_calls_total += len(tool_trace)
            self._tool_failures += max(0, int(failures))
            self._retries_total += max(0, int(retries))
            if elevator_disruption_seen:
                self._elevator_disruptions += 1

            replan_stage: dict[str, Any] | None = None
            if replan_diff is not None:
                self._replan_events_total += 1
                replan_succeeded = bool(
                    replan_diff.get("recommendation_changed")
                    or replan_diff.get("new_top_route_id") is None
                    or len(replan_diff.get("change_reasons", [])) > 0
                )
                if replan_succeeded:
                    self._successful_replans += 1
                replan_stage = {
                    "triggered": True,
                    "trigger_label": sanitize_text(trigger_label or "Condition or requirement updated"),
                    "recommendation_changed": bool(replan_diff.get("recommendation_changed")),
                    "previous_top_route_id": replan_diff.get("previous_top_route_id"),
                    "new_top_route_id": replan_diff.get("new_top_route_id"),
                    "factual_reasons": [
                        sanitize_text(r) for r in replan_diff.get("change_reasons", [])
                    ],
                }

            # Emit strictly local OpenTelemetry spans for this request
            span_start_idx = len(self._span_exporter.get_finished_spans())
            with self._tracer.start_as_current_span("accessai.request") as req_span:
                req_span.set_attribute("accessai.request_id", request_id)
                req_span.set_attribute("accessai.session_id", pseudo_sess)
                req_span.set_attribute("accessai.execution_time_ms", round(execution_time_ms, 2))
                req_span.set_attribute("accessai.journeys_evaluated", len(all_routes))
                req_span.set_attribute("accessai.compatible_count", len(compatible))
                req_span.set_attribute("accessai.unknown_count", len(unknown))
                req_span.set_attribute("accessai.incompatible_count", len(incompatible))
                req_span.set_attribute(
                    "accessai.nearest_unsuitable", baseline_cmp["nearest_unsuitable"]
                )
                for call in tool_trace:
                    with self._tracer.start_as_current_span(
                        f"accessai.tool.{call['tool']}"
                    ) as t_span:
                        t_span.set_attribute("accessai.tool_name", call["tool"])
                        t_span.set_attribute("accessai.elapsed_ms", call["elapsed_ms"])
                        t_span.set_attribute(
                            "accessai.result_summary",
                            sanitize_text(str(call.get("result_summary", ""))),
                        )
                if replan_stage is not None:
                    with self._tracer.start_as_current_span("accessai.replan") as rp_span:
                        rp_span.set_attribute(
                            "accessai.recommendation_changed",
                            replan_stage["recommendation_changed"],
                        )

            new_spans = self._span_exporter.get_finished_spans()[span_start_idx:]
            otel_spans_summary = [
                {
                    "name": sp.name,
                    "trace_id": format(sp.context.trace_id, "032x"),
                    "span_id": format(sp.context.span_id, "016x"),
                    "attributes": dict(sp.attributes or {}),
                }
                for sp in new_spans
            ]

            cfg = load_runtime_config()
            constraints_applied = evaluated.get("constraints_applied") or {}
            sanitized_tool_calls = [
                {
                    "tool": c["tool"],
                    "elapsed_ms": c["elapsed_ms"],
                    "result_summary": sanitize_text(str(c.get("result_summary", ""))),
                    "args": sanitize_payload(c.get("args", {})),
                }
                for c in tool_trace
            ]

            route_candidates = [
                {
                    "route_id": ev["route_id"],
                    "destination_id": ev["destination_id"],
                    "destination_name": ev["destination_name"],
                    "entrance_label": ev["entrance_label"],
                    "straight_line_distance_m": ev.get("straight_line_distance_m"),
                    "total_walk_m": ev["outbound"]["metrics"]["total_walk_m"],
                    "longest_uninterrupted_walk_m": ev["outbound"]["metrics"][
                        "longest_uninterrupted_walk_m"
                    ],
                    "duration_min": ev["outbound"]["metrics"]["total_duration_min"],
                    "status": ev["status"],
                }
                for ev in all_routes
            ]

            constraint_checks = [
                _build_constraint_check_ledger(ev, constraints_applied)
                for ev in all_routes
            ]

            rejections_and_unknowns = [
                {
                    "route_id": ev["route_id"],
                    "destination_name": ev["destination_name"],
                    "entrance_label": ev["entrance_label"],
                    "status": ev["status"],
                    "blocking_reasons": ev["outbound"].get("blocking_reasons", []),
                    "unknown_reasons": ev["outbound"].get("unknown_reasons", []),
                    "facts_to_verify": ev["outbound"].get("facts_to_verify", []),
                }
                for ev in (incompatible + unknown)
            ]

            top_compat = compatible[0] if compatible else None
            final_rec_stage = {
                "outcome": "RECOMMENDED" if top_compat else "ABSTAINED_NO_COMPATIBLE",
                "top_route_id": top_compat["route_id"] if top_compat else None,
                "top_destination_name": top_compat["destination_name"] if top_compat else None,
                "ranking_explanation": (
                    top_compat["outbound"].get("ranking_explanation", [])
                    if top_compat
                    else []
                ),
                "fallback_options_to_investigate": evaluated.get(
                    "fallback_options_to_investigate", []
                ),
                "baseline_comparison": baseline_cmp,
            }

            request_trace: dict[str, Any] = {
                "request_id": request_id,
                "session_id": pseudo_sess,
                "recorded_at": evaluated.get("evaluated_at", get_demo_clock().now_iso()),
                "execution_time_ms": round(float(execution_time_ms), 2),
                "failures": max(0, int(failures)),
                "retries": max(0, int(retries)),
                "provider_availability": self.provider_availability(),
                "model_metrics": self._model_metrics_unlocked(),
                "stages": {
                    "requirements": sanitize_payload(constraints_applied),
                    "tool_selection": {
                        "dispatch_mode": (
                            "adk_gemini_tool_selection"
                            if cfg.enable_gemini
                            else "direct_local_python_dispatch (Gemini disabled)"
                        ),
                        "tool_calls": sanitized_tool_calls,
                    },
                    "route_candidates": route_candidates,
                    "constraint_checks": constraint_checks,
                    "rejections_and_unknowns": rejections_and_unknowns,
                    "final_recommendation": final_rec_stage,
                    "replanning": replan_stage,
                },
                "barriers_detected": dict(req_barriers),
                "adk_otel_spans": otel_spans_summary,
                "scope_notice": SIMULATED_IMPACT_DISCLAIMER,
            }

            self._traces.append(request_trace)
            if len(self._traces) > self._max_traces:
                self._traces = self._traces[-self._max_traces :]

            # Write sanitized structured record to local JSONL log file
            self._write_log_unlocked(
                "request_completed",
                {
                    "request_id": request_id,
                    "session_id": pseudo_sess,
                    "execution_time_ms": round(float(execution_time_ms), 2),
                    "failures": max(0, int(failures)),
                    "retries": max(0, int(retries)),
                    "tool_count": len(sanitized_tool_calls),
                    "tools": [
                        {"tool": c["tool"], "elapsed_ms": c["elapsed_ms"]}
                        for c in sanitized_tool_calls
                    ],
                    "journeys_evaluated": len(all_routes),
                    "compatible_count": len(compatible),
                    "unknown_count": len(unknown),
                    "incompatible_count": len(incompatible),
                    "barriers_detected": dict(req_barriers),
                    "nearest_unsuitable": baseline_cmp["nearest_unsuitable"],
                    "baseline_mandatory_violation": baseline_cmp["baseline_mandatory_violation"],
                    "alternative_route_found": baseline_cmp[
                        "accessai_found_compatible_alternative"
                    ],
                    "replan_triggered": replan_stage is not None,
                    "provider_availability": self.provider_availability(),
                    "model_metrics_status": request_trace["model_metrics"]["status"],
                },
            )
            return request_trace

    def get_snapshot(self, *, request_id: str | None = None) -> dict[str, Any]:
        """Return aggregated simulated metrics (with counts & denominators) and trace inspection data."""
        with self._lock:
            denom = self._searches_with_candidates
            unsuitable = self._unsuitable_nearest_destinations
            selected = None
            if request_id:
                selected = next(
                    (t for t in self._traces if t["request_id"] == request_id), None
                )
            if selected is None and self._traces:
                selected = self._traces[-1]

            def _rate(num: int, den: int) -> dict[str, Any]:
                return {
                    "count": num,
                    "denominator": den,
                    "ratio_label": f"{num} / {den}",
                    "percent": round((num / den) * 100.0, 1) if den > 0 else None,
                }

            return {
                "is_simulated": True,
                "scope_notice": SIMULATED_IMPACT_DISCLAIMER,
                "log_path": str(load_runtime_config().observability_log_path),
                "provider_availability": self.provider_availability(),
                "model_metrics": self._model_metrics_unlocked(),
                "counts": {
                    "searches": self._searches,
                    "searches_with_candidates": denom,
                    "journeys_evaluated": self._journeys_evaluated,
                    "compatible_options": self._compatible_options,
                    "incompatible_options": self._incompatible_options,
                    "unknown_options": self._unknown_options,
                    "barriers_detected_total": sum(self._barriers_detected.values()),
                    "barriers_by_type": dict(self._barriers_detected),
                    "unsuitable_nearest_destinations": unsuitable,
                    "alternative_routes_found": self._alternative_routes_found,
                    "uncertainty_or_no_feasible_reported": self._uncertainty_or_no_feasible_reported,
                    "replan_events_total": self._replan_events_total,
                    "successful_replans": self._successful_replans,
                    "elevator_disruptions": self._elevator_disruptions,
                    "baseline_mandatory_violations": self._baseline_mandatory_violations,
                    "accessai_mandatory_violations": self._accessai_mandatory_violations,
                    "tool_calls_total": self._tool_calls_total,
                    "failures_total": self._tool_failures,
                    "retries_total": self._retries_total,
                },
                "strategy_comparison": {
                    "closest_destination_unsuitable": _rate(unsuitable, denom),
                    "accessai_found_alternative_when_nearest_unsuitable": _rate(
                        self._alternative_routes_found, unsuitable
                    ),
                    "accessai_found_alternative_overall": _rate(
                        self._alternative_routes_found, denom
                    ),
                    "uncertainty_or_no_feasible_reported": _rate(
                        self._uncertainty_or_no_feasible_reported, denom
                    ),
                    "baseline_mandatory_violations": _rate(
                        self._baseline_mandatory_violations, denom
                    ),
                    "accessai_mandatory_violations": _rate(
                        self._accessai_mandatory_violations, denom
                    ),
                    "successful_replans": _rate(
                        self._successful_replans, self._replan_events_total
                    ),
                },
                "recent_requests": [
                    {
                        "request_id": t["request_id"],
                        "session_id": t["session_id"],
                        "recorded_at": t["recorded_at"],
                        "execution_time_ms": t["execution_time_ms"],
                        "outcome": t["stages"]["final_recommendation"]["outcome"],
                        "replan_triggered": t["stages"]["replanning"] is not None,
                    }
                    for t in reversed(self._traces)
                ],
                "selected_trace": selected,
            }

    def reset(self, *, clear_log_file: bool = True) -> dict[str, Any]:
        """Reset in-memory metrics, traces, OTel spans, and optionally truncate local log file."""
        with self._lock:
            self._reset_counters_unlocked()
            self._span_exporter.clear()
            target = load_runtime_config().observability_log_path
            if self._log_handler is not None:
                self._logger.removeHandler(self._log_handler)
                self._log_handler.close()
                self._log_handler = None
                self._log_path = None
            if clear_log_file and target.exists():
                target.unlink()
            return {
                "status": "observability_reset",
                "log_cleared": clear_log_file,
                "log_path": str(target),
            }


class AccessAILocalObservabilityPlugin(BasePlugin):
    """ADK v2 BasePlugin wiring local tracing, tool timings, and real model metrics.

    Captures model latency and token counts ONLY when ``LlmResponse.usage_metadata``
    is genuinely populated by a live model call; never logs raw prompts, responses,
    or private model reasoning.
    """

    def __init__(self, store: LocalObservabilityStore | None = None) -> None:
        super().__init__(name="accessai_local_observability")
        self._store = store
        self._model_starts: dict[str, float] = {}
        self._tool_starts: dict[str, float] = {}

    def _active_store(self) -> LocalObservabilityStore:
        return self._store or get_observability_store()

    async def before_model_callback(
        self, *, callback_context: CallbackContext, llm_request: LlmRequest
    ) -> LlmResponse | None:
        del llm_request
        inv_id = getattr(callback_context, "invocation_id", "default")
        self._model_starts[inv_id] = time.perf_counter()
        return None

    async def after_model_callback(
        self, *, callback_context: CallbackContext, llm_response: LlmResponse
    ) -> LlmResponse | None:
        inv_id = getattr(callback_context, "invocation_id", "default")
        t0 = self._model_starts.pop(inv_id, None)
        latency_ms = (time.perf_counter() - t0) * 1000.0 if t0 is not None else 0.0
        usage = getattr(llm_response, "usage_metadata", None)
        # Only record model call metrics when genuine usage metadata is present.
        if usage is not None:
            in_tok = getattr(usage, "prompt_token_count", None)
            out_tok = getattr(usage, "candidates_token_count", None)
            tot_tok = getattr(usage, "total_token_count", None)
            if any(v is not None for v in (in_tok, out_tok, tot_tok)):
                model_name = (
                    getattr(llm_response, "model_version", None)
                    or load_runtime_config().gemini_model
                )
                sess = getattr(callback_context, "session", None)
                raw_sid = getattr(sess, "id", None) if sess is not None else inv_id
                self._active_store().record_model_call(
                    model_name=str(model_name),
                    latency_ms=latency_ms,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    total_tokens=tot_tok,
                    session_id=str(raw_sid),
                )
        return None

    async def on_model_error_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_request: LlmRequest,
        error: Exception,
    ) -> LlmResponse | None:
        del llm_request
        inv_id = getattr(callback_context, "invocation_id", "default")
        self._model_starts.pop(inv_id, None)
        self._active_store().record_tool_failure(
            tool_name="gemini_model",
            error_type=type(error).__name__,
            retries=0,
        )
        return None

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        del tool_args
        key = f"{getattr(tool_context, 'invocation_id', 'inv')}:{tool.name}"
        self._tool_starts[key] = time.perf_counter()
        return None

    async def after_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        result: dict[str, Any],
    ) -> dict[str, Any] | None:
        key = f"{getattr(tool_context, 'invocation_id', 'inv')}:{tool.name}"
        t0 = self._tool_starts.pop(key, None)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0 if t0 is not None else 0.0
        status = result.get("status", "ok") if isinstance(result, dict) else "ok"
        self._active_store().record_tool_call(
            tool_name=tool.name,
            elapsed_ms=elapsed_ms,
            result_summary=str(status),
            attributes={"args": sanitize_payload(tool_args)},
        )
        return None

    async def on_tool_error_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        error: Exception,
    ) -> dict[str, Any] | None:
        del tool_args
        key = f"{getattr(tool_context, 'invocation_id', 'inv')}:{tool.name}"
        self._tool_starts.pop(key, None)
        self._active_store().record_tool_failure(
            tool_name=tool.name,
            error_type=type(error).__name__,
            retries=0,
        )
        return None


_DEFAULT_STORE: LocalObservabilityStore | None = None
_DEFAULT_PLUGIN: AccessAILocalObservabilityPlugin | None = None


def get_observability_store() -> LocalObservabilityStore:
    """Return the process-wide local observability store."""
    global _DEFAULT_STORE
    if _DEFAULT_STORE is None:
        _DEFAULT_STORE = LocalObservabilityStore()
    return _DEFAULT_STORE


def get_adk_observability_plugin() -> AccessAILocalObservabilityPlugin:
    """Return the ADK v2 BasePlugin wired to the local observability store."""
    global _DEFAULT_PLUGIN
    if _DEFAULT_PLUGIN is None:
        _DEFAULT_PLUGIN = AccessAILocalObservabilityPlugin()
    return _DEFAULT_PLUGIN
