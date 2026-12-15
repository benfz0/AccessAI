"""Offline direct-tool demonstration for AccessAI (Gemini disabled).

IMPORTANT TRANSPARENCY NOTICE:
This script does NOT call Gemini and NEVER presents scripted output as live
LLM agent activity. Instead, it exercises the exact same 6 Python function tools
used by ``access_ai_agent`` directly against the local fictional SQLite fixtures
to demonstrate all four demonstration turns and replanning deterministically.
"""

from __future__ import annotations

import argparse
import json
from typing import Any

from app.clock import reset_demo_time
from app.config import DEFAULT_DEMO_NOW_ISO, load_runtime_config
from app.evaluator import compare_replan
from app.storage import OperationalRepository, reset_all_local_databases
from app.tools import (
    check_disruptions,
    evaluate_route_accessibility,
    find_nearby_destinations,
    get_accessibility_details,
    get_candidate_routes,
    manage_mobility_preferences,
)


def run_demo_conversation(*, reset_db: bool = True, user_id: str = "demo_user") -> dict[str, Any]:
    """Execute the 4-turn demonstration conversation directly via the 6 Python tools."""
    cfg = load_runtime_config()
    reset_demo_time(DEFAULT_DEMO_NOW_ISO)
    if reset_db:
        reset_all_local_databases(cfg)

    ops_repo = OperationalRepository(cfg.ops_db_path)

    # ------------------------------------------------------------------
    # Turn 1: "Find a pharmacy within 2 km. I can't climb stairs or walk
    #          more than 300 metres without sitting down."
    # ------------------------------------------------------------------
    turn1_nearby = find_nearby_destinations(
        origin="origin_union_commons",
        category="pharmacy",
        radius_m=2000,
        only_open=True,
    )
    turn1_disruptions = check_disruptions(active_only=True)
    turn1_eval = evaluate_route_accessibility(
        category="pharmacy",
        origin="origin_union_commons",
        radius_m=2000,
        step_free_required=True,
        max_continuous_walk_m=300,
    )

    # ------------------------------------------------------------------
    # Turn 2: "Why didn't you choose the closest pharmacy?"
    # ------------------------------------------------------------------
    closest_pharmacy = turn1_nearby["destinations"][0]
    turn2_details = get_accessibility_details(closest_pharmacy["destination_id"])
    turn2_routes = get_candidate_routes(closest_pharmacy["destination_id"])
    turn2_disruptions = check_disruptions(
        destination_id=closest_pharmacy["destination_id"], active_only=True
    )
    turn2_eval = evaluate_route_accessibility(
        destination_id=closest_pharmacy["destination_id"],
        step_free_required=True,
        max_continuous_walk_m=300,
    )

    # ------------------------------------------------------------------
    # Turn 3: "What if the elevator stops working?"
    # ------------------------------------------------------------------
    simulated_outage = ops_repo.set_disruption_active(
        "disr_bay_elevator_outage", active=True
    )
    turn3_disruptions = check_disruptions(
        disruption_type="elevator_outage", active_only=True
    )
    turn3_eval = evaluate_route_accessibility(
        category="pharmacy",
        origin="origin_union_commons",
        radius_m=2000,
        step_free_required=True,
        max_continuous_walk_m=300,
    )
    turn3_replan_diff = compare_replan(turn1_eval, turn3_eval)

    # ------------------------------------------------------------------
    # Turn 4: "Remember that I usually need a bench every 250 metres."
    #         (Demonstrates explicit consent gate -> save -> persist -> recompute)
    # ------------------------------------------------------------------
    turn4_permission_check = manage_mobility_preferences(
        action="save",
        user_id=user_id,
        consent_granted=False,
        step_free_required=True,
        max_continuous_walk_m=250,
    )
    turn4_saved = manage_mobility_preferences(
        action="save",
        user_id=user_id,
        consent_granted=True,
        step_free_required=True,
        max_continuous_walk_m=250,
    )
    turn4_retrieved = manage_mobility_preferences(action="get", user_id=user_id)
    turn4_eval = evaluate_route_accessibility(
        category="pharmacy",
        origin="origin_union_commons",
        radius_m=2000,
        user_id=user_id,
        use_saved_preferences=True,
    )
    turn4_replan_diff = compare_replan(turn3_eval, turn4_eval)

    # Restore elevator outage back to baseline inactive after demo if reset_db was requested.
    if reset_db:
        ops_repo.set_disruption_active("disr_bay_elevator_outage", active=False)

    return {
        "execution_mode": "offline_direct_tool_demo",
        "gemini_enabled": cfg.enable_gemini,
        "transparency_note": (
            "Executed directly against the 6 Python function tools using fictional "
            "downtown-Toronto-inspired SQLite fixtures (NOT live Gemini agent output)."
        ),
        "turn_1": {
            "user_prompt": (
                "Find a pharmacy within 2 km. I can't climb stairs or walk "
                "more than 300 metres without sitting down."
            ),
            "nearby_pharmacies_count": len(turn1_nearby["destinations"]),
            "active_disruptions_count": turn1_disruptions["count"],
            "evaluation": turn1_eval,
        },
        "turn_2": {
            "user_prompt": "Why didn't you choose the closest pharmacy?",
            "closest_pharmacy": closest_pharmacy,
            "accessibility_details": turn2_details,
            "candidate_routes_count": len(turn2_routes["routes"]),
            "related_disruptions": turn2_disruptions["disruptions"],
            "evaluation": turn2_eval,
        },
        "turn_3": {
            "user_prompt": "What if the elevator stops working?",
            "simulated_disruption": simulated_outage.to_dict() if simulated_outage else None,
            "elevator_disruptions": turn3_disruptions["disruptions"],
            "evaluation": turn3_eval,
            "replan_explanation": turn3_replan_diff,
        },
        "turn_4": {
            "user_prompt": "Remember that I usually need a bench every 250 metres.",
            "permission_gate_result": turn4_permission_check,
            "saved_after_explicit_consent": turn4_saved,
            "retrieved_from_sqlite": turn4_retrieved,
            "recomputed_with_saved_250m_limit": turn4_eval,
            "replan_explanation": turn4_replan_diff,
        },
    }


