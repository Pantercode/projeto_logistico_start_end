-- Staging de eventos de bipagem do pacote, já com turno e data do turno (o dia operacional começa às 6h).
-- Só tipagem e nomes; nenhuma regra de negócio entra aqui.
select
    cast(event_id as bigint)        as event_id,
    package_id,
    event_type,
    station,
    conveyor_id,
    operator_id,
    shift,
    {{ to_ts('event_at') }}         as event_at,
    {{ shift_date(to_ts('event_at')) }} as shift_date,
    notes
from {{ source('ops', 'package_events') }}
