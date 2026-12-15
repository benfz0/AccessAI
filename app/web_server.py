"""Local Python standard-library web server for AccessAI UI.

Serves static HTML, CSS, and vanilla JavaScript from ``app/web/`` and exposes
local JSON endpoints that directly invoke the real AccessAI Python tools and
deterministic evaluator. Keeps ADK Web completely separate for debugging.

Zero external installations, zero external assets, zero online map services,
and zero cloud/Gemini calls in offline mode.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from app.clock import get_demo_clock, reset_demo_time
from app.config import DEFAULT_DEMO_NOW_ISO, load_runtime_config
from app.evaluator import compare_replan
from app.fixtures import FICTIONAL_DISCLAIMER
from app.observability import get_observability_store
from app.storage import OperationalRepository, reset_all_local_databases
from app.tools import (
    VALID_CATEGORIES,
    check_disruptions,
    evaluate_route_accessibility,
    find_nearby_destinations,
    get_accessibility_details,
    get_candidate_routes,
    manage_mobility_preferences,
)

WEB_DIR = Path(__file__).resolve().parent / "web"

EXAMPLE_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "preset_id": "wheelchair_pharmacy",
        "title": "Wheelchair-accessible pharmacy",
        "prompt": "Find a wheelchair-accessible pharmacy within 2 km with step-free access and a bench every 300 m.",
        "params": {
            "origin": "origin_union_commons",
            "category": "pharmacy",
            "radius_m": 2000,
            "step_free_required": True,
            "wheelchair_required": True,
            "min_doorway_width_cm": 90,
            "max_continuous_walk_m": 300,
            "max_total_walk_m": None,
            "elevator_required": False,
            "max_slope_percent": 6.0,
            "accessible_washroom_required": False,
            "accessible_transit_required": True,
            "avoid_severe_weather_barriers": False,
            "prefer_indoor": False,
            "prefer_weather_shelter": False,
            "prefer_avoid_single_elevator_dependency": False,
            "evaluate_return": False,
        },
    },
    {
        "preset_id": "step_free_grocery",
        "title": "Step-free grocery store",
        "prompt": "Find a step-free grocery store within 2 km with seating along the way.",
        "params": {
            "origin": "origin_union_commons",
            "category": "grocery",
            "radius_m": 2000,
            "step_free_required": True,
            "wheelchair_required": False,
            "min_doorway_width_cm": None,
            "max_continuous_walk_m": 300,
            "max_total_walk_m": None,
            "elevator_required": False,
            "max_slope_percent": None,
            "accessible_washroom_required": False,
            "accessible_transit_required": False,
            "avoid_severe_weather_barriers": False,
            "prefer_indoor": True,
            "prefer_weather_shelter": True,
            "prefer_avoid_single_elevator_dependency": False,
            "evaluate_return": False,
        },
    },
    {
        "preset_id": "bench_every_200m",
        "title": "Bench every 200 m",
        "prompt": "I can walk 1 km in total but only 200 m before I need a seat. Find an accessible pharmacy.",
        "params": {
            "origin": "origin_union_commons",
            "category": "pharmacy",
            "radius_m": 2000,
            "step_free_required": True,
            "wheelchair_required": False,
            "min_doorway_width_cm": None,
            "max_total_walk_m": 1000,
            "max_continuous_walk_m": 200,
            "elevator_required": False,
            "max_slope_percent": None,
            "accessible_washroom_required": False,
            "accessible_transit_required": False,
            "avoid_severe_weather_barriers": False,
            "prefer_indoor": False,
            "prefer_weather_shelter": False,
            "prefer_avoid_single_elevator_dependency": False,
            "evaluate_return": False,
        },
    },
    {
        "preset_id": "restaurant_washroom",
        "title": "Accessible restaurant washroom",
        "prompt": "Find a step-free restaurant within 2 km with a verified accessible washroom.",
        "params": {
            "origin": "origin_union_commons",
            "category": "restaurant",
            "radius_m": 2000,
            "step_free_required": True,
            "wheelchair_required": False,
            "min_doorway_width_cm": None,
            "max_total_walk_m": None,
            "max_continuous_walk_m": 300,
            "elevator_required": False,
            "max_slope_percent": None,
            "accessible_washroom_required": True,
            "accessible_transit_required": False,
            "avoid_severe_weather_barriers": False,
            "prefer_indoor": False,
            "prefer_weather_shelter": False,
            "prefer_avoid_single_elevator_dependency": False,
            "evaluate_return": False,
        },
    },
    {
        "preset_id": "elevator_free_route",
        "title": "Elevator-free route",
        "prompt": "Find a step-free pharmacy route that avoids single-elevator dependencies.",
        "params": {
            "origin": "origin_union_commons",
            "category": "pharmacy",
            "radius_m": 2000,
            "step_free_required": True,
            "wheelchair_required": False,
            "min_doorway_width_cm": None,
            "max_total_walk_m": None,
            "max_continuous_walk_m": 300,
            "elevator_required": False,
            "max_slope_percent": None,
            "accessible_washroom_required": False,
            "accessible_transit_required": True,
            "avoid_severe_weather_barriers": False,
            "prefer_indoor": False,
            "prefer_weather_shelter": False,
            "prefer_avoid_single_elevator_dependency": True,
            "evaluate_return": False,
        },
    },
)

SIMULATED_DISRUPTION_CONTROLS: tuple[dict[str, str], ...] = (
    {
        "control_id": "elevator_outage",
        "disruption_id": "disr_bay_elevator_outage",
        "label": "Elevator outage (Bay Concourse Elevator)",
        "category": "elevator_outage",
        "description": "Disables elev_bay_concourse on the indoor PATH concourse route.",
    },
    {
        "control_id": "closed_entrance",
        "disruption_id": "disr_bay_entrance_closed",
        "label": "Closed entrance (Bay St Pharmacy Door)",
        "category": "closed_entrance",
        "description": "Closes the street-level accessible entrance at Concourse Health Pharmacy.",
    },
    {
        "control_id": "sidewalk_construction",
        "disruption_id": "disr_bay_sidewalk_construction",
        "label": "Sidewalk construction (Bay & Temperance)",
        "category": "construction",
        "description": "Blocks the step-free sidewalk between Bus 6B stop and Bay St entrance.",
    },
    {
        "control_id": "unavailable_bench",
        "disruption_id": "disr_union_atrium_bench_closed",
        "label": "Unavailable bench (Union South Atrium)",
        "category": "bench_unavailable",
        "description": "Removes the 190m indoor rest stop, extending continuous walk to 365m.",
    },
    {
        "control_id": "weather_snow",
        "disruption_id": "disr_winter_snowstorm",
        "label": "Weather change (Heavy snow & uncleared curbs)",
        "category": "weather_barrier",
        "description": "Blocks outdoor step-free/wheelchair segments and unsheltered benches.",
    },
)


def _opt_int(val: Any) -> int | None:
    if val is None or val == "":
        return None
    return int(val)


def _opt_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    return float(val)


def _opt_str(val: Any) -> str | None:
    if val is None:
        return None
    cleaned = str(val).strip()
    return cleaned if cleaned else None


def _build_step_by_step_directions(
    route_record: dict[str, Any],
    evaluation: dict[str, Any],
    entrance_details: dict[str, Any] | None,
) -> dict[str, Any]:
    """Build concrete step-by-step directions and pre-departure barrier summary from fixture data."""
    outbound = evaluation["outbound"]
    unavailable_rest_ids = {r["rest_id"] for r in outbound.get("unavailable_rests", [])}
    unverified_rest_ids = {r["rest_id"] for r in outbound.get("unverified_rests", [])}

    steps: list[dict[str, Any]] = []
    cumulative_walk_m = 0

    for idx, seg in enumerate(route_record.get("segments", []), start=1):
        mode = seg["mode"]
        is_walk = mode in ("walk", "indoor_walk")
        dist = seg["distance_m"]
        dur = seg["duration_min"]
        if is_walk:
            cumulative_walk_m += dist

        mode_label = {
            "walk": "Outdoor walk/roll",
            "indoor_walk": "Indoor concourse walk/roll",
            "elevator": "Elevator",
            "bus": "Accessible low-floor bus",
            "streetcar": "Accessible streetcar",
            "subway": "Subway",
        }.get(mode, mode)

        rest_notes: list[str] = []
        for rs in seg.get("rest_stops", []):
            rid = rs["rest_id"]
            if rid in unavailable_rest_ids:
                rest_notes.append(f"Bench unavailable at {rs['offset_m']} m ({rs['name']})")
            elif rid in unverified_rest_ids:
                rest_notes.append(f"Unverified bench at {rs['offset_m']} m ({rs['name']}) — verify locally")
            else:
                shelter_tag = "indoor" if rs.get("indoor") else ("sheltered" if rs.get("sheltered") else "outdoor")
                rest_notes.append(f"Usable {shelter_tag} seating after {rs['offset_m']} m ({rs['name']})")

        cautions: list[str] = []
        if seg.get("has_stairs"):
            cautions.append(f"Contains stairs ({seg.get('stair_count') or 'unspecified'} steps)")
        if seg.get("curb_cuts_accessible") is False:
            cautions.append("Inaccessible street crossing / missing curb cuts")
        if seg.get("max_slope_percent") is not None and seg["max_slope_percent"] >= 5.0:
            cautions.append(f"Slope grade {seg['max_slope_percent']}%")
        if seg.get("elevator_id"):
            sched = ""
            if seg.get("elevator_schedule_start") and seg.get("elevator_schedule_end"):
                sched = f" (hours {seg['elevator_schedule_start']}-{seg['elevator_schedule_end']})"
            cautions.append(f"Uses elevator {seg['elevator_id']}{sched}")

        steps.append(
            {
                "step_number": idx,
                "mode": mode,
                "mode_label": mode_label,
                "from_label": seg["from_label"],
                "to_label": seg["to_label"],
                "distance_m": dist,
                "duration_min": dur,
                "indoor": bool(seg["indoor"]),
                "seating_notes": rest_notes,
                "cautions": cautions,
            }
        )

    ent_label = evaluation.get("entrance_label") or route_record.get("entrance_label")
    approach_m = route_record.get("entrance_approach_walk_m", 0)
    door_parts: list[str] = []
    if entrance_details:
        if entrance_details.get("step_free") is True:
            door_parts.append("step-free")
        elif entrance_details.get("step_free") is False:
            door_parts.append(f"NOT step-free ({entrance_details.get('step_count')} steps)")
        else:
            door_parts.append("step-free status unverified")
        if entrance_details.get("doorway_width_cm") is not None:
            door_parts.append(f"doorway {entrance_details['doorway_width_cm']} cm")
        else:
            door_parts.append("doorway width unverified")
        if entrance_details.get("automatic_door") is True:
            door_parts.append("automatic door")
        if entrance_details.get("ramp_slope_percent") is not None:
            door_parts.append(f"entry slope {entrance_details['ramp_slope_percent']}%")

    steps.append(
        {
            "step_number": len(steps) + 1,
            "mode": "entrance",
            "mode_label": "Destination entrance",
            "from_label": f"Final approach ({approach_m} m)",
            "to_label": f"Enter via {ent_label}",
            "distance_m": approach_m,
            "duration_min": round(approach_m / 50.0, 1) if approach_m else 0.0,
            "indoor": bool(entrance_details.get("indoor_connected")) if entrance_details else False,
            "seating_notes": [
                f"Final walk after last bench: {outbound['metrics']['final_stretch_after_last_bench_m']} m"
            ],
            "cautions": door_parts,
        }
    )

    critical_barriers: list[str] = list(outbound.get("blocking_reasons", []))
    critical_barriers.extend(outbound.get("facts_to_verify", []))
    critical_barriers.extend(outbound.get("warnings", []))
    if evaluation.get("return_journey"):
        ret = evaluation["return_journey"]
        for reason in ret.get("blocking_reasons", []):
            critical_barriers.append(f"Return leg: {reason}")
        for fact in ret.get("facts_to_verify", []):
            critical_barriers.append(f"Return leg verify: {fact}")

    return {
        "steps": steps,
        "critical_barriers_before_start": critical_barriers,
    }


def _build_schematic_payload(
    *,
    repo: OperationalRepository,
    origin_rec: dict[str, Any],
    nearby_destinations: list[dict[str, Any]],
    routes_by_id: dict[str, dict[str, Any]],
    evaluations_by_id: dict[str, dict[str, Any]],
    top_route_id: str | None,
    active_disruptions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build local coordinate schematic payload directly from SQLite fixtures."""
    dest_objs = {d.destination_id: d for d in repo.list_destinations()}
    rest_objs = repo.list_rest_spots()
    disrupted_rest_ids = {
        d["target_id"] for d in active_disruptions if d["target_type"] == "rest_spot"
    }
    disrupted_elev_ids = {
        d["target_id"] for d in active_disruptions if d["target_type"] == "elevator"
    }
    disrupted_ent_ids = {
        d["target_id"] for d in active_disruptions if d["target_type"] == "entrance"
    }
    disrupted_seg_ids = {
        d["target_id"] for d in active_disruptions if d["target_type"] == "segment"
    }

    dest_best_status: dict[str, str] = {}
    status_priority = {"COMPATIBLE": 3, "UNKNOWN": 2, "INCOMPATIBLE": 1}
    for ev in evaluations_by_id.values():
        did = ev["destination_id"]
        st = ev["status"]
        if did not in dest_best_status or status_priority[st] > status_priority[dest_best_status[did]]:
            dest_best_status[did] = st

    dest_nodes: list[dict[str, Any]] = []
    for d_summary in nearby_destinations:
        d_obj = dest_objs.get(d_summary["destination_id"])
        if not d_obj:
            continue
        entrances = repo.list_entrances(d_obj.destination_id)
        dest_nodes.append(
            {
                "destination_id": d_obj.destination_id,
                "name": d_obj.name,
                "category": d_obj.category,
                "lat": d_obj.lat,
                "lon": d_obj.lon,
                "best_status": dest_best_status.get(d_obj.destination_id, "UNKNOWN"),
                "has_accessible_entrance": any(
                    e.step_free is True and e.entrance_id not in disrupted_ent_ids
                    for e in entrances
                ),
                "has_closed_entrance": any(
                    e.entrance_id in disrupted_ent_ids for e in entrances
                ),
            }
        )

    route_paths: list[dict[str, Any]] = []
    used_rest_ids: set[str] = set()
    elevator_markers: dict[str, dict[str, Any]] = {}
    stair_markers: list[dict[str, Any]] = []
    disruption_markers: list[dict[str, Any]] = []

    for rid, route_rec in routes_by_id.items():
        ev = evaluations_by_id.get(rid)
        if not ev:
            continue
        segs_geo: list[dict[str, Any]] = []
        for s in route_rec.get("segments", []):
            segs_geo.append(
                {
                    "segment_id": s["segment_id"],
                    "from_lat": s["from_lat"],
                    "from_lon": s["from_lon"],
                    "to_lat": s["to_lat"],
                    "to_lon": s["to_lon"],
                    "mode": s["mode"],
                    "indoor": s["indoor"],
                    "has_stairs": bool(s.get("has_stairs")),
                    "disrupted": s["segment_id"] in disrupted_seg_ids,
                }
            )
            for rs in s.get("rest_stops", []):
                used_rest_ids.add(rs["rest_id"])
            if s.get("elevator_id"):
                eid = s["elevator_id"]
                elevator_markers[eid] = {
                    "elevator_id": eid,
                    "label": s["from_label"],
                    "lat": s["from_lat"],
                    "lon": s["from_lon"],
                    "out_of_service": eid in disrupted_elev_ids,
                }
            if s.get("has_stairs"):
                stair_markers.append(
                    {
                        "label": f"Stairs ({s.get('stair_count') or '?'} steps)",
                        "lat": (s["from_lat"] + s["to_lat"]) / 2.0,
                        "lon": (s["from_lon"] + s["to_lon"]) / 2.0,
                    }
                )
            if s["segment_id"] in disrupted_seg_ids:
                disruption_markers.append(
                    {
                        "label": f"Blocked segment: {s['to_label']}",
                        "lat": (s["from_lat"] + s["to_lat"]) / 2.0,
                        "lon": (s["from_lon"] + s["to_lon"]) / 2.0,
                    }
                )

        # Entrance-level stairs marker for stepped front entrances
        ent_obj = repo.get_entrance(route_rec["entrance_id"])
        dest_obj = dest_objs.get(route_rec["destination_id"])
        if ent_obj and dest_obj and ent_obj.step_free is False:
            stair_markers.append(
                {
                    "label": f"Entrance steps ({ent_obj.step_count or '?'}): {dest_obj.name}",
                    "lat": dest_obj.lat - 0.00025,
                    "lon": dest_obj.lon + 0.00025,
                }
            )
        if ent_obj and dest_obj and ent_obj.entrance_id in disrupted_ent_ids:
            disruption_markers.append(
                {
                    "label": f"Closed entrance: {ent_obj.label}",
                    "lat": dest_obj.lat + 0.00025,
                    "lon": dest_obj.lon - 0.00025,
                }
            )

        route_paths.append(
            {
                "route_id": rid,
                "label": route_rec["label"],
                "destination_id": route_rec["destination_id"],
                "status": ev["status"],
                "is_recommended": rid == top_route_id,
                "segments": segs_geo,
            }
        )

    bench_markers: list[dict[str, Any]] = []
    for rsid in sorted(used_rest_ids):
        rs_obj = rest_objs.get(rsid)
        if not rs_obj:
            continue
        bench_markers.append(
            {
                "rest_id": rs_obj.rest_id,
                "name": rs_obj.name,
                "lat": rs_obj.lat,
                "lon": rs_obj.lon,
                "indoor": rs_obj.indoor,
                "usable": rs_obj.usable,
                "disrupted": rs_obj.rest_id in disrupted_rest_ids,
            }
        )

    snow_active = any(
        d["disruption_type"] == "weather_barrier" and d["active"]
        for d in active_disruptions
    )

    return {
        "is_simulated": True,
        "label": "Simulated schematic map — fictional downtown Toronto layout (offline SVG)",
        "origin": origin_rec,
        "destinations": dest_nodes,
        "routes": route_paths,
        "benches": bench_markers,
        "elevators": list(elevator_markers.values()),
        "stairs": stair_markers,
        "disruptions": disruption_markers,
        "snow_active": snow_active,
    }


