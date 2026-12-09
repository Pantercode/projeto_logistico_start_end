-- O catálogo precisa ter exatamente os 26 KPIs e todos precisam aparecer no mart (falha se retornar linhas)
with cat as (select count(*) as n from {{ ref('kpi_catalog') }}),
covered as (select count(distinct kpi_id) as n from {{ ref('mart_kpi_long') }})
select cat.n as catalogo, covered.n as no_mart
from cat, covered
where cat.n <> 26 or covered.n <> 26
