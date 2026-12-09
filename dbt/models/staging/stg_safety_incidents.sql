-- Staging de ocorrências de segurança (quase acidente, com e sem afastamento); base do LTIR.
-- Só tipagem e nomes; nenhuma regra de negócio entra aqui.
select
    incident_id,
    {{ to_ts('occurred_at') }}                  as occurred_at,
    {{ shift_date(to_ts('occurred_at')) }}      as shift_date,
    shift,
    area,
    incident_type,
    cast(days_lost as integer)                  as days_lost,
    description
from {{ source('ops', 'safety_incidents') }}
