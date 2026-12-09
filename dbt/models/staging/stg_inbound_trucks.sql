-- Staging de caminhões de entrada (LH ou first mile): chegada no pátio, início e fim da descarga.
-- Só tipagem e nomes; nenhuma regra de negócio entra aqui.
select
    truck_id,
    origin_type,
    case when origin_type = 'FM_PUDO' then 'FM' else 'LH' end as origin_group,
    origin_name,
    vehicle_type,
    {{ to_ts('checkin_at') }}       as checkin_at,
    {{ to_ts('dock_start_at') }}    as dock_start_at,
    {{ to_ts('unload_end_at') }}    as unload_end_at,
    cast(packages_count as integer) as packages_count
from {{ source('ops', 'inbound_trucks') }}
