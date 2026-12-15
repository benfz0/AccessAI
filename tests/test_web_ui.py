"""Automated accessibility, contrast, offline-constraint, and E2E HTTP UI tests for Step 4.

Uses only the Python standard library (unittest, html.parser, urllib, threading)
and existing AccessAI modules. Zero additional installations or external network calls.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import tempfile
import threading
import unittest
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from app.clock import reset_demo_time
from app.config import DEFAULT_DEMO_NOW_ISO
from app.observability import get_observability_store
from app.web_server import WEB_DIR, create_server


def _srgb_channel(hex_component: int) -> float:
    c = hex_component / 255.0
    if c <= 0.03928:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def relative_luminance(hex_color: str) -> float:
    cleaned = hex_color.strip().lstrip("#")
    if len(cleaned) != 6:
        raise ValueError(f"Expected 6-digit hex color, got {hex_color!r}")
    r = _srgb_channel(int(cleaned[0:2], 16))
    g = _srgb_channel(int(cleaned[2:4], 16))
    b = _srgb_channel(int(cleaned[4:6], 16))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(hex_a: str, hex_b: str) -> float:
    l1 = relative_luminance(hex_a)
    l2 = relative_luminance(hex_b)
    lighter = max(l1, l2)
    darker = min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def parse_css_variables(css_text: str) -> dict[str, str]:
    return {
        name: value.strip()
        for name, value in re.findall(r"(--[a-zA-Z0-9_-]+)\s*:\s*(#[0-9A-Fa-f]{6})\s*;", css_text)
    }


class _AccessibilityHTMLAuditParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.html_lang: str | None = None
        self.landmarks: set[str] = set()
        self.headings: list[int] = []
        self.labels_for: set[str] = set()
        self.form_controls: list[dict[str, str]] = []
        self.ids: dict[str, dict[str, str]] = {}
        self.svg_has_title = False
        self.svg_has_desc = False
        self._in_svg = False
        self.skip_link_href: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k: (v or "") for k, v in attrs}
        if tag == "html":
            self.html_lang = attr_map.get("lang")
        if tag in {"header", "nav", "main", "aside", "footer"}:
            self.landmarks.add(tag)
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self.headings.append(int(tag[1]))
        if tag == "label" and "for" in attr_map:
            self.labels_for.add(attr_map["for"])
        if tag in {"input", "select", "textarea"} and attr_map.get("type") != "hidden":
            self.form_controls.append({"tag": tag, "id": attr_map.get("id", "")})
        if "id" in attr_map and attr_map["id"]:
            self.ids[attr_map["id"]] = {"tag": tag, **attr_map}
        if tag == "a" and "skip-link" in attr_map.get("class", ""):
            self.skip_link_href = attr_map.get("href")
        if tag == "svg" and attr_map.get("id") == "schematic-svg":
            self._in_svg = True
        if self._in_svg and tag == "title":
            self.svg_has_title = True
        if self._in_svg and tag == "desc":
            self.svg_has_desc = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "svg" and self._in_svg:
            self._in_svg = False


class TestWCAGContrastAudit(unittest.TestCase):
    """Programmatically verify WCAG 2.2 AA contrast ratios across CSS & SVG color tokens."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.css_text = (WEB_DIR / "styles.css").read_text(encoding="utf-8")
        cls.tokens = parse_css_variables(cls.css_text)

    def test_text_contrast_meets_wcag_aa_4_5(self) -> None:
        text_pairs = [
            ("--ink-primary", "--bg-page"),
            ("--ink-primary", "--bg-surface"),
            ("--ink-primary", "--bg-subtle"),
            ("--ink-secondary", "--bg-page"),
            ("--ink-secondary", "--bg-surface"),
            ("--ink-secondary", "--bg-subtle"),
            ("--accent-ink", "--accent-primary"),
            ("--accent-ink", "--accent-hover"),
            ("--compat-ink", "--compat-bg"),
            ("--unknown-ink", "--unknown-bg"),
            ("--incompat-ink", "--incompat-bg"),
            ("--banner-ink", "--banner-bg"),
        ]
        for fg_var, bg_var in text_pairs:
            ratio = contrast_ratio(self.tokens[fg_var], self.tokens[bg_var])
            self.assertGreaterEqual(
                ratio,
                4.5,
                f"Text contrast failed WCAG AA (4.5:1): {fg_var} ({self.tokens[fg_var]}) on "
                f"{bg_var} ({self.tokens[bg_var]}) = {ratio:.2f}:1",
            )

    def test_non_text_ui_and_focus_contrast_meets_wcag_aa_3_0(self) -> None:
        ui_pairs = [
            ("--focus-ring", "--bg-surface"),
            ("--focus-ring", "--bg-page"),
            ("--focus-ring", "--bg-subtle"),
            ("--focus-ring", "--banner-bg"),
            ("--border-strong", "--bg-surface"),
            ("--compat-border", "--compat-bg"),
            ("--compat-border", "--bg-surface"),
            ("--unknown-border", "--unknown-bg"),
            ("--unknown-border", "--bg-surface"),
            ("--incompat-border", "--incompat-bg"),
            ("--incompat-border", "--bg-surface"),
            ("--accent-primary", "--bg-surface"),
        ]
        for fg_var, bg_var in ui_pairs:
            ratio = contrast_ratio(self.tokens[fg_var], self.tokens[bg_var])
            self.assertGreaterEqual(
                ratio,
                3.0,
                f"UI/focus contrast failed WCAG AA (3.0:1): {fg_var} ({self.tokens[fg_var]}) on "
                f"{bg_var} ({self.tokens[bg_var]}) = {ratio:.2f}:1",
            )

    def test_svg_badge_contrast_meets_wcag_aa(self) -> None:
        # Colors used for white icon symbols/labels inside app/web/app.js SVG markers.
        svg_fills = ("#14532D", "#78350F", "#7F1D1D", "#0B5D69", "#991B1B", "#B45309", "#102A43")
        for bg in svg_fills:
            ratio = contrast_ratio("#FFFFFF", bg)
            self.assertGreaterEqual(
                ratio,
                4.5,
                f"SVG white text on {bg} contrast {ratio:.2f}:1 < 4.5:1",
            )


