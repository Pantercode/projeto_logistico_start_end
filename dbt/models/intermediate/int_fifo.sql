-- % FIFO Broken: uma TO (pacote expedido) quebra o FIFO quando algum pacote da MESMA rota,
-- recebido depois dela (com folga de 30 min para ruído de descarga), saiu numa viagem anterior.
with shipped as (
    select package_id, trip_route_id, received_at, scheduled_departure, actual_departure
    from {{ ref('int_package_lifecycle') }}
    where scheduled_departure is not null
),

ordered as (
    select
        *,
        min(scheduled_departure) over (
            partition by trip_route_id
            order by received_at
            range between interval 30 minute following and unbounded following
        ) as min_departure_of_newer
    from shipped
)

select
    package_id,
    trip_route_id,
    received_at,
    scheduled_departure,
    actual_departure,
    coalesce(min_departure_of_newer < scheduled_departure, false) as fifo_broken
from ordered
