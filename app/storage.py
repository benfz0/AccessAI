"""Local SQLite storage for AccessAI (pure Python stdlib ``sqlite3``).

Strictly separates:
1. Operational database (``accessai_ops.db``): fictional destinations,
   entrances, transit access points, rest spots, routes, segments, and live
   simulated disruptions. Always queried fresh at evaluation time.
2. User preferences database (``accessai_prefs.db``): explicitly consented
   mobility preferences persisted locally across restarts.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from app.clock import get_demo_clock
from app.config import RuntimeConfig, load_runtime_config
from app.fixtures import (
    FICTIONAL_DISCLAIMER,
    FIXTURE_DESTINATIONS,
    FIXTURE_DISRUPTIONS,
    FIXTURE_ENTRANCES,
    FIXTURE_ORIGINS,
    FIXTURE_REST_SPOTS,
    FIXTURE_ROUTES,
    FIXTURE_TRANSIT_ACCESS_POINTS,
)
from app.models import (
    CandidateRoute,
    Destination,
    Disruption,
    Entrance,
    RestSpot,
    RouteSegment,
    SegmentRestStop,
    TransitAccessPoint,
)

_OPS_SCHEMA = """
CREATE TABLE IF NOT EXISTS metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS origins (
    origin_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    aliases_json TEXT NOT NULL,
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    is_fictional INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS destinations (
    destination_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    address TEXT NOT NULL,
    neighborhood TEXT NOT NULL,
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    open_time TEXT NOT NULL,
    close_time TEXT NOT NULL,
    has_elevator INTEGER,
    elevator_id TEXT,
    accessible_washroom INTEGER,
    wheelchair_accessible INTEGER,
    indoor_connected INTEGER NOT NULL,
    seating_available INTEGER,
    source TEXT NOT NULL,
    verified_at TEXT,
    evidence_quality TEXT NOT NULL,
    missing_fields_json TEXT NOT NULL,
    conflict_note TEXT,
    notes TEXT NOT NULL,
    is_fictional INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS entrances (
    entrance_id TEXT PRIMARY KEY,
    destination_id TEXT NOT NULL,
    label TEXT NOT NULL,
    is_primary INTEGER NOT NULL,
    step_free INTEGER,
    step_count INTEGER,
    doorway_width_cm INTEGER,
    automatic_door INTEGER,
    ramp_slope_percent REAL,
    wheelchair_accessible INTEGER,
    indoor_connected INTEGER NOT NULL,
    approach_walk_m INTEGER NOT NULL,
    source TEXT NOT NULL,
    verified_at TEXT,
    evidence_quality TEXT NOT NULL,
    conflict_note TEXT,
    notes TEXT NOT NULL,
    FOREIGN KEY (destination_id) REFERENCES destinations(destination_id)
);

CREATE TABLE IF NOT EXISTS transit_access_points (
    access_point_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    mode TEXT NOT NULL,
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    step_free INTEGER,
    wheelchair_boarding INTEGER,
    elevator_id TEXT,
    service_start TEXT NOT NULL,
    service_end TEXT NOT NULL,
    elevator_start TEXT,
    elevator_end TEXT,
    indoor_connected INTEGER NOT NULL,
    source TEXT NOT NULL,
    verified_at TEXT,
    notes TEXT NOT NULL,
    is_fictional INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS rest_spots (
    rest_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    indoor INTEGER NOT NULL,
    sheltered INTEGER NOT NULL,
    has_backrest INTEGER NOT NULL,
    has_armrests INTEGER NOT NULL,
    usable INTEGER,
    source TEXT NOT NULL,
    verified_at TEXT,
    notes TEXT NOT NULL,
    is_fictional INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS routes (
    route_id TEXT PRIMARY KEY,
    origin_id TEXT NOT NULL,
    origin_name TEXT NOT NULL,
    destination_id TEXT NOT NULL,
    entrance_id TEXT NOT NULL,
    label TEXT NOT NULL,
    summary TEXT NOT NULL,
    transfers INTEGER NOT NULL,
    reverse_supported INTEGER NOT NULL,
    is_fictional INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS route_segments (
    segment_id TEXT PRIMARY KEY,
    route_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    from_label TEXT NOT NULL,
    to_label TEXT NOT NULL,
    from_lat REAL NOT NULL,
    from_lon REAL NOT NULL,
    to_lat REAL NOT NULL,
    to_lon REAL NOT NULL,
    mode TEXT NOT NULL,
    distance_m INTEGER NOT NULL,
    duration_min REAL NOT NULL,
    has_stairs INTEGER,
    stair_count INTEGER,
    max_slope_percent REAL,
    curb_cuts_accessible INTEGER,
    indoor INTEGER NOT NULL,
    weather_exposed INTEGER NOT NULL,
    elevator_id TEXT,
    elevator_schedule_start TEXT,
    elevator_schedule_end TEXT,
    transit_access_point_id TEXT,
    accessible_transit INTEGER,
    transit_seating_available INTEGER,
    barriers_json TEXT NOT NULL,
    rest_stops_json TEXT NOT NULL,
    evidence_quality TEXT NOT NULL,
    source TEXT NOT NULL,
    verified_at TEXT,
    conflict_note TEXT,
    notes TEXT NOT NULL,
    FOREIGN KEY (route_id) REFERENCES routes(route_id)
);

CREATE TABLE IF NOT EXISTS disruptions (
    disruption_id TEXT PRIMARY KEY,
    disruption_type TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    title TEXT NOT NULL,
    severity TEXT NOT NULL,
    active INTEGER NOT NULL,
    affects_indoor INTEGER NOT NULL,
    affects_outdoor INTEGER NOT NULL,
    blocks_step_free INTEGER NOT NULL,
    blocks_wheelchair INTEGER NOT NULL,
    blocks_bench INTEGER NOT NULL,
    blocks_transit INTEGER NOT NULL,
    reported_at TEXT NOT NULL,
    expected_clear_at TEXT,
    notes TEXT NOT NULL,
    is_fictional INTEGER NOT NULL
);
"""

_PREFS_SCHEMA = """
CREATE TABLE IF NOT EXISTS user_preferences (
    user_id TEXT PRIMARY KEY,
    preferences_json TEXT NOT NULL,
    consent_granted INTEGER NOT NULL,
    consent_timestamp TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def _opt_bool_to_int(val: bool | None) -> int | None:
    if val is None:
        return None
    return 1 if val else 0


def _int_to_opt_bool(val: int | None) -> bool | None:
    if val is None:
        return None
    return bool(val)


@contextlib.contextmanager
def _connect(db_path: Path) -> Iterator[sqlite3.Connection]:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def seed_operational_db(db_path: Path | None = None, *, reset: bool = False) -> dict[str, Any]:
    """Seed (or reset and re-seed) the fictional operational SQLite database."""
    target = db_path or load_runtime_config().ops_db_path
    if reset and target.exists():
        target.unlink()

    with _connect(target) as conn:
        conn.executescript(_OPS_SCHEMA)
        if not reset:
            existing = conn.execute("SELECT COUNT(*) AS c FROM destinations").fetchone()["c"]
            if existing > 0:
                return get_operational_counts(target)

        conn.execute(
            "INSERT OR REPLACE INTO metadata (key, value) VALUES (?, ?)",
            ("disclaimer", FICTIONAL_DISCLAIMER),
        )
        conn.execute(
            "INSERT OR REPLACE INTO metadata (key, value) VALUES (?, ?)",
            ("seeded_at", get_demo_clock().now_iso()),
        )

        for origin in FIXTURE_ORIGINS.values():
            conn.execute(
                """
                INSERT OR REPLACE INTO origins
                (origin_id, name, aliases_json, lat, lon, is_fictional)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    origin["origin_id"],
                    origin["name"],
                    json.dumps(origin["aliases"]),
                    origin["lat"],
                    origin["lon"],
                    1,
                ),
            )

        for d in FIXTURE_DESTINATIONS:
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
                    _opt_bool_to_int(d.has_elevator),
                    d.elevator_id,
                    _opt_bool_to_int(d.accessible_washroom),
                    _opt_bool_to_int(d.wheelchair_accessible),
                    1 if d.indoor_connected else 0,
                    _opt_bool_to_int(d.seating_available),
                    d.source,
                    d.verified_at,
                    d.evidence_quality,
                    json.dumps(list(d.missing_fields)),
                    d.conflict_note,
                    d.notes,
                    1 if d.is_fictional else 0,
                ),
            )

        for e in FIXTURE_ENTRANCES:
            conn.execute(
                """
                INSERT OR REPLACE INTO entrances VALUES
                (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    e.entrance_id,
                    e.destination_id,
                    e.label,
                    1 if e.is_primary else 0,
                    _opt_bool_to_int(e.step_free),
                    e.step_count,
                    e.doorway_width_cm,
                    _opt_bool_to_int(e.automatic_door),
                    e.ramp_slope_percent,
                    _opt_bool_to_int(e.wheelchair_accessible),
                    1 if e.indoor_connected else 0,
                    e.approach_walk_m,
                    e.source,
                    e.verified_at,
                    e.evidence_quality,
                    e.conflict_note,
                    e.notes,
                ),
            )

        for tap in FIXTURE_TRANSIT_ACCESS_POINTS:
            conn.execute(
                """
                INSERT OR REPLACE INTO transit_access_points VALUES
                (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tap.access_point_id,
                    tap.name,
                    tap.mode,
                    tap.lat,
                    tap.lon,
                    _opt_bool_to_int(tap.step_free),
                    _opt_bool_to_int(tap.wheelchair_boarding),
                    tap.elevator_id,
                    tap.service_start,
                    tap.service_end,
                    tap.elevator_start,
                    tap.elevator_end,
                    1 if tap.indoor_connected else 0,
                    tap.source,
                    tap.verified_at,
                    tap.notes,
                    1 if tap.is_fictional else 0,
                ),
            )

        for rs in FIXTURE_REST_SPOTS:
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
                    1 if rs.indoor else 0,
                    1 if rs.sheltered else 0,
                    1 if rs.has_backrest else 0,
                    1 if rs.has_armrests else 0,
                    _opt_bool_to_int(rs.usable),
                    rs.source,
                    rs.verified_at,
                    rs.notes,
                    1 if rs.is_fictional else 0,
                ),
            )

        for route in FIXTURE_ROUTES:
            conn.execute(
                """
                INSERT OR REPLACE INTO routes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    route.route_id,
                    route.origin_id,
                    route.origin_name,
                    route.destination_id,
                    route.entrance_id,
                    route.label,
                    route.summary,
                    route.transfers,
                    1 if route.reverse_supported else 0,
                    1 if route.is_fictional else 0,
                ),
            )
            for s in route.segments:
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
                        _opt_bool_to_int(s.has_stairs),
                        s.stair_count,
                        s.max_slope_percent,
                        _opt_bool_to_int(s.curb_cuts_accessible),
                        1 if s.indoor else 0,
                        1 if s.weather_exposed else 0,
                        s.elevator_id,
                        s.elevator_schedule_start,
                        s.elevator_schedule_end,
                        s.transit_access_point_id,
                        _opt_bool_to_int(s.accessible_transit),
                        _opt_bool_to_int(s.transit_seating_available),
                        json.dumps(list(s.barriers)),
                        json.dumps([x.to_dict() for x in s.rest_stops]),
                        s.evidence_quality,
                        s.source,
                        s.verified_at,
                        s.conflict_note,
                        s.notes,
                    ),
                )

        for disr in FIXTURE_DISRUPTIONS:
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
                    1 if disr.active else 0,
                    1 if disr.affects_indoor else 0,
                    1 if disr.affects_outdoor else 0,
                    1 if disr.blocks_step_free else 0,
                    1 if disr.blocks_wheelchair else 0,
                    1 if disr.blocks_bench else 0,
                    1 if disr.blocks_transit else 0,
                    disr.reported_at,
                    disr.expected_clear_at,
                    disr.notes,
                    1 if disr.is_fictional else 0,
                ),
            )
        conn.commit()

    return get_operational_counts(target)


def ensure_operational_db(db_path: Path | None = None) -> Path:
    """Ensure the local operational SQLite DB exists and is seeded."""
    target = db_path or load_runtime_config().ops_db_path
    if not target.exists():
        seed_operational_db(target, reset=False)
    else:
        with _connect(target) as conn:
            conn.executescript(_OPS_SCHEMA)
            count = conn.execute("SELECT COUNT(*) AS c FROM destinations").fetchone()["c"]
            if count > 0:
                disr_count = conn.execute("SELECT COUNT(*) AS c FROM disruptions").fetchone()["c"]
                if disr_count < len(FIXTURE_DISRUPTIONS):
                    for disr in FIXTURE_DISRUPTIONS:
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO disruptions VALUES
                            (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                disr.disruption_id,
                                disr.disruption_type,
                                disr.target_type,
                                disr.target_id,
                                disr.title,
                                disr.severity,
                                1 if disr.active else 0,
                                1 if disr.affects_indoor else 0,
                                1 if disr.affects_outdoor else 0,
                                1 if disr.blocks_step_free else 0,
                                1 if disr.blocks_wheelchair else 0,
                                1 if disr.blocks_bench else 0,
                                1 if disr.blocks_transit else 0,
                                disr.reported_at,
                                disr.expected_clear_at,
                                disr.notes,
                                1 if disr.is_fictional else 0,
                            ),
                        )
        if count == 0:
            seed_operational_db(target, reset=False)
    return target


