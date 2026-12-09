-- KPIs em formato longo + meta + farol. Base do dashboard, dos alertas e do agente de IA.
{% set cols = ['fixed_hc','daily_workers_pct','absenteeism_pct','turnover_pct','processed_ado','packed_productivity',
               'avg_waiting_time_min','lt_received_to_packed_h','lt_arrived_to_packed_lh_h','lt_arrived_to_packed_fm_h',
               'lt_received_to_handover_h','packed_on_time_pct','cpt_on_time_pct','fifo_broken_pct','backlog_inbounded_pct',
               'backlog_outbounded_pct','spr','opr_pct','lmh_cap_fulfillment_pct','share_bulky_pct','loss_rate_pct',
               'damaged_rate_pct','misrouting_pct','misscanning_pct','ltir','spi_pct'] %}
with unpivoted as (
    {% for c in cols %}
    select kpi_date, '{{ c }}' as kpi_id, cast({{ c }} as double) as value from {{ ref('mart_kpi_daily') }}
    {% if not loop.last %}union all{% endif %}
    {% endfor %}
)
select
    u.kpi_date,
    u.kpi_id,
    k.kpi_name,
    k.pillar,
    k.unit,
    k.direction,
    cast(k.target as double) as target,
    u.value,
    case
        when u.value is null then 'SEM_DADO'
        when k.direction = 'info' or k.target is null then 'INFO'
        when k.direction = 'higher_better' and u.value >= k.target then 'OK'
        when k.direction = 'lower_better' and u.value <= k.target then 'OK'
        when k.direction = 'higher_better' and u.value >= k.target * 0.95 then 'ATENCAO'
        when k.direction = 'lower_better' and u.value <= greatest(k.target * 1.2, k.target + 0.05) then 'ATENCAO'
        else 'CRITICO'
    end as status
from unpivoted u
join {{ ref('kpi_catalog') }} k using (kpi_id)
