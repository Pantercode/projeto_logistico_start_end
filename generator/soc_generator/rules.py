"""Carrega config/business_rules.json e implementa as regras puras de negócio.

As mesmas regras existem em app/src/domain/rules.js; os testes de ambos os lados
usam os mesmos casos (config/rules_test_cases.json) para garantir paridade.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RULES_PATH = ROOT / "config" / "business_rules.json"
SCHEMA_PATH = ROOT / "db" / "schema.sql"

SIZE_ORDER = ("PP", "P", "M", "G", "BULK")


@lru_cache(maxsize=1)
def load_rules() -> dict:
    with RULES_PATH.open(encoding="utf-8") as fh:
        return json.load(fh)


@dataclass(frozen=True)
class Dimensions:
    """Peso e medidas de um volume, como saem da cubadora."""
    weight_kg: float
    length_cm: float
    width_cm: float
    height_cm: float

    @property
    def max_side(self) -> float:
        return max(self.length_cm, self.width_cm, self.height_cm)

    @property
    def sum_sides(self) -> float:
        return self.length_cm + self.width_cm + self.height_cm


def classify_size(dim: Dimensions) -> str:
    """Retorna a menor classe (PP < P < M < G < BULK) cujos limites o pacote respeita."""
    if min(dim.weight_kg, dim.length_cm, dim.width_cm, dim.height_cm) <= 0:
        raise ValueError("peso e dimensões devem ser positivos")
    for cls in load_rules()["size_classes"]:
        if cls["max_weight_kg"] is None:  # BULK: classe coringa
            return cls["code"]
        if (
            dim.weight_kg <= cls["max_weight_kg"]
            and dim.max_side <= cls["max_side_cm"]
            and dim.sum_sides <= cls["max_sum_cm"]
        ):
            return cls["code"]
    return "BULK"


def conveyor_for(size_class: str) -> str:
    for cls in load_rules()["size_classes"]:
        if cls["code"] == size_class:
            return cls["conveyor"]
    raise ValueError(f"classe de tamanho desconhecida: {size_class}")


def shift_of(ts: datetime) -> str:
    """T1 06-14, T2 14-22, T3 22-06."""
    h = ts.hour
    if 6 <= h < 14:
        return "T1"
    if 14 <= h < 22:
        return "T2"
    return "T3"


def parse_hhmm(value: str) -> time:
    hh, mm = value.split(":")
    return time(int(hh), int(mm))


def promised_dispatch(received_at: datetime, cutoff_hhmm: str) -> datetime:
    """Primeira saída da rota que respeita o tempo mínimo de processamento."""
    min_hours = load_rules()["sla"]["min_processing_hours"]
    earliest = received_at + timedelta(hours=min_hours)
    cutoff = parse_hhmm(cutoff_hhmm)
    candidate = datetime.combine(earliest.date(), cutoff)
    if candidate < earliest:
        candidate += timedelta(days=1)
    return candidate


def next_departure(ready_at: datetime, cutoff_hhmm: str) -> datetime:
    """Próxima partida cujo corte de doca (30 min antes) ainda não passou."""
    dock_cut = timedelta(minutes=load_rules()["sla"]["dock_cutoff_minutes_before_departure"])
    cutoff = parse_hhmm(cutoff_hhmm)
    candidate = datetime.combine(ready_at.date(), cutoff)
    while candidate - dock_cut < ready_at:
        candidate += timedelta(days=1)
    return candidate
