"""Integration boundary protocols for replacing local synthetic providers in the future.

Pure Python standard library (``typing.Protocol``). Defines the exact seams
where cloud-hosted services and Toronto pilot feeds can later replace the
default offline SQLite/synthetic providers WITHOUT changing deterministic
accessibility evaluation rules in ``app/evaluator.py``.

Local offline execution remains the sole active implementation during Steps 1-5.
See ``CLOUD_MIGRATION.md`` for full cloud and Toronto pilot transition designs.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from app.models import (
    CandidateRoute,
    Destination,
    Disruption,
    Entrance,
    RestSpot,
    TransitAccessPoint,
)


@runtime_checkable
class OperationalDataStore(Protocol):
    """Boundary for operational accessibility entities and live simulated/real conditions.

    Current local provider: ``app.storage.OperationalRepository`` (SQLite).
    Future cloud provider: Google Cloud Firestore (populated from municipal open
    data, transit feeds, weather alerts, and moderated community verifications;
    NEVER caches restricted Google Maps Platform content beyond ToS exceptions).
    """

    def resolve_origin(self, origin: str) -> dict[str, Any] | None: ...
    def list_destinations(self, category: str | None = None) -> list[Destination]: ...
    def get_destination(self, destination_id: str) -> Destination | None: ...
    def list_entrances(self, destination_id: str) -> list[Entrance]: ...
    def get_entrance(self, entrance_id: str) -> Entrance | None: ...
    def list_transit_access_points(self) -> list[TransitAccessPoint]: ...
    def list_rest_spots(self) -> dict[str, RestSpot]: ...
    def list_routes(
        self,
        *,
        destination_id: str | None = None,
        origin_id: str | None = None,
    ) -> list[CandidateRoute]: ...
    def get_route(self, route_id: str) -> CandidateRoute | None: ...
    def list_disruptions(self, *, active_only: bool = True) -> list[Disruption]: ...


@runtime_checkable
class PreferenceMemoryStore(Protocol):
    """Boundary for consent-gated, functional-only user mobility preferences.

    Current local provider: ``app.storage.PreferencesRepository`` (separate SQLite DB).
    Future cloud provider: Consent-gated Firestore user-preferences collection
    (for deterministic constraint fields) paired optionally with Vertex AI Agent
    Engine Sessions & Memory Bank (for conversational recall). Always kept
    strictly separate from operational accessibility facts.
    """

    def get(self, user_id: str) -> dict[str, Any] | None: ...
    def save(
        self,
        user_id: str,
        preferences: dict[str, Any],
        *,
        consent_granted: bool,
        timestamp_iso: str | None = None,
    ) -> dict[str, Any]: ...
    def edit(
        self,
        user_id: str,
        updates: dict[str, Any],
        *,
        consent_granted: bool,
        timestamp_iso: str | None = None,
    ) -> dict[str, Any]: ...
    def delete(self, user_id: str) -> bool: ...


@runtime_checkable
class DestinationSearchProvider(Protocol):
    """Boundary for nearby destination discovery and venue accessibility metadata.

    Current local provider: ``app.tools.find_nearby_destinations`` and
    ``app.tools.get_accessibility_details`` backed by fictional SQLite fixtures.
    Future pilot provider: Google Places API (New) (live on-demand queries with
    strict ``X-Goog-FieldMask``; only ``place_id`` persisted per ToS) merged with
    independent municipal washroom/facility datasets and verified community
    entrance/doorway/slope audits (missing fields remain ``None`` -> ``UNKNOWN``).
    """

    def search_nearby(
        self,
        *,
        origin: str,
        category: str | None = None,
        radius_m: int = 2000,
        open_at_iso: str | None = None,
        only_open: bool = False,
    ) -> dict[str, Any]: ...

    def get_accessibility_details(self, *, destination_id: str) -> dict[str, Any]: ...


@runtime_checkable
class RoutingProvider(Protocol):
    """Boundary for retrieving ordered multi-modal journey segments to a destination.

    Current local provider: ``app.tools.get_candidate_routes`` backed by SQLite.
    Future pilot provider: Google Maps Routes API (``computeRoutes`` on demand,
    never cached per ToS) enriched at evaluation time with independent pedestrian
    curb-cut/slope/bench overlays (OpenStreetMap, City of Toronto street
    furniture, PATH maps) and TTC/Metrolinx accessibility attributes.
    """

    def get_candidate_routes(
        self,
        *,
        destination_id: str,
        origin: str = "origin_union_commons",
    ) -> dict[str, Any]: ...


@runtime_checkable
class DisruptionFeedProvider(Protocol):
    """Boundary for live operational disruptions affecting journeys.

    Current local provider: ``app.tools.check_disruptions`` backed by SQLite.
    Future Toronto pilot providers:
      - TTC GTFS-Realtime Service Alerts (elevator & escalator outages)
      - Metrolinx / GO Transit Open Data Service Alerts (station elevators)
      - City of Toronto Open Data Road Restrictions (construction & closures)
      - Environment and Climate Change Canada (ECCC) MSC GeoMet weather alerts
      - Moderated/verified community barrier reports (tagged with provenance)
    """

    def list_active_disruptions(
        self,
        *,
        disruption_type: str | None = None,
        target_id: str | None = None,
        active_only: bool = True,
    ) -> dict[str, Any]: ...


@runtime_checkable
class ObservabilitySink(Protocol):
    """Boundary for structured tool-call timings, logs, and OpenTelemetry spans.

    Current local provider: In-memory ``tool_trace`` list returned to the local
    developer panel in ``app/web_server.py`` (no external export).
    Future cloud provider: OpenTelemetry OTLP exporter to Google Cloud
    Observability (``telemetry.googleapis.com`` -> Cloud Trace, Cloud Logging,
    Cloud Monitoring) via ADK ``otel_to_cloud=True`` / Agent Runtime telemetry.
    """

    def record_tool_call(
        self,
        *,
        tool_name: str,
        elapsed_ms: float,
        result_summary: str,
        attributes: dict[str, Any] | None = None,
    ) -> None: ...


@dataclass(frozen=True)
class ActiveProvidersSummary:
    """Read-only summary of currently active local vs. future cloud providers."""

    mode: str = "offline_local"
    model_provider: str = "disabled_offline"
    operational_store: str = "sqlite_local"
    preference_store: str = "sqlite_local_consented"
    destination_search: str = "synthetic_fixtures"
    routing: str = "synthetic_fixtures"
    disruptions: str = "synthetic_fixtures"
    observability: str = "local_in_memory_trace"
    web_host: str = "python_stdlib_http_server"

    def to_dict(self) -> dict[str, str]:
        return {
            "mode": self.mode,
            "model_provider": self.model_provider,
            "operational_store": self.operational_store,
            "preference_store": self.preference_store,
            "destination_search": self.destination_search,
            "routing": self.routing,
            "disruptions": self.disruptions,
            "observability": self.observability,
            "web_host": self.web_host,
        }


def describe_active_providers() -> ActiveProvidersSummary:
    """Return the active local provider configuration (offline defaults only)."""
    return ActiveProvidersSummary()
