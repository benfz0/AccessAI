"""Independent tests for all 6 ADK tools and local SQLite preference/session/memory persistence."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.agent import create_local_runner
from app.clock import DemoClock
from app.config import RuntimeConfig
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


class IndependentToolsAndMemoryTests(unittest.IsolatedAsyncioTestCase):
    """Test each of the 6 tools independently plus SQLite persistence & ADK memory."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmpdir.name)
        self.ops_db = self.tmp / "ops.db"
        self.prefs_db = self.tmp / "prefs.db"
        self.clock = DemoClock("2026-12-15T10:30:00-05:00")
        seed_operational_db(self.ops_db, reset=True)
        configure_tool_runtime(
            ops_db_path=self.ops_db,
            prefs_db_path=self.prefs_db,
            clock=self.clock,
        )

    def tearDown(self) -> None:
        reset_tool_runtime()
        self._tmpdir.cleanup()

    def test_1_find_nearby_destinations(self) -> None:
        res = find_nearby_destinations(
            origin="origin_union_commons",
            category="pharmacy",
            radius_m=2000,
            only_open=True,
        )
        self.assertEqual(res["status"], "ok")
        self.assertTrue(res["is_fictional"])
        self.assertEqual(len(res["destinations"]), 4)
        self.assertEqual(
            res["destinations"][0]["destination_id"], "dest_pharma_king_corner"
        )
        bad = find_nearby_destinations(category="unknown_cat", radius_m=500)
        self.assertEqual(bad["status"], "invalid_input")

    def test_2_get_accessibility_details(self) -> None:
        king = get_accessibility_details("dest_pharma_king_corner")
        self.assertEqual(king["status"], "ok")
        self.assertTrue(king["has_alternative_entrance"])
        self.assertEqual(len(king["entrances"]), 2)
        self.assertTrue(king["active_disruptions"])

        queen = get_accessibility_details("dest_pharma_queen_west")
        self.assertEqual(queen["status"], "ok")
        self.assertTrue(queen["is_stale"])
        self.assertIn("accessible_washroom", queen["missing_information"])

    def test_3_get_candidate_routes(self) -> None:
        res = get_candidate_routes("dest_pharma_concourse")
        self.assertEqual(res["status"], "ok")
        self.assertEqual(len(res["routes"]), 2)
        route_ids = {r["route_id"] for r in res["routes"]}
        self.assertEqual(
            route_ids,
            {"rt_concourse_pharma_indoor_elev", "rt_concourse_pharma_surface_bus"},
        )
        # Verify ordered segments carry required accessibility metadata.
        first_route = res["routes"][0]
        self.assertTrue(first_route["segments"])
        seg = first_route["segments"][0]
        for field in ("distance_m", "duration_min", "mode", "has_stairs", "max_slope_percent", "indoor", "evidence_quality"):
            self.assertIn(field, seg)

    def test_4_evaluate_route_accessibility_and_live_refresh(self) -> None:
        initial = evaluate_route_accessibility(
            category="pharmacy",
            radius_m=2000,
            step_free_required=True,
            max_continuous_walk_m=300,
        )
        self.assertEqual(initial["status"], "ok")
        self.assertEqual(
            initial["summary"]["top_recommendation_route_id"],
            "rt_concourse_pharma_indoor_elev",
        )
        self.assertEqual(initial["summary"]["unknown_count"], 1)

        # Mutate operational SQLite directly and verify live refresh immediately changes output.
        OperationalRepository(self.ops_db).set_disruption_active(
            "disr_bay_elevator_outage", active=True
        )
        after_outage = evaluate_route_accessibility(
            category="pharmacy",
            radius_m=2000,
            step_free_required=True,
            max_continuous_walk_m=300,
        )
        self.assertEqual(
            after_outage["summary"]["top_recommendation_route_id"],
            "rt_concourse_pharma_surface_bus",
        )

    def test_5_check_disruptions(self) -> None:
        baseline = check_disruptions(active_only=True)
        self.assertEqual(baseline["status"], "ok")
        self.assertEqual(baseline["count"], 3)
        king_only = check_disruptions(destination_id="dest_pharma_king_corner")
        self.assertEqual(king_only["count"], 1)
        self.assertEqual(
            king_only["disruptions"][0]["disruption_id"], "disr_king_alley_closure"
        )

    def test_6_manage_mobility_preferences_consent_and_restart_persistence(self) -> None:
        # Must refuse write without explicit consent.
        denied = manage_mobility_preferences(
            action="save",
            user_id="alice",
            consent_granted=False,
            max_continuous_walk_m=250,
        )
        self.assertEqual(denied["status"], "permission_required")
        self.assertEqual(
            manage_mobility_preferences(action="get", user_id="alice")["status"],
            "not_found",
        )

        # Save with explicit permission.
        saved = manage_mobility_preferences(
            action="save",
            user_id="alice",
            consent_granted=True,
            step_free_required=True,
            max_continuous_walk_m=250,
        )
        self.assertEqual(saved["status"], "saved")

        # Simulate restart by opening a brand new PreferencesRepository against the same SQLite file.
        restarted_record = PreferencesRepository(self.prefs_db).get("alice")
        self.assertIsNotNone(restarted_record)
        assert restarted_record is not None
        self.assertEqual(restarted_record["preferences"]["max_continuous_walk_m"], 250)

        # Edit existing preference with explicit permission.
        edited = manage_mobility_preferences(
            action="edit",
            user_id="alice",
            consent_granted=True,
            prefer_indoor=True,
        )
        self.assertEqual(edited["status"], "updated")
        self.assertTrue(edited["preferences"]["prefer_indoor"])
        self.assertEqual(edited["preferences"]["max_continuous_walk_m"], 250)

        # Delete preference cleanly.
        deleted = manage_mobility_preferences(action="delete", user_id="alice")
        self.assertEqual(deleted["status"], "deleted")
        self.assertEqual(
            manage_mobility_preferences(action="get", user_id="alice")["status"],
            "not_found",
        )

    async def test_adk_sqlite_session_and_memory_persistence(self) -> None:
        cfg = RuntimeConfig(
            enable_gemini=False,
            ops_db_path=self.ops_db,
            prefs_db_path=self.prefs_db,
            adk_session_db_path=self.tmp / "adk_sessions.db",
            adk_memory_db_path=self.tmp / "adk_memory.db",
        )
        runner1 = create_local_runner(cfg)
        sess = await runner1.session_service.create_session(
            app_name="app",
            user_id="local_tester",
            state={"user:mobility_preferences": {"max_continuous_walk_m": 250}},
        )
        await runner1.memory_service.add_session_to_memory(sess)
        await runner1.close()

        # Re-open fresh Runner against the same SQLite files (simulating restart).
        runner2 = create_local_runner(cfg)
        reloaded = await runner2.session_service.get_session(
            app_name="app", user_id="local_tester", session_id=sess.id
        )
        self.assertIsNotNone(reloaded)
        assert reloaded is not None
        self.assertEqual(
            reloaded.state["user:mobility_preferences"]["max_continuous_walk_m"], 250
        )
        await runner2.close()


if __name__ == "__main__":
    unittest.main()
