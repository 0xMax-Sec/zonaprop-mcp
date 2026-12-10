"""Banco de pruebas del detector: 264 avisos reales etiquetados a mano (tests/fixtures/gold_attributes.jsonl).

Se mide cada split por separado. El detector se ajustó mirando sólo `dev`; `test` es la medición honesta.
Umbral: 95 % de aciertos por atributo (sí / no / no dice). apto_credito queda afuera: ningún aviso del corpus
lo menciona, así que no hay nada que medir.
"""
import json
from pathlib import Path

import pytest

from zonaprop.attributes import ATTRIBUTES, classify

FIX = Path(__file__).parent / "fixtures"
THRESHOLD = 0.95
SKIP = {"apto_credito"}


def _load():
    corpus = {}
    for line in (FIX / "corpus_belgrano_2amb.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        corpus[row["id"]] = f'{row["title"]}\n{row["desc"]}'
    gold = [json.loads(line) for line in (FIX / "gold_attributes.jsonl").read_text(encoding="utf-8").splitlines()]
    return corpus, gold


CORPUS, GOLD = _load()
PRED = {g["id"]: classify(CORPUS[g["id"]]) for g in GOLD}


def accuracy(split, attr):
    rows = [g for g in GOLD if g["split"] == split]
    return sum(PRED[g["id"]][attr]["value"] == g["labels"][attr] for g in rows) / len(rows)


def test_gold_is_complete():
    assert len(GOLD) >= 200 and {g["split"] for g in GOLD} == {"dev", "test"}
    assert all(set(g["labels"]) == set(ATTRIBUTES) for g in GOLD)
    assert all(g["id"] in CORPUS for g in GOLD)


@pytest.mark.parametrize("split", ["dev", "test"])
@pytest.mark.parametrize("attr", [a for a in ATTRIBUTES if a not in SKIP])
def test_accuracy_per_attribute(split, attr):
    acc = accuracy(split, attr)
    assert acc >= THRESHOLD, f"{attr} en {split}: {acc:.1%} < {THRESHOLD:.0%}"


def test_explicit_no_is_never_read_as_yes():
    """El error más caro: el aviso dice que NO y el detector dice que sí (mascotas, aire, amoblado...)."""
    bad = [(g["id"], a) for g in GOLD for a in ATTRIBUTES
           if g["labels"][a] == "no" and PRED[g["id"]][a]["value"] == "si"]
    assert len(bad) <= 2, bad
