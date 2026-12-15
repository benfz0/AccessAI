"""Pure standard-library geographic distance and travel-time helpers."""

from __future__ import annotations

import math

EARTH_RADIUS_M = 6_371_000.0

# Mobility-conscious deterministic speeds used across fixtures and validation.
WALK_SPEED_M_PER_MIN = 50.0  # 3.0 km/h (0.83 m/s) comfortable mobility pace
SUBWAY_SPEED_M_PER_MIN = 400.0
STREETCAR_SPEED_M_PER_MIN = 230.0
BUS_SPEED_M_PER_MIN = 250.0


def haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance in metres between two WGS-84 coordinates."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return EARTH_RADIUS_M * c


def estimate_segment_duration_min(mode: str, distance_m: int) -> float:
    """Estimate deterministic travel duration in minutes for a segment."""
    if mode == "elevator":
        return 1.5
    if mode in ("walk", "indoor_walk"):
        return max(1.0, round(distance_m / WALK_SPEED_M_PER_MIN, 1))
    if mode == "subway":
        return round(4.0 + (distance_m / SUBWAY_SPEED_M_PER_MIN), 1)
    if mode == "streetcar":
        return round(5.0 + (distance_m / STREETCAR_SPEED_M_PER_MIN), 1)
    if mode == "bus":
        return round(5.0 + (distance_m / BUS_SPEED_M_PER_MIN), 1)
    return max(1.0, round(distance_m / WALK_SPEED_M_PER_MIN, 1))
