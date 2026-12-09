-- Staging de rotas de saída.
-- Só tipagem e nomes; nenhuma regra de negócio entra aqui.
select route_id, route_name, destination_hub, dock, cutoff_time, vehicle_type, cast(daily_cap as integer) as daily_cap
from {{ source('ops', 'routes') }}
