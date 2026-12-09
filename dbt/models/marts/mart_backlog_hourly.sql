-- Backlog hora a hora: pacotes recebidos e ainda sem packed ao fim de cada hora, por faixa de tamanho,
-- e quantos deles estão há mais de 6 h. Contrato aplicado (o alerta de backlog depende dessas colunas).
select
    hour_start,
    hour_end,
    {{ shift_of('hour_start') }} as shift,
    cast(backlog_total as bigint) as backlog_total,
    cast(backlog_pp_p as bigint) as backlog_pp_p,
    cast(backlog_m as bigint) as backlog_m,
    cast(backlog_g as bigint) as backlog_g,
    cast(backlog_bulk as bigint) as backlog_bulk,
    cast(backlog_aged as bigint) as backlog_aged
from {{ ref('int_backlog_hourly') }}
