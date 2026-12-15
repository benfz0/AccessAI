"""Six independently testable ADK Python function tools for AccessAI.

Every tool operates directly on the local SQLite repositories and pure-Python
deterministic evaluator so both the future Gemini-backed ADK agent and the
offline direct-tool demonstration execute the exact same business logic.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from google.adk.tools import ToolContext

from app.clock import DemoClock, get_demo_clock, parse_iso_datetime
from app.config import STRUCTURAL_STALE_DAYS, load_runtime_config
from app.evaluator import evaluate_journey, is_time_in_window, rank_evaluated_routes
from app.fixtures import FICTIONAL_DISCLAIMER
from app.geo import haversine_meters
from app.models import (
    MandatoryConstraints,
    MobilityNeedProfile,
    MobilityPreferences,
)
from app.storage import OperationalRepository, PreferencesRepository

VALID_CATEGORIES = (
    "pharmacy",
    "grocery",
    "restaurant",
    "clinic",
    "public_building",
    "transit_station",
)

# Optional test overrides (keeps ADK tool function signatures clean for Gemini).
_TEST_OPS_DB: Path | None = None
_TEST_PREFS_DB: Path | None = None
_TEST_CLOCK: DemoClock | None = None


def configure_tool_runtime(
    *,
    ops_db_path: Path | None = None,
    prefs_db_path: Path | None = None,
    clock: DemoClock | None = None,
) -> None:
    """Override local DB paths or clock for hermetic offline testing."""
    global _TEST_OPS_DB, _TEST_PREFS_DB, _TEST_CLOCK
    _TEST_OPS_DB = ops_db_path
    _TEST_PREFS_DB = prefs_db_path
    _TEST_CLOCK = clock


def reset_tool_runtime() -> None:
    """Restore default config-driven local DB paths and shared demo clock."""
    configure_tool_runtime(ops_db_path=None, prefs_db_path=None, clock=None)


def _ops_repo() -> OperationalRepository:
    # Provider seam (app/providers.py -> OperationalDataStore):
    # Replace with a factory returning a Firestore/live-provider adapter when
    # cloud mode is enabled in the future.
    return OperationalRepository(_TEST_OPS_DB or load_runtime_config().ops_db_path)


def _prefs_repo() -> PreferencesRepository:
    # Provider seam (app/providers.py -> PreferenceMemoryStore):
    # Replace with a consent-gated Firestore/managed memory store in cloud mode.
    return PreferencesRepository(_TEST_PREFS_DB or load_runtime_config().prefs_db_path)


def _active_clock() -> DemoClock:
    return _TEST_CLOCK or get_demo_clock()


# Provider seam (DestinationSearchProvider): future pilot replaces synthetic
# lookup with Google Places API (New) Nearby/Text Search (strict X-Goog-FieldMask,
# no prohibited caching) merged with municipal/verified community overlays.
def find_nearby_destinations(
    origin: str = "origin_union_commons",
    category: str | None = None,
    radius_m: int = 2000,
    open_at_iso: str | None = None,
    only_open: bool = False,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Search fictional nearby destinations by origin, category, radius, and opening hours.

    Supported categories: pharmacy, grocery, restaurant, clinic, public_building,
    transit_station. Omit category to search all categories.

    Args:
        origin: Origin identifier or name (defaults to Union Commons Hub (Fictional)).
        category: Optional destination category filter.
        radius_m: Maximum straight-line radius in metres (must be > 0).
        open_at_iso: Optional ISO-8601 timestamp to test opening hours (defaults to demo clock).
        only_open: When True, exclude destinations closed at the target time.

    Returns:
        Structured dictionary with matching fictional destinations sorted by distance.
    """
    del tool_context  # Not required for read-only operational search.
    if radius_m <= 0:
        return {
            "status": "invalid_input",
            "message": "radius_m must be a positive integer in metres.",
            "destinations": [],
        }

    normalized_category: str | None = None
    if category is not None and category.strip():
        normalized_category = category.strip().lower().replace(" ", "_")
        if normalized_category not in VALID_CATEGORIES:
            return {
                "status": "invalid_input",
                "message": (
                    f"Unsupported category '{category}'. "
                    f"Valid categories: {', '.join(VALID_CATEGORIES)}."
                ),
                "destinations": [],
            }

    repo = _ops_repo()
    origin_rec = repo.resolve_origin(origin)
    if origin_rec is None:
        return {
            "status": "invalid_input",
            "message": (
                f"Unknown origin '{origin}'. Try 'origin_union_commons' "
                "(Union Commons Hub (Fictional)), 'origin_king_bay', or 'origin_univ_dundas'."
            ),
            "destinations": [],
        }

    check_dt = parse_iso_datetime(open_at_iso) if open_at_iso else _active_clock().now()
    candidates = repo.list_destinations(category=normalized_category)
    matched: list[dict[str, Any]] = []
    closed_excluded: list[dict[str, Any]] = []

    for dest in candidates:
        dist_m = int(round(haversine_meters(origin_rec["lat"], origin_rec["lon"], dest.lat, dest.lon)))
        if dist_m > radius_m:
            continue
        is_open = is_time_in_window(check_dt, dest.open_time, dest.close_time)
        entry = {
            "destination_id": dest.destination_id,
            "name": dest.name,
            "category": dest.category,
            "address": dest.address,
            "neighborhood": dest.neighborhood,
            "straight_line_distance_m": dist_m,
            "open_time": dest.open_time,
            "close_time": dest.close_time,
            "is_open_at_check_time": is_open,
            "indoor_connected": dest.indoor_connected,
            "evidence_quality": dest.evidence_quality,
            "is_fictional": dest.is_fictional,
        }
        if only_open and not is_open:
            closed_excluded.append(entry)
        else:
            matched.append(entry)

    matched.sort(key=lambda item: (item["straight_line_distance_m"], item["destination_id"]))
    return {
        "status": "ok" if matched else "no_matches",
        "is_fictional": True,
        "disclaimer": FICTIONAL_DISCLAIMER,
        "origin": origin_rec,
        "category": normalized_category,
        "radius_m": radius_m,
        "checked_at": check_dt.isoformat(),
        "destinations": matched,
        "closed_excluded": closed_excluded,
        "note": (
            "Straight-line distance does not establish journey accessibility; "
            "call get_candidate_routes() and evaluate_route_accessibility() next."
        ),
    }


