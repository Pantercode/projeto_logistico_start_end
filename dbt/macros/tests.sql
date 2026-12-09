{# Teste genérico: valor dentro de um intervalo (ex.: percentuais 0..100) #}
{% test value_between(model, column_name, min_value, max_value) %}
select {{ column_name }}
from {{ model }}
where {{ column_name }} is not null
  and ({{ column_name }} < {{ min_value }} or {{ column_name }} > {{ max_value }})
{% endtest %}

{# Teste genérico: combinação de colunas única (sem depender de pacotes externos) #}
{% test dbt_utils_free_unique_combination(model, columns) %}
select {{ columns | join(', ') }}, count(*) as n
from {{ model }}
group by {{ columns | join(', ') }}
having count(*) > 1
{% endtest %}

{# Teste genérico: coluna A <= coluna B (ordem temporal) #}
{% test not_before(model, column_name, reference_column) %}
select {{ column_name }}, {{ reference_column }}
from {{ model }}
where {{ column_name }} is not null and {{ reference_column }} is not null
  and {{ column_name }} < {{ reference_column }}
{% endtest %}
