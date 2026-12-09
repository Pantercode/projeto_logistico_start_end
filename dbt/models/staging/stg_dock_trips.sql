-- Staging de viagens de doca (veículo, quantos veículos, cubagem e peso carregados, horários programado e real).
-- Só tipagem e nomes; nenhuma regra de negócio entra aqui.
select
    trip_id,
    route_id,
    dock,
    {{ to_ts('scheduled_departure') }}  as scheduled_departure,
    {{ to_ts('actual_departure') }}     as actual_departure,
    cast(packages_loaded as integer)    as packages_loaded,
    status,
    vehicle_type,
    cast(vehicles as integer)           as vehicles,
    cast(capacity_m3 as double)         as capacity_m3,
    cast(loaded_m3 as double)           as loaded_m3,
    cast(loaded_kg as double)           as loaded_kg
from {{ source('ops', 'dock_trips') }}
