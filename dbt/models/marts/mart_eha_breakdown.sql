-- Avarias e exceções por motivo, estágio, tipo de dano e responsável (operação x seller x transportadora).
select
    cast(opened_at as date)                         as opened_date,
    {{ shift_of('opened_at') }}                     as shift,
    reason,
    coalesce(process_stage, 'NAO_CLASSIFICADO')     as process_stage,
    coalesce(damage_type, 'NAO_CLASSIFICADO')       as damage_type,
    coalesce(responsibility, 'NAO_CLASSIFICADO')    as responsibility,
    coalesce(resolution, 'NAO_CLASSIFICADO')        as resolution,
    coalesce(classified_by, 'PENDENTE')             as classified_by,
    cast(count(*) as bigint)                        as cases,
    cast(round(coalesce(sum(cost_estimate), 0), 2) as double) as cost_brl
from {{ ref('stg_eha_cases') }}
group by all