def get_operational_counts(db_path: Path | None = None) -> dict[str, Any]:
    """Return record counts and fictional label from the operational SQLite DB."""
    target = ensure_operational_db(db_path)
    with _connect(target) as conn:
        counts = {
            table: conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()["c"]
            for table in (
                "origins",
                "destinations",
                "entrances",
                "transit_access_points",
                "rest_spots",
                "routes",
                "route_segments",
                "disruptions",
            )
        }
        active_disruptions = conn.execute(
            "SELECT COUNT(*) AS c FROM disruptions WHERE active = 1"
        ).fetchone()["c"]
    return {
        "db_path": str(target),
        "is_fictional": True,
        "disclaimer": FICTIONAL_DISCLAIMER,
        "counts": counts,
        "active_disruptions": active_disruptions,
    }


def reset_all_local_databases(config: RuntimeConfig | None = None) -> dict[str, Any]:
    """Reset both operational fixtures and local user preference/session/memory DBs."""
    cfg = config or load_runtime_config()
    for p in (cfg.prefs_db_path, cfg.adk_session_db_path, cfg.adk_memory_db_path):
        if p.exists():
            p.unlink()
    ops_summary = seed_operational_db(cfg.ops_db_path, reset=True)
    ensure_preferences_db(cfg.prefs_db_path)
    return {
        "status": "reset_complete",
        "operational": ops_summary,
        "preferences_db": str(cfg.prefs_db_path),
    }


