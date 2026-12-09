{# Esquema final = nome do schema customizado, sem prefixo do target (staging, intermediate, marts) #}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- if custom_schema_name is none -%}{{ target.schema }}{%- else -%}{{ custom_schema_name | trim }}{%- endif -%}
{%- endmacro %}

{# Texto ISO do SQLite -> timestamp #}
{% macro to_ts(col) -%}
    try_cast({{ col }} as timestamp)
{%- endmacro %}

{# Turno pelo horário: T1 06-14, T2 14-22, T3 22-06 #}
{% macro shift_of(ts) -%}
    case
        when extract(hour from {{ ts }}) >= 6 and extract(hour from {{ ts }}) < 14 then 'T1'
        when extract(hour from {{ ts }}) >= 14 and extract(hour from {{ ts }}) < 22 then 'T2'
        else 'T3'
    end
{%- endmacro %}

{# Data operacional do turno: o T3 que começa às 22h do dia D pertence ao dia D #}
{% macro shift_date(ts) -%}
    cast({{ ts }} - interval 6 hour as date)
{%- endmacro %}

{# divisão segura em percentual #}
{% macro pct(num, den) -%}
    cast(round(100.0 * ({{ num }}) / nullif({{ den }}, 0), 2) as double)
{%- endmacro %}

{# diferença em horas entre dois timestamps #}
{% macro hours_between(a, b) -%}
    cast(date_diff('second', {{ a }}, {{ b }}) / 3600.0 as double)
{%- endmacro %}
