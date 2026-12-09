-- Fato no grão do pacote: o ciclo de vida inteiro numa linha (chegada, packed, handover, saída, LMH),
-- com os lead times já calculados. É a tabela que o dashboard usa para a planta, a lista de risco e o Gantt.
select
    package_id, tracking_code, seller_id, route_id, trip_route_id, size_class, seller_declared_size,
    weight_kg, volume_m3, declared_value, category, product_name, is_fragile,
    origin_group, inbound_truck_id, arrived_at, received_at, promised_dispatch_at,
    first_inducted_at, last_packed_at, last_handover_at, lh_transporting_at, lmh_received_at, finished_at,
    status, received_shift, received_shift_date,
    lt_received_to_packed_h, lt_arrived_to_packed_h, lt_received_to_handover_h, queue_wait_h,
    packed_on_time, cpt_on_time, had_transport_scan, wrong_station,
    cast(missort_count as bigint) as missort_count,
    cast(eha_entries as bigint) as eha_entries,
    trip_id, scheduled_departure, actual_departure
from {{ ref('int_package_lifecycle') }}
