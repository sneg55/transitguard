select
    trip_id,
    stop_id,
    cast(stop_sequence as integer) as stop_sequence,
    departure_time
from {{ source('gtfs_raw', 'raw_stop_times') }}
