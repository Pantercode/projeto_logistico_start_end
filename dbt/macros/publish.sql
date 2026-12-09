{#
  Publica os marts validados de volta no SQLite operacional (tabelas mart_*).
  O app Node, o agente de IA e o servidor MCP leem SOMENTE estas tabelas para
  análises: se um teste do dbt falhar, o mart não é republicado.
#}
{% macro publish_marts_to_ops(results) %}
    {% if execute and target.type == 'duckdb' %}
        {% set failed = [] %}
        {% for r in results %}
            {% if r.status in ('error', 'fail') %}
                {% do failed.append(r.node.name) %}
            {% endif %}
        {% endfor %}
        {% if failed | length > 0 %}
            {% do log("publish: NÃO publicado, falhas em: " ~ failed | join(', '), info=True) %}
            {{ return('') }}
        {% endif %}
        {% set published = [] %}
        {% for r in results %}
            {% set node = r.node %}
            {% if node.resource_type == 'model' and 'publish' in node.tags and r.status == 'success' %}
                {% set target_name = 'mart_' ~ node.name if not node.name.startswith('mart_') else node.name %}
                {% do run_query('DROP TABLE IF EXISTS ops.main.' ~ target_name) %}
                {% do run_query('CREATE TABLE ops.main.' ~ target_name ~ ' AS SELECT * FROM ' ~ node.relation_name) %}
                {% do published.append(target_name) %}
            {% endif %}
        {% endfor %}
        {% if published | length > 0 %}
            {% do run_query("CREATE TABLE IF NOT EXISTS ops.main.mart__publish_log (published_at VARCHAR, models VARCHAR)") %}
            {% do run_query("INSERT INTO ops.main.mart__publish_log VALUES (strftime(now(), '%Y-%m-%d %H:%M:%S'), '" ~ published | join(',') ~ "')") %}
            {% do log("publish: " ~ published | length ~ " marts publicados no SQLite operacional", info=True) %}
        {% endif %}
    {% endif %}
{% endmacro %}
