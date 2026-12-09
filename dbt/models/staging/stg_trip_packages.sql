-- Staging de qual pacote embarcou em qual viagem e quando.
-- Só tipagem e nomes; nenhuma regra de negócio entra aqui.
select trip_id, package_id, {{ to_ts('loaded_at') }} as loaded_at
from {{ source('ops', 'trip_packages') }}
