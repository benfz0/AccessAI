"""Controllable local clock for reproducible AccessAI tests and demos."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.config import DEFAULT_DEMO_NOW_ISO, load_runtime_config

# Toronto winter/standard offset (-05:00) used across fictional fixtures.
TORONTO_TZ = timezone(timedelta(hours=-5))


def parse_iso_datetime(value: str) -> datetime:
    """Parse an ISO-8601 timestamp string, attaching Toronto TZ if naive."""
    cleaned = value.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=TORONTO_TZ)
    return dt


class DemoClock:
    """Deterministic controllable clock for tests and local demonstrations."""

    def __init__(self, initial_iso: str | None = None) -> None:
        if initial_iso is None:
            initial_iso = load_runtime_config().demo_now_iso
        self._now: datetime = parse_iso_datetime(initial_iso)

    def now(self) -> datetime:
        """Return the current controlled timestamp."""
        return self._now

    def now_iso(self) -> str:
        """Return the current controlled timestamp as an ISO-8601 string."""
        return self._now.isoformat()

    def set_iso(self, value: str) -> datetime:
        """Set the clock to an explicit ISO-8601 timestamp."""
        self._now = parse_iso_datetime(value)
        return self._now

    def advance_minutes(self, minutes: int) -> datetime:
        """Advance the clock forward (or backward if negative) by minutes."""
        self._now = self._now + timedelta(minutes=minutes)
        return self._now

    def reset(self, iso_value: str = DEFAULT_DEMO_NOW_ISO) -> datetime:
        """Reset the clock back to the default demo timestamp."""
        self._now = parse_iso_datetime(iso_value)
        return self._now


# Shared default clock instance used by tools unless a custom clock is injected.
_DEFAULT_CLOCK = DemoClock()


def get_demo_clock() -> DemoClock:
    """Return the process-local controllable demo clock."""
    return _DEFAULT_CLOCK


def set_demo_time(iso_value: str) -> str:
    """Set the shared demo clock to ``iso_value`` and return its ISO string."""
    return _DEFAULT_CLOCK.set_iso(iso_value).isoformat()


def reset_demo_time(iso_value: str = DEFAULT_DEMO_NOW_ISO) -> str:
    """Reset the shared demo clock to ``iso_value`` and return its ISO string."""
    return _DEFAULT_CLOCK.reset(iso_value).isoformat()