class TestAccessibilityAndOfflineConstraints(unittest.TestCase):
    """Static verification of semantic HTML, labels, keyboard hooks, responsive CSS, and zero external assets."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.html_text = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        cls.css_text = (WEB_DIR / "styles.css").read_text(encoding="utf-8")
        cls.js_text = (WEB_DIR / "app.js").read_text(encoding="utf-8")
        cls.parser = _AccessibilityHTMLAuditParser()
        cls.parser.feed(cls.html_text)

    def test_semantic_landmarks_headings_and_skip_link(self) -> None:
        self.assertEqual(self.parser.html_lang, "en")
        self.assertTrue({"header", "nav", "main", "aside", "footer"}.issubset(self.parser.landmarks))
        self.assertEqual(self.parser.skip_link_href, "#main-content")
        self.assertIn("main-content", self.parser.ids)
        self.assertEqual(self.parser.ids["main-content"].get("tabindex"), "-1")

        # Exactly one h1 and no skipped heading levels
        self.assertEqual(self.parser.headings.count(1), 1)
        self.assertEqual(self.parser.headings[0], 1)
        for prev, curr in zip(self.parser.headings, self.parser.headings[1:]):
            self.assertLessEqual(
                curr - prev,
                1,
                f"Skipped heading level h{prev} -> h{curr} in {self.parser.headings}",
            )

    def test_every_form_control_has_explicit_label(self) -> None:
        self.assertGreaterEqual(len(self.parser.form_controls), 15)
        for ctrl in self.parser.form_controls:
            cid = ctrl["id"]
            self.assertTrue(cid, f"Form control <{ctrl['tag']}> is missing an id attribute")
            self.assertIn(
                cid,
                self.parser.labels_for,
                f"Form control <{ctrl['tag']} id={cid!r}> has no matching <label for={cid!r}>",
            )

    def test_required_copy_live_regions_svg_and_controls_present(self) -> None:
        self.assertIn("AccessAI", self.html_text)
        self.assertIn("Find a journey that works for you.", self.html_text)
        self.assertIn("Offline demonstration — simulated journey data", self.html_text)
        self.assertIn("Why was a closer option ruled out?", self.html_text)

        self.assertEqual(self.parser.ids["sr-status"].get("aria-live"), "polite")
        self.assertEqual(self.parser.ids["form-error"].get("role"), "alert")
        self.assertEqual(self.parser.ids["schematic-svg"].get("role"), "img")
        self.assertTrue(self.parser.svg_has_title)
        self.assertTrue(self.parser.svg_has_desc)

        for required_id in (
            "font-size-100",
            "font-size-115",
            "font-size-130",
            "tab-both",
            "tab-text-only",
            "sim-reduced-endurance-btn",
            "reset-demo-btn",
            "dev-panel-details",
            "replan-panel",
            "closer-ruled-out-details",
        ):
            self.assertIn(required_id, self.parser.ids)

    def test_css_supports_focus_targets_resizing_responsive_and_reduced_motion(self) -> None:
        self.assertIn(":focus-visible", self.css_text)
        self.assertIn("min-height: 44px;", self.css_text)
        self.assertIn('html[data-text-scale="115"]', self.css_text)
        self.assertIn('html[data-text-scale="130"]', self.css_text)
        self.assertIn("@media (max-width: 960px)", self.css_text)
        self.assertIn("@media (max-width: 600px)", self.css_text)
        self.assertIn("@media (prefers-reduced-motion: reduce)", self.css_text)

    def test_zero_external_assets_or_online_map_references(self) -> None:
        # Remove only the standard W3C SVG DOM namespace constant in app.js before checking URLs.
        sanitized_js = self.js_text.replace("http://www.w3.org/2000/svg", "")
        for name, content in (
            ("index.html", self.html_text),
            ("styles.css", self.css_text),
            ("app.js", sanitized_js),
        ):
            self.assertNotRegex(
                content,
                r"https?://",
                f"External URL detected in {name}; UI must have zero external assets or map services.",
            )


class TestLocalWebServerEndToEnd(unittest.TestCase):
    """End-to-end HTTP verification of the local stdlib web server and full user task flows."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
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
        tmp_path = Path(self._tmp.name)
        os.environ["ACCESSAI_OPS_DB_PATH"] = str(tmp_path / "ops.db")
        os.environ["ACCESSAI_PREFS_DB_PATH"] = str(tmp_path / "prefs.db")
        os.environ["ACCESSAI_ADK_SESSION_DB_PATH"] = str(tmp_path / "sessions.db")
        os.environ["ACCESSAI_ADK_MEMORY_DB_PATH"] = str(tmp_path / "memory.db")
        os.environ["ACCESSAI_OBSERVABILITY_LOG_PATH"] = str(tmp_path / "obs.jsonl")
        os.environ["ACCESSAI_ENABLE_GEMINI"] = "false"
        reset_demo_time(DEFAULT_DEMO_NOW_ISO)
        get_observability_store().reset(clear_log_file=True)

        self.server = create_server("127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=3)
        get_observability_store().reset(clear_log_file=True)
        reset_demo_time(DEFAULT_DEMO_NOW_ISO)
        for k, val in self._orig_env.items():
            if val is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = val
        self._tmp.cleanup()

    def _get(self, path: str) -> tuple[int, str, str]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("GET", path)
            resp = conn.getresponse()
            body = resp.read().decode("utf-8")
            return resp.status, resp.getheader("Content-Type", ""), body
        finally:
            conn.close()

    def _post_json(self, path: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        data = json.dumps(payload).encode("utf-8")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(
                "POST",
                path,
                body=data,
                headers={"Content-Type": "application/json"},
            )
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw)
        finally:
            conn.close()

    def test_static_assets_and_path_traversal_guard(self) -> None:
        code, ctype, html = self._get("/")
        self.assertEqual(code, 200)
        self.assertIn("text/html", ctype)
        self.assertIn("AccessAI", html)

        code_css, ctype_css, css = self._get("/static/styles.css")
        self.assertEqual(code_css, 200)
        self.assertIn("text/css", ctype_css)
        self.assertIn(":focus-visible", css)

        code_js, _, js = self._get("/static/app.js")
        self.assertEqual(code_js, 200)
        self.assertIn("renderSchematic", js)

        bad_code, _, _ = self._get("/static/../config.py")
        self.assertIn(bad_code, (403, 404))

    def test_bootstrap_and_all_five_presets_task_flow(self) -> None:
        code, _, raw = self._get("/api/bootstrap")
        self.assertEqual(code, 200)
        boot = json.loads(raw)
        self.assertEqual(boot["app_name"], "AccessAI")
        self.assertEqual(boot["tagline"], "Find a journey that works for you.")
        self.assertEqual(boot["mode_label"], "Offline demonstration — simulated journey data")
        self.assertFalse(boot["gemini_enabled"])
        self.assertEqual(len(boot["presets"]), 5)
        self.assertEqual(len(boot["disruption_controls"]), 5)

        for preset in boot["presets"]:
            status, plan = self._post_json("/api/plan", preset["params"])
            self.assertEqual(status, 200, f"Preset {preset['preset_id']} failed: {plan}")
            self.assertEqual(plan["status"], "ok")
            self.assertTrue(plan["schematic"]["is_simulated"])
            self.assertGreater(len(plan["tool_trace"]), 0)
            # Zero incompatible routes may ever appear inside compatible
            for c in plan["compatible"]:
                self.assertEqual(c["status"], "COMPATIBLE")
                self.assertGreater(len(c["itinerary"]["steps"]), 1)
                if preset["params"].get("max_continuous_walk_m") is not None:
                    self.assertLessEqual(
                        c["outbound"]["metrics"]["longest_uninterrupted_walk_m"],
                        preset["params"]["max_continuous_walk_m"],
                    )
                if preset["params"].get("max_total_walk_m") is not None:
                    self.assertLessEqual(
                        c["outbound"]["metrics"]["total_walk_m"],
                        preset["params"]["max_total_walk_m"],
                    )

            if preset["preset_id"] == "wheelchair_pharmacy":
                self.assertGreaterEqual(plan["summary"]["compatible_count"], 1)
                self.assertGreaterEqual(len(plan["closer_ruled_out"]), 1)
                # Closest stepped King Corner Pharmacy must appear in closer_ruled_out
                ruled_ids = {x["destination_id"] for x in plan["closer_ruled_out"]}
                self.assertIn("dest_pharma_king_corner", ruled_ids)

    def test_disruption_toggles_replan_diff_and_reset_flow(self) -> None:
        # 1. Start with indoor-preferring pharmacy search so PATH Bay Concourse elevator route ranks #1
        base_params = {
            "origin": "origin_union_commons",
            "category": "pharmacy",
            "radius_m": 2000,
            "step_free_required": True,
            "max_continuous_walk_m": 300,
            "prefer_indoor": True,
        }
        status, before = self._post_json("/api/plan", base_params)
        self.assertEqual(status, 200)
        self.assertEqual(
            before["summary"]["top_recommendation_route_id"],
            "rt_concourse_pharma_indoor_elev",
        )

        # 2. Trigger elevator outage and replan with previous_ranked
        d_code, d_res = self._post_json(
            "/api/disrupt",
            {"disruption_id": "disr_bay_elevator_outage", "active": True},
        )
        self.assertEqual(d_code, 200)
        self.assertTrue(d_res["disruption"]["active"])

        after_params = {**base_params, "previous_ranked": before}
        status2, after = self._post_json("/api/plan", after_params)
        self.assertEqual(status2, 200)
        diff = after["replan_diff"]
        self.assertTrue(diff["recommendation_changed"])
        self.assertEqual(diff["previous_top_route_id"], "rt_concourse_pharma_indoor_elev")
        self.assertNotEqual(diff["new_top_route_id"], "rt_concourse_pharma_indoor_elev")
        self.assertTrue(any("elev_bay_concourse" in r for r in diff["change_reasons"]))

        # 3. Trigger unavailable bench, closed entrance, sidewalk construction, and snow storm
        for disr_id in (
            "disr_union_atrium_bench_closed",
            "disr_bay_entrance_closed",
            "disr_bay_sidewalk_construction",
            "disr_winter_snowstorm",
        ):
            dc, _ = self._post_json("/api/disrupt", {"disruption_id": disr_id, "active": True})
            self.assertEqual(dc, 200)

        sc, storm_plan = self._post_json(
            "/api/plan",
            {
                **base_params,
                "avoid_severe_weather_barriers": True,
                "previous_ranked": after,
            },
        )
        self.assertEqual(sc, 200)
        self.assertTrue(storm_plan["schematic"]["snow_active"])
        self.assertGreater(len(storm_plan["schematic"]["disruptions"]), 0)
        benches_by_id = {b["rest_id"]: b for b in storm_plan["schematic"]["benches"]}
        self.assertTrue(benches_by_id["rest_union_atrium"]["disrupted"])
        incompat_ids = {r["route_id"] for r in storm_plan["incompatible"]}
        self.assertIn("rt_concourse_pharma_surface_bus", incompat_ids)

        # 4. Reset demo cleanly restores default state
        rc, reset_res = self._post_json("/api/reset", {})
        self.assertEqual(rc, 200)
        self.assertEqual(reset_res["status"], "ok")
        for ctrl in reset_res["bootstrap"]["disruption_controls"]:
            self.assertFalse(
                ctrl["active"],
                f"Disruption control {ctrl['control_id']} should be inactive after reset",
            )

    def test_invalid_inputs_and_consent_gated_preferences(self) -> None:
        bad_code, bad_res = self._post_json(
            "/api/plan",
            {"origin": "origin_union_commons", "category": "pharmacy", "radius_m": 25},
        )
        self.assertEqual(bad_code, 400)
        self.assertEqual(bad_res["status"], "invalid_input")

        bad_walk_code, bad_walk = self._post_json(
            "/api/plan",
            {"origin": "origin_union_commons", "category": "pharmacy", "max_continuous_walk_m": -50},
        )
        self.assertEqual(bad_walk_code, 400)
        self.assertEqual(bad_walk["status"], "invalid_input")

        # Preferences: reject without consent
        c1, r1 = self._post_json(
            "/api/preferences",
            {
                "action": "save",
                "user_id": "ui_test_user",
                "consent_granted": False,
                "max_continuous_walk_m": 250,
            },
        )
        self.assertEqual(c1, 200)
        self.assertEqual(r1["status"], "permission_required")

        # Save with consent, load, and delete
        c2, r2 = self._post_json(
            "/api/preferences",
            {
                "action": "save",
                "user_id": "ui_test_user",
                "consent_granted": True,
                "max_continuous_walk_m": 250,
                "step_free_required": True,
            },
        )
        self.assertEqual(c2, 200)
        self.assertEqual(r2["status"], "saved")

        c3, r3 = self._post_json(
            "/api/preferences",
            {"action": "get", "user_id": "ui_test_user"},
        )
        self.assertEqual(c3, 200)
        self.assertEqual(r3["preferences"]["max_continuous_walk_m"], 250)

        c4, r4 = self._post_json(
            "/api/preferences",
            {"action": "delete", "user_id": "ui_test_user"},
        )
        self.assertEqual(c4, 200)
        self.assertEqual(r4["status"], "deleted")

    def test_reduced_endurance_and_return_journey_through_plan_api(self) -> None:
        base_params = {
            "origin": "origin_union_commons",
            "category": "pharmacy",
            "radius_m": 2000,
            "step_free_required": True,
            "max_continuous_walk_m": 300,
            "prefer_indoor": True,
        }
        s1, plan_300 = self._post_json("/api/plan", base_params)
        self.assertEqual(s1, 200)
        self.assertEqual(
            plan_300["summary"]["top_recommendation_route_id"],
            "rt_concourse_pharma_indoor_elev",
        )

        # Simulate reduced endurance (300m -> 150m) preserving step_free & prefer_indoor
        s2, plan_150 = self._post_json(
            "/api/plan",
            {**base_params, "max_continuous_walk_m": 150, "previous_ranked": plan_300},
        )
        self.assertEqual(s2, 200)
        self.assertTrue(plan_150["replan_diff"]["recommendation_changed"])
        for compat in plan_150["compatible"]:
            self.assertLessEqual(
                compat["outbound"]["metrics"]["longest_uninterrupted_walk_m"],
                150,
            )

        # Check all-categories search + separate return journey evaluation
        s3, plan_ret = self._post_json(
            "/api/plan",
            {
                "origin": "origin_union_commons",
                "category": "all",
                "radius_m": 1500,
                "step_free_required": True,
                "evaluate_return": True,
                "departure_iso": "2026-12-15T10:30:00-05:00",
                "return_departure_iso": "2026-12-15T22:15:00-05:00",
            },
        )
        self.assertEqual(s3, 200)
        all_routes = plan_ret["compatible"] + plan_ret["unknown"] + plan_ret["incompatible"]
        self.assertGreater(len(all_routes), 0)
        self.assertTrue(all(r["return_journey"] is not None for r in all_routes))


if __name__ == "__main__":
    unittest.main()