def _print_human_readable(report: dict[str, Any]) -> None:
    print("=" * 78)
    print("AccessAI — Offline Direct-Tool Demonstration (Gemini DISABLED)")
    print(report["transparency_note"])
    print("=" * 78)

    t1 = report["turn_1"]
    e1 = t1["evaluation"]
    print(f"\n[Turn 1] {t1['user_prompt']}")
    print(f"  COMPATIBLE ({e1['summary']['compatible_count']}):")
    for item in e1["compatible"]:
        m = item["outbound"]["metrics"]
        print(
            f"    #{item['rank']} {item['destination_name']} — {item['route_id']} "
            f"(walk {m['total_walk_m']}m, longest stretch {m['longest_uninterrupted_walk_m']}m, "
            f"after last bench {m['final_stretch_after_last_bench_m']}m, "
            f"{m['total_duration_min']} min, elevators={m['elevator_dependencies'] or 'none'})"
        )
    print(f"  UNKNOWN ({e1['summary']['unknown_count']}) — shown separately with facts to verify:")
    for item in e1["unknown"]:
        print(f"    ? {item['destination_name']} — {item['route_id']}")
        for fact in item["outbound"]["facts_to_verify"]:
            print(f"        verify: {fact}")
    print(f"  INCOMPATIBLE ({e1['summary']['incompatible_count']}):")
    for item in e1["incompatible"]:
        print(
            f"    x {item['destination_name']} — {item['route_id']}: "
            + "; ".join(item["outbound"]["blocking_reasons"])
        )

    t2 = report["turn_2"]
    print(f"\n[Turn 2] {t2['user_prompt']}")
    cp = t2["closest_pharmacy"]
    print(
        f"  Closest pharmacy: {cp['name']} ({cp['straight_line_distance_m']}m straight-line)"
    )
    for item in t2["evaluation"]["incompatible"]:
        print(
            f"    x {item['route_id']} ({item['entrance_label']}): "
            + "; ".join(item["outbound"]["blocking_reasons"])
        )

    t3 = report["turn_3"]
    diff3 = t3["replan_explanation"]
    print(f"\n[Turn 3] {t3['user_prompt']}")
    print(
        f"  Simulated disruption activated: {t3['simulated_disruption']['title']}"
    )
    print(
        f"  Recommendation changed: {diff3['previous_top_route_id']} -> {diff3['new_top_route_id']} "
        f"({diff3['new_top_destination']})"
    )
    for r in diff3["change_reasons"]:
        print(f"    reason: {r}")

    t4 = report["turn_4"]
    e4 = t4["recomputed_with_saved_250m_limit"]
    print(f"\n[Turn 4] {t4['user_prompt']}")
    print(f"  Consent check (without permission): {t4['permission_gate_result']['status']}")
    print(f"  After explicit permission: {t4['saved_after_explicit_consent']['status']} -> {t4['retrieved_from_sqlite']['preferences']}")
    print(
        f"  Recomputed under saved 250m limit: COMPATIBLE={e4['summary']['compatible_count']}, "
        f"UNKNOWN={e4['summary']['unknown_count']}, INCOMPATIBLE={e4['summary']['incompatible_count']}"
    )
    for item in e4["incompatible"]:
        if item["destination_id"] == "dest_pharma_harbour":
            print(
                f"    Now excluded under 250m limit: {item['destination_name']} — "
                + "; ".join(item["outbound"]["blocking_reasons"])
            )
    print("=" * 78)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the offline AccessAI direct-tool demonstration."
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit full structured JSON output instead of formatted summary.",
    )
    parser.add_argument(
        "--no-reset",
        action="store_true",
        help="Do not reset local SQLite databases before running the demo.",
    )
    args = parser.parse_args(argv)
    report = run_demo_conversation(reset_db=not args.no_reset)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        _print_human_readable(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
