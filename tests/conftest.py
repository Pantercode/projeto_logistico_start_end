"""Fixtures dos testes Python: uma simulação pequena (3 dias, 600 pacotes/dia, seed fixa, sem IA)
gravada num SQLite temporário. Rodar a simulação uma vez por sessão deixa a suíte em ~4 s."""
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT / "generator", ROOT / "automation", ROOT / "mcp_server"):
    sys.path.insert(0, str(p))

from soc_generator.db import connect, write_result  # noqa: E402
from soc_generator.simulate import SimConfig, simulate  # noqa: E402

NOW = datetime(2026, 12, 9, 10, 0)


@pytest.fixture(scope="session")
def sim_result():
    """Simulação pequena e determinística (catálogo de fallback, sem IA)."""
    cfg = SimConfig(start=(NOW - timedelta(days=2)).date(), days=3, base_per_day=600, seed=7, now=NOW, ai_catalog=None)
    return simulate(cfg)


@pytest.fixture(scope="session")
def sim_db(sim_result, tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("soc") / "soc.db"
    con = connect(path)
    write_result(con, sim_result)
    con.close()
    return path


@pytest.fixture()
def con(sim_db):
    c = sqlite3.connect(sim_db)
    yield c
    c.close()
