-- Dimensão de operadores com tempo de casa (tenure), usada para cruzar erro e avaria com experiência.
select operator_id, operator_name, shift, role, hired_at,
       cast(date_diff('day', hired_at, current_date) as integer) as tenure_days
from {{ ref('stg_operators') }}