class OperationalRepository:
    """Read/write repository for simulated operational facts in SQLite.

    Cloud migration seam (implements ``app.providers.OperationalDataStore``):
    A future Firestore-backed operational store can implement the same read/list
    interface for municipal/transit/community datasets, while respecting Google
    Maps Platform caching restrictions (see ``CLOUD_MIGRATION.md``).
    """

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = ensure_operational_db(db_path)

    def resolve_origin(self, origin: str) -> dict[str, Any] | None:
        cleaned = origin.strip().lower()
        with _connect(self.db_path) as conn:
            rows = conn.execute("SELECT * FROM origins").fetchall()
        for row in rows:
            aliases = json.loads(row["aliases_json"])
            if (
                cleaned == row["origin_id"].lower()
                or cleaned == row["name"].lower()
                or cleaned in [a.lower() for a in aliases]
                or any(a.lower() in cleaned for a in aliases if len(a) >= 5)
            ):
                return {
                    "origin_id": row["origin_id"],
                    "name": row["name"],
                    "lat": row["lat"],
                    "lon": row["lon"],
                    "is_fictional": bool(row["is_fictional"]),
                }
        return None

    def list_destinations(self, category: str | None = None) -> list[Destination]:
        with _connect(self.db_path) as conn:
            if category:
                rows = conn.execute(
                    "SELECT * FROM destinations WHERE LOWER(category) = LOWER(?) ORDER BY destination_id",
                    (category,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM destinations ORDER BY destination_id"
                ).fetchall()
        return [self._row_to_destination(r) for r in rows]

    def get_destination(self, destination_id: str) -> Destination | None:
        with _connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM destinations WHERE destination_id = ? OR LOWER(name) = LOWER(?)",
                (destination_id, destination_id),
            ).fetchone()
        return self._row_to_destination(row) if row else None

    def list_entrances(self, destination_id: str) -> list[Entrance]:
        with _connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT * FROM entrances WHERE destination_id = ? ORDER BY is_primary DESC, entrance_id",
                (destination_id,),
            ).fetchall()
        return [self._row_to_entrance(r) for r in rows]

    def get_entrance(self, entrance_id: str) -> Entrance | None:
        with _connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM entrances WHERE entrance_id = ?", (entrance_id,)
            ).fetchone()
        return self._row_to_entrance(row) if row else None

    def list_transit_access_points(self) -> list[TransitAccessPoint]:
        with _connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT * FROM transit_access_points ORDER BY access_point_id"
            ).fetchall()
        return [self._row_to_tap(r) for r in rows]

    def get_transit_access_point(self, access_point_id: str) -> TransitAccessPoint | None:
        with _connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM transit_access_points WHERE access_point_id = ?",
                (access_point_id,),
            ).fetchone()
        return self._row_to_tap(row) if row else None

    def list_rest_spots(self) -> dict[str, RestSpot]:
        with _connect(self.db_path) as conn:
            rows = conn.execute("SELECT * FROM rest_spots ORDER BY rest_id").fetchall()
        return {r["rest_id"]: self._row_to_rest_spot(r) for r in rows}

    def list_routes(
        self,
        *,
        destination_id: str | None = None,
        origin_id: str | None = None,
    ) -> list[CandidateRoute]:
        clauses: list[str] = []
        params: list[Any] = []
        if destination_id:
            clauses.append("destination_id = ?")
            params.append(destination_id)
        if origin_id:
            clauses.append("origin_id = ?")
            params.append(origin_id)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with _connect(self.db_path) as conn:
            route_rows = conn.execute(
                f"SELECT * FROM routes {where_sql} ORDER BY route_id", params
            ).fetchall()
            results: list[CandidateRoute] = []
            for rr in route_rows:
                seg_rows = conn.execute(
                    "SELECT * FROM route_segments WHERE route_id = ? ORDER BY seq ASC",
                    (rr["route_id"],),
                ).fetchall()
                results.append(self._rows_to_route(rr, seg_rows))
        return results

    def get_route(self, route_id: str) -> CandidateRoute | None:
        with _connect(self.db_path) as conn:
            rr = conn.execute(
                "SELECT * FROM routes WHERE route_id = ?", (route_id,)
            ).fetchone()
            if not rr:
                return None
            seg_rows = conn.execute(
                "SELECT * FROM route_segments WHERE route_id = ? ORDER BY seq ASC",
                (route_id,),
            ).fetchall()
        return self._rows_to_route(rr, seg_rows)

    def list_disruptions(self, *, active_only: bool = True) -> list[Disruption]:
        sql = "SELECT * FROM disruptions"
        if active_only:
            sql += " WHERE active = 1"
        sql += " ORDER BY disruption_id"
        with _connect(self.db_path) as conn:
            rows = conn.execute(sql).fetchall()
        return [self._row_to_disruption(r) for r in rows]

    def set_disruption_active(
        self, disruption_id: str, *, active: bool, reported_at: str | None = None
    ) -> Disruption | None:
        """Toggle a simulated disruption active/inactive in operational SQLite."""
        ts = reported_at or get_demo_clock().now_iso()
        with _connect(self.db_path) as conn:
            cur = conn.execute(
                "UPDATE disruptions SET active = ?, reported_at = ? WHERE disruption_id = ?",
                (1 if active else 0, ts, disruption_id),
            )
            conn.commit()
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM disruptions WHERE disruption_id = ?", (disruption_id,)
            ).fetchone()
        return self._row_to_disruption(row) if row else None

    def upsert_disruption(self, disruption: Disruption) -> Disruption:
        """Insert or update a simulated operational disruption in SQLite."""
        with _connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO disruptions VALUES
                (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    disruption.disruption_id,
                    disruption.disruption_type,
                    disruption.target_type,
                    disruption.target_id,
                    disruption.title,
                    disruption.severity,
                    1 if disruption.active else 0,
                    1 if disruption.affects_indoor else 0,
                    1 if disruption.affects_outdoor else 0,
                    1 if disruption.blocks_step_free else 0,
                    1 if disruption.blocks_wheelchair else 0,
                    1 if disruption.blocks_bench else 0,
                    1 if disruption.blocks_transit else 0,
                    disruption.reported_at,
                    disruption.expected_clear_at,
                    disruption.notes,
                    1 if disruption.is_fictional else 0,
                ),
            )
            conn.commit()
        return disruption

    @staticmethod
    def _row_to_destination(r: sqlite3.Row) -> Destination:
        return Destination(
            destination_id=r["destination_id"],
            name=r["name"],
            category=r["category"],
            address=r["address"],
            neighborhood=r["neighborhood"],
            lat=r["lat"],
            lon=r["lon"],
            open_time=r["open_time"],
            close_time=r["close_time"],
            has_elevator=_int_to_opt_bool(r["has_elevator"]),
            elevator_id=r["elevator_id"],
            accessible_washroom=_int_to_opt_bool(r["accessible_washroom"]),
            wheelchair_accessible=_int_to_opt_bool(r["wheelchair_accessible"]),
            indoor_connected=bool(r["indoor_connected"]),
            seating_available=_int_to_opt_bool(r["seating_available"]),
            source=r["source"],
            verified_at=r["verified_at"],
            evidence_quality=r["evidence_quality"],
            missing_fields=tuple(json.loads(r["missing_fields_json"])),
            conflict_note=r["conflict_note"],
            notes=r["notes"],
            is_fictional=bool(r["is_fictional"]),
        )

    @staticmethod
    def _row_to_entrance(r: sqlite3.Row) -> Entrance:
        return Entrance(
            entrance_id=r["entrance_id"],
            destination_id=r["destination_id"],
            label=r["label"],
            is_primary=bool(r["is_primary"]),
            step_free=_int_to_opt_bool(r["step_free"]),
            step_count=r["step_count"],
            doorway_width_cm=r["doorway_width_cm"],
            automatic_door=_int_to_opt_bool(r["automatic_door"]),
            ramp_slope_percent=r["ramp_slope_percent"],
            wheelchair_accessible=_int_to_opt_bool(r["wheelchair_accessible"]),
            indoor_connected=bool(r["indoor_connected"]),
            approach_walk_m=r["approach_walk_m"],
            source=r["source"],
            verified_at=r["verified_at"],
            evidence_quality=r["evidence_quality"],
            conflict_note=r["conflict_note"],
            notes=r["notes"],
        )

    @staticmethod
    def _row_to_tap(r: sqlite3.Row) -> TransitAccessPoint:
        return TransitAccessPoint(
            access_point_id=r["access_point_id"],
            name=r["name"],
            mode=r["mode"],
            lat=r["lat"],
            lon=r["lon"],
            step_free=_int_to_opt_bool(r["step_free"]),
            wheelchair_boarding=_int_to_opt_bool(r["wheelchair_boarding"]),
            elevator_id=r["elevator_id"],
            service_start=r["service_start"],
            service_end=r["service_end"],
            elevator_start=r["elevator_start"],
            elevator_end=r["elevator_end"],
            indoor_connected=bool(r["indoor_connected"]),
            source=r["source"],
            verified_at=r["verified_at"],
            notes=r["notes"],
            is_fictional=bool(r["is_fictional"]),
        )

    @staticmethod
    def _row_to_rest_spot(r: sqlite3.Row) -> RestSpot:
        return RestSpot(
            rest_id=r["rest_id"],
            name=r["name"],
            lat=r["lat"],
            lon=r["lon"],
            indoor=bool(r["indoor"]),
            sheltered=bool(r["sheltered"]),
            has_backrest=bool(r["has_backrest"]),
            has_armrests=bool(r["has_armrests"]),
            usable=_int_to_opt_bool(r["usable"]),
            source=r["source"],
            verified_at=r["verified_at"],
            notes=r["notes"],
            is_fictional=bool(r["is_fictional"]),
        )

    @staticmethod
    def _rows_to_route(
        rr: sqlite3.Row, seg_rows: list[sqlite3.Row]
    ) -> CandidateRoute:
        segments = tuple(
            RouteSegment(
                segment_id=s["segment_id"],
                route_id=s["route_id"],
                seq=s["seq"],
                from_label=s["from_label"],
                to_label=s["to_label"],
                from_lat=s["from_lat"],
                from_lon=s["from_lon"],
                to_lat=s["to_lat"],
                to_lon=s["to_lon"],
                mode=s["mode"],
                distance_m=s["distance_m"],
                duration_min=s["duration_min"],
                has_stairs=_int_to_opt_bool(s["has_stairs"]),
                stair_count=s["stair_count"],
                max_slope_percent=s["max_slope_percent"],
                curb_cuts_accessible=_int_to_opt_bool(s["curb_cuts_accessible"]),
                indoor=bool(s["indoor"]),
                weather_exposed=bool(s["weather_exposed"]),
                elevator_id=s["elevator_id"],
                elevator_schedule_start=s["elevator_schedule_start"],
                elevator_schedule_end=s["elevator_schedule_end"],
                transit_access_point_id=s["transit_access_point_id"],
                accessible_transit=_int_to_opt_bool(s["accessible_transit"]),
                transit_seating_available=_int_to_opt_bool(s["transit_seating_available"]),
                barriers=tuple(json.loads(s["barriers_json"])),
                rest_stops=tuple(
                    SegmentRestStop(rest_id=x["rest_id"], offset_m=int(x["offset_m"]))
                    for x in json.loads(s["rest_stops_json"])
                ),
                evidence_quality=s["evidence_quality"],
                source=s["source"],
                verified_at=s["verified_at"],
                conflict_note=s["conflict_note"],
                notes=s["notes"],
            )
            for s in seg_rows
        )
        return CandidateRoute(
            route_id=rr["route_id"],
            origin_id=rr["origin_id"],
            origin_name=rr["origin_name"],
            destination_id=rr["destination_id"],
            entrance_id=rr["entrance_id"],
            label=rr["label"],
            summary=rr["summary"],
            transfers=rr["transfers"],
            segments=segments,
            reverse_supported=bool(rr["reverse_supported"]),
            is_fictional=bool(rr["is_fictional"]),
        )

    @staticmethod
    def _row_to_disruption(r: sqlite3.Row) -> Disruption:
        return Disruption(
            disruption_id=r["disruption_id"],
            disruption_type=r["disruption_type"],
            target_type=r["target_type"],
            target_id=r["target_id"],
            title=r["title"],
            severity=r["severity"],
            active=bool(r["active"]),
            affects_indoor=bool(r["affects_indoor"]),
            affects_outdoor=bool(r["affects_outdoor"]),
            blocks_step_free=bool(r["blocks_step_free"]),
            blocks_wheelchair=bool(r["blocks_wheelchair"]),
            blocks_bench=bool(r["blocks_bench"]),
            blocks_transit=bool(r["blocks_transit"]),
            reported_at=r["reported_at"],
            expected_clear_at=r["expected_clear_at"],
            notes=r["notes"],
            is_fictional=bool(r["is_fictional"]),
        )