# Provider seam (DestinationSearchProvider): future pilot merges live Places API
# (New) `accessibilityOptions` with municipal washroom/entrance datasets and
# verified community audits — missing fields stay None so evaluator emits UNKNOWN.
def get_accessibility_details(
    destination_id: str,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Retrieve step-free & alternative entrances, facilities, freshness, and missing data.

    Args:
        destination_id: Destination ID or exact fictional destination name.

    Returns:
        Structured accessibility profile including all entrances, doorway widths
        where known, elevators, washrooms, automatic doors, source, verification
        timestamps, active disruptions, and missing/stale fields.
    """
    del tool_context
    if not destination_id or not destination_id.strip():
        return {
            "status": "invalid_input",
            "message": "destination_id is required.",
        }

    repo = _ops_repo()
    dest = repo.get_destination(destination_id.strip())
    if dest is None:
        return {
            "status": "not_found",
            "message": f"Destination '{destination_id}' was not found in fictional fixtures.",
        }

    now_dt = _active_clock().now()
    entrances = repo.list_entrances(dest.destination_id)
    active_disruptions = repo.list_disruptions(active_only=True)

    entrance_ids = {e.entrance_id for e in entrances}
    related_disruptions = [
        d.to_dict()
        for d in active_disruptions
        if (d.target_type == "entrance" and d.target_id in entrance_ids)
        or (dest.elevator_id and d.target_type == "elevator" and d.target_id == dest.elevator_id)
    ]

    missing_information: list[str] = list(dest.missing_fields)
    if dest.has_elevator is None and "has_elevator" not in missing_information:
        missing_information.append("has_elevator")
    if dest.accessible_washroom is None and "accessible_washroom" not in missing_information:
        missing_information.append("accessible_washroom")
    if dest.wheelchair_accessible is None and "wheelchair_accessible" not in missing_information:
        missing_information.append("wheelchair_accessible")

    entrance_records: list[dict[str, Any]] = []
    for e in entrances:
        e_missing: list[str] = []
        if e.step_free is None:
            e_missing.append("step_free")
        if e.doorway_width_cm is None:
            e_missing.append("doorway_width_cm")
        if e.automatic_door is None:
            e_missing.append("automatic_door")
        if e.wheelchair_accessible is None:
            e_missing.append("wheelchair_accessible")
        for field_name in e_missing:
            tagged = f"{e.entrance_id}.{field_name}"
            if tagged not in missing_information:
                missing_information.append(tagged)

        ent_disruptions = [
            d.title
            for d in active_disruptions
            if d.target_type == "entrance" and d.target_id == e.entrance_id
        ]
        e_dict = e.to_dict()
        e_dict["active_disruptions"] = ent_disruptions
        e_dict["missing_fields"] = e_missing
        entrance_records.append(e_dict)

    age_days: float | None = None
    is_stale = True
    if dest.verified_at:
        age_days = round(
            max(0.0, (now_dt - parse_iso_datetime(dest.verified_at)).total_seconds() / 86400.0),
            1,
        )
        is_stale = age_days > STRUCTURAL_STALE_DAYS

    return {
        "status": "ok",
        "is_fictional": True,
        "disclaimer": FICTIONAL_DISCLAIMER,
        "checked_at": now_dt.isoformat(),
        "destination_id": dest.destination_id,
        "name": dest.name,
        "category": dest.category,
        "address": dest.address,
        "hours": f"{dest.open_time}-{dest.close_time}",
        "entrances": entrance_records,
        "has_step_free_entrance": any(e.step_free is True for e in entrances),
        "has_alternative_entrance": len(entrances) > 1,
        "has_elevator": dest.has_elevator,
        "elevator_id": dest.elevator_id,
        "accessible_washroom": dest.accessible_washroom,
        "wheelchair_accessible": dest.wheelchair_accessible,
        "indoor_connected": dest.indoor_connected,
        "seating_available": dest.seating_available,
        "source": dest.source,
        "verified_at": dest.verified_at,
        "data_age_days": age_days,
        "is_stale": is_stale,
        "evidence_quality": dest.evidence_quality,
        "conflict_note": dest.conflict_note,
        "missing_information": missing_information,
        "active_disruptions": related_disruptions,
        "notes": dest.notes,
        "warning": (
            "An accessible entrance alone does not establish accessibility of the full journey; "
            "evaluate segments, rest intervals, transit, and active disruptions via evaluate_route_accessibility()."
        ),
    }


# Provider seam (RoutingProvider): future pilot calls Google Maps Routes API
# `computeRoutes` on demand (never cached per ToS) and overlays independent
# bench, curb-cut, slope, PATH, and TTC accessibility segment metadata.
def get_candidate_routes(
    destination_id: str,
    origin: str = "origin_union_commons",
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Return alternative journeys and entrances as ordered segments for a destination.

    Args:
        destination_id: Destination ID or exact fictional destination name.
        origin: Origin identifier or name (defaults to Union Commons Hub (Fictional)).

    Returns:
        Candidate routes with ordered segment details: distance, duration, mode,
        stairs, slope, seating/rest stops, elevator dependencies, curb access,
        indoor/outdoor status, barriers, and evidence quality.
    """
    del tool_context
    repo = _ops_repo()
    dest = repo.get_destination(destination_id.strip()) if destination_id else None
    if dest is None:
        return {
            "status": "not_found",
            "message": f"Destination '{destination_id}' was not found.",
            "routes": [],
        }

    origin_rec = repo.resolve_origin(origin)
    origin_id = origin_rec["origin_id"] if origin_rec else "origin_union_commons"

    routes = repo.list_routes(destination_id=dest.destination_id, origin_id=origin_id)
    if not routes:
        routes = repo.list_routes(destination_id=dest.destination_id)

    rest_spots = repo.list_rest_spots()
    entrances = {e.entrance_id: e for e in repo.list_entrances(dest.destination_id)}

    formatted_routes: list[dict[str, Any]] = []
    for route in routes:
        ent = entrances.get(route.entrance_id)
        segs_out: list[dict[str, Any]] = []
        total_walk_m = ent.approach_walk_m if ent else 0
        total_transit_m = 0
        total_duration_min = round((ent.approach_walk_m / 50.0), 1) if ent else 0.0

        for seg in route.segments:
            if seg.mode in ("walk", "indoor_walk"):
                total_walk_m += seg.distance_m
            elif seg.mode in ("subway", "streetcar", "bus"):
                total_transit_m += seg.distance_m
            total_duration_min += seg.duration_min

            enriched_rests = []
            for rs in seg.rest_stops:
                spot = rest_spots.get(rs.rest_id)
                enriched_rests.append(
                    {
                        "rest_id": rs.rest_id,
                        "offset_m": rs.offset_m,
                        "name": spot.name if spot else rs.rest_id,
                        "indoor": spot.indoor if spot else None,
                        "sheltered": spot.sheltered if spot else None,
                        "usable": spot.usable if spot else None,
                        "verified_at": spot.verified_at if spot else None,
                    }
                )
            seg_dict = seg.to_dict()
            seg_dict["rest_stops"] = enriched_rests
            segs_out.append(seg_dict)

        formatted_routes.append(
            {
                "route_id": route.route_id,
                "origin_id": route.origin_id,
                "origin_name": route.origin_name,
                "destination_id": route.destination_id,
                "destination_name": dest.name,
                "entrance_id": route.entrance_id,
                "entrance_label": ent.label if ent else route.entrance_id,
                "entrance_approach_walk_m": ent.approach_walk_m if ent else 0,
                "label": route.label,
                "summary": route.summary,
                "transfers": route.transfers,
                "total_walk_m": total_walk_m,
                "total_transit_m": total_transit_m,
                "estimated_duration_min": round(total_duration_min, 1),
                "reverse_supported": route.reverse_supported,
                "segments": segs_out,
                "is_fictional": route.is_fictional,
            }
        )

    return {
        "status": "ok" if formatted_routes else "no_routes",
        "is_fictional": True,
        "disclaimer": FICTIONAL_DISCLAIMER,
        "destination_id": dest.destination_id,
        "destination_name": dest.name,
        "origin_id": origin_id,
        "routes": formatted_routes,
    }


def evaluate_route_accessibility(
    route_id: str | None = None,
    destination_id: str | None = None,
    category: str | None = None,
    origin: str = "origin_union_commons",
    radius_m: int = 2000,
    step_free_required: bool = False,
    wheelchair_required: bool = False,
    min_doorway_width_cm: int | None = None,
    elevator_required: bool = False,
    max_total_walk_m: int | None = None,
    max_continuous_walk_m: int | None = None,
    max_slope_percent: float | None = None,
    accessible_washroom_required: bool = False,
    accessible_transit_required: bool = False,
    avoid_severe_weather_barriers: bool = False,
    prefer_indoor: bool = False,
    prefer_weather_shelter: bool = False,
    prefer_fewer_transfers: bool = True,
    prefer_extra_seating: bool = True,
    prefer_avoid_single_elevator_dependency: bool = False,
    prefer_automatic_doors: bool = False,
    departure_iso: str | None = None,
    arrival_deadline_iso: str | None = None,
    evaluate_return: bool = False,
    return_departure_iso: str | None = None,
    return_deadline_iso: str | None = None,
    user_id: str | None = None,
    use_saved_preferences: bool = False,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Deterministically evaluate route accessibility and classify INCOMPATIBLE / UNKNOWN / COMPATIBLE.

    Provide ``route_id`` to evaluate a specific route, OR ``destination_id`` to
    evaluate all candidate routes/entrances to that destination, OR ``category``
    to evaluate all candidate routes to nearby destinations in that category
    within ``radius_m``.

    Always refreshes operational conditions (disruptions, elevators, benches,
    opening hours) from local SQLite before evaluating. Accumulates walking
    across consecutive segments (segment boundaries do NOT count as rests) and
    includes walking after the last usable bench through to the destination entrance.

    Args:
        route_id: Specific route ID to evaluate.
        destination_id: Optional destination ID to evaluate all its candidate routes.
        category: Optional category (e.g. 'pharmacy') to evaluate all nearby destinations' routes.
        origin: Origin ID or name (used with category search).
        radius_m: Search radius in metres (used with category search).
        step_free_required: Mandatory step-free access requirement.
        wheelchair_required: Mandatory wheelchair accessibility requirement.
        min_doorway_width_cm: Mandatory minimum clear doorway width in cm.
        elevator_required: Mandatory building elevator requirement.
        max_total_walk_m: Mandatory total walking limit in metres (tracked separately from continuous limit).
        max_continuous_walk_m: Mandatory maximum uninterrupted walking distance before usable seating.
        max_slope_percent: Mandatory maximum ramp/sidewalk slope percentage.
        accessible_washroom_required: Mandatory accessible washroom at destination.
        accessible_transit_required: Mandatory accessible transit boarding & vehicles.
        avoid_severe_weather_barriers: Mandatory exclusion of routes with severe weather barriers.
        prefer_indoor: Soft preference for indoor routes.
        prefer_weather_shelter: Soft preference for weather-sheltered paths.
        prefer_fewer_transfers: Soft preference for fewer transit transfers.
        prefer_extra_seating: Soft preference for more usable resting stops.
        prefer_avoid_single_elevator_dependency: Soft preference for routes without single elevator bottlenecks.
        prefer_automatic_doors: Soft preference for automatic entrance doors.
        departure_iso: Optional ISO-8601 departure time (defaults to controllable demo clock).
        arrival_deadline_iso: Optional ISO-8601 mandatory arrival deadline.
        evaluate_return: When True, evaluates the reverse return journey separately.
        return_departure_iso: Optional ISO-8601 return departure time (defaults to outbound arrival + 30 min).
        return_deadline_iso: Optional ISO-8601 mandatory return arrival deadline.
        user_id: Optional user ID when loading saved preferences.
        use_saved_preferences: When True, merges explicitly saved local preferences without relaxing explicit args.

    Returns:
        Deterministic assessment(s) strictly separated into ``compatible`` (ranked),
        ``unknown`` (with ``facts_to_verify``), and ``incompatible`` (with ``blocking_reasons``).
    """
    del tool_context
    saved: dict[str, Any] = {}
    if use_saved_preferences and user_id:
        record = _prefs_repo().get(user_id)
        if record:
            saved = record["preferences"]

    # Merge saved functional defaults WITHOUT ever silently relaxing an explicit
    # stricter mandatory constraint passed in this call.
    def _tighter_min(explicit: int | None, stored: Any) -> int | None:
        stored_int = int(stored) if stored is not None else None
        if explicit is not None and stored_int is not None:
            return min(explicit, stored_int)
        return explicit if explicit is not None else stored_int

    def _tighter_min_float(explicit: float | None, stored: Any) -> float | None:
        stored_f = float(stored) if stored is not None else None
        if explicit is not None and stored_f is not None:
            return min(explicit, stored_f)
        return explicit if explicit is not None else stored_f

    def _tighter_max(explicit: int | None, stored: Any) -> int | None:
        stored_int = int(stored) if stored is not None else None
        if explicit is not None and stored_int is not None:
            return max(explicit, stored_int)
        return explicit if explicit is not None else stored_int

    mandatory = MandatoryConstraints(
        step_free_required=step_free_required or bool(saved.get("step_free_required", False)),
        wheelchair_required=wheelchair_required or bool(saved.get("wheelchair_required", False)),
        min_doorway_width_cm=_tighter_max(min_doorway_width_cm, saved.get("min_doorway_width_cm")),
        elevator_required=elevator_required or bool(saved.get("elevator_required", False)),
        max_total_walk_m=_tighter_min(max_total_walk_m, saved.get("max_total_walk_m")),
        max_continuous_walk_m=_tighter_min(
            max_continuous_walk_m, saved.get("max_continuous_walk_m")
        ),
        max_slope_percent=_tighter_min_float(max_slope_percent, saved.get("max_slope_percent")),
        accessible_washroom_required=accessible_washroom_required
        or bool(saved.get("accessible_washroom_required", False)),
        accessible_transit_required=accessible_transit_required
        or bool(saved.get("accessible_transit_required", False)),
        avoid_severe_weather_barriers=avoid_severe_weather_barriers
        or bool(saved.get("avoid_severe_weather_barriers", False)),
        arrival_deadline_iso=arrival_deadline_iso,
        return_deadline_iso=return_deadline_iso,
    )
    preferences = MobilityPreferences(
        prefer_indoor=prefer_indoor or bool(saved.get("prefer_indoor", False)),
        prefer_weather_shelter=prefer_weather_shelter
        or bool(saved.get("prefer_weather_shelter", False)),
        prefer_fewer_transfers=prefer_fewer_transfers,
        prefer_extra_seating=prefer_extra_seating,
        prefer_avoid_single_elevator_dependency=prefer_avoid_single_elevator_dependency
        or bool(saved.get("prefer_avoid_single_elevator_dependency", False)),
        prefer_automatic_doors=prefer_automatic_doors
        or bool(saved.get("prefer_automatic_doors", False)),
        preferred_rest_interval_m=(
            int(saved["preferred_rest_interval_m"])
            if saved.get("preferred_rest_interval_m") is not None
            else None
        ),
    )
    profile = MobilityNeedProfile(mandatory=mandatory, preferences=preferences)

    repo = _ops_repo()
    clock = _active_clock()

    if route_id:
        single = evaluate_journey(
            repo=repo,
            route_id=route_id.strip(),
            profile=profile,
            departure_iso=departure_iso,
            evaluate_return=evaluate_return,
            return_departure_iso=return_departure_iso,
            clock=clock,
        )
        if single.get("status") == "error":
            return single
        ranked = rank_evaluated_routes([single], preferences)
        return {
            "status": single["status"],
            "is_fictional": True,
            "disclaimer": FICTIONAL_DISCLAIMER,
            "evaluated_at": single["evaluated_at"],
            "evaluation": single,
            "ranked": ranked,
            "saved_preferences_applied": bool(saved),
        }

    target_route_ids: list[str] = []
    if destination_id:
        dest = repo.get_destination(destination_id.strip())
        if dest is None:
            return {
                "status": "not_found",
                "message": f"Destination '{destination_id}' not found.",
            }
        target_route_ids = [r.route_id for r in repo.list_routes(destination_id=dest.destination_id)]
    elif category:
        nearby = find_nearby_destinations(
            origin=origin,
            category=category,
            radius_m=radius_m,
            open_at_iso=departure_iso,
            only_open=False,
        )
        if nearby.get("status") == "invalid_input":
            return nearby
        for d in nearby.get("destinations", []):
            for r in repo.list_routes(destination_id=d["destination_id"]):
                target_route_ids.append(r.route_id)
    else:
        return {
            "status": "invalid_input",
            "message": "Provide at least one of route_id, destination_id, or category.",
        }

    if not target_route_ids:
        return {
            "status": "no_routes",
            "is_fictional": True,
            "message": "No candidate routes found for the requested destination or category.",
            "compatible": [],
            "unknown": [],
            "incompatible": [],
        }

    evaluations = [
        evaluate_journey(
            repo=repo,
            route_id=rid,
            profile=profile,
            departure_iso=departure_iso,
            evaluate_return=evaluate_return,
            return_departure_iso=return_departure_iso,
            clock=clock,
        )
        for rid in target_route_ids
    ]
    ranked = rank_evaluated_routes(evaluations, preferences)
    return {
        "status": "ok",
        "is_fictional": True,
        "disclaimer": FICTIONAL_DISCLAIMER,
        "evaluated_at": clock.now_iso(),
        "constraints_applied": profile.to_dict(),
        "saved_preferences_applied": bool(saved),
        **ranked,
    }


# Provider seam (DisruptionFeedProvider): future Toronto pilot reads normalized
# TTC GTFS-RT elevator/escalator alerts, Metrolinx alerts, City of Toronto Road
# Restrictions, ECCC MSC GeoMet weather alerts, and moderated community reports.
def check_disruptions(
    active_only: bool = True,
    disruption_type: str | None = None,
    target_id: str | None = None,
    destination_id: str | None = None,
    route_id: str | None = None,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Read live simulated outages, construction, closed entrances, blocked sidewalks, and weather barriers.

    Always reads directly from the local operational SQLite database so changes
    are immediately reflected on replanning.

    Args:
        active_only: When True (default), return only active disruptions.
        disruption_type: Optional filter (elevator_outage, construction, closed_entrance,
            blocked_sidewalk, transit_unavailable, bench_unavailable, weather_barrier).
        target_id: Optional exact target ID (e.g. 'elev_bay_concourse').
        destination_id: Optional destination ID to filter relevant disruptions.
        route_id: Optional route ID to filter disruptions touching any segment/entrance/rest/elevator on that route.

    Returns:
        Dictionary of simulated operational disruptions with check timestamp.
    """
    del tool_context
    repo = _ops_repo()
    clock = _active_clock()
    disruptions = repo.list_disruptions(active_only=active_only)

    if disruption_type:
        dt_lower = disruption_type.strip().lower()
        disruptions = [d for d in disruptions if d.disruption_type.lower() == dt_lower]

    if target_id:
        tid = target_id.strip()
        disruptions = [d for d in disruptions if d.target_id == tid]

    if destination_id:
        dest = repo.get_destination(destination_id.strip())
        if dest is None:
            return {
                "status": "not_found",
                "message": f"Destination '{destination_id}' not found.",
                "disruptions": [],
            }
        entrances = repo.list_entrances(dest.destination_id)
        routes = repo.list_routes(destination_id=dest.destination_id)
        relevant_targets: set[str] = {e.entrance_id for e in entrances}
        if dest.elevator_id:
            relevant_targets.add(dest.elevator_id)
        has_outdoor = False
        for r in routes:
            for s in r.segments:
                relevant_targets.add(s.segment_id)
                if s.elevator_id:
                    relevant_targets.add(s.elevator_id)
                if s.transit_access_point_id:
                    relevant_targets.add(s.transit_access_point_id)
                for rs in s.rest_stops:
                    relevant_targets.add(rs.rest_id)
                if s.weather_exposed:
                    has_outdoor = True
        disruptions = [
            d
            for d in disruptions
            if d.target_id in relevant_targets
            or (has_outdoor and d.target_type == "area" and d.affects_outdoor)
        ]

    if route_id:
        route = repo.get_route(route_id.strip())
        if route is None:
            return {
                "status": "not_found",
                "message": f"Route '{route_id}' not found.",
                "disruptions": [],
            }
        relevant_targets = {route.entrance_id}
        has_outdoor = False
        for s in route.segments:
            relevant_targets.add(s.segment_id)
            if s.elevator_id:
                relevant_targets.add(s.elevator_id)
            if s.transit_access_point_id:
                relevant_targets.add(s.transit_access_point_id)
            for rs in s.rest_stops:
                relevant_targets.add(rs.rest_id)
            if s.weather_exposed:
                has_outdoor = True
        disruptions = [
            d
            for d in disruptions
            if d.target_id in relevant_targets
            or (has_outdoor and d.target_type == "area" and d.affects_outdoor)
        ]

    return {
        "status": "ok",
        "is_fictional": True,
        "disclaimer": FICTIONAL_DISCLAIMER,
        "checked_at": clock.now_iso(),
        "active_only": active_only,
        "count": len(disruptions),
        "disruptions": [d.to_dict() for d in disruptions],
    }


def manage_mobility_preferences(
    action: str,
    user_id: str = "default_user",
    consent_granted: bool = False,
    step_free_required: bool | None = None,
    wheelchair_required: bool | None = None,
    min_doorway_width_cm: int | None = None,
    elevator_required: bool | None = None,
    max_total_walk_m: int | None = None,
    max_continuous_walk_m: int | None = None,
    max_slope_percent: float | None = None,
    accessible_washroom_required: bool | None = None,
    accessible_transit_required: bool | None = None,
    avoid_severe_weather_barriers: bool | None = None,
    prefer_indoor: bool | None = None,
    prefer_weather_shelter: bool | None = None,
    prefer_avoid_single_elevator_dependency: bool | None = None,
    prefer_automatic_doors: bool | None = None,
    preferred_rest_interval_m: int | None = None,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Explicitly save, retrieve, edit, or delete functional mobility preferences locally.

    Stores ONLY functional accessibility requirements and soft preferences —
    never medical diagnoses, age, or clinical notes. Saving or editing requires
    explicit user permission (``consent_granted=True``).

    Args:
        action: One of 'save', 'get', 'edit', or 'delete'.
        user_id: Local user identifier (default 'default_user').
        consent_granted: Must be True for 'save' or 'edit' to persist preferences locally.
        step_free_required: Functional step-free access requirement.
        wheelchair_required: Functional wheelchair clearance/access requirement.
        min_doorway_width_cm: Minimum doorway width in cm.
        elevator_required: Building elevator requirement.
        max_total_walk_m: Total walking limit in metres.
        max_continuous_walk_m: Continuous walking limit before needing seating in metres.
        max_slope_percent: Maximum tolerable ramp/sidewalk slope percentage.
        accessible_washroom_required: Accessible washroom requirement.
        accessible_transit_required: Accessible transit requirement.
        avoid_severe_weather_barriers: Avoid snow/ice/severe outdoor barriers.
        prefer_indoor: Preference for indoor routes.
        prefer_weather_shelter: Preference for sheltered routes.
        prefer_avoid_single_elevator_dependency: Preference to avoid single-elevator bottlenecks.
        prefer_automatic_doors: Preference for automatic doors.
        preferred_rest_interval_m: Soft preference for bench spacing in metres.

    Returns:
        Structured confirmation, retrieved preferences, or a permission-required prompt.
    """
    normalized_action = (action or "").strip().lower()
    if normalized_action not in {"save", "get", "edit", "delete"}:
        return {
            "status": "invalid_input",
            "message": "action must be one of: save, get, edit, delete.",
        }

    repo = _prefs_repo()
    clock = _active_clock()

    if normalized_action == "get":
        record = repo.get(user_id)
        if record is None:
            return {
                "status": "not_found",
                "user_id": user_id,
                "preferences": {},
                "message": "No saved mobility preferences found for this user.",
            }
        if tool_context is not None:
            tool_context.state["user:mobility_preferences"] = record["preferences"]
        return {
            "status": "ok",
            **record,
        }

    if normalized_action == "delete":
        deleted = repo.delete(user_id)
        if tool_context is not None:
            tool_context.state["user:mobility_preferences"] = {}
        return {
            "status": "deleted" if deleted else "not_found",
            "user_id": user_id,
            "message": (
                "Saved mobility preferences were deleted locally."
                if deleted
                else "No saved mobility preferences existed to delete."
            ),
        }

    # Build functional-only payload (explicitly excludes medical details).
    candidate_fields: dict[str, Any] = {
        "step_free_required": step_free_required,
        "wheelchair_required": wheelchair_required,
        "min_doorway_width_cm": min_doorway_width_cm,
        "elevator_required": elevator_required,
        "max_total_walk_m": max_total_walk_m,
        "max_continuous_walk_m": max_continuous_walk_m,
        "max_slope_percent": max_slope_percent,
        "accessible_washroom_required": accessible_washroom_required,
        "accessible_transit_required": accessible_transit_required,
        "avoid_severe_weather_barriers": avoid_severe_weather_barriers,
        "prefer_indoor": prefer_indoor,
        "prefer_weather_shelter": prefer_weather_shelter,
        "prefer_avoid_single_elevator_dependency": prefer_avoid_single_elevator_dependency,
        "prefer_automatic_doors": prefer_automatic_doors,
        "preferred_rest_interval_m": preferred_rest_interval_m,
    }
    provided = {k: v for k, v in candidate_fields.items() if v is not None}

    if not provided:
        return {
            "status": "invalid_input",
            "message": "Provide at least one functional mobility requirement or preference to save/edit.",
        }

    # Validate numeric limits deterministically.
    for numeric_key in (
        "min_doorway_width_cm",
        "max_total_walk_m",
        "max_continuous_walk_m",
        "preferred_rest_interval_m",
    ):
        if numeric_key in provided and int(provided[numeric_key]) <= 0:
            return {
                "status": "invalid_input",
                "message": f"{numeric_key} must be a positive integer.",
            }
    if "max_slope_percent" in provided and float(provided["max_slope_percent"]) <= 0:
        return {
            "status": "invalid_input",
            "message": "max_slope_percent must be positive.",
        }

    if not consent_granted:
        return {
            "status": "permission_required",
            "user_id": user_id,
            "proposed_changes": provided,
            "message": (
                "Explicit permission is required before saving or editing mobility preferences "
                "locally. Ask the user to confirm, then retry with consent_granted=True."
            ),
        }

    if normalized_action == "save":
        saved = repo.save(
            user_id,
            provided,
            consent_granted=True,
            timestamp_iso=clock.now_iso(),
        )
    else:
        saved = repo.edit(
            user_id,
            provided,
            consent_granted=True,
            timestamp_iso=clock.now_iso(),
        )

    if tool_context is not None:
        tool_context.state["user:mobility_preferences"] = saved["preferences"]

    return {
        "status": "saved" if normalized_action == "save" else "updated",
        "message": (
            "Saved functional mobility preferences locally (kept separate from operational facts)."
        ),
        **saved,
    }
