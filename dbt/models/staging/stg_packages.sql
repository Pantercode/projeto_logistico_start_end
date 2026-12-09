-- Staging de pacotes com tamanho medido e declarado pelo seller, rota, CPT prometido e status.
-- Só tipagem e nomes; nenhuma regra de negócio entra aqui.
select
    package_id,
    tracking_code,
    seller_id,
    route_id,
    size_class,
    coalesce(seller_declared_size, size_class)          as seller_declared_size,
    cast(weight_kg as double)                           as weight_kg,
    cast(length_cm as double)                           as length_cm,
    cast(width_cm as double)                            as width_cm,
    cast(height_cm as double)                           as height_cm,
    cast(length_cm * width_cm * height_cm / 1e6 as double) as volume_m3,
    cast(declared_value as double)                      as declared_value,
    category,
    product_name,
    cast(is_fragile as integer) = 1                     as is_fragile,
    inbound_truck_id,
    {{ to_ts('arrived_at') }}                           as arrived_at,
    {{ to_ts('received_at') }}                          as received_at,
    {{ to_ts('promised_dispatch_at') }}                 as promised_dispatch_at,
    status,
    current_station,
    {{ to_ts('updated_at') }}                           as updated_at,
    package_id like 'SIM-%'                             as is_simulated
from {{ source('ops', 'packages') }}
