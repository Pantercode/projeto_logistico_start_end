"""Persistência da simulação no SQLite operacional."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from .rules import SCHEMA_PATH
from .simulate import SimResult

# dados simulados: substituídos a cada execução, na ordem segura para DELETE (filhas primeiro)
SIM_TABLES_DELETE = [
    ("trip_packages", "package_id LIKE 'SIM-%'"),
    ("lmh_receipts", "package_id LIKE 'SIM-%'"),
    ("eha_ground_truth", "case_id IN (SELECT case_id FROM eha_cases WHERE package_id LIKE 'SIM-%')"),
    ("eha_cases", "package_id LIKE 'SIM-%'"),
    ("package_events", "package_id LIKE 'SIM-%'"),
    ("dock_trips", "trip_id NOT IN (SELECT DISTINCT trip_id FROM trip_packages)"),
    ("packages", "package_id LIKE 'SIM-%'"),
    ("inbound_trucks", "truck_id LIKE 'TRK-%'"),
    ("safety_incidents", "incident_id LIKE 'INC-%'"),
    ("safety_rituals", "coalesce(source, 'SIM') = 'SIM'"),   # NULL = linhas antigas do gerador
]

PACKAGE_COLS = [
    "package_id", "tracking_code", "seller_id", "route_id", "size_class", "weight_kg", "length_cm", "width_cm",
    "height_cm", "declared_value", "category", "product_name", "seller_declared_size", "inbound_truck_id",
    "arrived_at", "is_fragile", "received_at", "promised_dispatch_at", "status", "current_station", "updated_at",
]
TRIP_COLS = [
    "trip_id", "route_id", "dock", "scheduled_departure", "actual_departure", "packages_loaded", "status",
    "vehicle_type", "vehicles", "capacity_m3", "loaded_m3", "loaded_kg",
]
ROUTE_COLS = ["route_id", "route_name", "destination_hub", "dock", "cutoff_time", "vehicle_type", "daily_cap"]

# trabalho do agente/usuário em casos simulados que continua valendo se o caso ainda está aberto
PRESERVED_COLS = [
    "process_stage", "damage_type", "responsibility", "resolution", "severity", "photo_path",
    "status", "classified_by", "ai_confidence", "ai_payload", "cost_estimate", "closed_at", "updated_at",
]


def connect(db_path: Path) -> sqlite3.Connection:
    """Abre o SQLite, aplica o schema e a migração aditiva. Nunca apaga tabela nem coluna."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA busy_timeout=10000")
    schema = SCHEMA_PATH.read_text(encoding="utf-8")
    con.executescript(schema)
    migrate(con, schema)
    return con


def migrate(con: sqlite3.Connection, schema: str) -> list[str]:
    """Migração aditiva: compara o schema.sql com o banco e adiciona colunas que faltam.

    SQLite só permite ADD COLUMN sem restrições complexas, então a coluna nova entra
    só com o tipo; as regras de negócio continuam garantidas pelo app e pelos testes do dbt.
    """
    ref = sqlite3.connect(":memory:")
    ref.executescript(schema)
    added = []
    tables = [r[0] for r in ref.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    for table in tables:
        have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
        for _, name, ctype, *_ in ref.execute(f"PRAGMA table_info({table})"):
            if name not in have:
                ctype = re.sub(r"[^A-Z]", "", (ctype or "TEXT").upper()) or "TEXT"
                con.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ctype}")
                added.append(f"{table}.{name}")
    con.commit()
    ref.close()
    return added


def _insert(cur, table: str, cols: list[str], rows: list[tuple], verb: str = "INSERT") -> None:
    if rows:
        cur.executemany(f"{verb} INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", rows)


def write_result(con: sqlite3.Connection, res: SimResult) -> dict[str, int]:
    """Substitui os dados simulados preservando o que foi lançado pelo app/agente."""
    cur = con.cursor()
    cur.execute("BEGIN")
    try:
        preserved = cur.execute(
            f"SELECT {', '.join(PRESERVED_COLS)}, case_id FROM eha_cases "
            "WHERE package_id LIKE 'SIM-%' AND (classified_by IN ('IA','IA_REVISADO','REGRAS') OR status = 'AGUARDANDO_HUMANO')"
        ).fetchall()
        for table, where in SIM_TABLES_DELETE:
            cur.execute(f"DELETE FROM {table} WHERE {where}")

        cur.executemany("INSERT OR REPLACE INTO sellers VALUES (?,?,?,?,?)", res.sellers)
        _insert(cur, "routes", ROUTE_COLS, res.routes, "INSERT OR REPLACE")
        cur.executemany("INSERT OR REPLACE INTO operators VALUES (?,?,?,?,?)", res.operators)
        cur.executemany("INSERT OR REPLACE INTO conveyors VALUES (?,?,?,?)", res.conveyors)
        _insert(cur, "inbound_trucks",
                ["truck_id", "origin_type", "origin_name", "vehicle_type", "checkin_at", "dock_start_at", "unload_end_at", "packages_count"],
                res.inbound_trucks)
        _insert(cur, "packages", PACKAGE_COLS, res.packages)
        _insert(cur, "package_events",
                ["package_id", "event_type", "station", "conveyor_id", "operator_id", "shift", "event_at", "notes"], res.events)
        _insert(cur, "eha_cases",
                ["case_id", "package_id", "opened_at", "opened_by", "reason", "process_stage", "damage_type", "responsibility",
                 "resolution", "severity", "description", "photo_path", "status", "classified_by", "ai_confidence",
                 "ai_payload", "cost_estimate", "closed_at", "updated_at"], res.eha_cases)
        _insert(cur, "eha_ground_truth", ["case_id", "process_stage", "damage_type", "responsibility", "resolution"], res.ground_truth)
        _insert(cur, "dock_trips", TRIP_COLS, res.trips, "INSERT OR REPLACE")
        _insert(cur, "trip_packages", ["trip_id", "package_id", "loaded_at"], res.trip_packages, "INSERT OR REPLACE")
        _insert(cur, "lmh_receipts",
                ["package_id", "trip_id", "expected_station", "received_station", "received_at", "had_transport_scan", "wrong_station"],
                res.lmh_receipts)
        _insert(cur, "workforce_daily",
                ["shift_date", "shift", "fixed_hc", "hc_aptos", "hc_present", "daily_workers", "terminations"],
                res.workforce, "INSERT OR REPLACE")
        # rituais: não sobrescreve checklists lançados pelo app
        _insert(cur, "safety_rituals",
                ["shift_date", "shift", "ritual", "planned", "done", "participants", "recorded_by", "notes", "source"],
                res.safety_rituals, "INSERT OR IGNORE")
        _insert(cur, "safety_incidents",
                ["incident_id", "occurred_at", "shift", "area", "incident_type", "days_lost", "description"], res.safety_incidents)

        set_clause = ", ".join(f"{c} = ?" for c in PRESERVED_COLS)
        cur.executemany(f"UPDATE eha_cases SET {set_clause} WHERE case_id = ? AND status = 'ABERTO'", preserved)
        con.commit()
    except Exception:
        con.rollback()
        raise
    return {
        "packages": len(res.packages),
        "events": len(res.events),
        "eha_cases": len(res.eha_cases),
        "eha_open": sum(1 for c in res.eha_cases if c[12] == "ABERTO"),
        "trips": len(res.trips),
        "inbound_trucks": len(res.inbound_trucks),
        "lmh_receipts": len(res.lmh_receipts),
        "workforce_rows": len(res.workforce),
        "safety_incidents": len(res.safety_incidents),
        "sellers": len(res.sellers),
        "operators": len(res.operators),
    }
