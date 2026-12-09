-- Staging de casos de EHA com a classificação atual (de quem é a culpa, etapa, tipo de dano, destino do pacote).
-- Só tipagem e nomes; nenhuma regra de negócio entra aqui.
select
    case_id,
    package_id,
    {{ to_ts('opened_at') }}            as opened_at,
    opened_by,
    reason,
    process_stage,
    damage_type,
    responsibility,
    resolution,
    severity,
    description,
    status,
    classified_by,
    cast(ai_confidence as double)       as ai_confidence,
    cast(cost_estimate as double)       as cost_estimate,
    {{ to_ts('closed_at') }}            as closed_at,
    {{ to_ts('updated_at') }}           as updated_at
from {{ source('ops', 'eha_cases') }}
