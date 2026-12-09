-- Share of Parcels (D-1): mix indicado pelo seller x mix medido na cubagem do SOC.
with p as (select cast(received_at as date) as kpi_date, size_class, seller_declared_size from {{ ref('stg_packages') }}),
declared as (select kpi_date, seller_declared_size as size_class, count(*) as declared from p group by 1, 2),
measured as (select kpi_date, size_class, count(*) as measured from p group by 1, 2),
tot as (select kpi_date, count(*) as total from p group by 1)
select
    t.kpi_date,
    s.size_class,
    cast(coalesce(d.declared, 0) as bigint) as declared_orders,
    cast(coalesce(m.measured, 0) as bigint) as measured_orders,
    {{ pct('coalesce(d.declared, 0)', 't.total') }} as declared_share_pct,
    {{ pct('coalesce(m.measured, 0)', 't.total') }} as measured_share_pct
from tot t
cross join (select unnest(['PP','P','M','G','BULK']) as size_class) s
left join declared d on d.kpi_date = t.kpi_date and d.size_class = s.size_class
left join measured m on m.kpi_date = t.kpi_date and m.size_class = s.size_class
