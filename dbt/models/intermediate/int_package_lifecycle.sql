-- Uma linha por pacote com todos os marcos (bipes) do ciclo de vida e flags de KPI.
-- "packed" = bipe de triagem/consolidação na TO (TRIADO ou RETRIADO)
-- "handover" = carregamento/entrega ao motorista (OUTBOUND_CARREGADO)
-- "lh_transporting" = bipe de partida da viagem (EXPEDIDO)

with ev as (
    select
        package_id,
        min(event_at) filter (where event_type = 'INBOUND_RECEBIDO')                     as first_received_at,
        min(event_at) filter (where event_type = 'INDUZIDO_ESTEIRA')                     as first_inducted_at,
        min(event_at) filter (where event_type in ('TRIADO', 'RETRIADO'))                as first_packed_at,
        max(event_at) filter (where event_type in ('TRIADO', 'RETRIADO'))                as last_packed_at,
        max(event_at) filter (where event_type = 'OUTBOUND_CARREGADO')                   as last_handover_at,
        max(event_at) filter (where event_type = 'EXPEDIDO')                             as lh_transporting_at,
        max(event_at) filter (where event_type = 'DEVOLVIDO_SELLER')                     as returned_at,
        max(event_at) filter (where event_type = 'DESCARTADO' and notes = 'LOSS')        as loss_at,
        max(event_at) filter (where event_type = 'DESCARTADO' and coalesce(notes, 'DAMAGED') <> 'LOSS') as damaged_at,
        count(*) filter (where event_type = 'MISSORT_DETECTADO')                         as missort_count,
        count(*) filter (where event_type in ('EHA_ENTRADA'))                            as eha_entries
    from {{ ref('stg_package_events') }}
    group by package_id
),

trip as (
    select tp.package_id, tp.trip_id, tp.loaded_at, t.route_id as trip_route_id,
           t.scheduled_departure, t.actual_departure
    from {{ ref('stg_trip_packages') }} tp
    join {{ ref('stg_dock_trips') }} t using (trip_id)
    qualify row_number() over (partition by tp.package_id order by t.scheduled_departure desc) = 1
),

base as (
    select
        p.*,
        tr.origin_group,
        ev.first_received_at,
        ev.first_inducted_at,
        ev.first_packed_at,
        ev.last_packed_at,
        ev.last_handover_at,
        ev.lh_transporting_at,
        ev.returned_at,
        ev.loss_at,
        ev.damaged_at,
        coalesce(ev.missort_count, 0)  as missort_count,
        coalesce(ev.eha_entries, 0)    as eha_entries,
        trip.trip_id,
        trip.trip_route_id,
        trip.scheduled_departure,
        trip.actual_departure,
        l.received_at                  as lmh_received_at,
        l.had_transport_scan,
        l.wrong_station
    from {{ ref('stg_packages') }} p
    left join ev using (package_id)
    left join trip using (package_id)
    left join {{ ref('stg_lmh_receipts') }} l using (package_id)
    left join {{ ref('stg_inbound_trucks') }} tr on tr.truck_id = p.inbound_truck_id
)

select
    *,
    -- fim da responsabilidade do SOC sobre o pacote (fecha o backlog)
    coalesce(lh_transporting_at, case when had_transport_scan = false then lmh_received_at end,
             returned_at, loss_at, damaged_at)                                       as finished_at,
    {{ shift_of('received_at') }}                                                    as received_shift,
    {{ shift_date('received_at') }}                                                  as received_shift_date,
    {{ shift_date('last_packed_at') }}                                               as packed_shift_date,
    {{ shift_of('last_packed_at') }}                                                 as packed_shift,
    {{ hours_between('first_received_at', 'last_packed_at') }}                       as lt_received_to_packed_h,
    {{ hours_between('arrived_at', 'last_packed_at') }}                              as lt_arrived_to_packed_h,
    {{ hours_between('first_received_at', 'last_handover_at') }}                     as lt_received_to_handover_h,
    {{ hours_between('first_received_at', 'first_inducted_at') }}                    as queue_wait_h,
    -- packed antes do corte de doca do CPT prometido
    case when last_packed_at is not null
         then last_packed_at <= promised_dispatch_at - interval 30 minute end        as packed_on_time,
    -- saiu na viagem do CPT prometido (avaliado só para expedidos)
    case when scheduled_departure is not null
         then scheduled_departure <= promised_dispatch_at end                        as cpt_on_time
from base