def execute_plan_request(payload: dict[str, Any]) -> dict[str, Any]:
    """Execute a complete local journey planning request using the real Python tools."""
    req_t0 = time.perf_counter()
    tool_trace: list[dict[str, Any]] = []
    obs_store = get_observability_store()
    failures = 0
    retries = 0

    # Provider seam (app/providers.py -> ObservabilitySink):
    # Local execution collects structured tool timings in memory for the
    # developer panel; future cloud deployment exports spans/logs via
    # OpenTelemetry OTLP to Google Cloud Observability (telemetry.googleapis.com).
    def traced(tool_name: str, fn: Any, **kwargs: Any) -> Any:
        nonlocal failures
        t0 = time.perf_counter()
        try:
            res = fn(**kwargs)
        except Exception as exc:
            failures += 1
            obs_store.record_tool_failure(
                tool_name=tool_name,
                error_type=type(exc).__name__,
                retries=retries,
            )
            raise
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        summary = res.get("status", "ok")
        if "destinations" in res:
            summary = f"{summary} ({len(res['destinations'])} destination(s))"
        elif "routes" in res:
            summary = f"{summary} ({len(res['routes'])} route(s))"
        elif "disruptions" in res:
            summary = f"{summary} ({res.get('count', len(res['disruptions']))} disruption(s))"
        elif "summary" in res and isinstance(res["summary"], dict):
            s = res["summary"]
            summary = (
                f"compatible={s.get('compatible_count', 0)}, "
                f"unknown={s.get('unknown_count', 0)}, "
                f"incompatible={s.get('incompatible_count', 0)}"
            )
        tool_trace.append(
            {
                "tool": tool_name,
                "args": {k: v for k, v in kwargs.items() if v is not None},
                "elapsed_ms": elapsed_ms,
                "result_summary": summary,
            }
        )
        return res

    origin = _opt_str(payload.get("origin")) or "origin_union_commons"
    category = _opt_str(payload.get("category"))
    if category == "all":
        category = None
    radius_m = _opt_int(payload.get("radius_m")) or 2000
    if radius_m < 100 or radius_m > 10000:
        return {
            "status": "invalid_input",
            "message": "Search radius must be between 100 m and 10,000 m.",
            "tool_trace": tool_trace,
        }

    max_total_walk_m = _opt_int(payload.get("max_total_walk_m"))
    max_continuous_walk_m = _opt_int(payload.get("max_continuous_walk_m"))
    min_doorway_width_cm = _opt_int(payload.get("min_doorway_width_cm"))
    max_slope_percent = _opt_float(payload.get("max_slope_percent"))

    for label, value in (
        ("Total walking limit", max_total_walk_m),
        ("Continuous walking limit", max_continuous_walk_m),
        ("Minimum doorway width", min_doorway_width_cm),
    ):
        if value is not None and value <= 0:
            return {
                "status": "invalid_input",
                "message": f"{label} must be a positive number.",
                "tool_trace": tool_trace,
            }
    if max_slope_percent is not None and max_slope_percent <= 0:
        return {
            "status": "invalid_input",
            "message": "Maximum slope percentage must be greater than 0.",
            "tool_trace": tool_trace,
        }

    nearby = traced(
        "find_nearby_destinations",
        find_nearby_destinations,
        origin=origin,
        category=category,
        radius_m=radius_m,
        open_at_iso=_opt_str(payload.get("departure_iso")),
        only_open=False,
    )
    if nearby.get("status") == "invalid_input":
        return {**nearby, "tool_trace": tool_trace}

    disruptions_res = traced(
        "check_disruptions",
        check_disruptions,
        active_only=True,
    )

    eval_kwargs: dict[str, Any] = {
        "origin": origin,
        "radius_m": radius_m,
        "step_free_required": bool(payload.get("step_free_required", False)),
        "wheelchair_required": bool(payload.get("wheelchair_required", False)),
        "min_doorway_width_cm": min_doorway_width_cm,
        "elevator_required": bool(payload.get("elevator_required", False)),
        "max_total_walk_m": max_total_walk_m,
        "max_continuous_walk_m": max_continuous_walk_m,
        "max_slope_percent": max_slope_percent,
        "accessible_washroom_required": bool(payload.get("accessible_washroom_required", False)),
        "accessible_transit_required": bool(payload.get("accessible_transit_required", False)),
        "avoid_severe_weather_barriers": bool(payload.get("avoid_severe_weather_barriers", False)),
        "prefer_indoor": bool(payload.get("prefer_indoor", False)),
        "prefer_weather_shelter": bool(payload.get("prefer_weather_shelter", False)),
        "prefer_fewer_transfers": bool(payload.get("prefer_fewer_transfers", True)),
        "prefer_extra_seating": bool(payload.get("prefer_extra_seating", True)),
        "prefer_avoid_single_elevator_dependency": bool(
            payload.get("prefer_avoid_single_elevator_dependency", False)
        ),
        "prefer_automatic_doors": bool(payload.get("prefer_automatic_doors", False)),
        "departure_iso": _opt_str(payload.get("departure_iso")),
        "arrival_deadline_iso": _opt_str(payload.get("arrival_deadline_iso")),
        "evaluate_return": bool(payload.get("evaluate_return", False)),
        "return_departure_iso": _opt_str(payload.get("return_departure_iso")),
        "return_deadline_iso": _opt_str(payload.get("return_deadline_iso")),
    }

    if category is not None:
        evaluated = traced(
            "evaluate_route_accessibility",
            evaluate_route_accessibility,
            category=category,
            **eval_kwargs,
        )
    else:
        # Evaluate across all matched nearby destinations when category == all.
        all_evals: list[dict[str, Any]] = []
        for dest in nearby.get("destinations", []):
            d_eval = traced(
                "evaluate_route_accessibility",
                evaluate_route_accessibility,
                destination_id=dest["destination_id"],
                **eval_kwargs,
            )
            all_evals.extend(
                d_eval.get("compatible", [])
                + d_eval.get("unknown", [])
                + d_eval.get("incompatible", [])
            )
        from app.evaluator import rank_evaluated_routes
        from app.models import MobilityPreferences

        ranked = rank_evaluated_routes(
            all_evals,
            MobilityPreferences(
                prefer_indoor=eval_kwargs["prefer_indoor"],
                prefer_weather_shelter=eval_kwargs["prefer_weather_shelter"],
                prefer_fewer_transfers=eval_kwargs["prefer_fewer_transfers"],
                prefer_extra_seating=eval_kwargs["prefer_extra_seating"],
                prefer_avoid_single_elevator_dependency=eval_kwargs[
                    "prefer_avoid_single_elevator_dependency"
                ],
                prefer_automatic_doors=eval_kwargs["prefer_automatic_doors"],
            ),
        )
        evaluated = {
            "status": "ok",
            "is_fictional": True,
            "disclaimer": FICTIONAL_DISCLAIMER,
            "evaluated_at": get_demo_clock().now_iso(),
            "constraints_applied": {
                "mandatory": {
                    k: eval_kwargs[k]
                    for k in (
                        "step_free_required",
                        "wheelchair_required",
                        "min_doorway_width_cm",
                        "elevator_required",
                        "max_total_walk_m",
                        "max_continuous_walk_m",
                        "max_slope_percent",
                        "accessible_washroom_required",
                        "accessible_transit_required",
                        "avoid_severe_weather_barriers",
                        "arrival_deadline_iso",
                        "return_deadline_iso",
                    )
                },
                "preferences": {
                    k: eval_kwargs[k]
                    for k in (
                        "prefer_indoor",
                        "prefer_weather_shelter",
                        "prefer_fewer_transfers",
                        "prefer_extra_seating",
                        "prefer_avoid_single_elevator_dependency",
                        "prefer_automatic_doors",
                    )
                },
            },
            **ranked,
        }

    # Gather route segments & entrance accessibility details for step-by-step directions and schematic.
    nearby_by_id = {d["destination_id"]: d for d in nearby.get("destinations", [])}
    routes_by_id: dict[str, dict[str, Any]] = {}
    details_by_dest: dict[str, dict[str, Any]] = {}
    entrances_by_id: dict[str, dict[str, Any]] = {}

    for did in nearby_by_id:
        det = traced("get_accessibility_details", get_accessibility_details, destination_id=did)
        details_by_dest[did] = det
        for ent in det.get("entrances", []):
            entrances_by_id[ent["entrance_id"]] = ent
        cand = traced(
            "get_candidate_routes",
            get_candidate_routes,
            destination_id=did,
            origin=origin,
        )
        for r in cand.get("routes", []):
            routes_by_id[r["route_id"]] = r

    all_evaluated = (
        evaluated.get("compatible", [])
        + evaluated.get("unknown", [])
        + evaluated.get("incompatible", [])
    )
    evaluations_by_id = {e["route_id"]: e for e in all_evaluated}

    # Attach step-by-step directions, freshness & missing info to each evaluated route.
    for ev in all_evaluated:
        r_rec = routes_by_id.get(ev["route_id"], {})
        d_det = details_by_dest.get(ev["destination_id"], {})
        e_det = entrances_by_id.get(ev["entrance_id"])
        ev["straight_line_distance_m"] = nearby_by_id.get(
            ev["destination_id"], {}
        ).get("straight_line_distance_m")
        ev["data_freshness"] = {
            "source": d_det.get("source"),
            "verified_at": d_det.get("verified_at"),
            "data_age_days": d_det.get("data_age_days"),
            "is_stale": d_det.get("is_stale"),
            "evidence_quality": d_det.get("evidence_quality"),
            "missing_information": d_det.get("missing_information", []),
        }
        ev["itinerary"] = _build_step_by_step_directions(r_rec, ev, e_det)

    # Identify closer ruled-out options ("Why was a closer option ruled out?").
    top_route_id = evaluated["summary"]["top_recommendation_route_id"]
    top_ev = evaluations_by_id.get(top_route_id) if top_route_id else None
    top_straight_m = (
        top_ev.get("straight_line_distance_m") if top_ev else None
    )
    closer_ruled_out: list[dict[str, Any]] = []
    for ev in evaluated.get("incompatible", []) + evaluated.get("unknown", []):
        dist_m = ev.get("straight_line_distance_m")
        if top_straight_m is None or (dist_m is not None and dist_m <= top_straight_m):
            closer_ruled_out.append(
                {
                    "route_id": ev["route_id"],
                    "destination_id": ev["destination_id"],
                    "destination_name": ev["destination_name"],
                    "entrance_label": ev["entrance_label"],
                    "straight_line_distance_m": dist_m,
                    "status": ev["status"],
                    "blocking_reasons": ev["outbound"].get("blocking_reasons", []),
                    "unknown_reasons": ev["outbound"].get("unknown_reasons", []),
                    "facts_to_verify": ev["outbound"].get("facts_to_verify", []),
                }
            )
    closer_ruled_out.sort(
        key=lambda x: (
            x["straight_line_distance_m"] if x["straight_line_distance_m"] is not None else 99999,
            x["route_id"],
        )
    )

    # Compute side-by-side replan diff if client supplied previous ranked state.
    replan_diff = None
    prev_ranked = payload.get("previous_ranked")
    if isinstance(prev_ranked, dict) and "summary" in prev_ranked:
        replan_diff = compare_replan(prev_ranked, evaluated)

    repo = OperationalRepository(load_runtime_config().ops_db_path)
    schematic = _build_schematic_payload(
        repo=repo,
        origin_rec=nearby["origin"],
        nearby_destinations=nearby.get("destinations", []),
        routes_by_id=routes_by_id,
        evaluations_by_id=evaluations_by_id,
        top_route_id=top_route_id,
        active_disruptions=disruptions_res.get("disruptions", []),
    )

    total_elapsed_ms = round((time.perf_counter() - req_t0) * 1000.0, 2)
    request_trace = obs_store.record_plan_execution(
        raw_session_id=_opt_str(payload.get("session_id")) or "local_web_session",
        execution_time_ms=total_elapsed_ms,
        evaluated=evaluated,
        nearby_destinations=nearby.get("destinations", []),
        tool_trace=tool_trace,
        active_disruptions=disruptions_res.get("disruptions", []),
        replan_diff=replan_diff,
        trigger_label=_opt_str(payload.get("trigger_label")),
        failures=failures,
        retries=retries,
    )
    obs_snapshot = obs_store.get_snapshot(request_id=request_trace["request_id"])

    return {
        "status": "ok",
        "mode_label": "Offline demonstration — simulated journey data",
        "gemini_enabled": load_runtime_config().enable_gemini,
        "disclaimer": FICTIONAL_DISCLAIMER,
        "evaluated_at": evaluated.get("evaluated_at", get_demo_clock().now_iso()),
        "origin": nearby["origin"],
        "constraints_applied": evaluated.get("constraints_applied"),
        "summary": evaluated["summary"],
        "compatible": evaluated.get("compatible", []),
        "unknown": evaluated.get("unknown", []),
        "incompatible": evaluated.get("incompatible", []),
        "closer_ruled_out": closer_ruled_out,
        "fallback_options_to_investigate": evaluated.get(
            "fallback_options_to_investigate", []
        ),
        "active_disruptions": disruptions_res.get("disruptions", []),
        "replan_diff": replan_diff,
        "schematic": schematic,
        "tool_trace": tool_trace,
        "observability": obs_snapshot,
    }


