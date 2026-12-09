-- EHA: entrada, saída, tempo de tratativa, backlog de casos e custo, por dia.
with c as (select * from {{ ref('stg_eha_cases') }}),
days as (
    select unnest(generate_series(min(cast(opened_at as date)), max(cast(opened_at as date)), interval 1 day))::date as kpi_date from c
)
select
    d.kpi_date,
    cast((select count(*) from c where cast(c.opened_at as date) = d.kpi_date) as bigint) as cases_opened,
    cast((select count(*) from c where cast(c.closed_at as date) = d.kpi_date) as bigint) as cases_closed,
    cast((select count(*) from c where c.opened_at < d.kpi_date + interval 1 day
                                   and (c.closed_at is null or c.closed_at >= d.kpi_date + interval 1 day)) as bigint) as cases_open_eod,
    cast((select round(avg(date_diff('minute', c.opened_at, c.closed_at)) / 60.0, 2) from c
          where cast(c.closed_at as date) = d.kpi_date) as double) as avg_resolution_h,
    cast((select round(coalesce(sum(c.cost_estimate), 0), 2) from c where cast(c.closed_at as date) = d.kpi_date) as double) as cost_brl
from days d
