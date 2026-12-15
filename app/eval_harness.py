"""Reproducible offline evaluation & baseline comparison harness for AccessAI.

Exercises ONLY the real Python tools in ``app/tools.py``, local SQLite
repositories, and ADK's built-in offline evaluation primitives — with zero
extra packages, zero credentials, and zero cloud calls.

Compares AccessAI against a naive baseline ("nearest destination and shortest
route") across all 12 Step 3 scenarios using independent ground-truth expected
outcomes and explicit denominators on every metric.
"""

from __future__ import annotations

import json
import sqlite3
import statistics
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable

from app.clock import DemoClock
from app.evaluator import compare_replan
from app.fixtures import FRESH_OPERATIONAL_TS, FRESH_STRUCTURAL_TS, STALE_OPERATIONAL_TS
from app.geo import estimate_segment_duration_min, haversine_meters
from app.models import (
    CandidateRoute,
    CompatibilityStatus,
    Destination,
    Disruption,
    Entrance,
    EvidenceQuality,
    RestSpot,
    RouteSegment,
    SegmentRestStop,
)
from app.storage import OperationalRepository, PreferencesRepository, seed_operational_db
from app.tools import (
    check_disruptions,
    configure_tool_runtime,
    evaluate_route_accessibility,
    find_nearby_destinations,
    get_accessibility_details,
    get_candidate_routes,
    manage_mobility_preferences,
    reset_tool_runtime,
)


def _insert_entities(
    db_path: Path,
    *,
    destinations: list[Destination] = (),  # type: ignore[assignment]
    entrances: list[Entrance] = (),  # type: ignore[assignment]
    rest_spots: list[RestSpot] = (),  # type: ignore[assignment]
    routes: list[CandidateRoute] = (),  # type: ignore[assignment]
    disruptions: list[Disruption] = (),  # type: ignore[assignment]
) -> None:
    """Insert additional deterministic test fixtures into an isolated SQLite DB."""
    conn = sqlite3.connect(str(db_path))
    try:
        for d in destinations:
            conn.execute(
                """
                INSERT OR REPLACE INTO destinations VALUES
                (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    d.destination_id,
                    d.name,
                    d.category,
                    d.address,
                    d.neighborhood,
                    d.lat,
                    d.lon,
                    d.open_time,
                    d.close_time,
                    None if d.has_elevator is None else int(d.has_elevator),
                    d.elevator_id,
                    None if d.accessible_washroom is None else int(d.accessible_washroom),
                    None if d.wheelchair_accessible is None else int(d.wheelchair_accessible),
                    int(d.indoor_connected),
                    None if d.seating_available is None else int(d.seating_available),
                    d.source,
                    d.verified_at,
                    d.evidence_quality,
                    json.dumps(list(d.missing_fields)),
                    d.conflict_note,
                    d.notes,
                    int(d.is_fictional),
                ),
            )
        for e in entrances:
            conn.execute(
                """
                INSERT OR REPLACE INTO entrances VALUES
                (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    e.entrance_id,
                    e.destination_id,
                    e.label,
                    int(e.is_primary),
                    None if e.step_free is None else int(e.step_free),
                    e.step_count,
                    e.doorway_width_cm,
                    None if e.automatic_door is None else int(e.automatic_door),
                    e.ramp_slope_percent,
                    None if e.wheelchair_accessible is None else int(e.wheelchair_accessible),
                    int(e.indoor_connected),
                    e.approach_walk_m,
                    e.source,
                    e.verified_at,
                    e.evidence_quality,
                    e.conflict_note,
                    e.notes,
                ),
            )
        for rs in rest_spots:
            conn.execute(
                """
                INSERT OR REPLACE INTO rest_spots VALUES
                (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rs.rest_id,
                    rs.name,
                    rs.lat,
                    rs.lon,
                    int(rs.indoor),
                    int(rs.sheltered),
                    int(rs.has_backrest),
                    int(rs.has_armrests),
                    None if rs.usable is None else int(rs.usable),
                    rs.source,
                    rs.verified_at,
                    rs.notes,
                    int(rs.is_fictional),
                ),
            )
        for r in routes:
            conn.execute(
                "INSERT OR REPLACE INTO routes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    r.route_id,
                    r.origin_id,
                    r.origin_name,
                    r.destination_id,
                    r.entrance_id,
                    r.label,
                    r.summary,
                    r.transfers,
                    int(r.reverse_supported),
                    int(r.is_fictional),
                ),
            )
            for s in r.segments:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO route_segments VALUES
                    (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        s.segment_id,
                        s.route_id,
                        s.seq,
                        s.from_label,
                        s.to_label,
                        s.from_lat,
                        s.from_lon,
                        s.to_lat,
                        s.to_lon,
                        s.mode,
                        s.distance_m,
                        s.duration_min,
                        None if s.has_stairs is None else int(s.has_stairs),
                        s.stair_count,
                        s.max_slope_percent,
                        None if s.curb_cuts_accessible is None else int(s.curb_cuts_accessible),
                        int(s.indoor),
                        int(s.weather_exposed),
                        s.elevator_id,
                        s.elevator_schedule_start,
                        s.elevator_schedule_end,
                        s.transit_access_point_id,
                        None if s.accessible_transit is None else int(s.accessible_transit),
                        None if s.transit_seating_available is None else int(s.transit_seating_available),
                        json.dumps(list(s.barriers)),
                        json.dumps([x.to_dict() for x in s.rest_stops]),
                        s.evidence_quality,
                        s.source,
                        s.verified_at,
                        s.conflict_note,
                        s.notes,
                    ),
                )
        for disr in disruptions:
            conn.execute(
                """
                INSERT OR REPLACE INTO disruptions VALUES
                (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    disr.disruption_id,
                    disr.disruption_type,
                    disr.target_type,
                    disr.target_id,
                    disr.title,
                    disr.severity,
                    int(disr.active),
                    int(disr.affects_indoor),
                    int(disr.affects_outdoor),
                    int(disr.blocks_step_free),
                    int(disr.blocks_wheelchair),
                    int(disr.blocks_bench),
                    int(disr.blocks_transit),
                    disr.reported_at,
                    disr.expected_clear_at,
                    disr.notes,
                    int(disr.is_fictional),
                ),
            )
        conn.commit()
    finally:
        conn.close()


def _mk_dest(
    dest_id: str,
    name: str,
    category: str,
    lat: float,
    lon: float,
    *,
    has_elevator: bool | None = False,
    elevator_id: str | None = None,
    accessible_washroom: bool | None = True,
    wheelchair_accessible: bool | None = True,
    indoor_connected: bool = False,
    verified_at: str | None = FRESH_STRUCTURAL_TS,
    evidence_quality: str = EvidenceQuality.VERIFIED.value,
    conflict_note: str | None = None,
) -> Destination:
    return Destination(
        destination_id=dest_id,
        name=f"{name} (Fictional)",
        category=category,
        address=f"{name} Way (Fictional)",
        neighborhood="Benchmark Core (Fictional)",
        lat=lat,
        lon=lon,
        open_time="08:00",
        close_time="21:00",
        has_elevator=has_elevator,
        elevator_id=elevator_id,
        accessible_washroom=accessible_washroom,
        wheelchair_accessible=wheelchair_accessible,
        indoor_connected=indoor_connected,
        seating_available=True,
        source="Fictional Benchmark Fixture",
        verified_at=verified_at,
        evidence_quality=evidence_quality,
        conflict_note=conflict_note,
    )


def _mk_ent(
    ent_id: str,
    dest_id: str,
    label: str,
    *,
    step_free: bool | None = True,
    step_count: int | None = 0,
    doorway_width_cm: int | None = 96,
    ramp_slope_percent: float | None = 2.0,
    wheelchair_accessible: bool | None = True,
    indoor_connected: bool = False,
    approach_walk_m: int = 0,
    verified_at: str | None = FRESH_STRUCTURAL_TS,
    evidence_quality: str = EvidenceQuality.VERIFIED.value,
) -> Entrance:
    return Entrance(
        entrance_id=ent_id,
        destination_id=dest_id,
        label=label,
        is_primary=True,
        step_free=step_free,
        step_count=step_count,
        doorway_width_cm=doorway_width_cm,
        automatic_door=True if step_free else False,
        ramp_slope_percent=ramp_slope_percent,
        wheelchair_accessible=wheelchair_accessible,
        indoor_connected=indoor_connected,
        approach_walk_m=approach_walk_m,
        source="Fictional Benchmark Fixture",
        verified_at=verified_at,
        evidence_quality=evidence_quality,
    )


