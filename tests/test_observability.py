"""Tests for Step 6 lightweight local observability, privacy redaction, ADK tracing & reset.

Uses only Python stdlib ``unittest`` and existing ADK v2 types already in ``.venv``.
Zero external monitoring services, zero cloud calls, zero extra packages.
"""

from __future__ import annotations

import http.client
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from google.adk.models.llm_response import LlmResponse
from google.adk.runners import InMemoryRunner
from google.genai import types

from app.agent import app
from app.clock import reset_demo_time
from app.config import DEFAULT_DEMO_NOW_ISO, PROJECT_ROOT
from app.observability import (
    AccessAILocalObservabilityPlugin,
    LocalObservabilityStore,
    get_observability_store,
    pseudonymize_id,
    sanitize_payload,
)
from app.providers import ObservabilitySink
from app.web_server import EXAMPLE_PRESETS, create_server, execute_plan_request


class LocalObservabilityTests(unittest.IsolatedAsyncioTestCase):
    """Verify privacy redaction, strategy metrics, 7-stage trace, ADK plugin, and reset."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self._orig_env = {
            k: os.environ.get(k)
            for k in (
                "ACCESSAI_OPS_DB_PATH",
                "ACCESSAI_PREFS_DB_PATH",
                "ACCESSAI_ADK_SESSION_DB_PATH",
                "ACCESSAI_ADK_MEMORY_DB_PATH",
                "ACCESSAI_OBSERVABILITY_LOG_PATH",
                "ACCESSAI_ENABLE_GEMINI",
            )
        }
        os.environ["ACCESSAI_OPS_DB_PATH"] = str(self.tmp / "ops.db")
        os.environ["ACCESSAI_PREFS_DB_PATH"] = str(self.tmp / "prefs.db")
        os.environ["ACCESSAI_ADK_SESSION_DB_PATH"] = str(self.tmp / "sessions.db")
        os.environ["ACCESSAI_ADK_MEMORY_DB_PATH"] = str(self.tmp / "memory.db")
        os.environ["ACCESSAI_OBSERVABILITY_LOG_PATH"] = str(self.tmp / "obs.jsonl")
        os.environ["ACCESSAI_ENABLE_GEMINI"] = "false"
        reset_demo_time(DEFAULT_DEMO_NOW_ISO)
        get_observability_store().reset(clear_log_file=True)

    def tearDown(self) -> None:
        get_observability_store().reset(clear_log_file=True)
        reset_demo_time(DEFAULT_DEMO_NOW_ISO)
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def test_privacy_redaction_and_gitignore_exclusion(self) -> None:
        gitignore = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("logs/", gitignore)
        self.assertIn("*.jsonl", gitignore)
        self.assertIn("*.log", gitignore)

        store = LocalObservabilityStore()
        self.assertIsInstance(store, ObservabilitySink)

        pseudo = pseudonymize_id("alice.real.user@example.com", prefix="sess", salt="unit-salt")
        self.assertTrue(pseudo.startswith("sess_"))
        self.assertNotIn("alice", pseudo)

        dirty = {
            "user_id": "alice_real_name",
            "origin": "123 Secret Home St, Toronto",
            "from_lat": 43.6458,
            "from_lon": -79.3806,
            "nl_input": "I have multiple sclerosis and arthritis, my email is a@b.com",
            "diagnosis": "cerebral palsy",
            "thought": "private chain of thought",
            "api_key": "AIzaSyDummySecretKey1234567890",
            "note": "Contact 416-555-0199 or Bearer superSecretToken123 at 43.6502, -79.3806 after surgery",
            "input_tokens": 42,
        }
        cleaned = sanitize_payload(dirty)
        serialized = json.dumps(cleaned)

        for forbidden in (
            "alice_real_name",
            "123 Secret Home St",
            "43.6458",
            "-79.3806",
            "43.6502",
            "multiple sclerosis",
            "arthritis",
            "cerebral palsy",
            "surgery",
            "a@b.com",
            "416-555-0199",
            "AIzaSyDummySecretKey1234567890",
            "superSecretToken123",
            "private chain of thought",
        ):
            self.assertNotIn(forbidden, serialized)
        # Numeric token counter keys remain intact
        self.assertEqual(cleaned["input_tokens"], 42)

        # Write a tool call log containing sensitive fields and verify on-disk JSONL stays clean
        store.record_tool_call(
            tool_name="find_nearby_destinations",
            elapsed_ms=2.5,
            result_summary="ok",
            attributes=dirty,
        )
        log_text = (self.tmp / "obs.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("alice_real_name", log_text)
        self.assertNotIn("multiple sclerosis", log_text)
        self.assertNotIn("AIzaSyDummySecretKey", log_text)
        self.assertNotIn("43.6458", log_text)
        self.assertNotIn("private chain of thought", log_text)

    def test_metrics_strategy_comparison_and_seven_stage_trace(self) -> None:
        # 1. Search 1: Step-free pharmacy with 300m continuous limit & indoor pref
        #    Nearest pharmacy (King Corner Apothecary) has steps -> baseline VIOLATION,
        #    AccessAI finds compatible alternative (Concourse Health Pharmacy PATH)!
        p1_params: dict[str, Any] = {
            "origin": "origin_union_commons",
            "category": "pharmacy",
            "radius_m": 2000,
            "step_free_required": True,
            "max_continuous_walk_m": 300,
            "prefer_indoor": True,
            "session_id": "raw_user_session_xyz",
        }
        r1 = execute_plan_request(p1_params)
        self.assertEqual(r1["status"], "ok")
        obs1 = r1["observability"]
        t1 = obs1["selected_trace"]

        # Pseudonymous session ID must NOT expose raw session string
        self.assertTrue(t1["request_id"].startswith("req_"))
        self.assertTrue(t1["session_id"].startswith("sess_"))
        self.assertNotIn("raw_user_session_xyz", t1["session_id"])

        # All 7 single-request trace stages present + local OTel spans recorded
        stages = t1["stages"]
        for key in (
            "requirements",
            "tool_selection",
            "route_candidates",
            "constraint_checks",
            "rejections_and_unknowns",
            "final_recommendation",
            "replanning",
        ):
            self.assertIn(key, stages)
        self.assertIsNone(stages["replanning"])
        self.assertGreater(len(t1["adk_otel_spans"]), 1)
        self.assertTrue(any(s["name"] == "accessai.request" for s in t1["adk_otel_spans"]))

        # Strategy comparison on Search 1: nearest unsuitable & violated, AccessAI found alternative
        cmp1 = stages["final_recommendation"]["baseline_comparison"]
        self.assertTrue(cmp1["nearest_unsuitable"])
        self.assertTrue(cmp1["baseline_mandatory_violation"])
        self.assertTrue(cmp1["accessai_found_compatible_alternative"])
        self.assertFalse(cmp1["accessai_mandatory_violation"])

        # 2. Search 2: Trigger Bay elevator outage & replan!
        from app.storage import OperationalRepository

        repo = OperationalRepository(self.tmp / "ops.db")
        repo.set_disruption_active("disr_bay_elevator_outage", active=True)

        r2 = execute_plan_request(
            {
                **p1_params,
                "previous_ranked": r1,
                "trigger_label": "Elevator outage (Bay Concourse)",
            }
        )
        t2 = r2["observability"]["selected_trace"]
        self.assertIsNotNone(t2["stages"]["replanning"])
        self.assertTrue(t2["stages"]["replanning"]["recommendation_changed"])
        self.assertTrue(any(s["name"] == "accessai.replan" for s in t2["adk_otel_spans"]))

        # 3. Search 3: Add snowstorm + avoid_severe_weather_barriers -> NO feasible route (abstention)
        repo.set_disruption_active("disr_winter_snowstorm", active=True)
        r3 = execute_plan_request(
            {
                **p1_params,
                "avoid_severe_weather_barriers": True,
                "previous_ranked": r2,
                "trigger_label": "Heavy snowstorm",
            }
        )
        snap = r3["observability"]
        counts = snap["counts"]
        strat = snap["strategy_comparison"]

        self.assertIn("NOT real-world impact", snap["scope_notice"])
        self.assertIn("no claims of injuries prevented", snap["scope_notice"])
        self.assertEqual(counts["searches"], 3)
        self.assertEqual(counts["searches_with_candidates"], 3)
        self.assertEqual(counts["unsuitable_nearest_destinations"], 3)
        self.assertEqual(counts["baseline_mandatory_violations"], 3)
        self.assertEqual(counts["accessai_mandatory_violations"], 0)
        self.assertEqual(counts["alternative_routes_found"], 2)
        self.assertEqual(counts["uncertainty_or_no_feasible_reported"], 1)
        self.assertEqual(counts["replan_events_total"], 2)
        self.assertEqual(counts["successful_replans"], 2)
        self.assertGreaterEqual(counts["elevator_disruptions"], 2)
        self.assertGreater(counts["barriers_detected_total"], 0)

        # Verify explicit counts & denominators
        self.assertEqual(strat["closest_destination_unsuitable"]["ratio_label"], "3 / 3")
        self.assertEqual(
            strat["accessai_found_alternative_when_nearest_unsuitable"]["ratio_label"],
            "2 / 3",
        )
        self.assertEqual(strat["uncertainty_or_no_feasible_reported"]["ratio_label"], "1 / 3")
        self.assertEqual(strat["baseline_mandatory_violations"]["ratio_label"], "3 / 3")
        self.assertEqual(strat["accessai_mandatory_violations"]["ratio_label"], "0 / 3")

        # Verify JSONL log was written cleanly without raw session string
        log_lines = (self.tmp / "obs.jsonl").read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(log_lines), 3)
        for line in log_lines:
            parsed = json.loads(line)
            self.assertEqual(parsed["event_type"], "request_completed")
            self.assertNotIn("raw_user_session_xyz", line)

    async def test_model_metrics_marked_unavailable_offline_and_captured_when_present(self) -> None:
        # 1. Running ADK offline with guard_gemini_disabled must NOT fabricate token/model metrics
        runner = InMemoryRunner(app=app)
        session = await runner.session_service.create_session(
            app_name=app.name, user_id="offline_obs_user"
        )
        async for _ in runner.run_async(
            user_id=session.user_id,
            session_id=session.id,
            new_message=types.Content(role="user", parts=[types.Part.from_text(text="Hi")]),
        ):
            pass
        await runner.close()

        mm_offline = get_observability_store().model_metrics_snapshot()
        self.assertEqual(mm_offline["status"], "unavailable_offline")
        self.assertIsNone(mm_offline["model_calls"])
        self.assertIsNone(mm_offline["mean_latency_ms"])
        self.assertIsNone(mm_offline["input_tokens"])
        self.assertIsNone(mm_offline["output_tokens"])

        # 2. When real usage_metadata is returned by an LLM call, plugin records counts/latency
        #    and NEVER writes private reasoning/thought text to the log.
        plugin = AccessAILocalObservabilityPlugin(store=get_observability_store())
        fake_ctx = SimpleNamespace(
            invocation_id="inv_test_1",
            session=SimpleNamespace(id="raw_secret_session_id"),
        )
        await plugin.before_model_callback(callback_context=fake_ctx, llm_request=None)  # type: ignore[arg-type]
        fake_response = LlmResponse(
            content=types.Content(
                role="model",
                parts=[
                    types.Part(text="SECRET_PRIVATE_THOUGHT_DO_NOT_LOG", thought=True),
                    types.Part.from_text(text="Visible reply"),
                ],
            ),
            usage_metadata=types.GenerateContentResponseUsageMetadata(
                prompt_token_count=120,
                candidates_token_count=45,
                total_token_count=165,
            ),
        )
        await plugin.after_model_callback(
            callback_context=fake_ctx, llm_response=fake_response  # type: ignore[arg-type]
        )

        mm_after = get_observability_store().model_metrics_snapshot()
        self.assertEqual(mm_after["status"], "available")
        self.assertEqual(mm_after["model_calls"], 1)
        self.assertEqual(mm_after["input_tokens"], 120)
        self.assertEqual(mm_after["output_tokens"], 45)
        self.assertEqual(mm_after["total_tokens"], 165)
        self.assertGreaterEqual(mm_after["mean_latency_ms"], 0.0)

        log_text = (self.tmp / "obs.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("SECRET_PRIVATE_THOUGHT_DO_NOT_LOG", log_text)
        self.assertNotIn("Visible reply", log_text)
        self.assertNotIn("raw_secret_session_id", log_text)

    def test_http_observability_endpoint_and_reset_clears_metrics_and_logs(self) -> None:
        server = create_server("127.0.0.1", 0)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            def _post(path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                try:
                    conn.request(
                        "POST",
                        path,
                        body=json.dumps(body).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                    )
                    resp = conn.getresponse()
                    return resp.status, json.loads(resp.read().decode("utf-8"))
                finally:
                    conn.close()

            def _get(path: str) -> tuple[int, dict[str, Any]]:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                try:
                    conn.request("GET", path)
                    resp = conn.getresponse()
                    return resp.status, json.loads(resp.read().decode("utf-8"))
                finally:
                    conn.close()

            code, plan = _post(
                "/api/plan",
                {
                    "origin": "origin_union_commons",
                    "category": "pharmacy",
                    "radius_m": 2000,
                    "step_free_required": True,
                    "max_continuous_walk_m": 300,
                },
            )
            self.assertEqual(code, 200)
            req_id = plan["observability"]["selected_trace"]["request_id"]
            self.assertTrue((self.tmp / "obs.jsonl").exists())

            g_code, obs_by_id = _get(f"/api/observability?request_id={req_id}")
            self.assertEqual(g_code, 200)
            self.assertEqual(obs_by_id["counts"]["searches"], 1)
            self.assertEqual(obs_by_id["selected_trace"]["request_id"], req_id)

            # Reset must clear metrics, traces, and local JSONL log file
            r_code, reset_res = _post("/api/reset", {})
            self.assertEqual(r_code, 200)
            self.assertEqual(reset_res["observability_reset"]["status"], "observability_reset")
            self.assertFalse((self.tmp / "obs.jsonl").exists())

            g_code2, after_reset = _get("/api/observability")
            self.assertEqual(g_code2, 200)
            self.assertEqual(after_reset["counts"]["searches"], 0)
            self.assertEqual(after_reset["counts"]["journeys_evaluated"], 0)
            self.assertEqual(after_reset["recent_requests"], [])
            self.assertIsNone(after_reset["selected_trace"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)

    def test_metrics_verified_against_all_five_presets_independently(self) -> None:
        # Execute all 5 UI example presets and cross-check every observability numerator
        # and denominator against independent recomputation from the raw plan payloads.
        expected_journeys = 0
        expected_compat = 0
        expected_unknown = 0
        expected_incompat = 0
        expected_nearest_unsuitable = 0
        expected_alt_found = 0
        expected_abstained = 0
        expected_baseline_violations = 0

        for preset in EXAMPLE_PRESETS:
            res = execute_plan_request(dict(preset["params"]))
            self.assertEqual(res["status"], "ok")
            c_len = len(res["compatible"])
            u_len = len(res["unknown"])
            i_len = len(res["incompatible"])
            expected_journeys += c_len + u_len + i_len
            expected_compat += c_len
            expected_unknown += u_len
            expected_incompat += i_len

            cmp = res["observability"]["selected_trace"]["stages"]["final_recommendation"][
                "baseline_comparison"
            ]
            if cmp["nearest_unsuitable"]:
                expected_nearest_unsuitable += 1
            if cmp["accessai_found_compatible_alternative"]:
                expected_alt_found += 1
            if c_len == 0:
                expected_abstained += 1
            if cmp["baseline_mandatory_violation"]:
                expected_baseline_violations += 1

        snap = get_observability_store().get_snapshot()
        counts = snap["counts"]
        strat = snap["strategy_comparison"]

        self.assertEqual(counts["searches"], len(EXAMPLE_PRESETS))
        self.assertEqual(counts["searches_with_candidates"], len(EXAMPLE_PRESETS))
        self.assertEqual(counts["journeys_evaluated"], expected_journeys)
        self.assertEqual(counts["compatible_options"], expected_compat)
        self.assertEqual(counts["unknown_options"], expected_unknown)
        self.assertEqual(counts["incompatible_options"], expected_incompat)
        self.assertEqual(counts["unsuitable_nearest_destinations"], expected_nearest_unsuitable)
        self.assertEqual(counts["alternative_routes_found"], expected_alt_found)
        self.assertEqual(counts["uncertainty_or_no_feasible_reported"], expected_abstained)
        self.assertEqual(counts["baseline_mandatory_violations"], expected_baseline_violations)
        self.assertEqual(counts["accessai_mandatory_violations"], 0)
        self.assertEqual(
            strat["closest_destination_unsuitable"]["ratio_label"],
            f"{expected_nearest_unsuitable} / {len(EXAMPLE_PRESETS)}",
        )
        self.assertEqual(
            strat["accessai_found_alternative_when_nearest_unsuitable"]["ratio_label"],
            f"{expected_alt_found} / {expected_nearest_unsuitable}",
        )
        self.assertEqual(
            strat["baseline_mandatory_violations"]["ratio_label"],
            f"{expected_baseline_violations} / {len(EXAMPLE_PRESETS)}",
        )


if __name__ == "__main__":
    unittest.main()
