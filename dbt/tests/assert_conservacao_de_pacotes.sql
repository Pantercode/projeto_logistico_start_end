-- Conservação de massa: todo pacote recebido está em exatamente um estado final ou em andamento.
-- Nenhum pacote pode ser expedido e devolvido/descartado ao mesmo tempo.
select package_id
from {{ ref('int_package_lifecycle') }}
where (lh_transporting_at is not null)::int
    + (returned_at is not null)::int
    + (loss_at is not null or damaged_at is not null)::int > 1
