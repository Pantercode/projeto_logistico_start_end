"""Invariantes físicas e de processo da simulação: se alguma quebra, os KPIs mentem."""

import sqlite3
from datetime import timedelta

from conftest import NOW
from soc_generator.db import connect, write_result
from soc_generator.rules import Dimensions, classify_size
from soc_generator.simulate import SimConfig, simulate

NOW_S = NOW.strftime("%Y-%m-%d %H:%M:%S")


def test_has_volume_in_every_size(con):
    sizes = {r[0] for r in con.execute("SELECT DISTINCT size_class FROM packages")}
    assert sizes == {"PP", "P", "M", "G", "BULK"}


def test_size_class_matches_measured_dimensions(con):
    rows = con.execute("SELECT size_class, weight_kg, length_cm, width_cm, height_cm FROM packages").fetchall()
    wrong = [r for r in rows if classify_size(Dimensions(*r[1:])) != r[0]]
    assert not wrong, wrong[:5]


def test_nothing_happens_after_now(con):
    assert con.execute("SELECT COUNT(*) FROM package_events WHERE event_at > ?", (NOW_S,)).fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM packages WHERE received_at > ?", (NOW_S,)).fetchone()[0] == 0


def test_received_before_sorted_before_dispatched(con):
    bad = con.execute("""
        SELECT package_id FROM package_events GROUP BY package_id HAVING
           MIN(CASE WHEN event_type = 'INBOUND_RECEBIDO' THEN event_at END) > MIN(CASE WHEN event_type = 'TRIADO' THEN event_at END)
        OR MIN(CASE WHEN event_type = 'TRIADO' THEN event_at END) > MIN(CASE WHEN event_type = 'EXPEDIDO' THEN event_at END)
        LIMIT 5""").fetchall()
    assert not bad


def test_arrival_before_receiving(con):
    assert con.execute("SELECT COUNT(*) FROM packages WHERE arrived_at > received_at").fetchone()[0] == 0


def test_trips_never_exceed_capacity(con):
    assert con.execute("SELECT COUNT(*) FROM dock_trips WHERE loaded_m3 > capacity_m3 + 0.001").fetchone()[0] == 0


def test_every_eha_case_has_ground_truth(con):
    cases, truth = con.execute("""SELECT COUNT(*), COUNT(g.case_id) FROM eha_cases c
                                  LEFT JOIN eha_ground_truth g USING (case_id)""").fetchone()
    assert cases > 0 and cases == truth


def test_open_eha_cases_are_left_for_the_agent(con):
    """O retrato termina com casos abertos e sem classificação: é o trabalho do autopiloto."""
    n = con.execute("SELECT COUNT(*) FROM eha_cases WHERE status <> 'RESOLVIDO' AND classified_by IS NULL").fetchone()[0]
    assert n > 0


def test_names_are_unique(con):
    for table, col in (("sellers", "seller_name"), ("operators", "operator_name")):
        total, distinct = con.execute(f"SELECT COUNT(*), COUNT(DISTINCT lower({col})) FROM {table}").fetchone()
        assert total == distinct, f"{table}.{col} tem nomes repetidos"


def test_simulation_is_deterministic(sim_result):
    cfg = SimConfig(start=(NOW - timedelta(days=2)).date(), days=3, base_per_day=600, seed=7, now=NOW, ai_catalog=None)
    again = simulate(cfg)
    assert len(again.packages) == len(sim_result.packages)
    assert again.packages[:20] == sim_result.packages[:20]


def test_regenerate_is_idempotent_and_keeps_app_data(sim_result, tmp_path):
    path = tmp_path / "soc.db"
    con = connect(path)
    write_result(con, sim_result)
    n1 = con.execute("SELECT COUNT(*) FROM packages").fetchone()[0]
    day, shift, ritual = con.execute("SELECT shift_date, shift, ritual FROM safety_rituals LIMIT 1").fetchone()
    # um líder registra o checklist pelo app
    con.execute("UPDATE safety_rituals SET done = 1, notes = 'registrado no app', source = 'APP' "
                "WHERE shift_date = ? AND shift = ? AND ritual = ?", (day, shift, ritual))
    con.commit()
    write_result(con, sim_result)
    assert con.execute("SELECT COUNT(*) FROM packages").fetchone()[0] == n1
    kept = con.execute("SELECT notes, source FROM safety_rituals WHERE shift_date = ? AND shift = ? AND ritual = ?",
                       (day, shift, ritual)).fetchone()
    assert kept == ("registrado no app", "APP")
    con.close()


def test_schema_rejects_invalid_event(sim_db):
    con = sqlite3.connect(sim_db)
    pid = con.execute("SELECT package_id FROM packages LIMIT 1").fetchone()[0]
    try:
        con.execute("INSERT INTO package_events (package_id, event_at, event_type, station) VALUES (?, ?, 'TELETRANSPORTADO', 'X')",
                    (pid, NOW_S))
        raised = False
    except sqlite3.IntegrityError:
        raised = True
    con.close()
    assert raised
