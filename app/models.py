"""Pure standard-library domain models for AccessAI.

All models enforce strict separation between:
- Functional mandatory constraints vs. soft preferences (never medical diagnoses).
- Deterministic classification states: INCOMPATIBLE, UNKNOWN, COMPATIBLE.
- Fictional operational fixtures vs. user-consented preferences.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class CompatibilityStatus(str, Enum):
    """Deterministic 3-way classification required for every route assessment."""

    INCOMPATIBLE = "INCOMPATIBLE"
    UNKNOWN = "UNKNOWN"
    COMPATIBLE = "COMPATIBLE"


class EvidenceQuality(str, Enum):
    """Quality indicator for accessibility and route evidence."""

    VERIFIED = "verified"
    PARTIAL = "partial"
    MISSING = "missing"
    STALE = "stale"
    CONFLICTING = "conflicting"


@dataclass(frozen=True)
class MandatoryConstraints:
    """Functional mandatory constraints that must NEVER be silently relaxed.

    Captures functional requirements only (no diagnoses, age, or medical data).
    """

    step_free_required: bool = False
    wheelchair_required: bool = False
    min_doorway_width_cm: int | None = None
    elevator_required: bool = False
    max_total_walk_m: int | None = None
    max_continuous_walk_m: int | None = None
    max_slope_percent: float | None = None
    accessible_washroom_required: bool = False
    accessible_transit_required: bool = False
    avoid_severe_weather_barriers: bool = False
    arrival_deadline_iso: str | None = None
    return_deadline_iso: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class MobilityPreferences:
    """Soft preferences used for transparent ranking among COMPATIBLE routes."""

    prefer_indoor: bool = False
    prefer_weather_shelter: bool = False
    prefer_fewer_transfers: bool = True
    prefer_extra_seating: bool = True
    prefer_avoid_single_elevator_dependency: bool = False
    prefer_automatic_doors: bool = False
    preferred_rest_interval_m: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class MobilityNeedProfile:
    """Combined functional profile separating mandatory constraints and preferences."""

    mandatory: MandatoryConstraints = field(default_factory=MandatoryConstraints)
    preferences: MobilityPreferences = field(default_factory=MobilityPreferences)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mandatory": self.mandatory.to_dict(),
            "preferences": self.preferences.to_dict(),
        }


@dataclass(frozen=True)
class Entrance:
    """A physical entrance to a fictional destination."""

    entrance_id: str
    destination_id: str
    label: str
    is_primary: bool
    step_free: bool | None
    step_count: int | None
    doorway_width_cm: int | None
    automatic_door: bool | None
    ramp_slope_percent: float | None
    wheelchair_accessible: bool | None
    indoor_connected: bool
    approach_walk_m: int
    source: str
    verified_at: str | None
    evidence_quality: str = EvidenceQuality.VERIFIED.value
    conflict_note: str | None = None
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Destination:
    """A fictional downtown-Toronto-inspired destination."""

    destination_id: str
    name: str
    category: str  # pharmacy | grocery | restaurant | clinic | public_building | transit_station
    address: str
    neighborhood: str
    lat: float
    lon: float
    open_time: str  # HH:MM local time
    close_time: str  # HH:MM local time
    has_elevator: bool | None
    elevator_id: str | None
    accessible_washroom: bool | None
    wheelchair_accessible: bool | None
    indoor_connected: bool
    seating_available: bool | None
    source: str
    verified_at: str | None
    evidence_quality: str = EvidenceQuality.VERIFIED.value
    missing_fields: tuple[str, ...] = ()
    conflict_note: str | None = None
    notes: str = ""
    is_fictional: bool = True

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["missing_fields"] = list(self.missing_fields)
        return data


@dataclass(frozen=True)
class TransitAccessPoint:
    """A fictional transit stop or station entrance."""

    access_point_id: str
    name: str
    mode: str  # subway | streetcar | bus
    lat: float
    lon: float
    step_free: bool | None
    wheelchair_boarding: bool | None
    elevator_id: str | None
    service_start: str  # HH:MM
    service_end: str  # HH:MM
    elevator_start: str | None  # HH:MM
    elevator_end: str | None  # HH:MM
    indoor_connected: bool
    source: str
    verified_at: str | None
    notes: str = ""
    is_fictional: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RestSpot:
    """A fictional bench or seating location along pedestrian routes."""

    rest_id: str
    name: str
    lat: float
    lon: float
    indoor: bool
    sheltered: bool
    has_backrest: bool
    has_armrests: bool
    usable: bool | None  # None means unverified/unknown
    source: str
    verified_at: str | None
    notes: str = ""
    is_fictional: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SegmentRestStop:
    """A rest spot positioned at a specific distance offset along a route segment."""

    rest_id: str
    offset_m: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RouteSegment:
    """An ordered leg within a candidate journey."""

    segment_id: str
    route_id: str
    seq: int
    from_label: str
    to_label: str
    from_lat: float
    from_lon: float
    to_lat: float
    to_lon: float
    mode: str  # walk | indoor_walk | subway | streetcar | bus | elevator
    distance_m: int
    duration_min: float
    has_stairs: bool | None
    stair_count: int | None
    max_slope_percent: float | None
    curb_cuts_accessible: bool | None
    indoor: bool
    weather_exposed: bool
    elevator_id: str | None
    elevator_schedule_start: str | None
    elevator_schedule_end: str | None
    transit_access_point_id: str | None
    accessible_transit: bool | None
    transit_seating_available: bool | None
    barriers: tuple[str, ...] = ()
    rest_stops: tuple[SegmentRestStop, ...] = ()
    evidence_quality: str = EvidenceQuality.VERIFIED.value
    source: str = "Fictional Municipal Accessibility Feed"
    verified_at: str | None = None
    conflict_note: str | None = None
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["barriers"] = list(self.barriers)
        data["rest_stops"] = [rs.to_dict() for rs in self.rest_stops]
        return data


@dataclass(frozen=True)
class CandidateRoute:
    """A complete origin-to-destination-entrance journey candidate."""

    route_id: str
    origin_id: str
    origin_name: str
    destination_id: str
    entrance_id: str
    label: str
    summary: str
    transfers: int
    segments: tuple[RouteSegment, ...]
    reverse_supported: bool = True
    is_fictional: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "route_id": self.route_id,
            "origin_id": self.origin_id,
            "origin_name": self.origin_name,
            "destination_id": self.destination_id,
            "entrance_id": self.entrance_id,
            "label": self.label,
            "summary": self.summary,
            "transfers": self.transfers,
            "reverse_supported": self.reverse_supported,
            "is_fictional": self.is_fictional,
            "segments": [s.to_dict() for s in self.segments],
        }


@dataclass(frozen=True)
class Disruption:
    """A simulated live operational disruption stored in SQLite."""

    disruption_id: str
    disruption_type: str  # elevator_outage | construction | closed_entrance | blocked_sidewalk | transit_unavailable | bench_unavailable | weather_barrier
    target_type: str  # elevator | entrance | segment | transit | rest_spot | area
    target_id: str
    title: str
    severity: str  # blocking | caution | info
    active: bool
    affects_indoor: bool
    affects_outdoor: bool
    blocks_step_free: bool
    blocks_wheelchair: bool
    blocks_bench: bool
    blocks_transit: bool
    reported_at: str
    expected_clear_at: str | None
    notes: str = ""
    is_fictional: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
