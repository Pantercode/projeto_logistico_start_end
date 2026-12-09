"""Automação de alertas (substitui RPA): roda de hora em hora após o dbt.

Regras determinísticas, sem LLM, para que o alerta crítico nunca dependa de uma API externa:
  * backlog ao vivo acima do limite ou envelhecido
  * pacotes sem packed com CPT nas próximas N horas (SLA em risco)
  * KPIs críticos no último dia fechado (dos marts validados)
  * casos de EHA parados além do limite

Cada alerta é gravado em `alerts` (deduplicado) e enviado ao webhook (Slack ou Discord) se ALERT_WEBHOOK_URL existir.

    python automation/alerts.py [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "generator"))
from soc_generator.llm import load_env  # noqa: E402
from soc_generator.rules import load_rules  # noqa: E402

ICON = {"INFO": "ℹ️", "ATENCAO": "⚠️", "CRITICO": "🚨"}


def ts(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def evaluate(con: sqlite3.Connection, now: datetime, rules: dict) -> list[dict]:
    """Aplica as regras de alerta ao estado atual e devolve a lista, sem gravar nada."""
    a = rules["alerts"]
    open_st = "('RECEBIDO','INDUZIDO','EM_EHA')"
    out: list[dict] = []

    total, aged = con.execute(
        f"SELECT COUNT(*), SUM(received_at < ?) FROM packages WHERE status IN {open_st}",
        (ts(now - timedelta(hours=a["backlog_max_age_hours"])),),
    ).fetchone()
    aged = aged or 0
    if total > a["backlog_max_packages"] or aged > a["backlog_max_packages"] * 0.25:
        out.append({"type": "BACKLOG_ALTO", "severity": "CRITICO" if total > a["backlog_max_packages"] * 1.5 else "ATENCAO",
                    "title": f"Backlog em {total} pacotes ({aged} envelhecidos > {a['backlog_max_age_hours']}h)",
                    "body": f"Limite: {a['backlog_max_packages']}. Reforçar indução e priorizar os mais antigos (FIFO).",
                    "key": "PY:BACKLOG"})

    window = rules["sla"]["at_risk_window_hours"]
    at_risk, overdue = con.execute(
        f"SELECT COUNT(*), SUM(promised_dispatch_at < ?) FROM packages WHERE status IN {open_st} AND promised_dispatch_at <= ?",
        (ts(now), ts(now + timedelta(hours=window))),
    ).fetchone()
    overdue = overdue or 0
    if at_risk >= a["sla_at_risk_min_packages"]:
        top = con.execute(
            f"""SELECT route_id, COUNT(*) n FROM packages WHERE status IN {open_st} AND promised_dispatch_at <= ?
                GROUP BY 1 ORDER BY n DESC LIMIT 3""", (ts(now + timedelta(hours=window)),)).fetchall()
        out.append({"type": "SLA_EM_RISCO", "severity": "CRITICO" if overdue else "ATENCAO",
                    "title": f"{at_risk} pacotes com CPT em risco nas próximas {window}h",
                    "body": f"{overdue} já vencidos. Rotas mais afetadas: " + ", ".join(f"{r} ({n})" for r, n in top),
                    "key": "PY:SLA"})

    old = con.execute("SELECT COUNT(*) FROM eha_cases WHERE status <> 'RESOLVIDO' AND opened_at < ?",
                      (ts(now - timedelta(hours=a["eha_case_max_age_hours"])),)).fetchone()[0]
    if old:
        out.append({"type": "EHA_ENVELHECIDO", "severity": "ATENCAO", "title": f"{old} casos de EHA abertos há mais de {a['eha_case_max_age_hours']}h",
                    "body": "Rodar o autopiloto da IA e revisar os casos AGUARDANDO_HUMANO.", "key": "PY:EHA"})

    has_marts = con.execute("SELECT 1 FROM sqlite_master WHERE name = 'mart_kpi_long'").fetchone()
    if has_marts:
        rows = con.execute(
            """SELECT kpi_name, value, target, kpi_date FROM mart_kpi_long
               WHERE status = 'CRITICO' AND kpi_date = (SELECT MAX(kpi_date) FROM mart_kpi_long WHERE kpi_date < date(?))""",
            (now.strftime("%Y-%m-%d"),)).fetchall()
        if rows:
            out.append({"type": "OUTRO", "severity": "ATENCAO", "title": f"{len(rows)} KPIs críticos em {rows[0][3]}",
                        "body": "\n".join(f"• {n}: {v:.2f} (meta {t})" for n, v, t, _ in rows), "key": f"PY:KPI:{rows[0][3]}"})
    return out


def persist(con: sqlite3.Connection, alerts: list[dict], now: datetime, dedup_min: int) -> list[dict]:
    """Grava os alertas novos, ignorando os que já dispararam dentro da janela de dedup."""
    new = []
    for al in alerts:
        recent = con.execute("SELECT 1 FROM alerts WHERE dedup_key = ? AND created_at >= ?",
                             (al["key"], ts(now - timedelta(minutes=dedup_min)))).fetchone()
        if recent:
            continue
        con.execute("""INSERT INTO alerts (created_at, source, alert_type, severity, title, body, payload, delivered, dedup_key)
                       VALUES (?, 'AUTOMACAO_PY', ?, ?, ?, ?, NULL, 0, ?)""",
                    (ts(now), al["type"], al["severity"], al["title"], al["body"], al["key"]))
        new.append(al)
    con.commit()
    return new


def deliver(con: sqlite3.Connection, webhook: str) -> int:
    """Envia ao webhook os alertas ainda não entregues. Funciona com Slack (text) e Discord (content)."""
    sent = 0
    for alert_id, sev, title, body, created in con.execute(
            "SELECT alert_id, severity, title, body, created_at FROM alerts WHERE delivered = 0 ORDER BY created_at LIMIT 20").fetchall():
        text = f"{ICON.get(sev, '')} *[{sev}] {title}*\n{body}\n_{created}_"
        try:
            r = requests.post(webhook, json={"text": text, "content": text[:1900]}, timeout=10)
            if r.ok:
                con.execute("UPDATE alerts SET delivered = 1 WHERE alert_id = ?", (alert_id,))
                sent += 1
        except requests.RequestException:
            pass
    con.commit()
    return sent


def main(argv=None) -> int:
    """Avalia, grava e envia. Com --dry-run só imprime o que dispararia."""
    p = argparse.ArgumentParser()
    p.add_argument("--db", default=str(ROOT / "data" / "soc.db"))
    p.add_argument("--dry-run", action="store_true", help="só mostra os alertas, sem gravar nem enviar")
    args = p.parse_args(argv)
    load_env()
    rules = load_rules()
    con = sqlite3.connect(args.db)
    now = datetime.now()
    alerts = evaluate(con, now, rules)
    if args.dry_run:
        print(json.dumps(alerts, ensure_ascii=False, indent=2))
        return 0
    new = persist(con, alerts, now, rules["alerts"]["dedup_minutes"])
    webhook = os.environ.get("ALERT_WEBHOOK_URL", "")
    sent = deliver(con, webhook) if webhook else 0
    print(json.dumps({"avaliados": len(alerts), "novos": len(new), "enviados": sent, "webhook": bool(webhook)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
