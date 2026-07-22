-- NTD stop-level export: one row per stop with its scheduled departure count.
select
    stop_id,
    stop_name,
    count(trip_id) as departure_count
from {{ ref('mart_departures') }}
group by stop_id, stop_name
