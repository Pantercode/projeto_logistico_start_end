-- Os 26 KPIs operacionais do SOC, uma linha por dia.
-- Cada KPI respeita a sua data de referência (ver seed kpi_catalog):
--   * Processed ADO / Packed Productivity -> data do turno (cutoff date)
--   * lead times -> data do processamento (packed / handover)
--   * loss / damaged -> data da baixa; mis-routing / mis-scanning -> data de recebimento no LMH
with lc as (select * from {{ ref('int_package_lifecycle') }}),

-- Só dias fechados: descarta o primeiro dia (aquecimento da simulação, sem backlog herdado)
-- e o dia corrente (turnos ainda abertos distorcem ADO, LTIR e lead times).
days as (
    select unnest(generate_series(min(received_shift_date) + 1, max(received_shift_date) - 1, interval 1 day))::date as kpi_date
    from lc
),

people as (
    select shift_date as kpi_date,
           sum(fixed_hc) as fixed_hc, sum(hc_aptos) as hc_aptos, sum(hc_present) as hc_present,
           sum(daily_workers) as daily_workers, sum(terminations) as terminations
    from {{ ref('stg_workforce_daily') }} group by 1
),

packed as (
    select packed_shift_date as kpi_date,
           count(*) as processed_ado,
           avg(lt_received_to_packed_h) as lt_received_to_packed_h,
           avg(lt_arrived_to_packed_h) filter (where origin_group = 'LH') as lt_arrived_to_packed_lh_h,
           avg(lt_arrived_to_packed_h) filter (where origin_group = 'FM') as lt_arrived_to_packed_fm_h,
           avg(case when packed_on_time then 1.0 else 0.0 end) * 100 as packed_on_time_pct
    from lc where last_packed_at is not null group by 1
),

handover as (
    select cast(last_handover_at as date) as kpi_date, avg(lt_received_to_handover_h) as lt_received_to_handover_h
    from lc where last_handover_at is not null group by 1
),

yard as (
    select cast(checkin_at as date) as kpi_date,
           avg(date_diff('second', checkin_at, dock_start_at) / 60.0) as avg_waiting_time_min,
           count(*) as trucks_arrived
    from {{ ref('stg_inbound_trucks') }} where dock_start_at is not null group by 1
),

inbound as (
    select cast(received_at as date) as kpi_date,
           count(*) as inbound_volume,
           -- % Backlog Inbounded desconsidera domingo 6h -> segunda 6h (coletas caem)
           count(*) filter (where not (
               (dayofweek(received_at) = 0 and extract(hour from received_at) >= 6)
               or (dayofweek(received_at) = 1 and extract(hour from received_at) < 6))) as inbound_volume_adj,
           avg(case when seller_declared_size = 'BULK' then 100.0 else 0.0 end) as share_bulky_pct
    from lc group by 1
),

outbound as (
    select cast(lh_transporting_at as date) as kpi_date, count(*) as outbound_volume
    from lc where lh_transporting_at is not null group by 1
),

cpt as (
    select cast(actual_departure as date) as kpi_date,
           avg(case when cpt_on_time then 100.0 else 0.0 end) as cpt_on_time_pct
    from lc where actual_departure is not null group by 1
),

fifo as (
    select cast(actual_departure as date) as kpi_date,
           avg(case when fifo_broken then 100.0 else 0.0 end) as fifo_broken_pct
    from {{ ref('int_fifo') }} where actual_departure is not null group by 1
),

backlog_eod as (
    select cast(hour_start as date) as kpi_date, backlog_total as backlog_end_of_day
    from {{ ref('int_backlog_hourly') }} where extract(hour from hour_start) = 23
),

fleet as (
    select cast(actual_departure as date) as kpi_date,
           count(*) as trips, avg(packages_loaded) as spr,
           sum(loaded_m3) / nullif(sum(capacity_m3), 0) * 100 as opr_pct
    from {{ ref('stg_dock_trips') }} where actual_departure is not null group by 1
),

lmh as (
    select cast(received_at as date) as kpi_date,
           count(*) as lmh_received,
           avg(case when wrong_station then 100.0 else 0.0 end) as misrouting_pct,
           avg(case when not had_transport_scan then 100.0 else 0.0 end) as misscanning_pct
    from {{ ref('stg_lmh_receipts') }} group by 1
),

caps as (select sum(daily_cap) as total_cap from {{ ref('stg_routes') }}),

losses as (
    select kpi_date, sum(loss) as total_loss, sum(damaged) as total_damaged from (
        select cast(loss_at as date) as kpi_date, 1 as loss, 0 as damaged from lc where loss_at is not null
        union all
        select cast(damaged_at as date), 0, 1 from lc where damaged_at is not null
    ) group by 1
),

safety as (
    select shift_date as kpi_date, sum(done) * 100.0 / nullif(sum(planned), 0) as spi_pct
    from {{ ref('stg_safety_rituals') }} group by 1
),

injuries as (
    select shift_date as kpi_date,
           count(*) filter (where incident_type = 'COM_AFASTAMENTO') as lost_time_injuries,
           count(*) as incidents
    from {{ ref('stg_safety_incidents') }} group by 1
),

