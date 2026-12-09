"""Refaz docs/kpis.md a partir do seed do dbt, para a documentação nunca divergir da meta que o farol usa.

    python scripts/docs_kpis.py
"""

import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    rows = list(csv.DictReader(open(ROOT / "dbt" / "seeds" / "kpi_catalog.csv", encoding="utf-8")))
    out = [
        "# Os 26 KPIs",
        "",
        "Gerado a partir de `dbt/seeds/kpi_catalog.csv`, que é a fonte usada pelo dbt para calcular o farol.",
        "Se mudar uma meta, mude no CSV e rode `python scripts/docs_kpis.py` para refazer esta página.",
        "",
        "Direção: **↑** quanto maior melhor, **↓** quanto menor melhor, **—** só acompanhamento (sem meta).",
    ]
    pillar = None
    for r in rows:
        if r["pillar"] != pillar:
            pillar = r["pillar"]
            out += ["", f"## {pillar.split('. ', 1)[-1]}", "",
                    "| KPI | Como é calculado | Data de referência | Meta |", "|---|---|---|---|"]
        arrow = {"higher_better": "↑", "lower_better": "↓"}.get(r["direction"], "—")
        meta = f"{arrow} {r['target']} {r['unit']}".strip() if r["target"] else "—"
        out.append(f"| {r['kpi_name']} (`{r['kpi_id']}`) | {r['logic']} | {r['reference_date']} | {meta} |")
    (ROOT / "docs").mkdir(exist_ok=True)
    (ROOT / "docs" / "kpis.md").write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"{len(rows)} KPIs em docs/kpis.md")


if __name__ == "__main__":
    main()