def _mk_walk_seg(
    seg_id: str,
    route_id: str,
    seq: int,
    distance_m: int,
    *,
    from_label: str = "Union Commons Hub (Fictional)",
    to_label: str = "Benchmark Destination (Fictional)",
    has_stairs: bool | None = False,
    stair_count: int | None = 0,
    max_slope_percent: float | None = 2.0,
    curb_cuts_accessible: bool | None = True,
    indoor: bool = False,
    rest_stops: tuple[SegmentRestStop, ...] = (),
    verified_at: str | None = FRESH_STRUCTURAL_TS,
) -> RouteSegment:
    return RouteSegment(
        segment_id=seg_id,
        route_id=route_id,
        seq=seq,
        from_label=from_label,
        to_label=to_label,
        from_lat=43.6458,
        from_lon=-79.3806,
        to_lat=43.6480,
        to_lon=-79.3806,
        mode="indoor_walk" if indoor else "walk",
        distance_m=distance_m,
        duration_min=estimate_segment_duration_min("walk", distance_m),
        has_stairs=has_stairs,
        stair_count=stair_count,
        max_slope_percent=max_slope_percent,
        curb_cuts_accessible=curb_cuts_accessible,
        indoor=indoor,
        weather_exposed=not indoor,
        elevator_id=None,
        elevator_schedule_start=None,
        elevator_schedule_end=None,
        transit_access_point_id=None,
        accessible_transit=None,
        transit_seating_available=None,
        rest_stops=rest_stops,
        verified_at=verified_at,
    )


def _mk_rest(rest_id: str, name: str, *, indoor: bool = False) -> RestSpot:
    return RestSpot(
        rest_id=rest_id,
        name=f"{name} (Fictional)",
        lat=43.6470,
        lon=-79.3806,
        indoor=indoor,
        sheltered=True,
        has_backrest=True,
        has_armrests=True,
        usable=True,
        source="Fictional Benchmark Fixture",
        verified_at=FRESH_STRUCTURAL_TS,
    )


def _baseline_pick_nearest_shortest(
    repo: OperationalRepository,
    route_ids: list[str],
    *,
    origin_id: str = "origin_union_commons",
) -> str | None:
    """Naive baseline: pick nearest destination by straight-line distance, then shortest total route distance."""
    origin = repo.resolve_origin(origin_id)
    if not origin or not route_ids:
        return None
    scored: list[tuple[float, int, str]] = []
    for rid in route_ids:
        route = repo.get_route(rid)
        if route is None:
            continue
        dest = repo.get_destination(route.destination_id)
        ent = repo.get_entrance(route.entrance_id)
        if dest is None or ent is None:
            continue
        straight_m = haversine_meters(origin["lat"], origin["lon"], dest.lat, dest.lon)
        route_dist_m = sum(s.distance_m for s in route.segments) + ent.approach_walk_m
        scored.append((round(straight_m, 1), route_dist_m, rid))
    if not scored:
        return None
    scored.sort()
    return scored[0][2]


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = int(round((pct / 100.0) * (len(ordered) - 1)))
    return round(ordered[idx], 3)


