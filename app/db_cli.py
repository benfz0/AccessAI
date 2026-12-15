"""Local SQLite seed, reset, status, and disruption CLI for AccessAI.

Uses only the Python standard library (``argparse`` + ``json`` + ``sqlite3``).
"""

from __future__ import annotations

import argparse
import json
import sys

from app.config import load_runtime_config
from app.storage import (
    OperationalRepository,
    ensure_preferences_db,
    get_operational_counts,
    reset_all_local_databases,
    seed_operational_db,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Manage AccessAI's local fictional SQLite databases."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("seed", help="Create and seed local SQLite databases if empty.")
    sub.add_parser("reset", help="Reset and re-seed all local SQLite databases cleanly.")
    sub.add_parser("status", help="Show local SQLite counts and active disruptions.")

    disr = sub.add_parser(
        "disrupt", help="Toggle a simulated disruption active or inactive."
    )
    disr.add_argument("disruption_id", help="Simulated disruption ID (e.g. disr_bay_elevator_outage).")
    state_group = disr.add_mutually_exclusive_group(required=True)
    state_group.add_argument("--active", action="store_true", help="Activate disruption.")
    state_group.add_argument("--inactive", action="store_true", help="Deactivate disruption.")

    args = parser.parse_args(argv)
    cfg = load_runtime_config()

    if args.command == "seed":
        summary = seed_operational_db(cfg.ops_db_path, reset=False)
        ensure_preferences_db(cfg.prefs_db_path)
        print(json.dumps({"status": "seeded", "operational": summary, "preferences_db": str(cfg.prefs_db_path)}, indent=2))
        return 0

    if args.command == "reset":
        summary = reset_all_local_databases(cfg)
        print(json.dumps(summary, indent=2))
        return 0

    if args.command == "status":
        summary = get_operational_counts(cfg.ops_db_path)
        repo = OperationalRepository(cfg.ops_db_path)
        active = [d.to_dict() for d in repo.list_disruptions(active_only=True)]
        print(json.dumps({"operational": summary, "active_disruptions": active}, indent=2))
        return 0

    if args.command == "disrupt":
        repo = OperationalRepository(cfg.ops_db_path)
        updated = repo.set_disruption_active(args.disruption_id, active=args.active)
        if updated is None:
            print(
                json.dumps({"status": "not_found", "disruption_id": args.disruption_id}),
                file=sys.stderr,
            )
            return 1
        print(json.dumps({"status": "updated", "disruption": updated.to_dict()}, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
