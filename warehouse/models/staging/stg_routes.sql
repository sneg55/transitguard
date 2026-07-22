select
    route_id,
    route_short_name,
    route_long_name
from {{ source('gtfs_raw', 'raw_routes') }}
