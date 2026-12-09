-- Acurácia da IA na EHA: classificação do agente x gabarito (casos simulados) por campo.
with c as (
    select e.case_id, e.classified_by, e.ai_confidence, e.updated_at,
           e.process_stage, e.damage_type, e.responsibility, e.resolution,
           g.process_stage as gt_stage, g.damage_type as gt_damage, g.responsibility as gt_resp, g.resolution as gt_resolution
    from {{ ref('stg_eha_cases') }} e
    join {{ ref('stg_eha_ground_truth') }} g using (case_id)
    where e.classified_by in ('IA', 'IA_REVISADO', 'REGRAS')
)
select
    classified_by,
    cast(count(*) as bigint) as cases,
    {{ pct("count(*) filter (where responsibility = gt_resp)", "count(*)") }} as responsibility_acc_pct,
    {{ pct("count(*) filter (where process_stage = gt_stage)", "count(*)") }} as stage_acc_pct,
    {{ pct("count(*) filter (where damage_type = gt_damage)", "count(*)") }} as damage_acc_pct,
    {{ pct("count(*) filter (where resolution = gt_resolution)", "count(*)") }} as resolution_acc_pct,
    {{ pct("count(*) filter (where responsibility = gt_resp and process_stage = gt_stage and damage_type = gt_damage and resolution = gt_resolution)", "count(*)") }} as exact_match_pct,
    cast(round(avg(ai_confidence), 3) as double) as avg_confidence
from c
group by 1
