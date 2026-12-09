"""CLI do gerador de dados sintéticos do centro de triagem.

Exemplos:
    python generator/generate.py                       # 14 dias até agora
    python generator/generate.py --days 30 --volume 6000
    python generator/generate.py --now "2026-12-09 08:00"   # retrato reprodutível
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from soc_generator import catalog  # noqa: E402
from soc_generator.ai_catalog import load_or_create  # noqa: E402
from soc_generator.db import connect, write_result  # noqa: E402
from soc_generator.rules import ROOT  # noqa: E402
from soc_generator.simulate import SimConfig, simulate  # noqa: E402


def parse_args(argv=None):
    """Argumentos da linha de comando. --now fixa o 'agora' e deixa o retrato reproduzível."""
    p = argparse.ArgumentParser(description="Gera dados sintéticos de um centro de triagem (SOC).")
    p.add_argument("--db", default=str(ROOT / "data" / "soc.db"), help="caminho do SQLite operacional")
    p.add_argument("--days", type=int, default=14, help="dias de histórico")
    p.add_argument("--volume", type=int, default=5000, help="volume base de pacotes por dia")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--now", help="instante 'agora' da simulação (YYYY-MM-DD HH:MM). Padrão: relógio atual")
    p.add_argument("--no-ai", action="store_true", help="não usa o catálogo gerado por IA (fallback determinístico)")
    p.add_argument("--refresh-ai", action="store_true", help="força a IA a gerar um novo catálogo de sellers/operadores/produtos")
    return p.parse_args(argv)


def main(argv=None) -> int:
    """Gera o catálogo (IA ou fallback), simula a janela pedida e grava no SQLite preservando o que veio do app."""
    args = parse_args(argv)
    now = datetime.fromisoformat(args.now) if args.now else datetime.now().replace(second=0, microsecond=0)
    start = (now - timedelta(days=args.days - 1)).date()
    ai_cat = None
    if not args.no_ai:
        ai_cat = load_or_create(
            catalog.N_SELLERS, catalog.operator_count(), catalog.all_categories(),
            refresh=args.refresh_ai, log=lambda m: print(m, file=sys.stderr),
        )
    cfg = SimConfig(start=start, days=args.days, base_per_day=args.volume, seed=args.seed, now=now, ai_catalog=ai_cat)

    t0 = time.perf_counter()
    res = simulate(cfg)
    t1 = time.perf_counter()
    con = connect(Path(args.db))
    stats = write_result(con, res)
    con.close()
    t2 = time.perf_counter()

    stats["catalog_source"] = f"IA ({ai_cat['model']})" if ai_cat else "deterministico"
    stats.update({"now": now.isoformat(sep=" "), "start": start.isoformat(), "sim_s": round(t1 - t0, 1), "write_s": round(t2 - t1, 1)})
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
