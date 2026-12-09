"""Harness do MCP: somente leitura, sem SQL livre, argumentos em lista branca."""

import sqlite3

import pytest

import metrics as M


@pytest.fixture()
def marts(tmp_path):
    path = tmp_path / "marts.db"
    c = sqlite3.connect(path)
    c.executescript("""
        CREATE TABLE mart__publish_log (published_at TEXT, models TEXT);
        INSERT INTO mart__publish_log VALUES ('2026-12-09 06:00:00', 'mart_kpi_long');
        CREATE TABLE mart_kpi_long (kpi_date TEXT, kpi_id TEXT, kpi_name TEXT, pillar TEXT, unit TEXT,
                                    direction TEXT, target REAL, value REAL, status TEXT);
        INSERT INTO mart_kpi_long VALUES
          ('2026-12-07','cpt_on_time_pct','CPT on Time','3','%','higher_better',95,96.1,'OK'),
          ('2026-12-08','cpt_on_time_pct','CPT on Time','3','%','higher_better',95,91.0,'ATENCAO'),
          ('2026-12-08','opr_pct','OPR','5','%','higher_better',75,55.0,'CRITICO');
    """)
    c.commit()
    c.close()
    con = M.connect(path)
    yield con
    con.close()


def test_scorecard_uses_last_published_day(marts):
    r = M.kpi_scorecard(marts)
    assert r["data_referencia"] == "2026-12-08"
    assert r["resumo"]["CRITICO"] == 1 and r["resumo"]["ATENCAO"] == 1
    assert r["fonte"] == "mart_kpi_long" and r["publicado_em"]


def test_series_stats(marts):
    r = M.kpi_series(marts, "cpt_on_time_pct", 7)
    assert [d["value"] for d in r["dados"]] == [96.1, 91.0]
    assert r["estatisticas"]["min"] == 91.0


@pytest.mark.parametrize("kpi", ["x; DROP TABLE mart_kpi_long", "CPT_ON_TIME_PCT", ""])
def test_unknown_kpi_is_rejected(marts, kpi):
    with pytest.raises(M.MetricError):
        M.kpi_series(marts, kpi, 7)


@pytest.mark.parametrize("days", [0, -1, 61, "abc"])
def test_days_out_of_bounds(marts, days):
    with pytest.raises(M.MetricError):
        M.kpi_series(marts, "cpt_on_time_pct", days)


def test_connection_is_read_only(marts):
    with pytest.raises(sqlite3.OperationalError):
        marts.execute("DELETE FROM mart_kpi_long")


def test_missing_marts_is_explicit(tmp_path):
    p = tmp_path / "vazio.db"
    sqlite3.connect(p).close()
    con = M.connect(p)
    with pytest.raises(M.MetricError, match="não publicados"):
        M.kpi_scorecard(con)
    con.close()
