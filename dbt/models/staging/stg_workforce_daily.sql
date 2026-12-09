-- Staging de quadro de pessoal por turno: HC fixo, aptos, presentes, diaristas e desligamentos.
-- Só tipagem e nomes; nenhuma regra de negócio entra aqui.
select
    try_cast(shift_date as date)    as shift_date,
    shift,
    cast(fixed_hc as integer)       as fixed_hc,
    cast(hc_aptos as integer)       as hc_aptos,
    cast(hc_present as integer)     as hc_present,
    cast(daily_workers as integer)  as daily_workers,
    cast(terminations as integer)   as terminations
from {{ source('ops', 'workforce_daily') }}