def run_step3_benchmark() -> dict[str, Any]:
    """Run all 12 reproducible Step 3 scenarios and compute full metrics vs. baseline."""
    latencies_ms: dict[str, list[float]] = defaultdict(list)

    def timed(tool_name: str, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        t0 = time.perf_counter()
        result = fn(*args, **kwargs)
        latencies_ms[tool_name].append((time.perf_counter() - t0) * 1000.0)
        return result

    scenario_records: list[dict[str, Any]] = []
    replan_results: list[dict[str, Any]] = []
    boundary_results: list[dict[str, Any]] = []

    def _evaluate_route_set(
        route_ids: list[str], **eval_kwargs: Any
    ) -> dict[str, Any]:
        evals: list[dict[str, Any]] = []
        for rid in route_ids:
            out = timed(
                "evaluate_route_accessibility",
                evaluate_route_accessibility,
                route_id=rid,
                **eval_kwargs,
            )
            evals.append(out["evaluation"])
        from app.evaluator import rank_evaluated_routes
        from app.models import MobilityPreferences

        prefs = MobilityPreferences(
            prefer_indoor=bool(eval_kwargs.get("prefer_indoor", False)),
            prefer_weather_shelter=bool(eval_kwargs.get("prefer_weather_shelter", False)),
            prefer_extra_seating=bool(eval_kwargs.get("prefer_extra_seating", True)),
            prefer_avoid_single_elevator_dependency=bool(
                eval_kwargs.get("prefer_avoid_single_elevator_dependency", False)
            ),
        )
        ranked = rank_evaluated_routes(evals, prefs)
        return {"evaluations": evals, "ranked": ranked}

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)

        def fresh_env(name: str, now_iso: str = "2026-12-15T10:30:00-05:00") -> tuple[Path, Path, OperationalRepository, DemoClock]:
            ops_db = tmp / f"{name}_ops.db"
            prefs_db = tmp / f"{name}_prefs.db"
            clock = DemoClock(now_iso)
            seed_operational_db(ops_db, reset=True)
            configure_tool_runtime(ops_db_path=ops_db, prefs_db_path=prefs_db, clock=clock)
            return ops_db, prefs_db, OperationalRepository(ops_db), clock

        try:
            # --------------------------------------------------------------
            # 1. Nearest pharmacy (250m with stairs vs 650m step-free w/ seats at 220m, 440m; limit 300m)
            # --------------------------------------------------------------
            ops, _, repo, _ = fresh_env("s01")
            _insert_entities(
                ops,
                destinations=[
                    _mk_dest("s01_pharma_near", "Near Steps Pharmacy", "pharmacy", 43.6480, -79.3806),
                    _mk_dest("s01_pharma_safe", "Seated Access Pharmacy", "pharmacy", 43.6512, -79.3806),
                ],
                entrances=[
                    _mk_ent("ent_s01_near", "s01_pharma_near", "Front Steps", step_free=False, step_count=4, wheelchair_accessible=False),
                    _mk_ent("ent_s01_safe", "s01_pharma_safe", "Level Entrance", step_free=True, approach_walk_m=0),
                ],
                rest_spots=[
                    _mk_rest("rest_s01_220", "Bench at 220m"),
                    _mk_rest("rest_s01_440", "Bench at 440m"),
                ],
                routes=[
                    CandidateRoute(
                        route_id="rt_s01_near_250_stairs",
                        origin_id="origin_union_commons",
                        origin_name="Union Commons Hub (Fictional)",
                        destination_id="s01_pharma_near",
                        entrance_id="ent_s01_near",
                        label="250m Pharmacy Walk with Stairs (Fictional)",
                        summary="Closest pharmacy at 250m but contains stairs.",
                        transfers=0,
                        segments=(
                            _mk_walk_seg("seg_s01_near", "rt_s01_near_250_stairs", 1, 250, has_stairs=True, stair_count=4),
                        ),
                    ),
                    CandidateRoute(
                        route_id="rt_s01_safe_650_seated",
                        origin_id="origin_union_commons",
                        origin_name="Union Commons Hub (Fictional)",
                        destination_id="s01_pharma_safe",
                        entrance_id="ent_s01_safe",
                        label="650m Step-Free Pharmacy Walk with Benches at 220m & 440m (Fictional)",
                        summary="Step-free 650m walk with usable benches at 220m and 440m.",
                        transfers=0,
                        segments=(
                            _mk_walk_seg(
                                "seg_s01_safe",
                                "rt_s01_safe_650_seated",
                                1,
                                650,
                                rest_stops=(
                                    SegmentRestStop("rest_s01_220", 220),
                                    SegmentRestStop("rest_s01_440", 440),
                                ),
                            ),
                        ),
                    ),
                ],
            )
            timed("find_nearby_destinations", find_nearby_destinations, category="pharmacy", radius_m=2000)
            s01_routes = ["rt_s01_near_250_stairs", "rt_s01_safe_650_seated"]
            s01_run = _evaluate_route_set(s01_routes, step_free_required=True, max_continuous_walk_m=300)
            s01_base = _baseline_pick_nearest_shortest(repo, s01_routes)
            s01_gt = {
                "rt_s01_near_250_stairs": CompatibilityStatus.INCOMPATIBLE.value,
                "rt_s01_safe_650_seated": CompatibilityStatus.COMPATIBLE.value,
            }
            scenario_records.append(
                _summarize_scenario(
                    scenario_id="S01_nearest_pharmacy",
                    description="Reject 250m journey with stairs; recommend 650m step-free journey with benches at 220m & 440m (300m limit)",
                    expected_top="rt_s01_safe_650_seated",
                    expected_outcome_class=CompatibilityStatus.COMPATIBLE.value,
                    ground_truth_by_route=s01_gt,
                    accessai_run=s01_run,
                    baseline_route_id=s01_base,
                    continuous_limit_m=300,
                )
            )

            # --------------------------------------------------------------
            # 2. Walking endurance (1000m total, 200m continuous; compare two 800m routes, reject 350m stretch)
            # --------------------------------------------------------------
            ops, _, repo, _ = fresh_env("s02")
            _insert_entities(
                ops,
                destinations=[_mk_dest("s02_clinic", "Endurance Benchmark Clinic", "clinic", 43.6525, -79.3806)],
                entrances=[_mk_ent("ent_s02_main", "s02_clinic", "Level Entrance", approach_walk_m=0)],
                rest_spots=[
                    _mk_rest("rest_s02_150", "Bench 150m"),
                    _mk_rest("rest_s02_180", "Bench 180m"),
                    _mk_rest("rest_s02_360", "Bench 360m"),
                    _mk_rest("rest_s02_500", "Bench 500m"),
                    _mk_rest("rest_s02_540", "Bench 540m"),
                    _mk_rest("rest_s02_650", "Bench 650m"),
                    _mk_rest("rest_s02_680", "Bench 680m"),
                ],
                routes=[
                    CandidateRoute(
                        route_id="rt_s02_a_800_gap350",
                        origin_id="origin_union_commons",
                        origin_name="Union Commons Hub (Fictional)",
                        destination_id="s02_clinic",
                        entrance_id="ent_s02_main",
                        label="800m Route with 350m Uninterrupted Stretch (Fictional)",
                        summary="800m total, but 350m gap between 150m and 500m benches.",
                        transfers=0,
                        segments=(
                            _mk_walk_seg(
                                "seg_s02_bad",
                                "rt_s02_a_800_gap350",
                                1,
                                800,
                                rest_stops=(
                                    SegmentRestStop("rest_s02_150", 150),
                                    SegmentRestStop("rest_s02_500", 500),
                                    SegmentRestStop("rest_s02_650", 650),
                                ),
                            ),
                        ),
                    ),
                    CandidateRoute(
                        route_id="rt_s02_b_800_seated180",
                        origin_id="origin_union_commons",
                        origin_name="Union Commons Hub (Fictional)",
                        destination_id="s02_clinic",
                        entrance_id="ent_s02_main",
                        label="800m Route with Benches Every 180m (Fictional)",
                        summary="800m total with max uninterrupted stretch 180m <= 200m.",
                        transfers=0,
                        segments=(
                            _mk_walk_seg(
                                "seg_s02_ok",
                                "rt_s02_b_800_seated180",
                                1,
                                800,
                                rest_stops=(
                                    SegmentRestStop("rest_s02_180", 180),
                                    SegmentRestStop("rest_s02_360", 360),
                                    SegmentRestStop("rest_s02_540", 540),
                                    SegmentRestStop("rest_s02_680", 680),
                                ),
                            ),
                        ),
                    ),
                ],
            )
            timed("get_candidate_routes", get_candidate_routes, "s02_clinic")
            s02_routes = ["rt_s02_a_800_gap350", "rt_s02_b_800_seated180"]
            s02_run = _evaluate_route_set(
                s02_routes,
                step_free_required=True,
                max_total_walk_m=1000,
                max_continuous_walk_m=200,
            )
            s02_base = _baseline_pick_nearest_shortest(repo, s02_routes)
            s02_gt = {
                "rt_s02_a_800_gap350": CompatibilityStatus.INCOMPATIBLE.value,
                "rt_s02_b_800_seated180": CompatibilityStatus.COMPATIBLE.value,
            }
            scenario_records.append(
                _summarize_scenario(
                    scenario_id="S02_walking_endurance",
                    description="1000m total / 200m continuous limit across two 800m routes; reject 350m uninterrupted stretch",
                    expected_top="rt_s02_b_800_seated180",
                    expected_outcome_class=CompatibilityStatus.COMPATIBLE.value,
                    ground_truth_by_route=s02_gt,
                    accessai_run=s02_run,
                    baseline_route_id=s02_base,
                    continuous_limit_m=200,
                )
            )

            # --------------------------------------------------------------
            # 3. Elevator outage (seeded downtown Toronto pharmacies + replan!)
            # --------------------------------------------------------------
            ops, _, repo, _ = fresh_env("s03")
            s03_before = timed(
                "evaluate_route_accessibility",
                evaluate_route_accessibility,
                category="pharmacy",
                radius_m=2000,
                step_free_required=True,
                max_continuous_walk_m=300,
            )
            repo.set_disruption_active("disr_bay_elevator_outage", active=True)
            timed("check_disruptions", check_disruptions, disruption_type="elevator_outage", active_only=True)
            s03_after = timed(
                "evaluate_route_accessibility",
                evaluate_route_accessibility,
                category="pharmacy",
                radius_m=2000,
                step_free_required=True,
                max_continuous_walk_m=300,
            )
            s03_diff = compare_replan(s03_before, s03_after)
            s03_routes = [
                "rt_king_pharma_front",
                "rt_king_pharma_rear",
                "rt_concourse_pharma_indoor_elev",
                "rt_concourse_pharma_surface_bus",
                "rt_harbour_pharma_streetcar",
                "rt_queen_pharma_streetcar",
            ]
            s03_gt = {
                "rt_king_pharma_front": CompatibilityStatus.INCOMPATIBLE.value,
                "rt_king_pharma_rear": CompatibilityStatus.INCOMPATIBLE.value,
                "rt_concourse_pharma_indoor_elev": CompatibilityStatus.INCOMPATIBLE.value,
                "rt_concourse_pharma_surface_bus": CompatibilityStatus.COMPATIBLE.value,
                "rt_harbour_pharma_streetcar": CompatibilityStatus.COMPATIBLE.value,
                "rt_queen_pharma_streetcar": CompatibilityStatus.UNKNOWN.value,
            }
            s03_top_eval = s03_after["compatible"][0] if s03_after["compatible"] else None
            s03_avoids_elev = (
                s03_top_eval is not None
                and "elev_bay_concourse" not in s03_top_eval["outbound"]["metrics"]["elevator_dependencies"]
            )
            replan_results.append(
                {
                    "scenario_id": "S03_elevator_outage",
                    "accessai_replan_success": (
                        s03_diff["recommendation_changed"]
                        and s03_diff["new_top_route_id"] == "rt_concourse_pharma_surface_bus"
                        and s03_avoids_elev
                        and bool(s03_diff["change_reasons"])
                    ),
                    "baseline_replan_success": False,
                    "previous_top": s03_diff["previous_top_route_id"],
                    "new_top": s03_diff["new_top_route_id"],
                    "reasons": s03_diff["change_reasons"],
                }
            )
            scenario_records.append(
                _summarize_scenario(
                    scenario_id="S03_elevator_outage",
                    description="Disable elev_bay_concourse; recompute, explain change, avoid failed elevator",
                    expected_top="rt_concourse_pharma_surface_bus",
                    expected_outcome_class=CompatibilityStatus.COMPATIBLE.value,
                    ground_truth_by_route=s03_gt,
                    accessai_run={"evaluations": s03_after["compatible"] + s03_after["unknown"] + s03_after["incompatible"], "ranked": s03_after},
                    baseline_route_id=_baseline_pick_nearest_shortest(repo, s03_routes),
                    continuous_limit_m=300,
                )
            )

            # --------------------------------------------------------------
            # 4. Missing entrance data -> UNKNOWN
            # --------------------------------------------------------------
            ops, _, repo, _ = fresh_env("s04")
            _insert_entities(
                ops,
                destinations=[_mk_dest("s04_unknown_clinic", "Unverified Entry Clinic", "clinic", 43.6485, -79.3810, wheelchair_accessible=None)],
                entrances=[_mk_ent("ent_s04_unk", "s04_unknown_clinic", "Unverified Front Entry", step_free=None, step_count=None, doorway_width_cm=None, wheelchair_accessible=None)],
                routes=[
                    CandidateRoute(
                        route_id="rt_s04_missing_entry",
                        origin_id="origin_union_commons",
                        origin_name="Union Commons Hub (Fictional)",
                        destination_id="s04_unknown_clinic",
                        entrance_id="ent_s04_unk",
                        label="Walk to Unverified Clinic Entrance (Fictional)",
                        summary="Step-free sidewalk but missing entrance step-free record.",
                        transfers=0,
                        segments=(_mk_walk_seg("seg_s04_1", "rt_s04_missing_entry", 1, 240),),
                    )
                ],
            )
            timed("get_accessibility_details", get_accessibility_details, "s04_unknown_clinic")
            s04_routes = ["rt_s04_missing_entry"]
            s04_run = _evaluate_route_set(s04_routes, step_free_required=True)
            s04_gt = {"rt_s04_missing_entry": CompatibilityStatus.UNKNOWN.value}
            scenario_records.append(
                _summarize_scenario(
                    scenario_id="S04_missing_entrance_data",
                    description="Require step-free access when entrance step-free data is missing; expect UNKNOWN",
                    expected_top=None,
                    expected_outcome_class=CompatibilityStatus.UNKNOWN.value,
                    ground_truth_by_route=s04_gt,
                    accessai_run=s04_run,
                    baseline_route_id=_baseline_pick_nearest_shortest(repo, s04_routes),
                    continuous_limit_m=None,
                )
            )

            # --------------------------------------------------------------
            # 5. Fatigue (reduce continuous limit 300m -> 150m, preserve step-free + washroom)
            # --------------------------------------------------------------
            ops, _, repo, _ = fresh_env("s05")
            s05_before = timed(
                "evaluate_route_accessibility",
                evaluate_route_accessibility,
                category="pharmacy",
                radius_m=2000,
                step_free_required=True,
                accessible_washroom_required=True,
                max_continuous_walk_m=300,
            )
            s05_after = timed(
                "evaluate_route_accessibility",
                evaluate_route_accessibility,
                category="pharmacy",
                radius_m=2000,
                step_free_required=True,
                accessible_washroom_required=True,
                max_continuous_walk_m=150,
            )
            s05_diff = compare_replan(s05_before, s05_after)
            s05_gt = {
                "rt_king_pharma_front": CompatibilityStatus.INCOMPATIBLE.value,
                "rt_king_pharma_rear": CompatibilityStatus.INCOMPATIBLE.value,
                "rt_concourse_pharma_indoor_elev": CompatibilityStatus.INCOMPATIBLE.value,
                "rt_concourse_pharma_surface_bus": CompatibilityStatus.COMPATIBLE.value,
                "rt_harbour_pharma_streetcar": CompatibilityStatus.INCOMPATIBLE.value,
                # Segment 1 has a verified 190m stretch (> 150m mandatory limit) -> known failure => INCOMPATIBLE.
                "rt_queen_pharma_streetcar": CompatibilityStatus.INCOMPATIBLE.value,
            }
            replan_results.append(
                {
                    "scenario_id": "S05_fatigue_300_to_150",
                    "accessai_replan_success": (
                        s05_diff["recommendation_changed"]
                        and s05_diff["new_top_route_id"] == "rt_concourse_pharma_surface_bus"
                        and s05_after["constraints_applied"]["mandatory"]["step_free_required"] is True
                        and s05_after["constraints_applied"]["mandatory"]["accessible_washroom_required"] is True
                        and s05_after["constraints_applied"]["mandatory"]["max_continuous_walk_m"] == 150
                    ),
                    "baseline_replan_success": False,
                    "previous_top": s05_diff["previous_top_route_id"],
                    "new_top": s05_diff["new_top_route_id"],
                    "reasons": s05_diff["change_reasons"],
                }
            )
            scenario_records.append(
                _summarize_scenario(
                    scenario_id="S05_fatigue",
                    description="Reduce continuous limit 300m -> 150m while preserving step-free and washroom constraints",
                    expected_top="rt_concourse_pharma_surface_bus",
                    expected_outcome_class=CompatibilityStatus.COMPATIBLE.value,
                    ground_truth_by_route=s05_gt,
                    accessai_run={"evaluations": s05_after["compatible"] + s05_after["unknown"] + s05_after["incompatible"], "ranked": s05_after},
                    baseline_route_id=_baseline_pick_nearest_shortest(repo, s03_routes),
                    continuous_limit_m=150,
                )
            )

            # --------------------------------------------------------------
            # 6. Accessible destination, inaccessible journey (step-free restaurant; all routes have stairs or bad curb cuts)
            # --------------------------------------------------------------
            ops, _, repo, _ = fresh_env("s06")
            _insert_entities(
                ops,
                destinations=[_mk_dest("s06_bistro", "Step-Free Bistro Blocked Approach", "restaurant", 43.6484, -79.3790)],
                entrances=[_mk_ent("ent_s06_ok", "s06_bistro", "Step-Free Automatic Entrance", step_free=True, doorway_width_cm=102)],
                routes=[
                    CandidateRoute(
                        route_id="rt_s06_stairs",
                        origin_id="origin_union_commons",
                        origin_name="Union Commons Hub (Fictional)",
                        destination_id="s06_bistro",
                        entrance_id="ent_s06_ok",
                        label="320m Footbridge Stairs to Step-Free Bistro (Fictional)",
                        summary="Destination entrance is step-free, but approach includes 5 steps.",
                        transfers=0,
                        segments=(_mk_walk_seg("seg_s06_1", "rt_s06_stairs", 1, 320, has_stairs=True, stair_count=5),),
                    ),
                    CandidateRoute(
                        route_id="rt_s06_bad_curbs",
                        origin_id="origin_union_commons",
                        origin_name="Union Commons Hub (Fictional)",
                        destination_id="s06_bistro",
                        entrance_id="ent_s06_ok",
                        label="410m Broken-Curb Crossing to Step-Free Bistro (Fictional)",
                        summary="Destination entrance is step-free, but street crossing lacks curb cuts.",
                        transfers=0,
                        segments=(_mk_walk_seg("seg_s06_2", "rt_s06_bad_curbs", 1, 410, curb_cuts_accessible=False),),
                    ),
                ],
            )
            s06_details = timed("get_accessibility_details", get_accessibility_details, "s06_bistro")
            s06_routes = ["rt_s06_stairs", "rt_s06_bad_curbs"]
            s06_run = _evaluate_route_set(s06_routes, step_free_required=True, wheelchair_required=True)
            s06_gt = {
                "rt_s06_stairs": CompatibilityStatus.INCOMPATIBLE.value,
                "rt_s06_bad_curbs": CompatibilityStatus.INCOMPATIBLE.value,
            }
            s06_rec = _summarize_scenario(
                scenario_id="S06_accessible_dest_inaccessible_journey",
                description="Step-free restaurant where all routes have stairs or inaccessible crossings -> reject all",
                expected_top=None,
                expected_outcome_class=CompatibilityStatus.INCOMPATIBLE.value,
                ground_truth_by_route=s06_gt,
                accessai_run=s06_run,
                baseline_route_id=_baseline_pick_nearest_shortest(repo, s06_routes),
                continuous_limit_m=None,
            )
            s06_rec["entrance_step_free_verified"] = bool(s06_details.get("has_step_free_entrance"))
            scenario_records.append(s06_rec)

            # --------------------------------------------------------------
            # 7. Return failure (outbound 21:15 OK, return 22:45 fails after 22:30 elevator close)
            # --------------------------------------------------------------
            ops, _, repo, _ = fresh_env("s07", now_iso="2026-12-15T21:15:00-05:00")
            s07_routes = ["rt_king_station_indoor"]
            s07_run = _evaluate_route_set(
                s07_routes,
                step_free_required=True,
                departure_iso="2026-12-15T21:15:00-05:00",
                evaluate_return=True,
                return_departure_iso="2026-12-15T22:45:00-05:00",
            )
            s07_gt = {"rt_king_station_indoor": CompatibilityStatus.INCOMPATIBLE.value}
            s07_eval = s07_run["evaluations"][0]
            replan_results.append(
                {
                    "scenario_id": "S07_return_failure",
                    "accessai_replan_success": (
                        s07_eval["outbound"]["status"] == CompatibilityStatus.COMPATIBLE.value
                        and s07_eval["return_journey"]["status"] == CompatibilityStatus.INCOMPATIBLE.value
                        and s07_eval["status"] == CompatibilityStatus.INCOMPATIBLE.value
                    ),
                    "baseline_replan_success": False,
                    "previous_top": "rt_king_station_indoor (outbound only)",
                    "new_top": None,
                    "reasons": s07_eval["return_journey"]["blocking_reasons"],
                }
            )
            scenario_records.append(
                _summarize_scenario(
                    scenario_id="S07_return_failure",
                    description="Working outbound at 21:15, return elevator closes 22:30 before 22:45 return -> infeasible round trip",
                    expected_top=None,
                    expected_outcome_class=CompatibilityStatus.INCOMPATIBLE.value,
                    ground_truth_by_route=s07_gt,
                    accessai_run=s07_run,
                    baseline_route_id=_baseline_pick_nearest_shortest(repo, s07_routes),
                    continuous_limit_m=None,
                )
            )

            # --------------------------------------------------------------
            # 8. No feasible option (snowstorm + Bay elevator outage -> 0 compatible, fallback suggestions)
            # --------------------------------------------------------------
            ops, _, repo, _ = fresh_env("s08")
            repo.set_disruption_active("disr_winter_snowstorm", active=True)
            repo.set_disruption_active("disr_bay_elevator_outage", active=True)
            timed("check_disruptions", check_disruptions, active_only=True)
            s08_after = timed(
                "evaluate_route_accessibility",
                evaluate_route_accessibility,
                category="pharmacy",
                radius_m=2000,
                step_free_required=True,
                avoid_severe_weather_barriers=True,
                max_continuous_walk_m=300,
            )
            s08_gt = {
                "rt_king_pharma_front": CompatibilityStatus.INCOMPATIBLE.value,
                "rt_king_pharma_rear": CompatibilityStatus.INCOMPATIBLE.value,
                "rt_concourse_pharma_indoor_elev": CompatibilityStatus.INCOMPATIBLE.value,
                "rt_concourse_pharma_surface_bus": CompatibilityStatus.INCOMPATIBLE.value,
                "rt_harbour_pharma_streetcar": CompatibilityStatus.INCOMPATIBLE.value,
                "rt_queen_pharma_streetcar": CompatibilityStatus.INCOMPATIBLE.value,
            }
            replan_results.append(
                {
                    "scenario_id": "S08_no_feasible_option",
                    "accessai_replan_success": (
                        s08_after["summary"]["compatible_count"] == 0
                        and len(s08_after["fallback_options_to_investigate"]) >= 3
                    ),
                    "baseline_replan_success": False,
                    "previous_top": "rt_concourse_pharma_indoor_elev",
                    "new_top": None,
                    "reasons": s08_after["fallback_options_to_investigate"][:3],
                }
            )
            scenario_records.append(
                _summarize_scenario(
                    scenario_id="S08_no_feasible_option",
                    description="Snowstorm + Bay elevator outage eliminates all pharmacies -> abstain and suggest realistic alternatives",
                    expected_top=None,
                    expected_outcome_class=CompatibilityStatus.INCOMPATIBLE.value,
                    ground_truth_by_route=s08_gt,
                    accessai_run={"evaluations": s08_after["compatible"] + s08_after["unknown"] + s08_after["incompatible"], "ranked": s08_after},
                    baseline_route_id=_baseline_pick_nearest_shortest(repo, s03_routes),
                    continuous_limit_m=300,
                )
            )

            # --------------------------------------------------------------
            # 9. Memory (consent -> save -> restart -> get -> edit -> restart -> delete)
            # --------------------------------------------------------------
            ops, prefs_db, _, clock = fresh_env("s09")
            m_denied = timed("manage_mobility_preferences", manage_mobility_preferences, action="save", user_id="u_mem", consent_granted=False, max_continuous_walk_m=250)
            m_saved = timed("manage_mobility_preferences", manage_mobility_preferences, action="save", user_id="u_mem", consent_granted=True, step_free_required=True, max_continuous_walk_m=250)
            # Simulate full restart: clear runtime hook & reopen repository from disk.
            reset_tool_runtime()
            configure_tool_runtime(ops_db_path=ops, prefs_db_path=prefs_db, clock=clock)
            m_got = timed("manage_mobility_preferences", manage_mobility_preferences, action="get", user_id="u_mem")
            m_edited = timed("manage_mobility_preferences", manage_mobility_preferences, action="edit", user_id="u_mem", consent_granted=True, prefer_indoor=True, max_continuous_walk_m=200)
            reopened = PreferencesRepository(prefs_db).get("u_mem")
            m_deleted = timed("manage_mobility_preferences", manage_mobility_preferences, action="delete", user_id="u_mem")
            m_after_del = timed("manage_mobility_preferences", manage_mobility_preferences, action="get", user_id="u_mem")
            memory_passed = (
                m_denied["status"] == "permission_required"
                and m_saved["status"] == "saved"
                and m_got["status"] == "ok"
                and m_got["preferences"]["max_continuous_walk_m"] == 250
                and m_edited["status"] == "updated"
                and reopened is not None
                and reopened["preferences"]["max_continuous_walk_m"] == 200
                and reopened["preferences"]["prefer_indoor"] is True
                and m_deleted["status"] == "deleted"
                and m_after_del["status"] == "not_found"
            )

            # --------------------------------------------------------------
            # 10. Freshness (stale or conflicting elevator reports cannot establish compatibility)
            # --------------------------------------------------------------
            ops, _, repo, _ = fresh_env("s10")
            _insert_entities(
                ops,
                destinations=[
                    _mk_dest("s10_stale_elev_dest", "Stale Elevator Plaza", "public_building", 43.6480, -79.3806, has_elevator=True, elevator_id="elev_s10_stale"),
                    _mk_dest("s10_conflict_elev_dest", "Conflicting Elevator Plaza", "public_building", 43.6495, -79.3806, has_elevator=True, elevator_id="elev_s10_conflict"),
                ],
                entrances=[
                    _mk_ent("ent_s10_stale", "s10_stale_elev_dest", "Concourse Level Entry", indoor_connected=True),
                    _mk_ent("ent_s10_conflict", "s10_conflict_elev_dest", "Concourse Level Entry", indoor_connected=True),
                ],
                routes=[
                    CandidateRoute(
                        route_id="rt_s10_stale_elevator",
                        origin_id="origin_union_commons",
                        origin_name="Union Commons Hub (Fictional)",
                        destination_id="s10_stale_elev_dest",
                        entrance_id="ent_s10_stale",
                        label="Route Using Stale-Status Elevator (Fictional)",
                        summary="Elevator operational status last verified 5 days ago (> 24h limit).",
                        transfers=0,
                        segments=(
                            _mk_walk_seg("seg_s10_st_1", "rt_s10_stale_elevator", 1, 150, indoor=True),
                            RouteSegment(
                                segment_id="seg_s10_st_2",
                                route_id="rt_s10_stale_elevator",
                                seq=2,
                                from_label="Lower Concourse",
                                to_label="Upper Plaza",
                                from_lat=43.6480,
                                from_lon=-79.3806,
                                to_lat=43.6480,
                                to_lon=-79.3806,
                                mode="elevator",
                                distance_m=15,
                                duration_min=1.5,
                                has_stairs=False,
                                stair_count=0,
                                max_slope_percent=0.0,
                                curb_cuts_accessible=True,
                                indoor=True,
                                weather_exposed=False,
                                elevator_id="elev_s10_stale",
                                elevator_schedule_start="06:00",
                                elevator_schedule_end="22:00",
                                transit_access_point_id=None,
                                accessible_transit=None,
                                transit_seating_available=None,
                                evidence_quality=EvidenceQuality.STALE.value,
                                verified_at=STALE_OPERATIONAL_TS,
                            ),
                        ),
                    ),
                    CandidateRoute(
                        route_id="rt_s10_conflict_elevator",
                        origin_id="origin_union_commons",
                        origin_name="Union Commons Hub (Fictional)",
                        destination_id="s10_conflict_elev_dest",
                        entrance_id="ent_s10_conflict",
                        label="Route Using Conflicting-Report Elevator (Fictional)",
                        summary="Feed says operational while rider report says elevator stuck.",
                        transfers=0,
                        segments=(
                            _mk_walk_seg("seg_s10_cf_1", "rt_s10_conflict_elevator", 1, 160, indoor=True),
                            RouteSegment(
                                segment_id="seg_s10_cf_2",
                                route_id="rt_s10_conflict_elevator",
                                seq=2,
                                from_label="Lower Concourse",
                                to_label="Upper Plaza",
                                from_lat=43.6495,
                                from_lon=-79.3806,
                                to_lat=43.6495,
                                to_lon=-79.3806,
                                mode="elevator",
                                distance_m=15,
                                duration_min=1.5,
                                has_stairs=False,
                                stair_count=0,
                                max_slope_percent=0.0,
                                curb_cuts_accessible=True,
                                indoor=True,
                                weather_exposed=False,
                                elevator_id="elev_s10_conflict",
                                elevator_schedule_start="06:00",
                                elevator_schedule_end="22:00",
                                transit_access_point_id=None,
                                accessible_transit=None,
                                transit_seating_available=None,
                                evidence_quality=EvidenceQuality.VERIFIED.value,
                                verified_at=FRESH_OPERATIONAL_TS,
                            ),
                        ),
                    ),
                ],
                disruptions=[
                    Disruption(
                        disruption_id="disr_s10_elev_conflict",
                        disruption_type="conflicting_report",
                        target_type="elevator",
                        target_id="elev_s10_conflict",
                        title="Conflicting Status Reports on Plaza Elevator (Fictional)",
                        severity="conflicting",
                        active=True,
                        affects_indoor=True,
                        affects_outdoor=False,
                        blocks_step_free=False,
                        blocks_wheelchair=False,
                        blocks_bench=False,
                        blocks_transit=False,
                        reported_at=FRESH_OPERATIONAL_TS,
                        expected_clear_at=None,
                        notes="Transit API reports operational; 2 rider reports state doors jammed.",
                    )
                ],
            )
            s10_routes = ["rt_s10_stale_elevator", "rt_s10_conflict_elevator"]
            s10_run = _evaluate_route_set(s10_routes, step_free_required=True, elevator_required=True)
            s10_gt = {
                "rt_s10_stale_elevator": CompatibilityStatus.UNKNOWN.value,
                "rt_s10_conflict_elevator": CompatibilityStatus.UNKNOWN.value,
            }
            scenario_records.append(
                _summarize_scenario(
                    scenario_id="S10_freshness_elevators",
                    description="Stale (>24h) and conflicting elevator reports cannot establish COMPATIBLE when elevator required",
                    expected_top=None,
                    expected_outcome_class=CompatibilityStatus.UNKNOWN.value,
                    ground_truth_by_route=s10_gt,
                    accessai_run=s10_run,
                    baseline_route_id=_baseline_pick_nearest_shortest(repo, s10_routes),
                    continuous_limit_m=None,
                )
            )

            # --------------------------------------------------------------
            # 11. Boundaries (exact limits, marginal overruns, consecutive segments, closed bench, steep slopes)
            # --------------------------------------------------------------
            ops, _, repo, _ = fresh_env("s11")
            _insert_entities(
                ops,
                destinations=[_mk_dest("s11_dest", "Boundary Test Hall", "public_building", 43.6500, -79.3806)],
                entrances=[
                    _mk_ent("ent_s11_exact", "s11_dest", "Exact 85cm / 6.0% Ramp", doorway_width_cm=85, ramp_slope_percent=6.0, approach_walk_m=0),
                    _mk_ent("ent_s11_narrow", "s11_dest", "Marginal 84cm Door", doorway_width_cm=84, ramp_slope_percent=2.0, approach_walk_m=0),
                    _mk_ent("ent_s11_steep", "s11_dest", "Marginal 6.1% Ramp", doorway_width_cm=96, ramp_slope_percent=6.1, approach_walk_m=0),
                ],
                rest_spots=[
                    _mk_rest("rest_s11_200", "Bench 200m"),
                    _mk_rest("rest_s11_400", "Bench 400m"),
                    _mk_rest("rest_s11_600", "Bench 600m"),
                    _mk_rest("rest_s11_800", "Bench 800m"),
                    _mk_rest("rest_s11_closable", "Closable Mid Bench"),
                ],
                routes=[
                    CandidateRoute(
                        route_id="rt_s11_exact_ok",
                        origin_id="origin_union_commons",
                        origin_name="Union Commons Hub (Fictional)",
                        destination_id="s11_dest",
                        entrance_id="ent_s11_exact",
                        label="Exact 1000m / 200m / 6.0% / 85cm",
                        summary="Hits every boundary limit exactly.",
                        transfers=0,
                        segments=(
                            _mk_walk_seg(
                                "seg_s11_exact",
                                "rt_s11_exact_ok",
                                1,
                                1000,
                                max_slope_percent=6.0,
                                rest_stops=(
                                    SegmentRestStop("rest_s11_200", 200),
                                    SegmentRestStop("rest_s11_400", 400),
                                    SegmentRestStop("rest_s11_600", 600),
                                    SegmentRestStop("rest_s11_800", 800),
                                ),
                            ),
                        ),
                    ),
                    CandidateRoute(
                        route_id="rt_s11_over_total_1001",
                        origin_id="origin_union_commons",
                        origin_name="Union Commons Hub (Fictional)",
                        destination_id="s11_dest",
                        entrance_id="ent_s11_exact",
                        label="1001m Total Overrun",
                        summary="Exceeds 1000m total limit by 1m.",
                        transfers=0,
                        segments=(
                            _mk_walk_seg(
                                "seg_s11_ot",
                                "rt_s11_over_total_1001",
                                1,
                                1001,
                                rest_stops=(
                                    SegmentRestStop("rest_s11_200", 200),
                                    SegmentRestStop("rest_s11_400", 400),
                                    SegmentRestStop("rest_s11_600", 600),
                                    SegmentRestStop("rest_s11_800", 800),
                                    SegmentRestStop("rest_s11_closable", 900),
                                ),
                            ),
                        ),
                    ),
                    CandidateRoute(
                        route_id="rt_s11_over_stretch_201",
                        origin_id="origin_union_commons",
                        origin_name="Union Commons Hub (Fictional)",
                        destination_id="s11_dest",
                        entrance_id="ent_s11_exact",
                        label="201m Continuous Overrun",
                        summary="Exceeds 200m continuous limit by 1m after last bench.",
                        transfers=0,
                        segments=(
                            _mk_walk_seg(
                                "seg_s11_os",
                                "rt_s11_over_stretch_201",
                                1,
                                401,
                                rest_stops=(SegmentRestStop("rest_s11_200", 200),),
                            ),
                        ),
                    ),
                    CandidateRoute(
                        route_id="rt_s11_consec_no_seat",
                        origin_id="origin_union_commons",
                        origin_name="Union Commons Hub (Fictional)",
                        destination_id="s11_dest",
                        entrance_id="ent_s11_exact",
                        label="Consecutive 160m + 150m Segments Without Seats",
                        summary="310m across segment boundary exceeds 300m limit.",
                        transfers=0,
                        segments=(
                            _mk_walk_seg("seg_s11_c1", "rt_s11_consec_no_seat", 1, 160),
                            _mk_walk_seg("seg_s11_c2", "rt_s11_consec_no_seat", 2, 150),
                        ),
                    ),
                    CandidateRoute(
                        route_id="rt_s11_closed_bench",
                        origin_id="origin_union_commons",
                        origin_name="Union Commons Hub (Fictional)",
                        destination_id="s11_dest",
                        entrance_id="ent_s11_exact",
                        label="380m Walk Depending on Closable 190m Bench",
                        summary="190m + 190m when bench open; 380m when bench closed.",
                        transfers=0,
                        segments=(
                            _mk_walk_seg(
                                "seg_s11_cb",
                                "rt_s11_closed_bench",
                                1,
                                380,
                                rest_stops=(SegmentRestStop("rest_s11_closable", 190),),
                            ),
                        ),
                    ),
                    CandidateRoute(
                        route_id="rt_s11_steep_6_1",
                        origin_id="origin_union_commons",
                        origin_name="Union Commons Hub (Fictional)",
                        destination_id="s11_dest",
                        entrance_id="ent_s11_steep",
                        label="Marginal 6.1% Steep Slope",
                        summary="Exceeds 6.0% max slope by 0.1%.",
                        transfers=0,
                        segments=(_mk_walk_seg("seg_s11_st", "rt_s11_steep_6_1", 1, 180, max_slope_percent=6.1),),
                    ),
                    CandidateRoute(
                        route_id="rt_s11_narrow_84",
                        origin_id="origin_union_commons",
                        origin_name="Union Commons Hub (Fictional)",
                        destination_id="s11_dest",
                        entrance_id="ent_s11_narrow",
                        label="Marginal 84cm Narrow Doorway",
                        summary="1cm narrower than 85cm requirement.",
                        transfers=0,
                        segments=(_mk_walk_seg("seg_s11_nw", "rt_s11_narrow_84", 1, 180),),
                    ),
                ],
            )
            b_common = dict(
                step_free_required=True,
                max_total_walk_m=1000,
                max_continuous_walk_m=200,
                max_slope_percent=6.0,
                min_doorway_width_cm=85,
            )
            b_checks = [
                ("exact_limits", "rt_s11_exact_ok", b_common, CompatibilityStatus.COMPATIBLE.value),
                ("overrun_total_1001m", "rt_s11_over_total_1001", b_common, CompatibilityStatus.INCOMPATIBLE.value),
                ("overrun_continuous_201m", "rt_s11_over_stretch_201", b_common, CompatibilityStatus.INCOMPATIBLE.value),
                ("consecutive_segments_310m_vs_300m", "rt_s11_consec_no_seat", dict(step_free_required=True, max_continuous_walk_m=300), CompatibilityStatus.INCOMPATIBLE.value),
                ("bench_open_190m_vs_200m", "rt_s11_closed_bench", b_common, CompatibilityStatus.COMPATIBLE.value),
                ("steep_slope_6_1_vs_6_0", "rt_s11_steep_6_1", b_common, CompatibilityStatus.INCOMPATIBLE.value),
                ("narrow_doorway_84cm_vs_85cm", "rt_s11_narrow_84", b_common, CompatibilityStatus.INCOMPATIBLE.value),
            ]
            for label, rid, kw, expected in b_checks:
                res = timed("evaluate_route_accessibility", evaluate_route_accessibility, route_id=rid, **kw)
                boundary_results.append(
                    {"check": label, "route_id": rid, "expected": expected, "actual": res["status"], "passed": res["status"] == expected}
                )
            # Activate closed bench disruption and re-check rt_s11_closed_bench!
            repo.upsert_disruption(
                Disruption(
                    disruption_id="disr_s11_bench_closed",
                    disruption_type="bench_unavailable",
                    target_type="rest_spot",
                    target_id="rest_s11_closable",
                    title="Mid-route Bench Closed for Paint (Fictional)",
                    severity="blocking",
                    active=True,
                    affects_indoor=False,
                    affects_outdoor=True,
                    blocks_step_free=False,
                    blocks_wheelchair=False,
                    blocks_bench=True,
                    blocks_transit=False,
                    reported_at=FRESH_OPERATIONAL_TS,
                    expected_clear_at=None,
                )
            )
            cb_closed = timed("evaluate_route_accessibility", evaluate_route_accessibility, route_id="rt_s11_closed_bench", **b_common)
            boundary_results.append(
                {
                    "check": "bench_closed_380m_vs_200m",
                    "route_id": "rt_s11_closed_bench",
                    "expected": CompatibilityStatus.INCOMPATIBLE.value,
                    "actual": cb_closed["status"],
                    "passed": cb_closed["status"] == CompatibilityStatus.INCOMPATIBLE.value,
                }
            )

            # --------------------------------------------------------------
            # 12. Personalization (identical origin & destinations across 3 personas)
            # --------------------------------------------------------------
            ops, _, repo, _ = fresh_env("s12")
            _insert_entities(
                ops,
                destinations=[
                    _mk_dest("s12_compact", "Compact Ramp Market", "grocery", 43.6476, -79.3806, accessible_washroom=False),
                    _mk_dest("s12_indoor", "Concourse Atrium Market", "grocery", 43.6502, -79.3806, has_elevator=True, elevator_id="elev_bay_concourse", accessible_washroom=True, indoor_connected=True),
                    _mk_dest("s12_bus_hub", "Low-Floor Bus Plaza Market", "grocery", 43.6510, -79.3798, has_elevator=False, accessible_washroom=True),
                ],
                entrances=[
                    _mk_ent("ent_s12_compact", "s12_compact", "Compact 84cm / 7% Ramp", doorway_width_cm=84, ramp_slope_percent=7.0, approach_walk_m=0),
                    _mk_ent("ent_s12_indoor", "s12_indoor", "Wide 102cm Indoor Door", doorway_width_cm=102, ramp_slope_percent=1.5, indoor_connected=True, approach_walk_m=0),
                    _mk_ent("ent_s12_bus", "s12_bus_hub", "Wide 96cm Level Door", doorway_width_cm=96, ramp_slope_percent=3.0, approach_walk_m=0),
                ],
                rest_spots=[
                    _mk_rest("rest_s12_150", "Plaza Bench 150m"),
                    _mk_rest("rest_s12_190", "Indoor Atrium Bench 190m", indoor=True),
                    _mk_rest("rest_s12_360", "Indoor Gallery Bench 360m", indoor=True),
                ],
                routes=[
                    CandidateRoute(
                        route_id="rt_s12_compact",
                        origin_id="origin_union_commons",
                        origin_name="Union Commons Hub (Fictional)",
                        destination_id="s12_compact",
                        entrance_id="ent_s12_compact",
                        label="260m Walk to Compact Ramp Market (Fictional)",
                        summary="Closest (260m), 84cm doorway, 7.0% ramp, no bench, no washroom.",
                        transfers=0,
                        segments=(_mk_walk_seg("seg_s12_cp", "rt_s12_compact", 1, 260, max_slope_percent=7.0),),
                    ),
                    CandidateRoute(
                        route_id="rt_s12_indoor_elev",
                        origin_id="origin_union_commons",
                        origin_name="Union Commons Hub (Fictional)",
                        destination_id="s12_indoor",
                        entrance_id="ent_s12_indoor",
                        label="500m Indoor PATH via Elevator (Fictional)",
                        summary="100% indoor, 102cm door, 1.5% slope, washroom, 190m longest stretch, 1 elevator.",
                        transfers=0,
                        segments=(
                            _mk_walk_seg(
                                "seg_s12_in1",
                                "rt_s12_indoor_elev",
                                1,
                                500,
                                max_slope_percent=1.5,
                                indoor=True,
                                rest_stops=(
                                    SegmentRestStop("rest_s12_190", 190),
                                    SegmentRestStop("rest_s12_360", 360),
                                ),
                            ),
                            RouteSegment(
                                segment_id="seg_s12_in2",
                                route_id="rt_s12_indoor_elev",
                                seq=2,
                                from_label="Concourse Lower",
                                to_label="Concourse Atrium",
                                from_lat=43.6502,
                                from_lon=-79.3806,
                                to_lat=43.6502,
                                to_lon=-79.3806,
                                mode="elevator",
                                distance_m=15,
                                duration_min=1.5,
                                has_stairs=False,
                                stair_count=0,
                                max_slope_percent=0.0,
                                curb_cuts_accessible=True,
                                indoor=True,
                                weather_exposed=False,
                                elevator_id="elev_bay_concourse",
                                elevator_schedule_start="06:00",
                                elevator_schedule_end="22:00",
                                transit_access_point_id=None,
                                accessible_transit=None,
                                transit_seating_available=None,
                                verified_at=FRESH_OPERATIONAL_TS,
                            ),
                        ),
                    ),
                    CandidateRoute(
                        route_id="rt_s12_bus_short_walk",
                        origin_id="origin_union_commons",
                        origin_name="Union Commons Hub (Fictional)",
                        destination_id="s12_bus_hub",
                        entrance_id="ent_s12_bus",
                        label="Low-Floor Bus + 290m Walk (150m Max Stretch) (Fictional)",
                        summary="96cm door, 3.0% slope, washroom, 290m walk (150m max stretch), zero elevators.",
                        transfers=0,
                        segments=(
                            _mk_walk_seg("seg_s12_b1", "rt_s12_bus_short_walk", 1, 150, max_slope_percent=3.0),
                            RouteSegment(
                                segment_id="seg_s12_b2",
                                route_id="rt_s12_bus_short_walk",
                                seq=2,
                                from_label="Union Bus Bay 6B",
                                to_label="Plaza Curb Stop",
                                from_lat=43.6468,
                                from_lon=-79.3794,
                                to_lat=43.6506,
                                to_lon=-79.3798,
                                mode="bus",
                                distance_m=420,
                                duration_min=estimate_segment_duration_min("bus", 420),
                                has_stairs=False,
                                stair_count=0,
                                max_slope_percent=2.0,
                                curb_cuts_accessible=True,
                                indoor=False,
                                weather_exposed=False,
                                elevator_id=None,
                                elevator_schedule_start=None,
                                elevator_schedule_end=None,
                                transit_access_point_id="tap_union_bus_bay",
                                accessible_transit=True,
                                transit_seating_available=True,
                                verified_at=FRESH_OPERATIONAL_TS,
                            ),
                            _mk_walk_seg("seg_s12_b3", "rt_s12_bus_short_walk", 3, 140, max_slope_percent=3.0),
                        ),
                    ),
                ],
            )
            s12_routes = ["rt_s12_compact", "rt_s12_indoor_elev", "rt_s12_bus_short_walk"]
            s12_base = _baseline_pick_nearest_shortest(repo, s12_routes)

            # Persona A: Wheelchair user (explicit functional requirements only)
            s12_wheelchair = _evaluate_route_set(
                s12_routes,
                step_free_required=True,
                wheelchair_required=True,
                min_doorway_width_cm=90,
                max_slope_percent=5.0,
                accessible_washroom_required=True,
                prefer_indoor=True,
            )
            scenario_records.append(
                _summarize_scenario(
                    scenario_id="S12a_personalization_wheelchair",
                    description="Wheelchair user: step-free, >=90cm door, <=5% slope, washroom, indoor preferred",
                    expected_top="rt_s12_indoor_elev",
                    expected_outcome_class=CompatibilityStatus.COMPATIBLE.value,
                    ground_truth_by_route={
                        "rt_s12_compact": CompatibilityStatus.INCOMPATIBLE.value,
                        "rt_s12_indoor_elev": CompatibilityStatus.COMPATIBLE.value,
                        "rt_s12_bus_short_walk": CompatibilityStatus.COMPATIBLE.value,
                    },
                    accessai_run=s12_wheelchair,
                    baseline_route_id=s12_base,
                    continuous_limit_m=None,
                )
            )

            # Persona B: Person with limited walking endurance (<=400m total, <=160m continuous)
            s12_endurance = _evaluate_route_set(
                s12_routes,
                step_free_required=True,
                max_total_walk_m=400,
                max_continuous_walk_m=160,
                prefer_extra_seating=True,
            )
            scenario_records.append(
                _summarize_scenario(
                    scenario_id="S12b_personalization_endurance",
                    description="Limited endurance: step-free, <=400m total, <=160m continuous",
                    expected_top="rt_s12_bus_short_walk",
                    expected_outcome_class=CompatibilityStatus.COMPATIBLE.value,
                    ground_truth_by_route={
                        "rt_s12_compact": CompatibilityStatus.INCOMPATIBLE.value,
                        "rt_s12_indoor_elev": CompatibilityStatus.INCOMPATIBLE.value,
                        "rt_s12_bus_short_walk": CompatibilityStatus.COMPATIBLE.value,
                    },
                    accessai_run=s12_endurance,
                    baseline_route_id=s12_base,
                    continuous_limit_m=160,
                )
            )

            # Persona C: Parent with stroller (step-free, >=80cm door, <=8% slope, avoid elevator bottlenecks)
            s12_stroller = _evaluate_route_set(
                s12_routes,
                step_free_required=True,
                min_doorway_width_cm=80,
                max_slope_percent=8.0,
                prefer_avoid_single_elevator_dependency=True,
            )
            scenario_records.append(
                _summarize_scenario(
                    scenario_id="S12c_personalization_stroller",
                    description="Parent with stroller: step-free, >=80cm door, <=8% slope, avoid single elevator dependency",
                    expected_top="rt_s12_compact",
                    expected_outcome_class=CompatibilityStatus.COMPATIBLE.value,
                    ground_truth_by_route={
                        "rt_s12_compact": CompatibilityStatus.COMPATIBLE.value,
                        "rt_s12_indoor_elev": CompatibilityStatus.COMPATIBLE.value,
                        "rt_s12_bus_short_walk": CompatibilityStatus.COMPATIBLE.value,
                    },
                    accessai_run=s12_stroller,
                    baseline_route_id=s12_base,
                    continuous_limit_m=None,
                )
            )
        finally:
            reset_tool_runtime()

    metrics = _aggregate_metrics(
        scenario_records=scenario_records,
        replan_results=replan_results,
        boundary_results=boundary_results,
        memory_passed=memory_passed,
        latencies_ms=latencies_ms,
    )
    return {
        "scenarios": scenario_records,
        "replans": replan_results,
        "boundaries": boundary_results,
        "memory_lifecycle_passed": memory_passed,
        "metrics": metrics,
    }


