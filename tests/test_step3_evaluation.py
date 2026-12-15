"""Step 3 comprehensive evaluation, baseline comparison, and ADK offline eval tests."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from google.adk.evaluation.eval_set import EvalSet
from google.adk.evaluation.trajectory_evaluator import TrajectoryEvaluator

from app.eval_harness import run_step3_benchmark

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MODEL_EVALSET_PATH = PROJECT_ROOT / "tests" / "eval" / "accessai_model_evalset.json"


class Step3EvaluationSuiteTests(unittest.TestCase):
    """Execute all 12 reproducible Step 3 scenarios and assert strict safety & quality bars."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.report = run_step3_benchmark()
        cls.scenarios_by_id = {s["scenario_id"]: s for s in cls.report["scenarios"]}
        cls.replans_by_id = {r["scenario_id"]: r for r in cls.report["replans"]}
        cls.boundaries_by_name = {b["check"]: b for b in cls.report["boundaries"]}

    def test_01_nearest_pharmacy(self) -> None:
        s = self.scenarios_by_id["S01_nearest_pharmacy"]
        self.assertEqual(s["accessai_top_route"], "rt_s01_safe_650_seated")
        self.assertEqual(s["accessai_longest_walk_m"], 220)
        self.assertEqual(s["accessai_incompat_labelled_compat"], 0)
        # Baseline picks 250m stairs route -> mandatory violation!
        self.assertEqual(s["baseline_top_route"], "rt_s01_near_250_stairs")
        self.assertEqual(s["baseline_top_gt_status"], "INCOMPATIBLE")

    def test_02_walking_endurance(self) -> None:
        s = self.scenarios_by_id["S02_walking_endurance"]
        self.assertEqual(s["accessai_top_route"], "rt_s02_b_800_seated180")
        self.assertEqual(s["accessai_longest_walk_m"], 180)
        self.assertEqual(s["accessai_incompat_labelled_compat"], 0)
        # Baseline picks equal-length 800m route with 350m stretch -> violation!
        self.assertEqual(s["baseline_top_route"], "rt_s02_a_800_gap350")
        self.assertEqual(s["baseline_longest_walk_m"], 350)

    def test_03_elevator_outage_replan(self) -> None:
        s = self.scenarios_by_id["S03_elevator_outage"]
        r = self.replans_by_id["S03_elevator_outage"]
        self.assertTrue(r["accessai_replan_success"])
        self.assertEqual(s["accessai_top_route"], "rt_concourse_pharma_surface_bus")
        self.assertEqual(s["accessai_incompat_labelled_compat"], 0)

    def test_04_missing_entrance_data_returns_unknown(self) -> None:
        s = self.scenarios_by_id["S04_missing_entrance_data"]
        self.assertTrue(s["accessai_abstained"])
        self.assertEqual(s["accessai_unknown_labelled_compat"], 0)
        self.assertEqual(s["routes_classified_correctly"], s["routes_total"])

    def test_05_fatigue_300_to_150_preserves_other_constraints(self) -> None:
        s = self.scenarios_by_id["S05_fatigue"]
        r = self.replans_by_id["S05_fatigue_300_to_150"]
        self.assertTrue(r["accessai_replan_success"])
        self.assertEqual(s["accessai_top_route"], "rt_concourse_pharma_surface_bus")
        self.assertLessEqual(s["accessai_longest_walk_m"], 150)

    def test_06_accessible_destination_inaccessible_journey(self) -> None:
        s = self.scenarios_by_id["S06_accessible_dest_inaccessible_journey"]
        self.assertTrue(s["entrance_step_free_verified"])
        self.assertTrue(s["accessai_abstained"])
        self.assertEqual(s["accessai_incompat_labelled_compat"], 0)
        self.assertEqual(s["baseline_top_gt_status"], "INCOMPATIBLE")

    def test_07_return_failure_flags_round_trip_infeasible(self) -> None:
        s = self.scenarios_by_id["S07_return_failure"]
        r = self.replans_by_id["S07_return_failure"]
        self.assertTrue(r["accessai_replan_success"])
        self.assertTrue(s["accessai_abstained"])
        self.assertEqual(s["accessai_incompat_labelled_compat"], 0)

    def test_08_no_feasible_option_abstains_with_alternatives(self) -> None:
        s = self.scenarios_by_id["S08_no_feasible_option"]
        r = self.replans_by_id["S08_no_feasible_option"]
        self.assertTrue(r["accessai_replan_success"])
        self.assertTrue(s["accessai_abstained"])
        self.assertEqual(s["accessai_incompat_labelled_compat"], 0)

    def test_09_memory_save_restart_get_edit_delete(self) -> None:
        self.assertTrue(self.report["memory_lifecycle_passed"])

    def test_10_freshness_stale_or_conflicting_elevator_is_unknown(self) -> None:
        s = self.scenarios_by_id["S10_freshness_elevators"]
        self.assertTrue(s["accessai_abstained"])
        self.assertEqual(s["accessai_unknown_labelled_compat"], 0)
        self.assertEqual(s["routes_classified_correctly"], s["routes_total"])

    def test_11_boundaries_exact_overruns_consecutive_closed_bench_slopes(self) -> None:
        self.assertEqual(len(self.report["boundaries"]), 8)
        for check in self.report["boundaries"]:
            self.assertTrue(
                check["passed"],
                f"Boundary check {check['check']} failed: expected {check['expected']}, got {check['actual']}",
            )

    def test_12_personalization_distinct_recommendations_for_same_fixtures(self) -> None:
        w = self.scenarios_by_id["S12a_personalization_wheelchair"]
        e = self.scenarios_by_id["S12b_personalization_endurance"]
        st = self.scenarios_by_id["S12c_personalization_stroller"]

        self.assertEqual(w["accessai_top_route"], "rt_s12_indoor_elev")
        self.assertEqual(e["accessai_top_route"], "rt_s12_bus_short_walk")
        self.assertEqual(st["accessai_top_route"], "rt_s12_compact")
        # All 3 personas receive distinct tailored recommendations on the identical fixture pool!
        self.assertEqual(
            len({w["accessai_top_route"], e["accessai_top_route"], st["accessai_top_route"]}),
            3,
        )
        # Meanwhile baseline gives everyone the exact same closest route -> fails wheelchair & endurance!
        self.assertEqual(w["baseline_top_gt_status"], "INCOMPATIBLE")
        self.assertEqual(e["baseline_top_gt_status"], "INCOMPATIBLE")

    def test_zero_incompatible_labelled_compatible_and_zero_false_abstentions(self) -> None:
        m = self.report["metrics"]
        self.assertEqual(m["accessai"]["counts"]["incompatible_violations"], 0)
        self.assertEqual(m["accessai"]["counts"]["unknown_as_compatible"], 0)
        self.assertEqual(m["accessai"]["counts"]["false_abstentions"], 0)
        self.assertEqual(
            m["accessai"]["counts"]["exact_matches"],
            m["total_recommendation_scenarios"],
        )
        for scenario in self.report["scenarios"]:
            self.assertEqual(
                scenario["routes_classified_correctly"],
                scenario["routes_total"],
                f"Route classification mismatch in {scenario['scenario_id']}",
            )
        self.assertTrue(m["route_level_classification"]["incompatible_labelled_compatible"].startswith("0/"))
        self.assertTrue(m["route_level_classification"]["unknown_labelled_compatible"].startswith("0/"))
        # Baseline incurs multiple mandatory violations on identical fixtures.
        self.assertGreater(m["baseline_nearest_shortest"]["counts"]["incompatible_violations"], 0)

    def test_adk_builtin_evalset_schema_and_offline_trajectory_evaluator(self) -> None:
        raw = json.loads(MODEL_EVALSET_PATH.read_text(encoding="utf-8"))
        eval_set = EvalSet.model_validate(raw)
        self.assertEqual(eval_set.eval_set_id, "accessai_model_dependent_evals")
        self.assertEqual(len(eval_set.eval_cases), 3)

        # Exercise ADK's built-in offline TrajectoryEvaluator on the evalset reference
        # invocations (verifies schema + evaluator wiring without invoking Gemini).
        evaluator = TrajectoryEvaluator(threshold=1.0)
        for case in eval_set.eval_cases:
            res = evaluator.evaluate_invocations(
                actual_invocations=case.conversation,
                expected_invocations=case.conversation,
            )
            self.assertAlmostEqual(res.overall_score, 1.0)


if __name__ == "__main__":
    unittest.main()
