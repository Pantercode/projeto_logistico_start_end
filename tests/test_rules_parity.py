"""As regras de negócio existem em Python (gerador) e em JS (app). Os mesmos casos rodam nas duas
(app/test/rules.test.js lê o mesmo arquivo), então uma divergência quebra um dos dois lados."""

import json
from datetime import datetime

import pytest

from conftest import ROOT
from soc_generator.rules import Dimensions, classify_size, conveyor_for, load_rules, next_departure, promised_dispatch, shift_of

CASES = json.loads((ROOT / "config" / "rules_test_cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", CASES["classify_size"], ids=lambda c: c["why"])
def test_classify_size(case):
    assert classify_size(Dimensions(*case["dim"])) == case["expected"]


@pytest.mark.parametrize("case", CASES["shift_of"], ids=lambda c: c["ts"])
def test_shift_of(case):
    assert shift_of(datetime.fromisoformat(case["ts"])) == case["expected"]


@pytest.mark.parametrize("case", CASES["promised_dispatch"], ids=lambda c: c["received_at"])
def test_promised_dispatch(case):
    got = promised_dispatch(datetime.fromisoformat(case["received_at"]), case["cutoff"])
    assert got == datetime.fromisoformat(case["expected"])


@pytest.mark.parametrize("case", CASES["next_departure"], ids=lambda c: c["ready_at"])
def test_next_departure(case):
    got = next_departure(datetime.fromisoformat(case["ready_at"]), case["cutoff"])
    assert got == datetime.fromisoformat(case["expected"])


def test_every_size_has_a_conveyor():
    rules = load_rules()
    conveyors = {c["conveyor_id"] for c in rules["conveyors"]}
    for size in rules["size_classes"]:
        assert conveyor_for(size["code"]) in conveyors
