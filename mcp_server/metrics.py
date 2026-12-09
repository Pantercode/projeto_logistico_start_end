"""Camada semântica do MCP: só lê marts publicados pelo dbt (que só publica se TODOS os testes passaram).

Regras do harness:
  * nenhuma SQL livre: cada ferramenta é uma consulta fixa e parametrizada;
  * conexão SQLite em modo somente leitura (`mode=ro`);
  * argumentos validados contra listas brancas (kpi_id, turno) e limites (dias, linhas);
  * toda resposta carrega `fonte` e `publicado_em` para o agente citar a origem.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = Path(os.environ.get("SOC_DB_PATH", ROOT / "data" / "soc.db"))

MAX_DAYS = 60
MAX_ROWS = 200
SHIFTS = ("T1", "T2", "T3")


class MetricError(ValueError):
    """Erro de argumento: volta para o modelo como mensagem, nunca como stack trace."""


def connect(path: Path | str = DB_PATH) -> sqlite3.Connection:
    """Conexão somente leitura (mode=ro): nenhuma ferramenta do MCP consegue escrever no banco."""
    p = Path(path)
    if not p.exists():
        raise MetricError(f"Banco não encontrado em {p}. Rode scripts/run_pipeline.py primeiro.")
    con = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def _rows(con: sqlite3.Connection, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    return [dict(r) for r in con.execute(sql, params).fetchmany(MAX_ROWS)]


def _days(days: int) -> int:
    try:
        d = int(days)
    except (TypeError, ValueError) as e:
        raise MetricError("days precisa ser inteiro") from e
    if not 1 <= d <= MAX_DAYS:
        raise MetricError(f"days precisa estar entre 1 e {MAX_DAYS}")
    return d


def _envelope(con: sqlite3.Connection, fonte: str, data: Any, **extra) -> dict[str, Any]:
    pub = con.execute("SELECT published_at FROM mart__publish_log ORDER BY published_at DESC LIMIT 1").fetchone()
    return {"fonte": fonte, "publicado_em": pub[0] if pub else None, **extra, "dados": data}


def _require_marts(con: sqlite3.Connection) -> None:
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name = 'mart_kpi_long'").fetchone():
        raise MetricError("Marts ainda não publicados: o dbt build não rodou ou algum teste falhou.")


def kpi_ids(con: sqlite3.Connection) -> list[str]:
    return [r[0] for r in con.execute("SELECT DISTINCT kpi_id FROM mart_kpi_long ORDER BY 1")]


def _kpi(con: sqlite3.Connection, kpi_id: str) -> str:
    valid = kpi_ids(con)
    if kpi_id not in valid:
        raise MetricError(f"kpi_id desconhecido: {kpi_id!r}. Válidos: {', '.join(valid)}")
    return kpi_id


# ---------------------------------------------------------------------------
# Consultas (uma por ferramenta)
# ---------------------------------------------------------------------------
def list_kpis(con) -> dict:
    _require_marts(con)
    data = _rows(con, """SELECT DISTINCT kpi_id, kpi_name, pillar, unit, direction, target
                         FROM mart_kpi_long ORDER BY pillar, kpi_name""")
    return _envelope(con, "mart_kpi_long", data, total=len(data))


def kpi_scorecard(con, date: str | None = None) -> dict:
    """Todos os KPIs de um dia fechado, com o resumo de quantos estão OK, em atenção e críticos."""
    _require_marts(con)
    d = date or con.execute("SELECT MAX(kpi_date) FROM mart_kpi_long").fetchone()[0]
    data = _rows(con, """SELECT kpi_id, kpi_name, pillar, unit, direction, target, round(value, 2) AS value, status
                         FROM mart_kpi_long WHERE kpi_date = ? ORDER BY pillar, kpi_name""", (d,))
    if not data:
        raise MetricError(f"Sem KPIs publicados para {d}.")
    resumo = {s: sum(1 for r in data if r["status"] == s) for s in ("OK", "ATENCAO", "CRITICO", "INFO", "SEM_DADO")}
    return _envelope(con, "mart_kpi_long", data, data_referencia=d, resumo=resumo)


def kpi_series(con, kpi_id: str, days: int = 14) -> dict:
    """Série diária de um KPI com média, mínimo e máximo do período."""
    _require_marts(con)
    k, n = _kpi(con, kpi_id), _days(days)
    data = _rows(con, """SELECT kpi_date, round(value, 2) AS value, target, status FROM mart_kpi_long
                         WHERE kpi_id = ? AND kpi_date > date((SELECT MAX(kpi_date) FROM mart_kpi_long), ?)
                         ORDER BY kpi_date""", (k, f"-{n} day"))
    vals = [r["value"] for r in data if r["value"] is not None]
    stats = {"media": round(sum(vals) / len(vals), 2), "min": min(vals), "max": max(vals)} if vals else {}
    return _envelope(con, "mart_kpi_long", data, kpi_id=k, estatisticas=stats)


def shift_comparison(con, days: int = 7) -> dict:
    """Médias por turno (T1, T2, T3) dos indicadores que mais separam um turno do outro."""
    _require_marts(con)
    n = _days(days)
    data = _rows(con, """SELECT shift,
                                round(avg(cpt_on_time_pct), 2)     AS cpt_on_time_pct,
                                round(avg(packed_on_time_pct), 2)  AS packed_on_time_pct,
                                round(avg(missort_pct), 3)         AS missort_pct,
                                round(avg(absenteeism_pct), 2)     AS presenca_pct,
                                round(avg(packed_productivity), 2) AS packed_productivity,
                                round(avg(spi_pct), 2)             AS spi_pct,
                                sum(processed_ado)                 AS processed_ado,
                                sum(damages_operation)             AS avarias_operacao
                         FROM mart_kpi_shift_daily
                         WHERE shift_date > date((SELECT MAX(shift_date) FROM mart_kpi_shift_daily), ?)
                         GROUP BY shift ORDER BY shift""", (f"-{n} day",))
    return _envelope(con, "mart_kpi_shift_daily", data, dias=n)


def eha_breakdown(con, days: int = 7) -> dict:
    """Casos de EHA por responsável e por etapa x motivo, com custo."""
    _require_marts(con)
    n = _days(days)
    cut = (f"-{n} day",)
    by_resp = _rows(con, """SELECT responsibility, sum(cases) AS casos, round(sum(cost_brl), 2) AS custo_brl
                            FROM mart_eha_breakdown WHERE opened_date > date((SELECT MAX(opened_date) FROM mart_eha_breakdown), ?)
                            GROUP BY 1 ORDER BY casos DESC""", cut)
    by_stage = _rows(con, """SELECT process_stage, reason, sum(cases) AS casos
                             FROM mart_eha_breakdown WHERE opened_date > date((SELECT MAX(opened_date) FROM mart_eha_breakdown), ?)
                             GROUP BY 1, 2 ORDER BY casos DESC LIMIT 15""", cut)
    return _envelope(con, "mart_eha_breakdown", {"por_responsabilidade": by_resp, "por_etapa_motivo": by_stage}, dias=n)


def route_performance(con, days: int = 7) -> dict:
    """OPR, SPR, CPT e pontualidade por rota, da pior ocupação para a melhor."""
    _require_marts(con)
    n = _days(days)
    data = _rows(con, """SELECT route_id, route_name, vehicle_type, sum(trips) AS viagens, sum(packages) AS pacotes,
                                round(avg(opr_pct), 1) AS opr_pct, round(avg(spr), 1) AS spr,
                                round(avg(cpt_on_time_pct), 1) AS cpt_on_time_pct,
                                round(avg(on_time_departure_pct), 1) AS saida_no_horario_pct
                         FROM mart_route_daily WHERE kpi_date > date((SELECT MAX(kpi_date) FROM mart_route_daily), ?)
                         GROUP BY 1, 2, 3 ORDER BY opr_pct""", (f"-{n} day",))
    return _envelope(con, "mart_route_daily", data, dias=n)


def seller_offenders(con, limit: int = 10) -> dict:
    """Sellers com mais exceções de responsabilidade deles por 10 mil pacotes."""
    _require_marts(con)
    lim = max(1, min(int(limit), 50))
    data = _rows(con, """SELECT seller_id, seller_name, state, tier, packaging_score, packages, seller_faults,
                                round(faults_per_10k, 1) AS faults_per_10k, round(size_divergence_pct, 2) AS size_divergence_pct,
                                round(seller_cost_brl, 2) AS seller_cost_brl
                         FROM mart_seller_offenders ORDER BY faults_per_10k DESC LIMIT ?""", (lim,))
    return _envelope(con, "mart_seller_offenders", data)


def backlog_hourly(con, hours: int = 24, shift: str | None = None) -> dict:
    """Backlog hora a hora (opcionalmente de um turno) e o pico do período."""
    _require_marts(con)
    h = max(1, min(int(hours), 168))
    if shift is not None and shift not in SHIFTS:
        raise MetricError(f"shift inválido: {shift!r}. Use {', '.join(SHIFTS)}.")
    sql = """SELECT hour_start, shift, backlog_total, backlog_aged, backlog_pp_p, backlog_m, backlog_g, backlog_bulk
             FROM mart_backlog_hourly {where} ORDER BY hour_start DESC LIMIT ?"""
    data = _rows(con, sql.format(where="WHERE shift = ?" if shift else ""), ((shift, h) if shift else (h,)))
    data.reverse()
    pico = max(data, key=lambda r: r["backlog_total"]) if data else None
    return _envelope(con, "mart_backlog_hourly", data, pico=pico)


def ai_accuracy(con) -> dict:
    _require_marts(con)
    return _envelope(con, "mart_ai_accuracy", _rows(con, "SELECT * FROM mart_ai_accuracy ORDER BY cases DESC"))


def publish_status(con) -> dict:
    rows = _rows(con, "SELECT published_at, models FROM mart__publish_log ORDER BY published_at DESC LIMIT 5") \
        if con.execute("SELECT 1 FROM sqlite_master WHERE name = 'mart__publish_log'").fetchone() else []
    return {"fonte": "mart__publish_log", "publicacoes": rows,
            "regra": "Marts só são publicados quando o dbt build termina sem nenhum teste com falha."}
