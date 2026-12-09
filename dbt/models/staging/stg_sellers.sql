-- Staging de sellers com o score de embalagem.
-- Só tipagem e nomes; nenhuma regra de negócio entra aqui.
select seller_id, seller_name, state, tier, cast(packaging_score as double) as packaging_score
from {{ source('ops', 'sellers') }}
