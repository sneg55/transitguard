"""Declarative spec of the derived warehouse chain and its column-level lineage.

This mirrors the SQL in warehouse/models/. We author the lineage ourselves (not
via DataHub's dbt source) so the derived datasets connect directly to the custom
`gtfs` platform and a rename of e.g. stops.stop_id propagates through the whole
chain. Keep this in sync with the .sql files."""

from dataclasses import dataclass, field

GTFS_PLATFORM = "gtfs"
DERIVED_PLATFORM = "transitguard"


@dataclass(frozen=True)
class ColumnEdge:
    out_col: str  # column on this model
    up_kind: str  # "gtfs" (raw feed table) or "derived" (upstream model)
    up_ref: str  # gtfs table name, or upstream model name
    up_col: str  # column on the upstream


@dataclass(frozen=True)
class DerivedModel:
    name: str
    upstreams: tuple[tuple[str, str], ...]  # table-level (kind, ref)
    edges: tuple[ColumnEdge, ...] = field(default_factory=tuple)
    is_dashboard_source: bool = False


def _edges(rows: list[tuple[str, str, str, str]]) -> tuple[ColumnEdge, ...]:
    return tuple(ColumnEdge(*r) for r in rows)


# Dependency order: staging (from gtfs) -> mart -> export.
MODELS: tuple[DerivedModel, ...] = (
    DerivedModel(
        "stg_stops",
        (("gtfs", "stops"),),
        _edges(
            [
                ("stop_id", "gtfs", "stops", "stop_id"),
                ("stop_name", "gtfs", "stops", "stop_name"),
                ("stop_lat", "gtfs", "stops", "stop_lat"),
                ("stop_lon", "gtfs", "stops", "stop_lon"),
            ]
        ),
    ),
    DerivedModel(
        "stg_stop_times",
        (("gtfs", "stop_times"),),
        _edges(
            [
                ("trip_id", "gtfs", "stop_times", "trip_id"),
                ("stop_id", "gtfs", "stop_times", "stop_id"),
                ("stop_sequence", "gtfs", "stop_times", "stop_sequence"),
                ("departure_time", "gtfs", "stop_times", "departure_time"),
            ]
        ),
    ),
    DerivedModel(
        "stg_trips",
        (("gtfs", "trips"),),
        _edges(
            [
                ("trip_id", "gtfs", "trips", "trip_id"),
                ("route_id", "gtfs", "trips", "route_id"),
                ("service_id", "gtfs", "trips", "service_id"),
            ]
        ),
    ),
    DerivedModel(
        "stg_routes",
        (("gtfs", "routes"),),
        _edges(
            [
                ("route_id", "gtfs", "routes", "route_id"),
                ("route_short_name", "gtfs", "routes", "route_short_name"),
                ("route_long_name", "gtfs", "routes", "route_long_name"),
            ]
        ),
    ),
    DerivedModel(
        "mart_departures",
        (
            ("derived", "stg_stop_times"),
            ("derived", "stg_stops"),
            ("derived", "stg_trips"),
            ("derived", "stg_routes"),
        ),
        _edges(
            [
                ("stop_id", "derived", "stg_stop_times", "stop_id"),
                ("stop_id", "derived", "stg_stops", "stop_id"),
                ("stop_name", "derived", "stg_stops", "stop_name"),
                ("route_short_name", "derived", "stg_routes", "route_short_name"),
                # trip_id is both selected from stop_times and the stg_trips join
                # key, so record both legs (mirrors stop_id's dual-leg lineage).
                ("trip_id", "derived", "stg_stop_times", "trip_id"),
                ("trip_id", "derived", "stg_trips", "trip_id"),
                ("departure_time", "derived", "stg_stop_times", "departure_time"),
            ]
        ),
        is_dashboard_source=True,
    ),
    DerivedModel(
        "ntd_stop_export",
        (("derived", "mart_departures"),),
        _edges(
            [
                ("stop_id", "derived", "mart_departures", "stop_id"),
                ("stop_name", "derived", "mart_departures", "stop_name"),
                ("departure_count", "derived", "mart_departures", "trip_id"),
            ]
        ),
    ),
)