def ensure_preferences_db(db_path: Path | None = None) -> Path:
    """Ensure the separate user-preferences SQLite database exists."""
    target = db_path or load_runtime_config().prefs_db_path
    with _connect(target) as conn:
        conn.executescript(_PREFS_SCHEMA)
        conn.commit()
    return target


class PreferencesRepository:
    """Consent-gated local SQLite store for user mobility preferences.

    Kept strictly separate from operational facts (elevators, disruptions,
    opening hours), which are always refreshed from ``OperationalRepository``.

    Cloud migration seam (implements ``app.providers.PreferenceMemoryStore``):
    Replace with a consent-gated Firestore user-preferences collection (with
    IAM/security rules + deletion SLA) and optional Vertex AI Memory Bank recall.
    """

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = ensure_preferences_db(db_path)

    def get(self, user_id: str) -> dict[str, Any] | None:
        with _connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM user_preferences WHERE user_id = ?", (user_id,)
            ).fetchone()
        if not row:
            return None
        return {
            "user_id": row["user_id"],
            "preferences": json.loads(row["preferences_json"]),
            "consent_granted": bool(row["consent_granted"]),
            "consent_timestamp": row["consent_timestamp"],
            "updated_at": row["updated_at"],
        }

    def save(
        self,
        user_id: str,
        preferences: dict[str, Any],
        *,
        consent_granted: bool,
        timestamp_iso: str | None = None,
    ) -> dict[str, Any]:
        if not consent_granted:
            raise PermissionError(
                "Explicit user permission (consent_granted=True) is required before saving preferences."
            )
        ts = timestamp_iso or get_demo_clock().now_iso()
        existing = self.get(user_id)
        consent_ts = existing["consent_timestamp"] if existing else ts
        with _connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO user_preferences
                (user_id, preferences_json, consent_granted, consent_timestamp, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (user_id, json.dumps(preferences, sort_keys=True), 1, consent_ts, ts),
            )
            conn.commit()
        return self.get(user_id) or {}

    def edit(
        self,
        user_id: str,
        updates: dict[str, Any],
        *,
        consent_granted: bool,
        timestamp_iso: str | None = None,
    ) -> dict[str, Any]:
        if not consent_granted:
            raise PermissionError(
                "Explicit user permission (consent_granted=True) is required before editing saved preferences."
            )
        existing = self.get(user_id)
        merged = dict(existing["preferences"]) if existing else {}
        for key, value in updates.items():
            if value is None:
                merged.pop(key, None)
            else:
                merged[key] = value
        return self.save(
            user_id, merged, consent_granted=True, timestamp_iso=timestamp_iso
        )

    def delete(self, user_id: str) -> bool:
        with _connect(self.db_path) as conn:
            cur = conn.execute(
                "DELETE FROM user_preferences WHERE user_id = ?", (user_id,)
            )
            conn.commit()
        return cur.rowcount > 0
