#!/usr/bin/env python3
"""Mide cuántos avisos cargados como un barrio caen realmente dentro de su polígono oficial.

    python scripts/measure_geo.py                       # corpus de Belgrano, barrio Belgrano
    python scripts/measure_geo.py --json
    python scripts/measure_geo.py otro.jsonl --barrio palermo

Sólo mide un sentido: avisos ETIQUETADOS con el barrio que caen fuera de él. El caso inverso (avisos dentro
del barrio etiquetados con otro) necesita un corpus de los barrios vecinos.
"""
import argparse
import json
import pathlib
import sys
from collections import Counter

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from zonaprop.geo import area_from_spec, locate  # noqa: E402

BUCKETS = ((100, "0–100 m"), (300, "100–300 m"), (1000, "300–1000 m"), (float("inf"), ">1000 m"))


def measure(rows: list[dict], barrio: str) -> dict:
    area = area_from_spec(barrio)
    out = {"barrio": area.barrios[0] if area.barrios else barrio, "total": len(rows), "sin_coordenadas": 0,
           "dentro": 0, "fuera": 0, "fuera_por_distancia": dict.fromkeys((b[1] for b in BUCKETS), 0),
           "fuera_por_barrio_oficial": Counter(), "fuera_ejemplos": []}
    for r in rows:
        loc = locate(r.get("lat"), r.get("lon"), area)
        if loc["inside"] is None:
            out["sin_coordenadas"] += 1
        elif loc["inside"]:
            out["dentro"] += 1
        else:
            out["fuera"] += 1
            d = loc["distance_m"]
            out["fuera_por_distancia"][next(label for top, label in BUCKETS if d <= top)] += 1
            out["fuera_por_barrio_oficial"][loc["barrio"] or "fuera de CABA"] += 1
            out["fuera_ejemplos"].append({"id": r.get("id"), "addr": r.get("addr"), "distance_m": d,
                                          "barrio": loc["barrio"]})
    out["fuera_ejemplos"].sort(key=lambda e: -e["distance_m"])
    out["fuera_por_barrio_oficial"] = dict(out["fuera_por_barrio_oficial"].most_common())
    return out


def report(m: dict) -> str:
    con = m["total"] - m["sin_coordenadas"]
    pct = (lambda n: f"{100 * n / con:.1f} %") if con else (lambda n: "-")
    lines = [f"Avisos cargados como {m['barrio']}: {m['total']} ({m['sin_coordenadas']} sin coordenadas, {con} con)",
             f"  dentro del polígono oficial: {m['dentro']} ({pct(m['dentro'])})",
             f"  fuera:                       {m['fuera']} ({pct(m['fuera'])})", "  fuera, por distancia al borde:"]
    lines += [f"    {k:<11} {v}" for k, v in m["fuera_por_distancia"].items()]
    lines.append("  fuera, en qué barrio oficial caen:")
    lines += [f"    {k:<18} {v}" for k, v in m["fuera_por_barrio_oficial"].items()]
    if m["fuera_ejemplos"]:
        lines.append("  los más lejanos:")
        lines += [f"    {e['id']}  {e['distance_m']:>7.0f} m  {e['barrio'] or '-':<14} {str(e['addr'] or '')[:40]}"
                  for e in m["fuera_ejemplos"][:5]]
    lines.append("Nota: mide sólo avisos etiquetados con el barrio; no cuenta los de adentro etiquetados como otro.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("corpus", nargs="?", default=str(ROOT / "tests/fixtures/corpus_belgrano_2amb.jsonl"))
    ap.add_argument("--barrio", default="belgrano")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    lines = pathlib.Path(a.corpus).read_text(encoding="utf-8").splitlines()
    m = measure([json.loads(x) for x in lines if x.strip()], a.barrio)
    print(json.dumps(m, ensure_ascii=False, indent=2) if a.json else report(m))
    return 0


if __name__ == "__main__":
    sys.exit(main())