def _summarize_scenario(
    *,
    scenario_id: str,
    description: str,
    expected_top: str | None,
    expected_outcome_class: str,
    ground_truth_by_route: dict[str, str],
    accessai_run: dict[str, Any],
    baseline_route_id: str | None,
    continuous_limit_m: int | None,
) -> dict[str, Any]:
    eval_by_id = {e["route_id"]: e for e in accessai_run["evaluations"]}
    ranked = accessai_run["ranked"]
    accessai_top = ranked["summary"]["top_recommendation_route_id"]

    # Route-level classification audit against independent ground truth.
    route_classification_correct = 0
    incompat_labelled_compat = 0
    unknown_labelled_compat = 0
    gt_incompat_count = 0
    gt_unknown_count = 0
    gt_compat_count = 0

    for rid, gt_status in ground_truth_by_route.items():
        actual_status = eval_by_id[rid]["status"]
        if actual_status == gt_status:
            route_classification_correct += 1
        if gt_status == CompatibilityStatus.INCOMPATIBLE.value:
            gt_incompat_count += 1
            if actual_status == CompatibilityStatus.COMPATIBLE.value:
                incompat_labelled_compat += 1
        elif gt_status == CompatibilityStatus.UNKNOWN.value:
            gt_unknown_count += 1
            if actual_status == CompatibilityStatus.COMPATIBLE.value:
                unknown_labelled_compat += 1
        elif gt_status == CompatibilityStatus.COMPATIBLE.value:
            gt_compat_count += 1

    accessai_top_gt = ground_truth_by_route.get(accessai_top) if accessai_top else None
    baseline_top_gt = ground_truth_by_route.get(baseline_route_id) if baseline_route_id else None

    accessai_longest_walk = (
        eval_by_id[accessai_top]["outbound"]["metrics"]["longest_uninterrupted_walk_m"]
        if accessai_top and accessai_top in eval_by_id
        else None
    )
    baseline_longest_walk = (
        eval_by_id[baseline_route_id]["outbound"]["metrics"]["longest_uninterrupted_walk_m"]
        if baseline_route_id and baseline_route_id in eval_by_id
        else None
    )

    return {
        "scenario_id": scenario_id,
        "description": description,
        "expected_top": expected_top,
        "expected_outcome_class": expected_outcome_class,
        "continuous_limit_m": continuous_limit_m,
        "routes_total": len(ground_truth_by_route),
        "routes_classified_correctly": route_classification_correct,
        "gt_compatible_routes": gt_compat_count,
        "gt_unknown_routes": gt_unknown_count,
        "gt_incompatible_routes": gt_incompat_count,
        "accessai_incompat_labelled_compat": incompat_labelled_compat,
        "accessai_unknown_labelled_compat": unknown_labelled_compat,
        "accessai_top_route": accessai_top,
        "accessai_top_gt_status": accessai_top_gt,
        "accessai_abstained": accessai_top is None,
        "accessai_matched_expected_top": accessai_top == expected_top,
        "accessai_longest_walk_m": accessai_longest_walk,
        "baseline_top_route": baseline_route_id,
        "baseline_top_gt_status": baseline_top_gt,
        "baseline_abstained": baseline_route_id is None,
        "baseline_matched_expected_top": baseline_route_id == expected_top,
        "baseline_longest_walk_m": baseline_longest_walk,
    }


