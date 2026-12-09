-- Por rota e dia: CPT on time, SPR, OPR, partida no horário, misroute recebido.
with t as (
    select * from {{ ref('stg_dock_trips') }} where actual_departure is not null
),
pk as (
    select trip_id, avg(case when cpt_on_time then 100.0 else 0.0 end) as cpt_on_time_pct
    from {{ ref('int_package_lifecycle') }} where trip_id is not null group by 1
)
select
    cast(t.actual_departure as date) as kpi_date,
    t.route_id, r.route_name, r.destination_hub, t.vehicle_type,
    cast(count(*) as bigint) as trips,
    cast(sum(t.packages_loaded) as bigint) as packages,
    cast(round(avg(t.packages_loaded), 1) as double) as spr,
    cast(round(100 * sum(t.loaded_m3) / nullif(sum(t.capacity_m3), 0), 2) as double) as opr_pct,
    cast(sum(t.vehicles) as bigint) as vehicles,
    cast(round(avg(pk.cpt_on_time_pct), 2) as double) as cpt_on_time_pct,
    cast(round(avg(date_diff('minute', t.scheduled_departure, t.actual_departure)), 1) as double) as avg_departure_delay_min,
    cast(round(100 * avg(case when date_diff('minute', t.scheduled_departure, t.actual_departure)
                                    <= {{ var('sla_on_time_tolerance_min') }} then 1.0 else 0 end), 2) as double) as on_time_departure_pct
from t
join {{ ref('stg_routes') }} r using (route_id)
left join pk using (trip_id)
group by all
