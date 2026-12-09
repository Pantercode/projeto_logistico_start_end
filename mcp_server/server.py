"""Servidor MCP do SOC: expõe SÓ métricas validadas pelo dbt, sem SQL livre.

Uso com qualquer cliente MCP (Claude Desktop, Claude Code, Gemini CLI...):

    {"mcpServers": {"soc-metrics": {"command": ".venv/Scripts/python.exe", "args": ["mcp_server/server.py"]}}}

Transporte padrão: stdio. `--http` sobe em streamable-http (porta 8765).
"""

from __future__ import annotations

import sys
from contextlib import closing
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402
from mcp.types import ToolAnnotations  # noqa: E402

import metrics as M  # noqa: E402

INSTRUCTIONS = """Você responde perguntas sobre a operação de um centro de triagem (SOC) usando APENAS estas ferramentas.
Os dados vêm de marts do dbt publicados somente quando todos os testes passaram.
Regras: (1) todo número da resposta tem que vir de uma ferramenta chamada nesta conversa;
(2) cite a fonte (campo `fonte`) e a data de referência; (3) se a ferramenta não cobre a pergunta, diga isso
em vez de estimar; (4) status CRITICO/ATENCAO vêm do farol do dbt — não reclassifique."""

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)

mcp = MCPServer(name="soc-metrics", title="SOC — métricas validadas", instructions=INSTRUCTIONS, version="1.0.0")


def _run(fn: Callable[..., dict], *args: Any) -> dict:
    # Erro de argumento vira ToolError: o cliente recebe isError=true COM a mensagem e o modelo corrige o argumento.
    # Qualquer outra exceção o SDK esconde do cliente (não vaza caminho, SQL nem stack trace).
    try:
        with closing(M.connect()) as con:
            return fn(con, *args)
    except M.MetricError as e:
        raise ToolError(str(e)) from e


@mcp.tool(annotations=READ_ONLY)
def list_kpis() -> dict:
    """Catálogo dos 26 KPIs avaliados (id, nome, pilar, unidade, direção e meta)."""
    return _run(M.list_kpis)


@mcp.tool(annotations=READ_ONLY)
def get_kpi_scorecard(date: str | None = None) -> dict:
    """Farol de todos os KPIs num dia fechado (YYYY-MM-DD). Sem data: último dia publicado."""
    return _run(M.kpi_scorecard, date)


@mcp.tool(annotations=READ_ONLY)
def get_kpi_series(kpi_id: str, days: int = 14) -> dict:
    """Série diária de um KPI (valor, meta, status) com média/mín/máx. kpi_id vem de list_kpis."""
    return _run(M.kpi_series, kpi_id, days)


@mcp.tool(annotations=READ_ONLY)
def compare_shifts(days: int = 7) -> dict:
    """Compara T1/T2/T3: CPT, packed on time, missort, presença, produtividade, SPI e avarias da operação."""
    return _run(M.shift_comparison, days)


@mcp.tool(annotations=READ_ONLY)
def get_eha_breakdown(days: int = 7) -> dict:
    """Casos de EHA por responsabilidade (operação/seller/transportadora) e por etapa x motivo, com custo."""
    return _run(M.eha_breakdown, days)


@mcp.tool(annotations=READ_ONLY)
def get_route_performance(days: int = 7) -> dict:
    """Desempenho por rota: OPR, SPR, CPT on time e saída no horário (ordenado do pior OPR)."""
    return _run(M.route_performance, days)


@mcp.tool(annotations=READ_ONLY)
def get_seller_offenders(limit: int = 10) -> dict:
    """Sellers com mais falhas atribuídas a eles (embalagem, declaração de tamanho) por 10 mil pacotes."""
    return _run(M.seller_offenders, limit)


@mcp.tool(annotations=READ_ONLY)
def get_backlog_hourly(hours: int = 24, shift: str | None = None) -> dict:
    """Backlog hora a hora (pacotes recebidos sem packed), por faixa de tamanho, com o pico do período."""
    return _run(M.backlog_hourly, hours, shift)


@mcp.tool(annotations=READ_ONLY)
def get_ai_accuracy() -> dict:
    """Acurácia da classificação de EHA (IA vs regras) contra o gabarito."""
    return _run(M.ai_accuracy)


@mcp.tool(annotations=READ_ONLY)
def get_publish_status() -> dict:
    """Quando os marts foram publicados pela última vez (frescor dos dados)."""
    return _run(M.publish_status)


if __name__ == "__main__":
    if "--http" in sys.argv:
        mcp.run(transport="streamable-http", port=8765)
    else:
        mcp.run()
