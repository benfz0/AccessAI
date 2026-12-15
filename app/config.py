"""Runtime configuration for AccessAI (local-first, Gemini disabled by default).

Reads environment variables using only the Python standard library. No
credentials are requested or validated while ``ACCESSAI_ENABLE_GEMINI`` is false.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"
DEFAULT_LOGS_DIR = PROJECT_ROOT / "logs"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
DEFAULT_DEMO_NOW_ISO = "2026-12-15T10:30:00-05:00"

# Data freshness thresholds used by deterministic UNKNOWN classification.
STRUCTURAL_STALE_DAYS = 90
OPERATIONAL_STALE_HOURS = 24

_TRUTHY_VALUES = frozenset({"1", "true", "yes", "on"})


@dataclass(frozen=True)
class RuntimeConfig:
    """Immutable local runtime configuration for AccessAI."""

    enable_gemini: bool = False
    gemini_model: str = DEFAULT_GEMINI_MODEL
    ops_db_path: Path = DEFAULT_DATA_DIR / "accessai_ops.db"
    prefs_db_path: Path = DEFAULT_DATA_DIR / "accessai_prefs.db"
    adk_session_db_path: Path = DEFAULT_DATA_DIR / "adk_sessions.db"
    adk_memory_db_path: Path = DEFAULT_DATA_DIR / "adk_memory.db"
    observability_log_path: Path = DEFAULT_LOGS_DIR / "accessai_observability.jsonl"
    demo_now_iso: str = DEFAULT_DEMO_NOW_ISO
    local_only: bool = True


def _parse_bool(raw: str | None, *, default: bool = False) -> bool:
    if raw is None:
        return default
    return raw.strip().lower() in _TRUTHY_VALUES


def _resolve_path(raw: str | None, default: Path) -> Path:
    if not raw or not raw.strip():
        return default
    candidate = Path(raw.strip())
    if not candidate.is_absolute():
        return (PROJECT_ROOT / candidate).resolve()
    return candidate


def load_runtime_config(env: Mapping[str, str] | None = None) -> RuntimeConfig:
    """Load runtime configuration from ``env`` (defaults to ``os.environ``)."""
    source = os.environ if env is None else env
    enable_gemini = _parse_bool(source.get("ACCESSAI_ENABLE_GEMINI"), default=False)
    model = (source.get("ACCESSAI_GEMINI_MODEL") or DEFAULT_GEMINI_MODEL).strip()
    if not model:
        model = DEFAULT_GEMINI_MODEL
    data_dir = _resolve_path(source.get("ACCESSAI_DATA_DIR"), DEFAULT_DATA_DIR)
    ops_db = _resolve_path(
        source.get("ACCESSAI_OPS_DB_PATH"), data_dir / "accessai_ops.db"
    )
    prefs_db = _resolve_path(
        source.get("ACCESSAI_PREFS_DB_PATH"), data_dir / "accessai_prefs.db"
    )
    session_db = _resolve_path(
        source.get("ACCESSAI_ADK_SESSION_DB_PATH"), data_dir / "adk_sessions.db"
    )
    memory_db = _resolve_path(
        source.get("ACCESSAI_ADK_MEMORY_DB_PATH"), data_dir / "adk_memory.db"
    )
    obs_log = _resolve_path(
        source.get("ACCESSAI_OBSERVABILITY_LOG_PATH"),
        DEFAULT_LOGS_DIR / "accessai_observability.jsonl",
    )
    demo_now = (source.get("ACCESSAI_DEMO_NOW") or DEFAULT_DEMO_NOW_ISO).strip()
    if not demo_now:
        demo_now = DEFAULT_DEMO_NOW_ISO

    return RuntimeConfig(
        enable_gemini=enable_gemini,
        gemini_model=model,
        ops_db_path=ops_db,
        prefs_db_path=prefs_db,
        adk_session_db_path=session_db,
        adk_memory_db_path=memory_db,
        observability_log_path=obs_log,
        demo_now_iso=demo_now,
        local_only=True,
    )
    # Cloud migration seam (see .env.example & CLOUD_MIGRATION.md):
    # Future provider selection flags (ACCESSAI_OPS_STORE, ACCESSAI_PLACES_PROVIDER,
    # ACCESSAI_ROUTES_PROVIDER, ACCESSAI_DISRUPTIONS_PROVIDER) will resolve here
    # while preserving offline local defaults whenever unset.
