-- Sellers que mais geram exceção por responsabilidade própria (embalagem, etiqueta, peso).
with pk as (
    select seller_id, count(*) as packages, avg(case when seller_declared_size <> size_class then 1.0 else 0 end) * 100 as size_divergence_pct
    from {{ ref('stg_packages') }} group by 1
),
ex as (
    select p.seller_id,
           count(*) filter (where e.responsibility = 'SELLER') as seller_faults,
           count(*) filter (where e.responsibility = 'SELLER' and e.reason in ('AVARIA','EMBALAGEM_INADEQUADA')) as packaging_faults,
           sum(e.cost_estimate) filter (where e.responsibility = 'SELLER') as seller_cost
    from {{ ref('stg_eha_cases') }} e join {{ ref('stg_packages') }} p using (package_id)
    group by 1
)
select
    s.seller_id, s.seller_name, s.state, s.tier, s.packaging_score,
    cast(pk.packages as bigint) as packages,
    cast(coalesce(ex.seller_faults, 0) as bigint) as seller_faults,
    cast(coalesce(ex.packaging_faults, 0) as bigint) as packaging_faults,
    cast(round(10000.0 * coalesce(ex.seller_faults, 0) / nullif(pk.packages, 0), 1) as double) as faults_per_10k,
    cast(round(pk.size_divergence_pct, 2) as double) as size_divergence_pct,
    cast(round(coalesce(ex.seller_cost, 0), 2) as double) as seller_cost_brl
from {{ ref('stg_sellers') }} s
join pk using (seller_id)
left join ex using (seller_id)
