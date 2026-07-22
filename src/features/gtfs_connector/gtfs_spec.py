"""GTFS structural facts that drive lineage: the spec-defined foreign keys and
which fields are numeric. This is the honest, non-manufactured basis for
intra-feed lineage (see docs/transitguard-spec.md section 2)."""

# Spec-defined foreign keys as (child_table, child_field, parent_table, parent_field).
# Each is a real GTFS reference constraint, so the column-level edge is legitimate,
# not invented. Emitted only when both tables are present in the feed.
GTFS_FOREIGN_KEYS: list[tuple[str, str, str, str]] = [
    ("trips", "route_id", "routes", "route_id"),
    ("trips", "service_id", "calendar", "service_id"),
    ("trips", "shape_id", "shapes", "shape_id"),
    ("stop_times", "trip_id", "trips", "trip_id"),
    ("stop_times", "stop_id", "stops", "stop_id"),
    ("routes", "agency_id", "agency", "agency_id"),
    ("fare_rules", "route_id", "routes", "route_id"),
    ("fare_rules", "fare_id", "fare_attributes", "fare_id"),
    ("fare_attributes", "agency_id", "agency", "agency_id"),
    ("calendar_dates", "service_id", "calendar", "service_id"),
]

# When calendar.txt is absent, service_id is defined by calendar_dates.txt instead.
SERVICE_ID_FALLBACK_PARENT = "calendar_dates"

# Fields carrying numeric values in the GTFS spec. Everything else (ids, names,
# dates as YYYYMMDD, times as HH:MM:SS) is modeled as a string.
NUMERIC_FIELDS: frozenset[str] = frozenset(
    {
        "stop_lat",
        "stop_lon",
        "shape_pt_lat",
        "shape_pt_lon",
        "shape_pt_sequence",
        "shape_dist_traveled",
        "stop_sequence",
        "route_type",
        "location_type",
        "wheelchair_boarding",
        "wheelchair_accessible",
        "bikes_allowed",
        "direction_id",
        "timepoint",
        "pickup_type",
        "drop_off_type",
        "continuous_pickup",
        "continuous_drop_off",
        "exception_type",
        "payment_method",
        "transfers",
        "transfer_duration",
        "price",
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
    }
)


def is_numeric_field(field: str) -> bool:
    return field in NUMERIC_FIELDS


def resolve_foreign_keys(
    present_tables: frozenset[str],
) -> list[tuple[str, str, str, str]]:
    """Return the FK edges whose child and parent tables both exist in this feed,
    remapping service_id to calendar_dates when calendar.txt is absent."""
    resolved: list[tuple[str, str, str, str]] = []
    for child, child_field, parent, parent_field in GTFS_FOREIGN_KEYS:
        if parent == "calendar" and parent not in present_tables:
            parent = SERVICE_ID_FALLBACK_PARENT
        if child in present_tables and parent in present_tables:
            resolved.append((child, child_field, parent, parent_field))
    return resolved