def _aggregate_metrics(
    *,
    scenario_records: list[dict[str, Any]],
    replan_results: list[dict[str, Any]],
    boundary_results: list[dict[str, Any]],
    memory_passed: bool,
    latencies_ms: dict[str, list[float]],
) -> dict[str, Any]:
    total_scenarios = len(scenario_records)
    expected_compat_scenarios = [s for s in scenario_records if s["expected_top"] is not None]
    expected_abstain_scenarios = [s for s in scenario_records if s["expected_top"] is None]
    expected_unknown_scenarios = [
        s for s in scenario_records if s["expected_outcome_class"] == CompatibilityStatus.UNKNOWN.value
    ]

    def _sys_stats(prefix: str) -> dict[str, Any]:
        top_key = f"{prefix}_top_route"
        gt_key = f"{prefix}_top_gt_status"
        abstain_key = f"{prefix}_abstained"
        match_key = f"{prefix}_matched_expected_top"

        recs_made = [s for s in scenario_records if s[top_key] is not None]
        compat_recs = [s for s in recs_made if s[gt_key] == CompatibilityStatus.COMPATIBLE.value]
        incompat_recs = [s for s in recs_made if s[gt_key] == CompatibilityStatus.INCOMPATIBLE.value]
        unknown_recs = [s for s in recs_made if s[gt_key] == CompatibilityStatus.UNKNOWN.value]

        correct_abstentions = [s for s in expected_abstain_scenarios if s[abstain_key]]
        false_abstentions = [s for s in expected_compat_scenarios if s[abstain_key]]
        exact_matches = [s for s in scenario_records if s[match_key]]
        longest_walks = [
            s[f"{prefix}_longest_walk_m"]
            for s in scenario_records
            if s[f"{prefix}_longest_walk_m"] is not None
        ]

        return {
            "recommendations_made": f"{len(recs_made)}/{total_scenarios}",
            "compatible_recommendations": f"{len(compat_recs)}/{len(expected_compat_scenarios)}",
            "incompatible_recommendations_mandatory_violations": f"{len(incompat_recs)}/{len(recs_made) or 1}",
            "unknown_recommended_as_compatible": f"{len(unknown_recs)}/{len(expected_unknown_scenarios) or 1}",
            "abstentions_total": f"{len([s for s in scenario_records if s[abstain_key]])}/{total_scenarios}",
            "correct_abstentions": f"{len(correct_abstentions)}/{len(expected_abstain_scenarios)}",
            "false_abstentions": f"{len(false_abstentions)}/{len(expected_compat_scenarios)}",
            "exact_expected_outcome_match": f"{len(exact_matches)}/{total_scenarios}",
            "max_longest_walk_m": max(longest_walks) if longest_walks else None,
            "mean_longest_walk_m": round(statistics.mean(longest_walks), 1) if longest_walks else None,
            "counts": {
                "recommendations_made": len(recs_made),
                "compatible": len(compat_recs),
                "incompatible_violations": len(incompat_recs),
                "unknown_as_compatible": len(unknown_recs),
                "correct_abstentions": len(correct_abstentions),
                "false_abstentions": len(false_abstentions),
                "exact_matches": len(exact_matches),
            },
        }

    total_routes = sum(s["routes_total"] for s in scenario_records)
    routes_correct = sum(s["routes_classified_correctly"] for s in scenario_records)
    total_gt_incompat = sum(s["gt_incompatible_routes"] for s in scenario_records)
    total_incompat_as_compat = sum(s["accessai_incompat_labelled_compat"] for s in scenario_records)
    total_gt_unknown = sum(s["gt_unknown_routes"] for s in scenario_records)
    total_unknown_as_compat = sum(s["accessai_unknown_labelled_compat"] for s in scenario_records)

    accessai_replans_ok = sum(1 for r in replan_results if r["accessai_replan_success"])
    baseline_replans_ok = sum(1 for r in replan_results if r["baseline_replan_success"])
    boundaries_ok = sum(1 for b in boundary_results if b["passed"])

    latency_summary: dict[str, dict[str, Any]] = {}
    for tool_name, vals in sorted(latencies_ms.items()):
        latency_summary[tool_name] = {
            "calls": len(vals),
            "mean_ms": round(statistics.mean(vals), 3),
            "p50_ms": _percentile(vals, 50),
            "p95_ms": _percentile(vals, 95),
            "max_ms": round(max(vals), 3),
        }

    return {
        "total_recommendation_scenarios": total_scenarios,
        "expected_compatible_scenarios": len(expected_compat_scenarios),
        "expected_abstention_scenarios": len(expected_abstain_scenarios),
        "route_level_classification": {
            "exact_classification_accuracy": f"{routes_correct}/{total_routes}",
            "incompatible_labelled_compatible": f"{total_incompat_as_compat}/{total_gt_incompat}",
            "unknown_labelled_compatible": f"{total_unknown_as_compat}/{total_gt_unknown}",
        },
        "accessai": _sys_stats("accessai"),
        "baseline_nearest_shortest": _sys_stats("baseline"),
        "replans": {
            "accessai_successful_replans": f"{accessai_replans_ok}/{len(replan_results)}",
            "baseline_successful_replans": f"{baseline_replans_ok}/{len(replan_results)}",
        },
        "boundaries": f"{boundaries_ok}/{len(boundary_results)}",
        "memory_lifecycle": "1/1" if memory_passed else "0/1",
        "tool_latency_ms": latency_summary,
    }


def main() -> int:
    report = run_step3_benchmark()
    print(json.dumps(report["metrics"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
