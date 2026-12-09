-- Backlog por hora = pacotes recebidos que ainda NÃO receberam bipe de packed (inclui os parados no EHA).
-- Pacote já embalado aguardando o CPT é estoque de staging, não backlog.
with bounds as (
    select
        date_trunc('hour', min(received_at)) as first_hour,
        date_trunc('hour', max(received_at)) as last_hour
    from {{ ref('int_package_lifecycle') }}
),

spine as (
    select unnest(generate_series(first_hour, last_hour, interval 1 hour)) as hour_start
    from bounds
),

pk as (
    select package_id, size_class, received_at,
           coalesce(first_packed_at, finished_at) as processed_at,
           status, eha_entries
    from {{ ref('int_package_lifecycle') }}
)

select
    s.hour_start,
    s.hour_start + interval 1 hour                                                as hour_end,
    count(pk.package_id)                                                           as backlog_total,
    count(*) filter (where pk.size_class in ('PP', 'P'))                           as backlog_pp_p,
    count(*) filter (where pk.size_class = 'M')                                    as backlog_m,
    count(*) filter (where pk.size_class = 'G')                                    as backlog_g,
    count(*) filter (where pk.size_class = 'BULK')                                 as backlog_bulk,
    count(*) filter (where s.hour_start + interval 1 hour - pk.received_at
                     > interval {{ var('backlog_aging_hours') }} hour)             as backlog_aged
from spine s
left join pk
    on pk.received_at < s.hour_start + interval 1 hour
   and (pk.processed_at is null or pk.processed_at >= s.hour_start + interval 1 hour)
group by 1, 2
