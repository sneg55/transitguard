select
    trip_id,
    route_id,
    service_id
from {{ source('gtfs_raw', 'raw_trips') }}
