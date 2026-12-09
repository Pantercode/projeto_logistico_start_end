-- Dimensão de rotas: doca, horário de corte, veículo padrão e capacidade diária (base do LMH Cap Fulfillment).
select route_id, route_name, destination_hub, dock, cutoff_time, vehicle_type, daily_cap from {{ ref('stg_routes') }}
