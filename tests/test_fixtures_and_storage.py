"""Tests for fictional fixture counts, coordinate/time consistency, and SQLite CLI."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from app.fixtures import (
    FIXTURE_DESTINATIONS,
    FIXTURE_DISRUPTIONS,
    FIXTURE_REST_SPOTS,
    FIXTURE_ROUTES,
    FIXTURE_TRANSIT_ACCESS_POINTS,
)
from app.geo import estimate_segment_duration_min, haversine_meters
from app.storage import OperationalRepository, get_operational_counts, seed_operational_db


class FixturesAndStorageTests(unittest.TestCase):
    """Verify synthetic fixture scale, fictional labeling, geometry, and SQLite ops."""

    def test_fixture_counts_and_categories(self) -> None:
        self.assertEqual(len(FIXTURE_DESTINATIONS), 20)
        self.assertEqual(len(FIXTURE_TRANSIT_ACCESS_POINTS), 8)
        self.assertEqual(len(FIXTURE_REST_SPOTS), 15)

        categories = {d.category for d in FIXTURE_DESTINATIONS}
        self.assertEqual(
            categories,
            {
                "pharmacy",
                "grocery",
                "restaurant",
                "clinic",
                "public_building",
                "transit_station",
            },
        )

    def test_all_entities_labeled_fictional(self) -> None:
        for d in FIXTURE_DESTINATIONS:
            self.assertTrue(d.is_fictional)
            self.assertIn("Fictional", d.name)
        for tap in FIXTURE_TRANSIT_ACCESS_POINTS:
            self.assertTrue(tap.is_fictional)
            self.assertIn("Fictional", tap.name)
        for rs in FIXTURE_REST_SPOTS:
            self.assertTrue(rs.is_fictional)
            self.assertIn("Fictional", rs.name)
        for disr in FIXTURE_DISRUPTIONS:
            self.assertTrue(disr.is_fictional)
            self.assertIn("Fictional", disr.title)

    def test_coordinates_distances_and_durations_are_internally_consistent(self) -> None:
        rest_ids = {r.rest_id for r in FIXTURE_REST_SPOTS}
        for route in FIXTURE_ROUTES:
            self.assertTrue(route.segments)
            for seg in route.segments:
                # Downtown Toronto coordinate bounding box check.
                self.assertTrue(43.63 <= seg.from_lat <= 43.67)
                self.assertTrue(-79.41 <= seg.from_lon <= -79.36)
                self.assertTrue(43.63 <= seg.to_lat <= 43.67)
                self.assertTrue(-79.41 <= seg.to_lon <= -79.36)

                straight_m = haversine_meters(
                    seg.from_lat, seg.from_lon, seg.to_lat, seg.to_lon
                )
                if seg.mode != "elevator" and straight_m > 10:
                    # Grid route distance must be at least ~straight-line and <= 1.5x straight-line.
                    self.assertGreaterEqual(seg.distance_m, int(straight_m * 0.95))
                    self.assertLessEqual(seg.distance_m, int(straight_m * 1.5) + 15)

                expected_dur = estimate_segment_duration_min(seg.mode, seg.distance_m)
                self.assertAlmostEqual(seg.duration_min, expected_dur, places=1)

                for rs in seg.rest_stops:
                    self.assertIn(rs.rest_id, rest_ids)
                    self.assertGreaterEqual(rs.offset_m, 0)
                    self.assertLessEqual(rs.offset_m, seg.distance_m)

    def test_sqlite_seed_reset_and_cli_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ops_db = Path(tmpdir) / "ops.db"
            prefs_db = Path(tmpdir) / "prefs.db"
            summary = seed_operational_db(ops_db, reset=True)
            self.assertEqual(summary["counts"]["destinations"], 20)
            self.assertEqual(summary["counts"]["transit_access_points"], 8)
            self.assertEqual(summary["counts"]["rest_spots"], 15)

            repo = OperationalRepository(ops_db)
            updated = repo.set_disruption_active("disr_bay_elevator_outage", active=True)
            self.assertIsNotNone(updated)
            assert updated is not None
            self.assertTrue(updated.active)

            # Verify CLI status & reset against temp DB paths via env vars.
            env = dict(os.environ)
            env["ACCESSAI_OPS_DB_PATH"] = str(ops_db)
            env["ACCESSAI_PREFS_DB_PATH"] = str(prefs_db)
            env["ACCESSAI_ADK_SESSION_DB_PATH"] = str(Path(tmpdir) / "sess.db")
            env["ACCESSAI_ADK_MEMORY_DB_PATH"] = str(Path(tmpdir) / "mem.db")

            res = subprocess.run(
                [sys.executable, "-m", "app.db_cli", "reset"],
                capture_output=True,
                text=True,
                check=True,
                env=env,
            )
            payload = json.loads(res.stdout)
            self.assertEqual(payload["status"], "reset_complete")
            counts = get_operational_counts(ops_db)
            self.assertEqual(counts["counts"]["destinations"], 20)
            # After reset, toggleable bay elevator outage is back to inactive.
            reloaded = OperationalRepository(ops_db).list_disruptions(active_only=True)
            self.assertNotIn(
                "disr_bay_elevator_outage", {d.disruption_id for d in reloaded}
            )


if __name__ == "__main__":
    unittest.main()
