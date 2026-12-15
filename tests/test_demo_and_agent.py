"""Tests for the 4-turn offline direct-tool demo and ADK v2 access_ai_agent setup."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from google.adk.runners import InMemoryRunner
from google.adk.tools import FunctionTool
from google.genai import types

from app.agent import app, root_agent
from app.config import PROJECT_ROOT
from app.demo import run_demo_conversation
from app.providers import (
    OperationalDataStore,
    PreferenceMemoryStore,
    describe_active_providers,
)
from app.storage import OperationalRepository, PreferencesRepository
from app.tools import configure_tool_runtime, reset_tool_runtime


class DemoAndAgentTests(unittest.IsolatedAsyncioTestCase):
    """Verify the 4-turn demo conversation and the Gemini-disabled ADK v2 agent."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmpdir.name)
        self._prev_env = {
            k: os.environ.get(k)
            for k in (
                "ACCESSAI_ENABLE_GEMINI",
                "ACCESSAI_OPS_DB_PATH",
                "ACCESSAI_PREFS_DB_PATH",
                "ACCESSAI_ADK_SESSION_DB_PATH",
                "ACCESSAI_ADK_MEMORY_DB_PATH",
            )
        }
        os.environ["ACCESSAI_ENABLE_GEMINI"] = "false"
        os.environ["ACCESSAI_OPS_DB_PATH"] = str(self.tmp / "ops.db")
        os.environ["ACCESSAI_PREFS_DB_PATH"] = str(self.tmp / "prefs.db")
        os.environ["ACCESSAI_ADK_SESSION_DB_PATH"] = str(self.tmp / "sess.db")
        os.environ["ACCESSAI_ADK_MEMORY_DB_PATH"] = str(self.tmp / "mem.db")
        reset_tool_runtime()

    def tearDown(self) -> None:
        reset_tool_runtime()
        for key, value in self._prev_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmpdir.cleanup()

    def test_agent_architecture_matches_step2_requirements(self) -> None:
        self.assertEqual(root_agent.name, "access_ai_agent")
        self.assertEqual(app.name, "app")
        # Simple single-agent design: no sub-agents.
        self.assertFalse(root_agent.sub_agents)
        tool_names = [
            t.name if isinstance(t, FunctionTool) else getattr(t, "__name__", str(t))
            for t in root_agent.tools
        ]
        self.assertEqual(
            tool_names,
            [
                "find_nearby_destinations",
                "get_accessibility_details",
                "get_candidate_routes",
                "evaluate_route_accessibility",
                "check_disruptions",
                "manage_mobility_preferences",
            ],
        )
        # Verify ADK generates clean tool declarations for all 6 functions.
        for fn in root_agent.tools:
            ft = fn if isinstance(fn, FunctionTool) else FunctionTool(fn)
            decl = ft._get_declaration()
            self.assertIsNotNone(decl)
            assert decl is not None
            self.assertNotIn(
                "tool_context", (decl.parameters_json_schema or {}).get("properties", {})
            )

    async def test_gemini_disabled_callback_blocks_cloud_calls_offline(self) -> None:
        runner = InMemoryRunner(app=app)
        session = await runner.session_service.create_session(
            app_name=app.name, user_id="offline_user"
        )
        msg = types.Content(
            role="user",
            parts=[types.Part.from_text(text="Find a pharmacy within 2 km.")],
        )
        texts: list[str] = []
        async for event in runner.run_async(
            user_id=session.user_id,
            session_id=session.id,
            new_message=msg,
        ):
            if event.content and event.content.parts:
                for p in event.content.parts:
                    if getattr(p, "text", None):
                        texts.append(p.text)
        await runner.close()

        combined = "\n".join(texts)
        self.assertIn("ACCESSAI_ENABLE_GEMINI=false", combined)

    def test_four_turn_demonstration_conversation(self) -> None:
        configure_tool_runtime(
            ops_db_path=self.tmp / "ops.db",
            prefs_db_path=self.tmp / "prefs.db",
        )
        report = run_demo_conversation(reset_db=True, user_id="demo_test_user")
        self.assertEqual(report["execution_mode"], "offline_direct_tool_demo")
        self.assertFalse(report["gemini_enabled"])

        # Turn 1: Concourse Health Pharmacy (indoor elevator) ranked #1; Queen West UNKNOWN; King Corner INCOMPATIBLE.
        e1 = report["turn_1"]["evaluation"]
        self.assertEqual(
            e1["summary"]["top_recommendation_route_id"],
            "rt_concourse_pharma_indoor_elev",
        )
        self.assertEqual(e1["summary"]["compatible_count"], 3)
        self.assertEqual(e1["summary"]["unknown_count"], 1)
        self.assertEqual(e1["summary"]["incompatible_count"], 2)

        # Turn 2: Closest pharmacy is King Corner Apothecary; both routes INCOMPATIBLE (steps + alley closure).
        self.assertEqual(
            report["turn_2"]["closest_pharmacy"]["destination_id"],
            "dest_pharma_king_corner",
        )
        self.assertEqual(report["turn_2"]["evaluation"]["summary"]["compatible_count"], 0)
        self.assertEqual(report["turn_2"]["evaluation"]["summary"]["incompatible_count"], 2)

        # Turn 3: Elevator outage switches top recommendation to no-elevator surface bus route!
        diff3 = report["turn_3"]["replan_explanation"]
        self.assertTrue(diff3["recommendation_changed"])
        self.assertEqual(diff3["previous_top_route_id"], "rt_concourse_pharma_indoor_elev")
        self.assertEqual(diff3["new_top_route_id"], "rt_concourse_pharma_surface_bus")

        # Turn 4: Consent gate enforced, 250m preference persisted, and Harbourfront (280m stretch) now excluded!
        self.assertEqual(
            report["turn_4"]["permission_gate_result"]["status"], "permission_required"
        )
        self.assertEqual(report["turn_4"]["saved_after_explicit_consent"]["status"], "saved")
        self.assertEqual(
            report["turn_4"]["retrieved_from_sqlite"]["preferences"]["max_continuous_walk_m"],
            250,
        )
        e4 = report["turn_4"]["recomputed_with_saved_250m_limit"]
        self.assertEqual(e4["summary"]["compatible_count"], 1)
        self.assertEqual(
            e4["summary"]["top_recommendation_route_id"],
            "rt_concourse_pharma_surface_bus",
        )
        harbour_incompat = [
            x for x in e4["incompatible"] if x["destination_id"] == "dest_pharma_harbour"
        ]
        self.assertEqual(len(harbour_incompat), 1)

    def test_provider_boundaries_and_env_template_keep_offline_defaults(self) -> None:
        summary = describe_active_providers().to_dict()
        self.assertEqual(summary["mode"], "offline_local")
        self.assertEqual(summary["model_provider"], "disabled_offline")
        self.assertEqual(summary["operational_store"], "sqlite_local")

        ops_repo = OperationalRepository(self.tmp / "ops.db")
        prefs_repo = PreferencesRepository(self.tmp / "prefs.db")
        self.assertIsInstance(ops_repo, OperationalDataStore)
        self.assertIsInstance(prefs_repo, PreferenceMemoryStore)

        env_example = (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8")
        active_lines = [
            line.strip()
            for line in env_example.splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        self.assertIn("ACCESSAI_ENABLE_GEMINI=false", active_lines)
        # All official Google / cloud / API key vars must remain commented out by default.
        for forbidden_active in (
            "GEMINI_API_KEY=",
            "GOOGLE_API_KEY=",
            "GOOGLE_GENAI_USE_VERTEXAI=",
            "GOOGLE_CLOUD_PROJECT=",
            "ACCESSAI_MAPS_API_KEY=",
            "ACCESSAI_METROLINX_API_KEY=",
        ):
            self.assertFalse(
                any(line.startswith(forbidden_active) for line in active_lines),
                f"{forbidden_active} must stay commented out in .env.example for offline default",
            )


if __name__ == "__main__":
    unittest.main()
