"""Pipeline completo (o que o GitHub Actions/cron roda de hora em hora):

    1. gerador  -> SQLite operacional (avança o "agora" da simulação)
    2. dbt build -> staging / intermediate / marts + testes + contratos; publica marts validados no SQLite
    3. alertas  -> regras de SLA/backlog/KPI + webhook
    4. (opcional) autopiloto da IA -> classifica EHA e gera briefing  (--with-agent)

    python scripts/run_pipeline.py [--skip-generate] [--with-agent] [--now "2026-12-09 10:00"]
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = Path(sys.executable).parent


def run(step: str, cmd: list[str], cwd: Path = ROOT, env: dict | None = None) -> None:
    """Roda um passo e interrompe o pipeline inteiro se ele falhar."""
    print(f"\n=== {step} ===\n$ {' '.join(cmd)}", flush=True)
    t0 = time.perf_counter()
    r = subprocess.run(cmd, cwd=cwd, env={**os.environ, **(env or {})})
    print(f"--- {step}: {'OK' if r.returncode == 0 else 'FALHOU'} em {time.perf_counter() - t0:.1f}s", flush=True)
    if r.returncode != 0:
        raise SystemExit(r.returncode)


def main() -> None:
    """Gerador, dbt seed, dbt build, alertas e, opcionalmente, o autopiloto da IA."""
    p = argparse.ArgumentParser()
    p.add_argument("--skip-generate", action="store_true")
    p.add_argument("--with-agent", action="store_true")
    p.add_argument("--now")
    p.add_argument("--days", default="14")
    a = p.parse_args()

    if not a.skip_generate:
        cmd = [sys.executable, "generator/generate.py", "--days", a.days]
        if a.now:
            cmd += ["--now", a.now]
        run("1. gerador de dados sintéticos", cmd)

    dbt = str(BIN / ("dbt.exe" if os.name == "nt" else "dbt"))
    env = {"DBT_PROFILES_DIR": str(ROOT / "dbt")}
    run("2a. dbt seed", [dbt, "seed", "--quiet"], cwd=ROOT / "dbt", env=env)
    run("2b. dbt build (modelos + testes + contratos + publicação)", [dbt, "build"], cwd=ROOT / "dbt", env=env)
    run("3. automação de alertas", [sys.executable, "automation/alerts.py"])
    if a.with_agent:
        run("4. autopiloto da IA", ["node", "scripts/autopilot_once.js"], cwd=ROOT / "app")


if __name__ == "__main__":
    main()
