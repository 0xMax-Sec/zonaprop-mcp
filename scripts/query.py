#!/usr/bin/env python3
"""Filtra un listings.json del kit sin red.

Ejemplos:
  python3 scripts/query.py data/2026-11-25_deptos-2amb-balcon/listings.json --zona Núñez --max-total 1100000 --sort total
  python3 scripts/query.py data/.../listings.json --calle libertador --min-m2 45 --format csv > libertador.csv
"""
import argparse
import csv
import json
import sys
import unicodedata

SORT_KEYS = {"precio": "precioARS", "total": "totalARS", "m2": "m2Cubiertos", "precio_m2": "precioPorM2"}


def norm(text):
    return unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()


def csv_safe(value):
    """Texto de anunciantes: una celda que empieza con = + - @ (o TAB/CR) no debe ejecutarse como fórmula."""
    return "'" + value if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


def money(n):
    return "" if n is None else f"${n:,}".replace(",", ".")


def matches(r, a, zonas):
    return ((not zonas or norm(r["zona"]) in zonas)
            and (not a.sub or norm(a.sub) == norm(r.get("subBarrio")))
            and (a.max_precio is None or r["precioARS"] <= a.max_precio)
            and (a.max_total is None or (r["totalARS"] is not None and r["totalARS"] <= a.max_total))
            and (a.min_m2 is None or (r["m2Cubiertos"] or 0) >= a.min_m2)
            and (not a.calle or norm(a.calle) in norm(r["direccion"]))
            and (a.con_duplicados or not r.get("posibleDuplicadoDe")))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("--zona", action="append", help="repetible: Belgrano, Núñez, 'Vicente López', 'Las Cañitas'")
    ap.add_argument("--sub", help="sub-barrio: Olivos, 'Belgrano R', ...")
    ap.add_argument("--max-precio", type=int)
    ap.add_argument("--max-total", type=int, help="precio + expensas")
    ap.add_argument("--min-m2", type=int)
    ap.add_argument("--calle")
    ap.add_argument("--con-duplicados", action="store_true", help="incluir posibles duplicados (por defecto se ocultan)")
    ap.add_argument("--sort", choices=list(SORT_KEYS), default="precio")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--format", choices=["table", "json", "csv"], default="table")
    a = ap.parse_args()

    with open(a.file, encoding="utf-8") as f:
        rows = json.load(f)
    zonas = {norm(z) for z in a.zona} if a.zona else None
    key = SORT_KEYS[a.sort]
    sign = -1 if a.sort == "m2" else 1  # m² de mayor a menor; el resto de menor a mayor
    out = sorted((r for r in rows if matches(r, a, zonas)), key=lambda r: (r[key] is None, sign * (r[key] or 0)))
    out = out[: a.limit] if a.limit else out

    if a.format == "json":
        json.dump(out, sys.stdout, ensure_ascii=False, indent=2)
        print()
    elif a.format == "csv":
        fields = list(out[0]) if out else ["id"]
        w = csv.DictWriter(sys.stdout, fieldnames=fields)
        w.writeheader()
        w.writerows({k: csv_safe("; ".join(v) if isinstance(v, list) else v) for k, v in r.items()} for r in out)
    else:
        print(f"{len(out)} avisos", file=sys.stderr)
        for r in out:
            print(f"{r['zona'][:13]:<13} {(r['subBarrio'] or '')[:14]:<14} {money(r['precioARS']):>11} "
                  f"{money(r['totalARS']):>11} {r['m2Cubiertos'] or ''!s:>3}m²  {r['direccion'][:38]:<38} {r['url']}")


if __name__ == "__main__":
    main()
