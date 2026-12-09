-- Staging de operadores por turno e função.
-- Só tipagem e nomes; nenhuma regra de negócio entra aqui.
select operator_id, operator_name, shift, role, try_cast(hired_at as date) as hired_at
from {{ source('ops', 'operators') }}
