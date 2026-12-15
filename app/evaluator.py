"""Deterministic Python route accessibility evaluator, ranker, and replanner.

All distance math, continuous walking accumulation across consecutive segments,
post-last-bench stretch checks, disruption checks, opening-hour & schedule
validation, return-journey checks, 3-way classification
(INCOMPATIBLE / UNKNOWN / COMPATIBLE), and transparent ranking happen here in
pure standard-library Python. No model calls or opaque scores are used.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from app.clock import DemoClock, get_demo_clock, parse_iso_datetime
from app.config import OPERATIONAL_STALE_HOURS, STRUCTURAL_STALE_DAYS
from app.models import (
    CandidateRoute,
    CompatibilityStatus,
    Destination,
    Disruption,
    Entrance,
    EvidenceQuality,
    MandatoryConstraints,
    MobilityNeedProfile,
    MobilityPreferences,
    RestSpot,
    RouteSegment,
    SegmentRestStop,
    TransitAccessPoint,
)
from app.storage import OperationalRepository

_WALK_MODES = frozenset({"walk", "indoor_walk"})
_TRANSIT_MODES = frozenset({"subway", "streetcar", "bus"})


def _parse_hhmm(hhmm: str) -> int:
    hour_str, minute_str = hhmm.strip().split(":", 1)
    return int(hour_str) * 60 + int(minute_str)


def is_time_in_window(dt: datetime, start_hhmm: str, end_hhmm: str) -> bool:
    """Return True if local time of ``dt`` falls inside ``[start_hhmm, end_hhmm]``.

    Handles overnight operating windows where ``end_hhmm < start_hhmm``
    (for example ``05:00`` to ``01:30``).
    """
    current_min = dt.hour * 60 + dt.minute
    start_min = _parse_hhmm(start_hhmm)
    end_min = _parse_hhmm(end_hhmm)
    if start_min <= end_min:
        return start_min <= current_min <= end_min
    return current_min >= start_min or current_min <= end_min


def _age_hours(verified_at: str | None, now: datetime) -> float | None:
    if not verified_at:
        return None
    ts = parse_iso_datetime(verified_at)
    return max(0.0, (now - ts).total_seconds() / 3600.0)


def _is_stale(
    verified_at: str | None,
    now: datetime,
    *,
    operational: bool = False,
) -> bool:
    age = _age_hours(verified_at, now)
    if age is None:
        return True
    threshold_hours = (
        float(OPERATIONAL_STALE_HOURS)
        if operational
        else float(STRUCTURAL_STALE_DAYS * 24)
    )
    return age > threshold_hours


def _reverse_route(route: CandidateRoute) -> CandidateRoute:
    """Construct the return-direction route by reversing segment order and offsets."""
    reversed_segments: list[RouteSegment] = []
    total_segs = len(route.segments)
    for idx, seg in enumerate(reversed(route.segments), start=1):
        rev_rests = tuple(
            sorted(
                (
                    SegmentRestStop(
                        rest_id=rs.rest_id,
                        offset_m=max(0, min(seg.distance_m, seg.distance_m - rs.offset_m)),
                    )
                    for rs in seg.rest_stops
                ),
                key=lambda x: x.offset_m,
            )
        )
        reversed_segments.append(
            RouteSegment(
                segment_id=seg.segment_id,
                route_id=f"{route.route_id}__return",
                seq=idx,
                from_label=seg.to_label,
                to_label=seg.from_label,
                from_lat=seg.to_lat,
                from_lon=seg.to_lon,
                to_lat=seg.from_lat,
                to_lon=seg.from_lon,
                mode=seg.mode,
                distance_m=seg.distance_m,
                duration_min=seg.duration_min,
                has_stairs=seg.has_stairs,
                stair_count=seg.stair_count,
                max_slope_percent=seg.max_slope_percent,
                curb_cuts_accessible=seg.curb_cuts_accessible,
                indoor=seg.indoor,
                weather_exposed=seg.weather_exposed,
                elevator_id=seg.elevator_id,
                elevator_schedule_start=seg.elevator_schedule_start,
                elevator_schedule_end=seg.elevator_schedule_end,
                transit_access_point_id=seg.transit_access_point_id,
                accessible_transit=seg.accessible_transit,
                transit_seating_available=seg.transit_seating_available,
                barriers=seg.barriers,
                rest_stops=rev_rests,
                evidence_quality=seg.evidence_quality,
                source=seg.source,
                verified_at=seg.verified_at,
                conflict_note=seg.conflict_note,
                notes=f"Return leg ({idx}/{total_segs}): {seg.notes}".strip(),
            )
        )
    return CandidateRoute(
        route_id=f"{route.route_id}__return",
        origin_id=route.destination_id,
        origin_name=f"Return from {route.destination_id}",
        destination_id=route.origin_id,
        entrance_id=route.entrance_id,
        label=f"Return: {route.label}",
        summary=f"Reverse journey of {route.route_id}.",
        transfers=route.transfers,
        segments=tuple(reversed_segments),
        reverse_supported=route.reverse_supported,
        is_fictional=route.is_fictional,
    )


def _disruptions_for_target(
    disruptions: list[Disruption], target_type: str, target_id: str
) -> list[Disruption]:
    return [
        d
        for d in disruptions
        if d.active and d.target_type == target_type and d.target_id == target_id
    ]


def _outdoor_area_disruptions(disruptions: list[Disruption]) -> list[Disruption]:
    return [
        d
        for d in disruptions
        if d.active and d.target_type == "area" and d.affects_outdoor
    ]


def _evaluate_single_direction(
    *,
    route: CandidateRoute,
    destination: Destination,
    entrance: Entrance,
    rest_spots: dict[str, RestSpot],
    transit_points: dict[str, TransitAccessPoint],
    disruptions: list[Disruption],
    profile: MobilityNeedProfile,
    departure_dt: datetime,
    now_dt: datetime,
    is_return: bool = False,
    alternative_count: int = 0,
) -> dict[str, Any]:
    """Deterministically evaluate a single journey direction (outbound or return)."""
    mandatory: MandatoryConstraints = profile.mandatory
    preferences: MobilityPreferences = profile.preferences

    blocking_reasons: list[str] = []
    unknown_reasons: list[str] = []
    facts_to_verify: list[str] = []
    warnings: list[str] = []
    active_disruptions_hit: list[dict[str, Any]] = []
    seen_disruption_ids: set[str] = set()

    def record_disruption(d: Disruption) -> None:
        if d.disruption_id not in seen_disruption_ids:
            seen_disruption_ids.add(d.disruption_id)
            active_disruptions_hit.append(
                {
                    "disruption_id": d.disruption_id,
                    "type": d.disruption_type,
                    "title": d.title,
                    "severity": d.severity,
                    "target": f"{d.target_type}:{d.target_id}",
                    "notes": d.notes,
                }
            )

    def add_unknown(reason: str, verify_fact: str) -> None:
        if reason not in unknown_reasons:
            unknown_reasons.append(reason)
        if verify_fact not in facts_to_verify:
            facts_to_verify.append(verify_fact)

    outdoor_disruptions = _outdoor_area_disruptions(disruptions)

    # Track walking distance & uninterrupted stretches across ALL consecutive
    # walking segments (segment boundaries NEVER count as a rest!).
    # Track both:
    # - verified_stretch_m: counts ONLY fresh, verified usable benches.
    # - optimistic_stretch_m: also counts unverified/stale benches (used to
    #   distinguish INCOMPATIBLE vs. UNKNOWN when a route depends on an
    #   unverified bench to meet max_continuous_walk_m).
    total_walk_m = 0
    total_transit_m = 0
    total_duration_min = 0.0
    indoor_walk_m = 0
    sheltered_segments = 0

    verified_current_stretch_m = 0
    verified_longest_stretch_m = 0
    optimistic_current_stretch_m = 0
    optimistic_longest_stretch_m = 0

    usable_rests: list[dict[str, Any]] = []
    unavailable_rests: list[dict[str, Any]] = []
    unverified_rests: list[dict[str, Any]] = []
    elevator_dependencies: list[str] = []
    max_slope_seen: float = 0.0
    freshness_ages_hours: list[float] = []
    transit_leg_count = 0

    cursor_dt = departure_dt

    # On a return journey, the traveller starts by exiting the destination's
    # entrance approach walk, which carries directly into the first segment.
    if is_return and entrance.approach_walk_m > 0:
        total_walk_m += entrance.approach_walk_m
        verified_current_stretch_m += entrance.approach_walk_m
        optimistic_current_stretch_m += entrance.approach_walk_m
        verified_longest_stretch_m = max(
            verified_longest_stretch_m, verified_current_stretch_m
        )
        optimistic_longest_stretch_m = max(
            optimistic_longest_stretch_m, optimistic_current_stretch_m
        )
        if entrance.indoor_connected:
            indoor_walk_m += entrance.approach_walk_m

    # --- 1. Inspect every ordered segment (first, middle, last) ---
    for seg in route.segments:
        seg_start_dt = cursor_dt
        seg_end_dt = cursor_dt + timedelta(minutes=seg.duration_min)
        total_duration_min += seg.duration_min

        if seg.indoor or not seg.weather_exposed:
            sheltered_segments += 1

        seg_age = _age_hours(seg.verified_at, now_dt)
        if seg_age is not None:
            freshness_ages_hours.append(seg_age)

        # Segment-specific disruptions
        for disr in _disruptions_for_target(disruptions, "segment", seg.segment_id):
            record_disruption(disr)
            if disr.severity == "blocking" or (
                disr.blocks_wheelchair and mandatory.wheelchair_required
            ) or (disr.blocks_step_free and mandatory.step_free_required):
                blocking_reasons.append(
                    f"Segment '{seg.from_label} -> {seg.to_label}' blocked by active disruption: {disr.title}."
                )
            elif disr.severity == "caution":
                warnings.append(f"{disr.title} ({disr.notes})")
                if mandatory.wheelchair_required or mandatory.min_doorway_width_cm is not None:
                    add_unknown(
                        f"Active sidewalk construction caution on '{seg.from_label} -> {seg.to_label}' leaves clearance unverified.",
                        f"Verify passable sidewalk width around '{disr.title}' on {seg.from_label} -> {seg.to_label}.",
                    )

        # Area-wide outdoor weather disruptions on weather-exposed segments
        if seg.weather_exposed:
            for disr in outdoor_disruptions:
                record_disruption(disr)
                if disr.blocks_wheelchair and mandatory.wheelchair_required:
                    blocking_reasons.append(
                        f"Outdoor segment '{seg.from_label} -> {seg.to_label}' is blocked for wheelchairs by {disr.title}."
                    )
                elif disr.blocks_step_free and (
                    mandatory.step_free_required
                    or mandatory.avoid_severe_weather_barriers
                ):
                    blocking_reasons.append(
                        f"Outdoor segment '{seg.from_label} -> {seg.to_label}' has a severe weather barrier: {disr.title}."
                    )
                else:
                    warnings.append(
                        f"Weather advisory on outdoor segment '{seg.from_label} -> {seg.to_label}': {disr.title}."
                    )

        # Stairs check
        if mandatory.step_free_required or mandatory.wheelchair_required:
            if seg.has_stairs is True:
                steps_txt = (
                    f" ({seg.stair_count} steps)" if seg.stair_count else ""
                )
                blocking_reasons.append(
                    f"Segment '{seg.from_label} -> {seg.to_label}' has stairs{steps_txt}, violating mandatory step-free access."
                )
            elif seg.has_stairs is None:
                add_unknown(
                    f"Step-free status is missing on segment '{seg.from_label} -> {seg.to_label}'.",
                    f"Confirm whether '{seg.from_label} -> {seg.to_label}' is completely step-free.",
                )

        # Curb cuts check on outdoor walking segments
        if seg.mode == "walk" and (
            mandatory.step_free_required or mandatory.wheelchair_required
        ):
            if seg.curb_cuts_accessible is False:
                blocking_reasons.append(
                    f"Segment '{seg.from_label} -> {seg.to_label}' lacks accessible curb cuts."
                )
            elif seg.curb_cuts_accessible is None:
                add_unknown(
                    f"Curb-cut accessibility is unverified on '{seg.from_label} -> {seg.to_label}'.",
                    f"Verify curb cuts and sidewalk condition on '{seg.from_label} -> {seg.to_label}'.",
                )

        # Slope check
        if seg.max_slope_percent is not None:
            max_slope_seen = max(max_slope_seen, seg.max_slope_percent)
        if mandatory.max_slope_percent is not None:
            if seg.max_slope_percent is None:
                add_unknown(
                    f"Slope grade is missing on '{seg.from_label} -> {seg.to_label}'.",
                    f"Verify maximum slope on '{seg.from_label} -> {seg.to_label}' (limit {mandatory.max_slope_percent}%).",
                )
            elif seg.max_slope_percent > mandatory.max_slope_percent:
                blocking_reasons.append(
                    f"Segment '{seg.from_label} -> {seg.to_label}' has {seg.max_slope_percent}% slope, exceeding maximum {mandatory.max_slope_percent}%."
                )

        # Segment evidence staleness / conflict
        if seg.conflict_note or seg.evidence_quality == EvidenceQuality.CONFLICTING.value:
            add_unknown(
                f"Conflicting accessibility evidence on '{seg.from_label} -> {seg.to_label}': {seg.conflict_note or 'conflicting reports'}.",
                f"Verify current conditions on '{seg.from_label} -> {seg.to_label}'.",
            )
        elif _is_stale(seg.verified_at, now_dt, operational=(seg.mode in _TRANSIT_MODES or seg.mode == "elevator")):
            if (
                mandatory.step_free_required
                or mandatory.wheelchair_required
                or mandatory.elevator_required
                or mandatory.max_continuous_walk_m is not None
                or seg.elevator_id is not None
            ):
                add_unknown(
                    f"Accessibility data for segment '{seg.from_label} -> {seg.to_label}' is stale (last verified {seg.verified_at or 'unknown'}).",
                    f"Confirm current status on '{seg.from_label} -> {seg.to_label}'.",
                )

        # Elevator segment checks (outages, conflicting reports, and operating hours)
        if seg.elevator_id:
            if seg.elevator_id not in elevator_dependencies:
                elevator_dependencies.append(seg.elevator_id)
            for disr in _disruptions_for_target(disruptions, "elevator", seg.elevator_id):
                record_disruption(disr)
                if disr.severity == "conflicting" or disr.disruption_type == "conflicting_report":
                    add_unknown(
                        f"Conflicting status reports for required elevator '{seg.elevator_id}': {disr.title}.",
                        f"Verify live operating status of elevator '{seg.elevator_id}' before travelling.",
                    )
                else:
                    blocking_reasons.append(
                        f"Required elevator '{seg.elevator_id}' is out of service: {disr.title}."
                    )
            if seg.elevator_schedule_start and seg.elevator_schedule_end:
                if not is_time_in_window(
                    seg_start_dt, seg.elevator_schedule_start, seg.elevator_schedule_end
                ) or not is_time_in_window(
                    seg_end_dt, seg.elevator_schedule_start, seg.elevator_schedule_end
                ):
                    blocking_reasons.append(
                        f"Elevator '{seg.elevator_id}' operates {seg.elevator_schedule_start}-{seg.elevator_schedule_end} "
                        f"and is closed at {seg_start_dt.strftime('%H:%M')}."
                    )

        # Transit segment checks (disruptions, accessibility, service hours, transit seating)
        if seg.mode in _TRANSIT_MODES:
            transit_leg_count += 1
            total_transit_m += seg.distance_m
            tap = (
                transit_points.get(seg.transit_access_point_id)
                if seg.transit_access_point_id
                else None
            )
            if seg.transit_access_point_id:
                for disr in _disruptions_for_target(
                    disruptions, "transit", seg.transit_access_point_id
                ):
                    record_disruption(disr)
                    if disr.blocks_transit or disr.severity == "blocking":
                        blocking_reasons.append(
                            f"Transit access point '{tap.name if tap else seg.transit_access_point_id}' is unavailable: {disr.title}."
                        )
            if tap is not None:
                if not is_time_in_window(seg_start_dt, tap.service_start, tap.service_end):
                    blocking_reasons.append(
                        f"Transit service at '{tap.name}' operates {tap.service_start}-{tap.service_end} "
                        f"and is unavailable at {seg_start_dt.strftime('%H:%M')}."
                    )
                if tap.elevator_id:
                    if tap.elevator_id not in elevator_dependencies:
                        elevator_dependencies.append(tap.elevator_id)
                    if _is_stale(tap.verified_at, now_dt, operational=True):
                        add_unknown(
                            f"Transit elevator '{tap.elevator_id}' at '{tap.name}' has stale operational status (last verified {tap.verified_at or 'unknown'}).",
                            f"Verify live operating status of transit elevator '{tap.elevator_id}' at '{tap.name}'.",
                        )
                    for disr in _disruptions_for_target(disruptions, "elevator", tap.elevator_id):
                        record_disruption(disr)
                        if disr.severity == "conflicting" or disr.disruption_type == "conflicting_report":
                            add_unknown(
                                f"Conflicting status reports for transit elevator '{tap.elevator_id}' at '{tap.name}': {disr.title}.",
                                f"Verify live operating status of transit elevator '{tap.elevator_id}' at '{tap.name}'.",
                            )
                        else:
                            blocking_reasons.append(
                                f"Transit elevator '{tap.elevator_id}' at '{tap.name}' is out of service: {disr.title}."
                            )
                    if tap.elevator_start and tap.elevator_end and not is_time_in_window(
                        seg_start_dt, tap.elevator_start, tap.elevator_end
                    ):
                        blocking_reasons.append(
                            f"Transit elevator '{tap.elevator_id}' at '{tap.name}' operates "
                            f"{tap.elevator_start}-{tap.elevator_end} and is closed at {seg_start_dt.strftime('%H:%M')}."
                        )
                if mandatory.step_free_required or mandatory.wheelchair_required or mandatory.accessible_transit_required:
                    if tap.step_free is False or tap.wheelchair_boarding is False:
                        blocking_reasons.append(
                            f"Transit stop '{tap.name}' does not provide step-free/wheelchair boarding."
                        )
                    elif tap.step_free is None or tap.wheelchair_boarding is None:
                        add_unknown(
                            f"Boarding accessibility is unverified at transit stop '{tap.name}'.",
                            f"Verify step-free boarding at '{tap.name}'.",
                        )

            if mandatory.accessible_transit_required or mandatory.wheelchair_required or mandatory.step_free_required:
                if seg.accessible_transit is False:
                    blocking_reasons.append(
                        f"Transit segment '{seg.from_label} -> {seg.to_label}' ({seg.mode}) is not accessible."
                    )
                elif seg.accessible_transit is None:
                    add_unknown(
                        f"Transit vehicle accessibility is unverified on '{seg.from_label} -> {seg.to_label}'.",
                        f"Verify low-floor/accessible boarding for {seg.mode} on '{seg.from_label} -> {seg.to_label}'.",
                    )

            # Seated transit resets continuous walking stretch ONLY if priority seating is verified.
            if seg.transit_seating_available is True:
                usable_rests.append(
                    {
                        "rest_id": f"transit_seating_{seg.segment_id}",
                        "name": f"Priority seating aboard {seg.mode} ({seg.from_label} -> {seg.to_label})",
                        "kind": "transit_seating",
                        "indoor": True,
                    }
                )
                verified_current_stretch_m = 0
                optimistic_current_stretch_m = 0

        # Walking segment accumulation (segment boundary does NOT reset stretch!)
        elif seg.mode in _WALK_MODES:
            total_walk_m += seg.distance_m
            if seg.indoor:
                indoor_walk_m += seg.distance_m

            ordered_rests = sorted(seg.rest_stops, key=lambda rs: rs.offset_m)
            prev_verified_offset = 0
            prev_optimistic_offset = 0

            for rs in ordered_rests:
                offset = max(0, min(seg.distance_m, rs.offset_m))
                spot = rest_spots.get(rs.rest_id)

                # Check live disruptions affecting this rest spot.
                bench_disruptions = _disruptions_for_target(
                    disruptions, "rest_spot", rs.rest_id
                )
                blocked_by_weather = False
                if spot is not None and not spot.indoor and not spot.sheltered:
                    for disr in outdoor_disruptions:
                        if disr.blocks_bench:
                            blocked_by_weather = True
                            record_disruption(disr)
                for disr in bench_disruptions:
                    record_disruption(disr)

                is_blocked = bool(bench_disruptions) or blocked_by_weather or (
                    spot is not None and spot.usable is False
                )
                is_unverified = (
                    spot is None
                    or spot.usable is None
                    or _is_stale(spot.verified_at, now_dt, operational=False)
                )

                if is_blocked:
                    reason = (
                        bench_disruptions[0].title
                        if bench_disruptions
                        else (
                            "Blocked by active outdoor snow/weather barrier"
                            if blocked_by_weather
                            else "Bench marked unusable"
                        )
                    )
                    unavailable_rests.append(
                        {
                            "rest_id": rs.rest_id,
                            "name": spot.name if spot else rs.rest_id,
                            "segment_id": seg.segment_id,
                            "offset_m": offset,
                            "reason": reason,
                        }
                    )
                    continue

                if is_unverified:
                    unverified_rests.append(
                        {
                            "rest_id": rs.rest_id,
                            "name": spot.name if spot else rs.rest_id,
                            "segment_id": seg.segment_id,
                            "offset_m": offset,
                            "verified_at": spot.verified_at if spot else None,
                            "reason": "Bench availability is missing or stale",
                        }
                    )
                    # Optimistic tracker resets at unverified bench; verified tracker does NOT.
                    optimistic_current_stretch_m += offset - prev_optimistic_offset
                    optimistic_longest_stretch_m = max(
                        optimistic_longest_stretch_m, optimistic_current_stretch_m
                    )
                    optimistic_current_stretch_m = 0
                    prev_optimistic_offset = offset
                    continue

                # Verified usable bench: resets BOTH verified and optimistic trackers.
                assert spot is not None
                verified_current_stretch_m += offset - prev_verified_offset
                verified_longest_stretch_m = max(
                    verified_longest_stretch_m, verified_current_stretch_m
                )
                verified_current_stretch_m = 0
                prev_verified_offset = offset

                optimistic_current_stretch_m += offset - prev_optimistic_offset
                optimistic_longest_stretch_m = max(
                    optimistic_longest_stretch_m, optimistic_current_stretch_m
                )
                optimistic_current_stretch_m = 0
                prev_optimistic_offset = offset

                usable_rests.append(
                    {
                        "rest_id": spot.rest_id,
                        "name": spot.name,
                        "kind": "bench",
                        "segment_id": seg.segment_id,
                        "offset_m": offset,
                        "indoor": spot.indoor,
                        "sheltered": spot.sheltered,
                    }
                )

            # Distance after the last bench on this segment carries directly
            # into the next segment (NO reset at segment boundary!).
            verified_current_stretch_m += seg.distance_m - prev_verified_offset
            verified_longest_stretch_m = max(
                verified_longest_stretch_m, verified_current_stretch_m
            )
            optimistic_current_stretch_m += seg.distance_m - prev_optimistic_offset
            optimistic_longest_stretch_m = max(
                optimistic_longest_stretch_m, optimistic_current_stretch_m
            )

        # Elevator segment carries current_stretch_m across unchanged (no bench in elevator).
        cursor_dt = seg_end_dt

    # --- 2. Outbound destination entrance approach (included in post-last-bench stretch!) ---
    if not is_return and entrance.approach_walk_m > 0:
        total_walk_m += entrance.approach_walk_m
        verified_current_stretch_m += entrance.approach_walk_m
        optimistic_current_stretch_m += entrance.approach_walk_m
        verified_longest_stretch_m = max(
            verified_longest_stretch_m, verified_current_stretch_m
        )
        optimistic_longest_stretch_m = max(
            optimistic_longest_stretch_m, optimistic_current_stretch_m
        )
        if entrance.indoor_connected:
            indoor_walk_m += entrance.approach_walk_m
        approach_min = round(entrance.approach_walk_m / 50.0, 1)
        total_duration_min += approach_min
        cursor_dt = cursor_dt + timedelta(minutes=approach_min)

    final_stretch_after_last_bench_m = verified_current_stretch_m
    estimated_arrival_dt = cursor_dt

    # --- 3. Destination & entrance accessibility + disruptions + hours ---
    ent_age = _age_hours(entrance.verified_at, now_dt)
    if ent_age is not None:
        freshness_ages_hours.append(ent_age)
    dest_age = _age_hours(destination.verified_at, now_dt)
    if dest_age is not None:
        freshness_ages_hours.append(dest_age)

    for disr in _disruptions_for_target(disruptions, "entrance", entrance.entrance_id):
        record_disruption(disr)
        if disr.severity == "blocking" or disr.disruption_type == "closed_entrance":
            blocking_reasons.append(
                f"Destination entrance '{entrance.label}' is closed/blocked: {disr.title}."
            )

    if mandatory.step_free_required or mandatory.wheelchair_required:
        if entrance.step_free is False:
            steps_txt = f" ({entrance.step_count} steps)" if entrance.step_count else ""
            blocking_reasons.append(
                f"Entrance '{entrance.label}' is not step-free{steps_txt}."
            )
        elif entrance.step_free is None:
            add_unknown(
                f"Step-free entrance status for '{entrance.label}' is unverified.",
                f"Confirm whether '{entrance.label}' at {destination.name} is step-free.",
            )

    if mandatory.wheelchair_required:
        if entrance.wheelchair_accessible is False or destination.wheelchair_accessible is False:
            blocking_reasons.append(
                f"{destination.name} via '{entrance.label}' is not wheelchair accessible."
            )
        elif entrance.wheelchair_accessible is None or destination.wheelchair_accessible is None:
            add_unknown(
                f"Wheelchair accessibility at {destination.name} ('{entrance.label}') is unverified.",
                f"Verify wheelchair access and interior manoeuvring at {destination.name}.",
            )

    min_width = mandatory.min_doorway_width_cm
    if min_width is None and mandatory.wheelchair_required:
        min_width = 85  # Standard accessible doorway width threshold when wheelchair required
    if min_width is not None:
        if entrance.doorway_width_cm is None:
            add_unknown(
                f"Doorway width for '{entrance.label}' is missing.",
                f"Verify doorway clear width (>= {min_width}cm) at '{entrance.label}' of {destination.name}.",
            )
        elif entrance.doorway_width_cm < min_width:
            blocking_reasons.append(
                f"Entrance '{entrance.label}' doorway width is {entrance.doorway_width_cm}cm, narrower than required {min_width}cm."
            )

    if entrance.ramp_slope_percent is not None:
        max_slope_seen = max(max_slope_seen, entrance.ramp_slope_percent)
    if mandatory.max_slope_percent is not None:
        if entrance.ramp_slope_percent is not None:
            if entrance.ramp_slope_percent > mandatory.max_slope_percent:
                blocking_reasons.append(
                    f"Entrance '{entrance.label}' ramp slope is {entrance.ramp_slope_percent}%, exceeding maximum {mandatory.max_slope_percent}%."
                )
        elif entrance.step_free is True:
            add_unknown(
                f"Ramp/entry slope for '{entrance.label}' is missing.",
                f"Verify entry slope <= {mandatory.max_slope_percent}% at '{entrance.label}' of {destination.name}.",
            )

    if mandatory.elevator_required:
        if destination.has_elevator is False:
            blocking_reasons.append(
                f"{destination.name} does not have an elevator (required)."
            )
        elif destination.has_elevator is None:
            add_unknown(
                f"Building elevator availability at {destination.name} is unverified.",
                f"Confirm whether {destination.name} has an operating elevator.",
            )
        elif destination.elevator_id:
            if destination.elevator_id not in elevator_dependencies:
                elevator_dependencies.append(destination.elevator_id)
            for disr in _disruptions_for_target(
                disruptions, "elevator", destination.elevator_id
            ):
                record_disruption(disr)
                if disr.severity == "conflicting" or disr.disruption_type == "conflicting_report":
                    add_unknown(
                        f"Conflicting status reports for building elevator '{destination.elevator_id}' at {destination.name}: {disr.title}.",
                        f"Verify live operating status of building elevator '{destination.elevator_id}' at {destination.name}.",
                    )
                else:
                    blocking_reasons.append(
                        f"Building elevator '{destination.elevator_id}' at {destination.name} is out of service: {disr.title}."
                    )

    if mandatory.accessible_washroom_required:
        if destination.accessible_washroom is False:
            blocking_reasons.append(
                f"{destination.name} does not have an accessible washroom."
            )
        elif destination.accessible_washroom is None:
            add_unknown(
                f"Accessible washroom availability at {destination.name} is unverified.",
                f"Confirm whether {destination.name} has a usable accessible washroom.",
            )

    # Entrance & destination conflict/staleness checks
    if entrance.conflict_note or entrance.evidence_quality == EvidenceQuality.CONFLICTING.value:
        add_unknown(
            f"Conflicting accessibility evidence for '{entrance.label}': {entrance.conflict_note or destination.conflict_note}.",
            f"Confirm current entrance status for '{entrance.label}' at {destination.name}.",
        )
    if destination.conflict_note or destination.evidence_quality == EvidenceQuality.CONFLICTING.value:
        add_unknown(
            f"Conflicting accessibility evidence for {destination.name}: {destination.conflict_note}.",
            f"Verify accessibility details directly with {destination.name}.",
        )
    if _is_stale(entrance.verified_at, now_dt, operational=False) or _is_stale(
        destination.verified_at, now_dt, operational=False
    ):
        if (
            mandatory.step_free_required
            or mandatory.wheelchair_required
            or mandatory.accessible_washroom_required
            or mandatory.elevator_required
        ):
            add_unknown(
                f"Accessibility verification for {destination.name} is stale (last verified {entrance.verified_at or destination.verified_at or 'unknown'}).",
                f"Re-verify current entrance and accessibility features at {destination.name} before travelling.",
            )

    # Opening hours & arrival deadline checks
    if not is_return:
        if not is_time_in_window(
            estimated_arrival_dt, destination.open_time, destination.close_time
        ):
            blocking_reasons.append(
                f"{destination.name} is closed at estimated arrival {estimated_arrival_dt.strftime('%H:%M')} "
                f"(hours: {destination.open_time}-{destination.close_time})."
            )
        if mandatory.arrival_deadline_iso:
            deadline_dt = parse_iso_datetime(mandatory.arrival_deadline_iso)
            if estimated_arrival_dt > deadline_dt:
                blocking_reasons.append(
                    f"Estimated arrival {estimated_arrival_dt.strftime('%H:%M')} misses arrival deadline "
                    f"{deadline_dt.strftime('%H:%M')}."
                )
    else:
        if not is_time_in_window(
            departure_dt, destination.open_time, destination.close_time
        ):
            warnings.append(
                f"Return departure {departure_dt.strftime('%H:%M')} is outside {destination.name} "
                f"operating hours ({destination.open_time}-{destination.close_time})."
            )
        if mandatory.return_deadline_iso:
            ret_deadline_dt = parse_iso_datetime(mandatory.return_deadline_iso)
            if estimated_arrival_dt > ret_deadline_dt:
                blocking_reasons.append(
                    f"Estimated return arrival {estimated_arrival_dt.strftime('%H:%M')} misses return deadline "
                    f"{ret_deadline_dt.strftime('%H:%M')}."
                )

    # --- 4. Total & continuous walking distance enforcement ---
    if mandatory.max_total_walk_m is not None and total_walk_m > mandatory.max_total_walk_m:
        blocking_reasons.append(
            f"Total walking distance {total_walk_m}m exceeds mandatory limit of {mandatory.max_total_walk_m}m."
        )

    if mandatory.max_continuous_walk_m is not None:
        limit = mandatory.max_continuous_walk_m
        if optimistic_longest_stretch_m > limit:
            blocking_reasons.append(
                f"Longest uninterrupted walking stretch is {verified_longest_stretch_m}m "
                f"(even with unverified benches: {optimistic_longest_stretch_m}m), "
                f"exceeding mandatory limit of {limit}m."
            )
        elif verified_longest_stretch_m > limit:
            bench_names = ", ".join(r["name"] for r in unverified_rests) or "route benches"
            add_unknown(
                f"Verified longest uninterrupted walking stretch is {verified_longest_stretch_m}m (> {limit}m), "
                f"but drops to {optimistic_longest_stretch_m}m if unverified seating ({bench_names}) is usable.",
                f"Verify whether seating at {bench_names} is present and usable to keep continuous walking <= {limit}m.",
            )

    # --- 5. Deterministic 3-way classification ---
    if blocking_reasons:
        status = CompatibilityStatus.INCOMPATIBLE
    elif unknown_reasons:
        status = CompatibilityStatus.UNKNOWN
    else:
        status = CompatibilityStatus.COMPATIBLE

    indoor_ratio = round(indoor_walk_m / total_walk_m, 3) if total_walk_m > 0 else 1.0
    max_data_age_hours = round(max(freshness_ages_hours), 1) if freshness_ages_hours else None

    # Transparent deterministic ranking factors (computed for COMPATIBLE routes,
    # never used to promote UNKNOWN or INCOMPATIBLE routes).
    ranking_factors = {
        "indoor_walk_ratio": indoor_ratio,
        "sheltered_segment_ratio": (
            round(sheltered_segments / len(route.segments), 3) if route.segments else 1.0
        ),
        "total_walk_m": total_walk_m,
        "longest_uninterrupted_walk_m": verified_longest_stretch_m,
        "final_stretch_after_last_bench_m": final_stretch_after_last_bench_m,
        "total_duration_min": round(total_duration_min, 1),
        "transfers": route.transfers,
        "transit_legs": transit_leg_count,
        "usable_rest_count": len(usable_rests),
        "max_data_age_hours": max_data_age_hours,
        "critical_elevator_dependencies": len(elevator_dependencies),
        "alternative_routes_or_entrances": alternative_count,
        "automatic_door": entrance.automatic_door is True,
    }

    ranking_notes: list[str] = []
    if preferences.prefer_indoor:
        ranking_notes.append(f"Indoor walking coverage: {int(indoor_ratio * 100)}% (indoor preferred)")
    ranking_notes.append(
        f"Walking: {total_walk_m}m total, {verified_longest_stretch_m}m longest uninterrupted stretch "
        f"({final_stretch_after_last_bench_m}m after last bench)"
    )
    ranking_notes.append(
        f"Duration: {round(total_duration_min, 1)} min, {route.transfers} transfer(s), {len(usable_rests)} usable rest option(s)"
    )
    if elevator_dependencies:
        ranking_notes.append(
            f"Critical elevator dependencies: {', '.join(elevator_dependencies)}"
        )
    else:
        ranking_notes.append("No elevator dependencies (resilient to elevator outages)")
    if alternative_count > 0:
        ranking_notes.append(
            f"{alternative_count} alternative route/entrance option(s) available for this destination"
        )

    return {
        "direction": "return" if is_return else "outbound",
        "route_id": route.route_id,
        "route_label": route.label,
        "destination_id": destination.destination_id,
        "destination_name": destination.name,
        "destination_category": destination.category,
        "entrance_id": entrance.entrance_id,
        "entrance_label": entrance.label,
        "status": status.value,
        "departure_time": departure_dt.isoformat(),
        "estimated_arrival_time": estimated_arrival_dt.isoformat(),
        "destination_hours": f"{destination.open_time}-{destination.close_time}",
        "metrics": {
            "total_walk_m": total_walk_m,
            "total_transit_m": total_transit_m,
            "longest_uninterrupted_walk_m": verified_longest_stretch_m,
            "optimistic_longest_walk_m": optimistic_longest_stretch_m,
            "final_stretch_after_last_bench_m": final_stretch_after_last_bench_m,
            "total_duration_min": round(total_duration_min, 1),
            "transfers": route.transfers,
            "transit_legs": transit_leg_count,
            "max_slope_percent": max_slope_seen,
            "indoor_walk_ratio": indoor_ratio,
            "elevator_dependencies": elevator_dependencies,
        },
        "usable_rests": usable_rests,
        "unavailable_rests": unavailable_rests,
        "unverified_rests": unverified_rests,
        "active_disruptions": active_disruptions_hit,
        "blocking_reasons": blocking_reasons,
        "unknown_reasons": unknown_reasons,
        "facts_to_verify": facts_to_verify,
        "warnings": warnings,
        "ranking_factors": ranking_factors,
        "ranking_explanation": ranking_notes,
        "safety_note": (
            "Classification is based on fictional local fixtures and does not guarantee real-world safety; "
            "verify live conditions before travelling."
        ),
    }


def evaluate_journey(
    *,
    repo: OperationalRepository,
    route_id: str,
    profile: MobilityNeedProfile,
    departure_iso: str | None = None,
    evaluate_return: bool = False,
    return_departure_iso: str | None = None,
    clock: DemoClock | None = None,
) -> dict[str, Any]:
    """Evaluate an outbound route (and optionally its separate return journey)."""
    active_clock = clock or get_demo_clock()
    now_dt = active_clock.now()
    departure_dt = parse_iso_datetime(departure_iso) if departure_iso else now_dt

    route = repo.get_route(route_id)
    if route is None:
        return {
            "status": "error",
            "message": f"Unknown route_id '{route_id}'. Call get_candidate_routes() to inspect valid routes.",
        }

    destination = repo.get_destination(route.destination_id)
    entrance = repo.get_entrance(route.entrance_id)
    if destination is None or entrance is None:
        return {
            "status": "error",
            "message": f"Route '{route_id}' references missing destination or entrance metadata.",
        }

    # Always refresh operational conditions (disruptions, rest spots, transit stops) from SQLite.
    disruptions = repo.list_disruptions(active_only=True)
    rest_spots = repo.list_rest_spots()
    transit_points = {
        t.access_point_id: t for t in repo.list_transit_access_points()
    }
    all_dest_routes = repo.list_routes(destination_id=destination.destination_id)
    alternative_count = max(0, len(all_dest_routes) - 1)

    outbound = _evaluate_single_direction(
        route=route,
        destination=destination,
        entrance=entrance,
        rest_spots=rest_spots,
        transit_points=transit_points,
        disruptions=disruptions,
        profile=profile,
        departure_dt=departure_dt,
        now_dt=now_dt,
        is_return=False,
        alternative_count=alternative_count,
    )

    result: dict[str, Any] = {
        "is_fictional": True,
        "evaluated_at": now_dt.isoformat(),
        "route_id": route.route_id,
        "destination_id": destination.destination_id,
        "destination_name": destination.name,
        "entrance_id": entrance.entrance_id,
        "entrance_label": entrance.label,
        "status": outbound["status"],
        "outbound": outbound,
        "return_journey": None,
        "constraints_applied": profile.to_dict(),
    }

    if evaluate_return:
        if not route.reverse_supported:
            ret_eval = {
                "direction": "return",
                "status": CompatibilityStatus.UNKNOWN.value,
                "blocking_reasons": [],
                "unknown_reasons": ["Reverse route geometry is not verified for return travel."],
                "facts_to_verify": [f"Verify a step-free return path from {destination.name}."],
            }
        else:
            outbound_arrival = parse_iso_datetime(outbound["estimated_arrival_time"])
            ret_dep = (
                parse_iso_datetime(return_departure_iso)
                if return_departure_iso
                else outbound_arrival + timedelta(minutes=30)
            )
            reversed_route = _reverse_route(route)
            ret_eval = _evaluate_single_direction(
                route=reversed_route,
                destination=destination,
                entrance=entrance,
                rest_spots=rest_spots,
                transit_points=transit_points,
                disruptions=disruptions,
                profile=profile,
                departure_dt=ret_dep,
                now_dt=now_dt,
                is_return=True,
                alternative_count=alternative_count,
            )

        result["return_journey"] = ret_eval
        # Overall round-trip status never hides a return-leg incompatibility or unknown.
        statuses = {outbound["status"], ret_eval["status"]}
        if CompatibilityStatus.INCOMPATIBLE.value in statuses:
            result["status"] = CompatibilityStatus.INCOMPATIBLE.value
        elif CompatibilityStatus.UNKNOWN.value in statuses:
            result["status"] = CompatibilityStatus.UNKNOWN.value
        else:
            result["status"] = CompatibilityStatus.COMPATIBLE.value

    return result


def rank_evaluated_routes(
    evaluations: list[dict[str, Any]],
    preferences: MobilityPreferences,
) -> dict[str, Any]:
    """Partition evaluations into COMPATIBLE (transparently ranked), UNKNOWN, and INCOMPATIBLE.

    NEVER mixes UNKNOWN or INCOMPATIBLE routes into the compatible recommendations.
    """
    compatible = [e for e in evaluations if e.get("status") == CompatibilityStatus.COMPATIBLE.value]
    unknown = [e for e in evaluations if e.get("status") == CompatibilityStatus.UNKNOWN.value]
    incompatible = [e for e in evaluations if e.get("status") == CompatibilityStatus.INCOMPATIBLE.value]

    def _rank_key(ev: dict[str, Any]) -> tuple[Any, ...]:
        f = ev["outbound"]["ranking_factors"]
        # Explicit transparent lexicographic preference + resilience + comfort key
        # (lower tuple values rank higher — zero opaque ML scores).
        indoor_tier = (
            -round(f["indoor_walk_ratio"], 2)
            if preferences.prefer_indoor
            else 0.0
        )
        shelter_tier = (
            -round(f["sheltered_segment_ratio"], 2)
            if (preferences.prefer_indoor or preferences.prefer_weather_shelter)
            else 0.0
        )
        elev_penalty = (
            f["critical_elevator_dependencies"]
            if preferences.prefer_avoid_single_elevator_dependency
            else 0
        )
        transfer_tier = f["transfers"] if preferences.prefer_fewer_transfers else 0
        # Prefer direct routes over transit boarding wait when duration/walk are comparable,
        # and prefer shorter duration, shorter longest stretch, shorter walk, more benches,
        # fresher data, fewer elevator dependencies, and more backup alternatives.
        return (
            indoor_tier,
            shelter_tier,
            elev_penalty,
            transfer_tier,
            f["transit_legs"],
            round(f["total_duration_min"], 1),
            f["longest_uninterrupted_walk_m"],
            f["total_walk_m"],
            -f["usable_rest_count"] if preferences.prefer_extra_seating else 0,
            f["max_data_age_hours"] if f["max_data_age_hours"] is not None else 99999.0,
            f["critical_elevator_dependencies"],
            -f["alternative_routes_or_entrances"],
            ev["route_id"],
        )

    compatible.sort(key=_rank_key)
    unknown.sort(key=lambda e: (e["outbound"]["metrics"]["total_walk_m"], e["route_id"]))
    incompatible.sort(key=lambda e: (e["outbound"]["metrics"]["total_walk_m"], e["route_id"]))

    for idx, ev in enumerate(compatible, start=1):
        ev["rank"] = idx

    fallback_suggestions: list[str] = []
    if not compatible:
        fallback_suggestions = [
            "No route currently qualifies as COMPATIBLE under all mandatory constraints.",
            "Investigate pharmacy/grocery delivery or remote telehealth options instead of travelling.",
            "Consider an alternative destination category or wider search radius.",
            "Check accessible paratransit or door-to-door accessible taxi/ride services.",
            "Consider a later departure after simulated disruptions clear or weather/curb clearing improves.",
        ]
        if unknown:
            fallback_suggestions.append(
                f"There are {len(unknown)} UNKNOWN option(s) whose missing/stale details could be verified directly before deciding."
            )

    return {
        "compatible": compatible,
        "unknown": unknown,
        "incompatible": incompatible,
        "summary": {
            "compatible_count": len(compatible),
            "unknown_count": len(unknown),
            "incompatible_count": len(incompatible),
            "top_recommendation_route_id": (
                compatible[0]["route_id"] if compatible else None
            ),
            "top_recommendation_destination": (
                compatible[0]["destination_name"] if compatible else None
            ),
        },
        "fallback_options_to_investigate": fallback_suggestions,
    }


def compare_replan(
    previous_ranked: dict[str, Any],
    updated_ranked: dict[str, Any],
) -> dict[str, Any]:
    """Explain deterministically why a recommendation changed after replanning."""
    prev_top_id = previous_ranked["summary"]["top_recommendation_route_id"]
    new_top_id = updated_ranked["summary"]["top_recommendation_route_id"]

    # Locate the previous top route in the updated assessment to explain what happened to it.
    all_updated = (
        updated_ranked["compatible"]
        + updated_ranked["unknown"]
        + updated_ranked["incompatible"]
    )
    prev_in_updated = next((e for e in all_updated if e["route_id"] == prev_top_id), None)

    changed = prev_top_id != new_top_id
    reasons: list[str] = []
    if prev_top_id is None and new_top_id is not None:
        reasons.append(f"A compatible route is now available: {new_top_id}.")
    elif prev_top_id is not None and prev_in_updated is not None:
        new_status = prev_in_updated["status"]
        if new_status == CompatibilityStatus.INCOMPATIBLE.value:
            reasons.append(
                f"Previous recommendation '{prev_top_id}' is now INCOMPATIBLE: "
                + "; ".join(prev_in_updated["outbound"]["blocking_reasons"])
            )
            if prev_in_updated.get("return_journey") and prev_in_updated["return_journey"].get("blocking_reasons"):
                reasons.append(
                    "Return journey blocked: "
                    + "; ".join(prev_in_updated["return_journey"]["blocking_reasons"])
                )
        elif new_status == CompatibilityStatus.UNKNOWN.value:
            reasons.append(
                f"Previous recommendation '{prev_top_id}' is now UNKNOWN: "
                + "; ".join(prev_in_updated["outbound"]["unknown_reasons"])
            )
        elif changed:
            reasons.append(
                f"Previous recommendation '{prev_top_id}' remains COMPATIBLE, "
                f"but '{new_top_id}' now ranks higher under the updated preferences/conditions."
            )
        else:
            reasons.append(
                f"Recommendation '{prev_top_id}' remains the top COMPATIBLE option."
            )

    if new_top_id is None:
        reasons.append(
            "No route currently qualifies as COMPATIBLE; see fallback_options_to_investigate."
        )

    return {
        "recommendation_changed": changed,
        "previous_top_route_id": prev_top_id,
        "new_top_route_id": new_top_id,
        "new_top_destination": updated_ranked["summary"]["top_recommendation_destination"],
        "change_reasons": reasons,
        "fallback_options_to_investigate": updated_ranked["fallback_options_to_investigate"],
    }
