"""El extractor de condiciones contra 264 avisos reales etiquetados a mano por un agente independiente
(tests/fixtures/gold_conditions.jsonl, mismos splits que gold_attributes.jsonl).

Las reglas se ajustaron mirando los errores de las dos mitades, así que acá sólo se vigila que no retrocedan.
La medición honesta (avisos que el extractor nunca vio) está en docs/SCORECARD.md.
"""
import json
from datetime import date
from pathlib import Path

import pytest

from zonaprop.conditions import FIELDS, extract

FIX = Path(__file__).parent / "fixtures"
THRESHOLD = 0.95
REF = date(2026, 11, 26)  # fecha del relevamiento: "disponible desde enero" = enero de 2027


def _rows(name):
    return [json.loads(line) for line in (FIX / name).read_text(encoding="utf-8").splitlines()]


CORPUS = {r["id"]: f'{r["title"]}\n{r["desc"]}' for r in _rows("corpus_belgrano_2amb.jsonl")}
SPLIT = {r["id"]: r["split"] for r in _rows("gold_attributes.jsonl")}
GOLD = _rows("gold_conditions.jsonl")
PRED = {g["id"]: extract(CORPUS[g["id"]], REF) for g in GOLD}


def _norm(field, value):
    if field == "garantia":
        return sorted(value or [])
    return float(value) if field == "deposito_meses" and value is not None else value


def accuracy(split, field):
    rows = [g for g in GOLD if SPLIT[g["id"]] == split]
    return sum(_norm(field, PRED[g["id"]].get(field)) == _norm(field, g[field]) for g in rows) / len(rows)


def test_gold_is_complete():
    assert len(GOLD) == len(CORPUS) and {g["id"] for g in GOLD} == set(CORPUS) == set(SPLIT)
    assert all(set(FIELDS) <= set(g) for g in GOLD)


@pytest.mark.parametrize("split", ["dev", "test"])
@pytest.mark.parametrize("field", FIELDS)
def test_accuracy_per_field(split, field):
    assert accuracy(split, field) >= THRESHOLD, f"{field} en {split}: {accuracy(split, field):.3f}"


def test_evidence_is_literal_text():
    for gid, pred in PRED.items():
        low = " ".join(CORPUS[gid].split()).lower()
        assert all(ev.lower() in low for ev in pred["evidence"].values()), gid
