-- Staging de rituais de segurança planejados x feitos por turno; base do SPI.
-- Só tipagem e nomes; nenhuma regra de negócio entra aqui.
select
    try_cast(shift_date as date)    as shift_date,
    shift,
    ritual,
    cast(planned as integer)        as planned,
    cast(done as integer)           as done,
    cast(participants as integer)   as participants,
    recorded_by,
    notes
from {{ source('ops', 'safety_rituals') }}