def _bootstrap_payload() -> dict[str, Any]:
    cfg = load_runtime_config()
    repo = OperationalRepository(cfg.ops_db_path)
    all_disr = {d.disruption_id: d.to_dict() for d in repo.list_disruptions(active_only=False)}
    controls = []
    for ctrl in SIMULATED_DISRUPTION_CONTROLS:
        rec = all_disr.get(ctrl["disruption_id"], {})
        controls.append(
            {
                **ctrl,
                "active": bool(rec.get("active", False)),
                "title": rec.get("title", ctrl["label"]),
            }
        )
    saved_prefs = manage_mobility_preferences(action="get", user_id="local_web_user")
    return {
        "status": "ok",
        "app_name": "AccessAI",
        "tagline": "Find a journey that works for you.",
        "mode_label": "Offline demonstration — simulated journey data",
        "gemini_enabled": cfg.enable_gemini,
        "disclaimer": FICTIONAL_DISCLAIMER,
        "demo_now": get_demo_clock().now_iso(),
        "categories": list(VALID_CATEGORIES),
        "origins": [
            {"origin_id": "origin_union_commons", "name": "Union Commons Hub (Fictional)"},
            {"origin_id": "origin_king_bay", "name": "King & Bay Concourse Plaza (Fictional)"},
            {"origin_id": "origin_univ_dundas", "name": "University & Dundas Corner (Fictional)"},
        ],
        "presets": list(EXAMPLE_PRESETS),
        "disruption_controls": controls,
        "saved_preferences": saved_prefs.get("preferences", {}),
    }


