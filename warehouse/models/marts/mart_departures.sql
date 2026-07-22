-- Rider-facing departures board: every scheduled departure with its stop and route.
select
    st.stop_id,
    s.stop_name,
    r.route_short_name,
    st.trip_id,
    st.departure_time
from {{ ref('stg_stop_times') }} as st
join {{ ref('stg_stops') }} as s using (stop_id)
join {{ ref('stg_trips') }} as t using (trip_id)
join {{ ref('stg_routes') }} as r using (route_id)
