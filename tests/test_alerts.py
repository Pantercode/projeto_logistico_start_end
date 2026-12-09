"""Automação de alertas: regras determinísticas e deduplicação."""

import alerts as A
from conftest import NOW
from soc_generator.rules import load_rules


def test_alerts_have_required_fields(con):
    for al in A.evaluate(con, NOW, load_rules()):
        assert al["severity"] in {"INFO", "ATENCAO", "CRITICO"}
        assert al["title"] and al["key"].startswith("PY:")


def test_backlog_alert_fires_when_threshold_is_low(con):
    rules = load_rules()
    rules["alerts"]["backlog_max_packages"] = 1
    types = {a["type"] for a in A.evaluate(con, NOW, rules)}
    assert "BACKLOG_ALTO" in types


def test_persist_deduplicates(con):
    rules = load_rules()
    rules["alerts"]["backlog_max_packages"] = 1
    found = A.evaluate(con, NOW, rules)
    first = A.persist(con, found, NOW, dedup_min=60)
    second = A.persist(con, found, NOW, dedup_min=60)
    assert first and second == []
