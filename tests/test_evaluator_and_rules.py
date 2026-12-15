"""Tests for deterministic walking/bench rules, 3-way classification, return trips, and replanning."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.clock import DemoClock
from app.evaluator import compare_replan, evaluate_journey, rank_evaluated_routes
from app.models import (
    CompatibilityStatus,
    MandatoryConstraints,
    MobilityNeedProfile,
    MobilityPreferences,
)
from app.storage import OperationalRepository, seed_operational_db


class EvaluatorAndRulesTests(unittest.TestCase):
    """Verify core mobility math, classification boundaries, return journeys, and replanning."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.ops_db = Path(self._tmpdir.name) / "ops.db"
        seed_operational_db(self.ops_db, reset=True)
        self.repo = OperationalRepository(self.ops_db)
        self.clock = DemoClock("2026-12-15T10:30:00-05:00")

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_consecutive_walking_segments_accumulate_without_boundary_reset(self) -> None:
        # rt_front_bakehouse_walk_chain has two consecutive outdoor walk segments
        # (~210m + ~195m + 10m approach = ~415m) and its only bench is disrupted!
        profile = MobilityNeedProfile(
            mandatory=MandatoryConstraints(
                step_free_required=True,
                max_continuous_walk_m=300,
            )
        )
        res = evaluate_journey(
            repo=self.repo,
            route_id="rt_front_bakehouse_walk_chain",
            profile=profile,
            clock=self.clock,
        )
        self.assertEqual(res["status"], CompatibilityStatus.INCOMPATIBLE.value)
        metrics = res["outbound"]["metrics"]
        # Even though each individual segment is < 250m, accumulated walk exceeds 300m.
        self.assertGreater(metrics["longest_uninterrupted_walk_m"], 300)
        self.assertEqual(
            metrics["final_stretch_after_last_bench_m"],
            metrics["total_walk_m"],
        )
        self.assertTrue(res["outbound"]["unavailable_rests"])

    def test_distance_after_last_bench_is_enforced(self) -> None:
        # rt_harbour_pharma_streetcar has a bench at the stop (0m), then 270m walk + 10m approach = 280m.
        profile_300 = MobilityNeedProfile(
            mandatory=MandatoryConstraints(
                step_free_required=True, max_continuous_walk_m=300
            )
        )
        res_300 = evaluate_journey(
            repo=self.repo,
            route_id="rt_harbour_pharma_streetcar",
            profile=profile_300,
            clock=self.clock,
        )
        self.assertEqual(res_300["status"], CompatibilityStatus.COMPATIBLE.value)
        self.assertEqual(
            res_300["outbound"]["metrics"]["final_stretch_after_last_bench_m"], 280
        )

        # Lowering continuous limit to 250m makes the post-last-bench 280m stretch INCOMPATIBLE.
        profile_250 = MobilityNeedProfile(
            mandatory=MandatoryConstraints(
                step_free_required=True, max_continuous_walk_m=250
            )
        )
        res_250 = evaluate_journey(
            repo=self.repo,
            route_id="rt_harbour_pharma_streetcar",
            profile=profile_250,
            clock=self.clock,
        )
        self.assertEqual(res_250["status"], CompatibilityStatus.INCOMPATIBLE.value)

    def test_total_and_continuous_walking_limits_tracked_separately(self) -> None:
        # "I can walk 1 km in total but only 200 m before I need a seat"
        profile_ok = MobilityNeedProfile(
            mandatory=MandatoryConstraints(
                step_free_required=True,
                max_total_walk_m=1000,
                max_continuous_walk_m=200,
            )
        )
        ok_res = evaluate_journey(
            repo=self.repo,
            route_id="rt_concourse_pharma_indoor_elev",
            profile=profile_ok,
            clock=self.clock,
        )
        self.assertEqual(ok_res["status"], CompatibilityStatus.COMPATIBLE.value)
        self.assertLessEqual(ok_res["outbound"]["metrics"]["total_walk_m"], 1000)
        self.assertLessEqual(
            ok_res["outbound"]["metrics"]["longest_uninterrupted_walk_m"], 200
        )

        # Tight total limit (400m) rejects indoor route (~515m) even though continuous stretch is 190m <= 200m.
        profile_tight_total = MobilityNeedProfile(
            mandatory=MandatoryConstraints(
                step_free_required=True,
                max_total_walk_m=400,
                max_continuous_walk_m=200,
            )
        )
        tight_res = evaluate_journey(
            repo=self.repo,
            route_id="rt_concourse_pharma_indoor_elev",
            profile=profile_tight_total,
            clock=self.clock,
        )
        self.assertEqual(tight_res["status"], CompatibilityStatus.INCOMPATIBLE.value)

    def test_three_way_classification_unknown_vs_incompatible_vs_compatible(self) -> None:
        profile = MobilityNeedProfile(
            mandatory=MandatoryConstraints(
                step_free_required=True,
                wheelchair_required=True,
                max_continuous_walk_m=300,
            )
        )
        # Stale/missing evidence -> UNKNOWN (never COMPATIBLE!)
        unknown_stale = evaluate_journey(
            repo=self.repo,
            route_id="rt_queen_pharma_streetcar",
            profile=profile,
            clock=self.clock,
        )
        self.assertEqual(unknown_stale["status"], CompatibilityStatus.UNKNOWN.value)
        self.assertTrue(unknown_stale["outbound"]["facts_to_verify"])

        # Conflicting ramp evidence -> UNKNOWN
        unknown_conflict = evaluate_journey(
            repo=self.repo,
            route_id="rt_dundas_market_subway",
            profile=profile,
            clock=self.clock,
        )
        self.assertEqual(unknown_conflict["status"], CompatibilityStatus.UNKNOWN.value)
        self.assertTrue(unknown_conflict["outbound"]["facts_to_verify"])

        # Narrow 74cm doorway + step -> INCOMPATIBLE
        incompat_door = evaluate_journey(
            repo=self.repo,
            route_id="rt_spadina_lantern_streetcar",
            profile=profile,
            clock=self.clock,
        )
        self.assertEqual(incompat_door["status"], CompatibilityStatus.INCOMPATIBLE.value)

        # Steep 9.2% ramp fails max_slope_percent=6.0 even though step-free!
        slope_profile = MobilityNeedProfile(
            mandatory=MandatoryConstraints(
                step_free_required=True, max_slope_percent=6.0
            )
        )
        incompat_slope = evaluate_journey(
            repo=self.repo,
            route_id="rt_harbour_pavilion_streetcar",
            profile=slope_profile,
            clock=self.clock,
        )
        self.assertEqual(incompat_slope["status"], CompatibilityStatus.INCOMPATIBLE.value)

    def test_accessible_washroom_missing_triggers_unknown_only_when_required(self) -> None:
        # Remove utility bench disruption so walking passes; Front Street Bakehouse has washroom=None.
        self.repo.set_disruption_active("disr_front_bench_removed", active=False)
        no_washroom_req = MobilityNeedProfile(
            mandatory=MandatoryConstraints(
                step_free_required=True,
                accessible_washroom_required=False,
            )
        )
        ok_res = evaluate_journey(
            repo=self.repo,
            route_id="rt_front_bakehouse_walk_chain",
            profile=no_washroom_req,
            clock=self.clock,
        )
        self.assertEqual(ok_res["status"], CompatibilityStatus.COMPATIBLE.value)

        washroom_req = MobilityNeedProfile(
            mandatory=MandatoryConstraints(
                step_free_required=True,
                accessible_washroom_required=True,
            )
        )
        unk_res = evaluate_journey(
            repo=self.repo,
            route_id="rt_front_bakehouse_walk_chain",
            profile=washroom_req,
            clock=self.clock,
        )
        self.assertEqual(unk_res["status"], CompatibilityStatus.UNKNOWN.value)
        self.assertTrue(
            any("washroom" in f.lower() for f in unk_res["outbound"]["facts_to_verify"])
        )

    def test_opening_hours_arrival_deadline_and_separate_return_journey(self) -> None:
        profile = MobilityNeedProfile(
            mandatory=MandatoryConstraints(step_free_required=True)
        )
        # University Walk-In Clinic closes at 16:00 -> departing at 15:55 arrives after 16:00 -> INCOMPATIBLE.
        late_clinic = evaluate_journey(
            repo=self.repo,
            route_id="rt_univ_walkin_subway",
            profile=profile,
            departure_iso="2026-12-15T15:55:00-05:00",
            clock=self.clock,
        )
        self.assertEqual(late_clinic["status"], CompatibilityStatus.INCOMPATIBLE.value)
        self.assertTrue(
            any("closed" in r.lower() for r in late_clinic["outbound"]["blocking_reasons"])
        )

        # Return journey elevator schedule check: King Station elevator closes at 22:30.
        # Outbound at 21:15 is COMPATIBLE, but return at 22:45 is INCOMPATIBLE!
        round_trip = evaluate_journey(
            repo=self.repo,
            route_id="rt_king_station_indoor",
            profile=profile,
            departure_iso="2026-12-15T21:15:00-05:00",
            evaluate_return=True,
            return_departure_iso="2026-12-15T22:45:00-05:00",
            clock=self.clock,
        )
        self.assertEqual(round_trip["outbound"]["status"], CompatibilityStatus.COMPATIBLE.value)
        self.assertEqual(
            round_trip["return_journey"]["status"], CompatibilityStatus.INCOMPATIBLE.value
        )
        self.assertEqual(round_trip["status"], CompatibilityStatus.INCOMPATIBLE.value)

        # Return deadline check: return arrives after tight return_deadline_iso -> INCOMPATIBLE.
        deadline_profile = MobilityNeedProfile(
            mandatory=MandatoryConstraints(
                step_free_required=True,
                return_deadline_iso="2026-12-15T11:30:00-05:00",
            )
        )
        missed_return = evaluate_journey(
            repo=self.repo,
            route_id="rt_ref_library_bus",
            profile=deadline_profile,
            departure_iso="2026-12-15T10:30:00-05:00",
            evaluate_return=True,
            return_departure_iso="2026-12-15T11:25:00-05:00",
            clock=self.clock,
        )
        self.assertEqual(missed_return["outbound"]["status"], CompatibilityStatus.COMPATIBLE.value)
        self.assertEqual(
            missed_return["return_journey"]["status"], CompatibilityStatus.INCOMPATIBLE.value
        )
        self.assertEqual(missed_return["status"], CompatibilityStatus.INCOMPATIBLE.value)

    def test_replanning_snow_indoor_preference_and_no_route_fallbacks(self) -> None:
        pharma_routes = [
            "rt_king_pharma_front",
            "rt_king_pharma_rear",
            "rt_concourse_pharma_indoor_elev",
            "rt_concourse_pharma_surface_bus",
            "rt_harbour_pharma_streetcar",
            "rt_queen_pharma_streetcar",
        ]
        # Scenario A: "I prefer indoor routes, but I must avoid stairs" + snowstorm!
        self.repo.set_disruption_active("disr_winter_snowstorm", active=True)
        snow_profile = MobilityNeedProfile(
            mandatory=MandatoryConstraints(
                step_free_required=True,
                max_continuous_walk_m=300,
                avoid_severe_weather_barriers=True,
            ),
            preferences=MobilityPreferences(prefer_indoor=True),
        )
        snow_evals = [
            evaluate_journey(
                repo=self.repo, route_id=rid, profile=snow_profile, clock=self.clock
            )
            for rid in pharma_routes
        ]
        snow_ranked = rank_evaluated_routes(snow_evals, snow_profile.preferences)
        self.assertEqual(
            snow_ranked["summary"]["top_recommendation_route_id"],
            "rt_concourse_pharma_indoor_elev",
        )
        # Outdoor bus & streetcar routes are blocked by snowstorm.
        self.assertEqual(snow_ranked["summary"]["compatible_count"], 1)

        # Scenario B: Combine snowstorm + Bay elevator outage -> NO qualifying route!
        self.repo.set_disruption_active("disr_bay_elevator_outage", active=True)
        no_route_evals = [
            evaluate_journey(
                repo=self.repo, route_id=rid, profile=snow_profile, clock=self.clock
            )
            for rid in pharma_routes
        ]
        no_route_ranked = rank_evaluated_routes(no_route_evals, snow_profile.preferences)
        self.assertEqual(no_route_ranked["summary"]["compatible_count"], 0)
        self.assertIsNone(no_route_ranked["summary"]["top_recommendation_route_id"])
        self.assertTrue(no_route_ranked["fallback_options_to_investigate"])
        diff = compare_replan(snow_ranked, no_route_ranked)
        self.assertTrue(diff["recommendation_changed"])
        self.assertIsNone(diff["new_top_route_id"])


if __name__ == "__main__":
    unittest.main()