class AccessAIRequestHandler(BaseHTTPRequestHandler):
    """HTTP handler serving static local UI assets and real Python tool APIs."""

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Keep console output clean during unit tests and demos.
        return

    def _send_json(self, data: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
        raw = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_file(self, file_path: Path) -> None:
        if not file_path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return
        content = file_path.read_bytes()
        ctype, _ = mimetypes.guess_type(str(file_path))
        if ctype is None:
            ctype = "application/octet-stream"
        if ctype.startswith(("text/", "application/javascript")):
            ctype = f"{ctype}; charset=utf-8"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(content)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise ValueError("JSON body must be an object.")
        return parsed

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        if path in ("/", "/index.html"):
            self._send_file(WEB_DIR / "index.html")
            return
        if path.startswith("/static/"):
            rel = path.removeprefix("/static/")
            candidate = (WEB_DIR / rel).resolve()
            if WEB_DIR.resolve() not in candidate.parents:
                self.send_error(HTTPStatus.FORBIDDEN, "Invalid static path")
                return
            self._send_file(candidate)
            return
        if path == "/api/bootstrap":
            self._send_json(_bootstrap_payload())
            return
        if path == "/api/observability":
            qs = parse_qs(parsed.query)
            req_id = qs.get("request_id", [None])[0]
            self._send_json(get_observability_store().get_snapshot(request_id=req_id))
            return
        self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            body = self._read_json_body()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json(
                {"status": "invalid_input", "message": f"Invalid JSON request: {exc}"},
                HTTPStatus.BAD_REQUEST,
            )
            return

        if path == "/api/plan":
            result = execute_plan_request(body)
            code = (
                HTTPStatus.BAD_REQUEST
                if result.get("status") == "invalid_input"
                else HTTPStatus.OK
            )
            self._send_json(result, code)
            return

        if path == "/api/disrupt":
            disruption_id = _opt_str(body.get("disruption_id"))
            active = bool(body.get("active", True))
            if not disruption_id:
                self._send_json(
                    {"status": "invalid_input", "message": "disruption_id is required."},
                    HTTPStatus.BAD_REQUEST,
                )
                return
            repo = OperationalRepository(load_runtime_config().ops_db_path)
            updated = repo.set_disruption_active(disruption_id, active=active)
            if updated is None:
                self._send_json(
                    {"status": "not_found", "message": f"Unknown disruption_id '{disruption_id}'."},
                    HTTPStatus.NOT_FOUND,
                )
                return
            self._send_json(
                {
                    "status": "ok",
                    "disruption": updated.to_dict(),
                    "bootstrap": _bootstrap_payload(),
                }
            )
            return

        if path == "/api/preferences":
            action = _opt_str(body.get("action")) or "get"
            t0 = time.perf_counter()
            res = manage_mobility_preferences(
                action=action,
                user_id=_opt_str(body.get("user_id")) or "local_web_user",
                consent_granted=bool(body.get("consent_granted", False)),
                step_free_required=body.get("step_free_required"),
                wheelchair_required=body.get("wheelchair_required"),
                min_doorway_width_cm=_opt_int(body.get("min_doorway_width_cm")),
                elevator_required=body.get("elevator_required"),
                max_total_walk_m=_opt_int(body.get("max_total_walk_m")),
                max_continuous_walk_m=_opt_int(body.get("max_continuous_walk_m")),
                max_slope_percent=_opt_float(body.get("max_slope_percent")),
                accessible_washroom_required=body.get("accessible_washroom_required"),
                accessible_transit_required=body.get("accessible_transit_required"),
                avoid_severe_weather_barriers=body.get("avoid_severe_weather_barriers"),
                prefer_indoor=body.get("prefer_indoor"),
                prefer_weather_shelter=body.get("prefer_weather_shelter"),
                prefer_avoid_single_elevator_dependency=body.get(
                    "prefer_avoid_single_elevator_dependency"
                ),
            )
            res["elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
            self._send_json(res)
            return

        if path == "/api/reset":
            reset_demo_time(DEFAULT_DEMO_NOW_ISO)
            reset_summary = reset_all_local_databases(load_runtime_config())
            obs_reset = get_observability_store().reset(clear_log_file=True)
            self._send_json(
                {
                    "status": "ok",
                    "reset": reset_summary,
                    "observability_reset": obs_reset,
                    "bootstrap": _bootstrap_payload(),
                }
            )
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not found")


def create_server(host: str = "127.0.0.1", port: int = 8080) -> ThreadingHTTPServer:
    """Create a local AccessAI HTTP server bound to ``host:port``.

    Cloud migration seam: for Google Cloud Run, package the static UI and API
    proxy behind a production ASGI/WSGI server binding to ``0.0.0.0:$PORT``,
    add IAM/IAP or Identity Platform authentication, and read secrets from
    Secret Manager rather than local ``.env`` files (see ``CLOUD_MIGRATION.md``).
    """
    return ThreadingHTTPServer((host, port), AccessAIRequestHandler)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the local AccessAI offline web interface (stdlib http.server)."
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default 127.0.0.1).")
    parser.add_argument("--port", type=int, default=8080, help="Port number (default 8080).")
    args = parser.parse_args(argv)
    server = create_server(args.host, args.port)
    print(f"AccessAI local UI running at http://{args.host}:{args.port}")
    print("Mode: Offline demonstration — simulated journey data (Gemini disabled by default)")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping AccessAI local UI...")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
