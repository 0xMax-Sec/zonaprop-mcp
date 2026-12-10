#!/usr/bin/env python3
"""Mide el detector de atributos contra los filtros del sitio, sin red.

Corre `zonaprop.attributes.classify` (sin `site`) sobre el corpus real de Belgrano y, para balcón, mascotas, aire,
cochera y dueño directo, imprime la tabla texto (si / no / ?) × sitio (dentro / fuera del filtro) y hasta N ejemplos
con evidencia de los dos desacuerdos que importan:

- "texto dice sí pero el sitio lo dejó afuera" (el sitio perdió el aviso, o falso positivo nuestro)
- "texto dice no pero el sitio lo incluyó" (error del anunciante, o falso negativo nuestro)

Uso:  python scripts/measure_attributes.py [corpus.jsonl] [--examples 5] [--attr mascotas]
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time

KIT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KIT))

from zonaprop.attributes import classify  # noqa: E402  (el kit no está instalado: se importa desde la carpeta)

CORPUS = KIT / "tests" / "fixtures" / "corpus_belgrano_2amb.jsonl"
# atributo del detector -> clave de `site` en el corpus
MEASURED = {"balcon": "balcon", "mascotas": "mascotas", "aire": "aire", "cochera": "cochera", "dueno_directo": "dueno"}
VALUES = ("si", "no", "?")


def load(path: pathlib.Path) -> list[dict]:
    with path.open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def listing_text(row: dict) -> str:
    return f"{row.get('title') or ''}. {row.get('desc') or ''}"


def table(rows: list[dict], results: list[dict], attr: str, site_key: str) -> dict[tuple[str, bool], int]:
    counts = {(v, inside): 0 for v in VALUES for inside in (True, False)}
    for row, res in zip(rows, results, strict=True):
        counts[(res[attr]["value"], bool(row["site"].get(site_key)))] += 1
    return counts


def print_table(attr: str, counts: dict[tuple[str, bool], int]) -> None:
    print(f"\n## {attr}")
    print(f"{'texto':>8} | {'dentro':>7} | {'fuera':>7} | {'total':>6}")
    for v in VALUES:
        inside, outside = counts[(v, True)], counts[(v, False)]
        print(f"{v:>8} | {inside:>7} | {outside:>7} | {inside + outside:>6}")


def print_examples(rows, results, attr, site_key, value, inside, limit, title) -> None:
    found = [(r, res) for r, res in zip(rows, results, strict=True)
             if res[attr]["value"] == value and bool(r["site"].get(site_key)) is inside]
    print(f"  {title}: {len(found)}")
    for row, res in found[:limit]:
        print(f"    - {row['id']}: {res[attr]['evidence']}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("corpus", nargs="?", default=str(CORPUS))
    ap.add_argument("--examples", type=int, default=5)
    ap.add_argument("--attr", choices=sorted(MEASURED), action="append")
    args = ap.parse_args(argv)

    rows = load(pathlib.Path(args.corpus))
    t0 = time.perf_counter()
    results = [classify(listing_text(r)) for r in rows]
    elapsed = time.perf_counter() - t0
    print(f"{len(rows)} avisos clasificados en {elapsed:.2f} s (sin `site`)")

    for attr in args.attr or MEASURED:
        site_key = MEASURED[attr]
        print_table(attr, table(rows, results, attr, site_key))
        print_examples(rows, results, attr, site_key, "si", False, args.examples, "texto dice sí, el sitio lo dejó afuera")
        print_examples(rows, results, attr, site_key, "no", True, args.examples, "texto dice no, el sitio lo incluyó")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
