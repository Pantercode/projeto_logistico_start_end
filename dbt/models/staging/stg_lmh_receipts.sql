-- Staging de recebimentos no last mile hub; é daqui que saem mis-routing e mis-scanning.
-- Só tipagem e nomes; nenhuma regra de negócio entra aqui.
select
    package_id,
    trip_id,
    expected_station,
    received_station,
    {{ to_ts('received_at') }}                  as received_at,
    cast(had_transport_scan as integer) = 1     as had_transport_scan,
    cast(wrong_station as integer) = 1          as wrong_station
from {{ source('ops', 'lmh_receipts') }}
