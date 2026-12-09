-- Staging de gabarito de cada caso simulado de EHA; só serve para medir a acurácia da IA e das regras.
-- Só tipagem e nomes; nenhuma regra de negócio entra aqui.
select case_id, process_stage, damage_type, responsibility, resolution
from {{ source('ops', 'eha_ground_truth') }}
