-- KPIs por data do turno e turno (T1/T2/T3): onde a noite perde para o dia.
with lc as (select * from {{ ref('int_package_lifecycle') }}),
snap as (select max(received_at) as snapshot_at, min(received_shift_date) as first_day, max(received_shift_date) as last_day from lc),
packed as (
    select packed_shift_date as shift_date, packed_shift as shift,
           count(*) as processed_ado,
           avg(case when packed_on_time then 100.0 else 0.0 end) as packed_on_time_pct,
           avg(lt_received_to_packed_h) as lt_received_to_packed_h
    from lc where last_packed_at is not null group by 1, 2
),
received as (
    select received_shift_date as shift_date, received_shift as shift,
           count(*) as inbound_volume,
           avg(queue_wait_h) as avg_queue_wait_h,
           -- coorte de recebimento: CPT já vencido sem expedição conta como falha (sem viés de censura no fim da janela)
           avg(case when cpt_on_time then 100.0
                    when cpt_on_time = false then 0.0
                    when lc.scheduled_departure is null and lc.promised_dispatch_at < snap.snapshot_at then 0.0 end) as cpt_on_time_pct
    from lc cross join snap group by 1, 2
),
missort as (
    select shift_date, shift,
           count(*) filter (where event_type = 'MISSORT_DETECTADO') as missorts,
           count(*) filter (where event_type = 'TRIADO') as sorted
    from {{ ref('stg_package_events') }} group by 1, 2
),
eha as (
    select {{ shift_date('opened_at') }} as shift_date, {{ shift_of('opened_at') }} as shift,
           count(*) as eha_opened,
           count(*) filter (where responsibility = 'OPERACAO' and reason = 'AVARIA') as damages_operation
    from {{ ref('stg_eha_cases') }} group by 1, 2
),
wf as (select * from {{ ref('stg_workforce_daily') }}),
spi as (
    select shift_date, shift, sum(done) * 100.0 / nullif(sum(planned), 0) as spi_pct
    from {{ ref('stg_safety_rituals') }} group by 1, 2
)
select
    wf.shift_date,
    wf.shift,
    cast(wf.fixed_hc as bigint) as fixed_hc,
    cast(wf.hc_present as bigint) as hc_present,
    cast(wf.daily_workers as bigint) as daily_workers,
    {{ pct('wf.hc_present', 'wf.hc_aptos') }} as absenteeism_pct,
    cast(coalesce(p.processed_ado, 0) as bigint) as processed_ado,
    cast(round(p.processed_ado / nullif(wf.hc_present + wf.daily_workers, 0), 2) as double) as packed_productivity,
    cast(round(p.packed_on_time_pct, 2) as double) as packed_on_time_pct,
    cast(round(p.lt_received_to_packed_h, 2) as double) as lt_received_to_packed_h,
    cast(coalesce(r.inbound_volume, 0) as bigint) as inbound_volume,
    cast(round(r.avg_queue_wait_h, 2) as double) as avg_queue_wait_h,
    cast(round(r.cpt_on_time_pct, 2) as double) as cpt_on_time_pct,
    {{ pct('m.missorts', 'm.sorted') }} as missort_pct,
    cast(coalesce(e.eha_opened, 0) as bigint) as eha_opened,
    cast(coalesce(e.damages_operation, 0) as bigint) as damages_operation,
    cast(round(s.spi_pct, 2) as double) as spi_pct
from wf
left join packed p   using (shift_date, shift)
left join received r using (shift_date, shift)
left join missort m  using (shift_date, shift)
left join eha e      using (shift_date, shift)
left join spi s      using (shift_date, shift)
cross join snap
where wf.shift_date > snap.first_day and wf.shift_date < snap.last_day   -- só turnos fechados