joined as (
    select
        d.kpi_date,
        -- 1. Pessoas & Presença
        coalesce(pe.fixed_hc, 0)                                                   as fixed_hc,
        {{ pct('pe.daily_workers', 'pe.hc_aptos + pe.daily_workers') }}            as daily_workers_pct,
        {{ pct('pe.hc_present', 'pe.hc_aptos') }}                                  as absenteeism_pct,
        {{ pct('pe.terminations', 'pe.fixed_hc + pe.terminations') }}              as turnover_pct,
        -- 2. Pulso & Produtividade
        coalesce(pk.processed_ado, 0)                                              as processed_ado,
        cast(round(pk.processed_ado / nullif(pe.hc_present + pe.daily_workers, 0), 2) as double) as packed_productivity,
        -- 3. Pátio & Travessia
        cast(round(y.avg_waiting_time_min, 1) as double)                           as avg_waiting_time_min,
        cast(round(pk.lt_received_to_packed_h, 2) as double)                       as lt_received_to_packed_h,
        cast(round(pk.lt_arrived_to_packed_lh_h, 2) as double)                     as lt_arrived_to_packed_lh_h,
        cast(round(pk.lt_arrived_to_packed_fm_h, 2) as double)                     as lt_arrived_to_packed_fm_h,
        cast(round(h.lt_received_to_handover_h, 2) as double)                      as lt_received_to_handover_h,
        -- 4. Janelas, Fila & Backlog
        cast(round(pk.packed_on_time_pct, 2) as double)                            as packed_on_time_pct,
        cast(round(c.cpt_on_time_pct, 2) as double)                                as cpt_on_time_pct,
        cast(round(f.fifo_broken_pct, 2) as double)                                as fifo_broken_pct,
        {{ pct('b.backlog_end_of_day', 'i.inbound_volume_adj') }}                  as backlog_inbounded_pct,
        {{ pct('b.backlog_end_of_day', 'o.outbound_volume') }}                     as backlog_outbounded_pct,
        -- 5. Frota & Ocupação
        cast(round(fl.spr, 1) as double)                                           as spr,
        cast(round(fl.opr_pct, 2) as double)                                       as opr_pct,
        {{ pct('l.lmh_received', 'caps.total_cap') }}                              as lmh_cap_fulfillment_pct,
        cast(round(i.share_bulky_pct, 2) as double)                                as share_bulky_pct,
        -- 6. Qualidade, Perdas & Desvios
        coalesce(ls.total_loss, 0)                                                 as total_loss,
        cast(round(100.0 * coalesce(ls.total_loss, 0) / nullif(i.inbound_volume, 0), 4) as double)    as loss_rate_pct,
        coalesce(ls.total_damaged, 0)                                              as total_damaged,
        cast(round(100.0 * coalesce(ls.total_damaged, 0) / nullif(i.inbound_volume, 0), 4) as double) as damaged_rate_pct,
        cast(round(l.misrouting_pct, 3) as double)                                 as misrouting_pct,
        cast(round(l.misscanning_pct, 3) as double)                                as misscanning_pct,
        -- 7. Segurança
        cast(round(coalesce(inj.lost_time_injuries, 0) * 1000000.0
                   / nullif((pe.hc_present + pe.daily_workers) * 8, 0), 1) as double) as ltir,
        cast(round(s.spi_pct, 2) as double)                                        as spi_pct,
        -- volumes de apoio
        coalesce(i.inbound_volume, 0)                                              as inbound_volume,
        coalesce(o.outbound_volume, 0)                                             as outbound_volume,
        coalesce(b.backlog_end_of_day, 0)                                          as backlog_end_of_day,
        coalesce(fl.trips, 0)                                                      as trips,
        coalesce(y.trucks_arrived, 0)                                              as trucks_arrived,
        coalesce(inj.incidents, 0)                                                 as safety_incidents,
        coalesce(pe.hc_present + pe.daily_workers, 0)                              as hc_operating,
        cast(coalesce(l.lmh_received, 0) as bigint)                                                as lmh_received
    from days d
    cross join caps
    left join people pe   on pe.kpi_date = d.kpi_date
    left join packed pk   on pk.kpi_date = d.kpi_date
    left join handover h  on h.kpi_date = d.kpi_date
    left join yard y      on y.kpi_date = d.kpi_date
    left join inbound i   on i.kpi_date = d.kpi_date
    left join outbound o  on o.kpi_date = d.kpi_date
    left join cpt c       on c.kpi_date = d.kpi_date
    left join fifo f      on f.kpi_date = d.kpi_date
    left join backlog_eod b on b.kpi_date = d.kpi_date
    left join fleet fl    on fl.kpi_date = d.kpi_date
    left join lmh l       on l.kpi_date = d.kpi_date
    left join losses ls   on ls.kpi_date = d.kpi_date
    left join safety s    on s.kpi_date = d.kpi_date
    left join injuries inj on inj.kpi_date = d.kpi_date
)

select
    * replace (
        cast(fixed_hc as bigint) as fixed_hc,
        cast(processed_ado as bigint) as processed_ado,
        cast(total_loss as bigint) as total_loss,
        cast(total_damaged as bigint) as total_damaged,
        cast(inbound_volume as bigint) as inbound_volume,
        cast(outbound_volume as bigint) as outbound_volume,
        cast(backlog_end_of_day as bigint) as backlog_end_of_day,
        cast(trips as bigint) as trips,
        cast(trucks_arrived as bigint) as trucks_arrived,
        cast(safety_incidents as bigint) as safety_incidents,
        cast(hc_operating as bigint) as hc_operating,
        cast(lmh_received as bigint) as lmh_received
    ),
    -- LMH Cap Fulfillment comparado à semana anterior (W-1)
    lag(lmh_cap_fulfillment_pct, 7) over (order by kpi_date)                  as lmh_cap_fulfillment_w1_pct
from joined
