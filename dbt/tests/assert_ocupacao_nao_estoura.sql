-- Nenhuma viagem pode carregar mais cubagem do que a capacidade alocada
select trip_id, loaded_m3, capacity_m3
from {{ ref('stg_dock_trips') }}
where loaded_m3 > capacity_m3 + 0.001
