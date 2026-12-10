"""Items realistas para los tests de salidas (tracker y dashboard).

Parte del corpus real `fixtures/corpus_belgrano_2amb.jsonl` (264 avisos de Belgrano, 26/11/2026) y lo lleva a la
forma de `normalize.normalize()`, más `attributes` y `geo` SIMULADOS: los arman attributes.py y geo.py, que se
desarrollan en paralelo. Acá sólo importa que tengan la forma del contrato (docs/V04_DISENO.md).
"""
from __future__ import annotations

import json
import pathlib
import re
import unicodedata

CORPUS = pathlib.Path(__file__).parent / "fixtures" / "corpus_belgrano_2amb.jsonl"
BASE_URL = "https://www.zonaprop.com.ar"

# palabras clave de juguete (no es el detector real)
KEYWORDS = {
    "balcon": r"balcon", "terraza": r"terraza", "mascotas": r"mascota", "aire": r"aire acondicionado|split|frio.calor",
    "cochera": r"cochera", "dueno_directo": r"dueno directo", "apto_profesional": r"apto profesional",
    "amoblado": r"amoblado|amueblado", "luminoso": r"luminos", "pileta": r"pileta|piscina",
    "seguridad": r"seguridad|encargado|vigilancia", "lavadero": r"lavadero", "apto_credito": r"apto credito",
    "seguro_caucion": r"caucion",
}
SITE_KEYS = {"balcon": "balcon", "mascotas": "mascotas", "aire": "aire", "dueno": "dueno_directo", "cochera": "cochera"}


def _plain(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if unicodedata.category(c) != "Mn")


def fake_attributes(text: str, site: dict[str, bool]) -> dict[str, dict]:
    plain = _plain(text)
    site_attr = {SITE_KEYS[k]: v for k, v in (site or {}).items() if k in SITE_KEYS}
    out = {}
    for key, pattern in KEYWORDS.items():
        m = re.search(rf"(no|sin)\s+(se\s+)?(aceptan?\s+|es\s+apto\s+)?({pattern})", plain)
        hit = m or re.search(pattern, plain)
        by_site = site_attr.get(key)
        if m:
            value, source = "no", "conflicto" if by_site else "texto"
        elif hit:
            value, source = "si", "ambos" if by_site else "texto"
        elif by_site:
            value, source = "si", "sitio"
        else:
            value, source = "?", None
        evidence = None
        if hit:
            start = max(hit.start() - 40, 0)
            evidence = text[start:hit.end() + 40]
        out[key] = {"value": value, "source": source, "evidence": evidence}
    return out


def fake_geo(row: dict) -> dict:
    if row.get("lat") is None:
        return {"inside": None, "distance_m": None, "barrio": None}
    n = int(row["id"])
    if n % 7 == 0:
        return {"inside": False, "distance_m": float(20 + n % 400), "barrio": "Colegiales" if n % 2 else "Núñez"}
    return {"inside": True, "distance_m": 0.0, "barrio": "Belgrano"}


def to_item(row: dict, with_extras: bool = True) -> dict:
    by_level = {lvl: name for lvl, name, _ in row["chain"]}
    cur = "USD" if row["cur"] == "USD" else "ARS"
    item = {
        "id": row["id"],
        "url": BASE_URL + row["url"],
        "source": "zonaprop",
        "country": "AR",
        "scrapedAt": "2026-11-26T12:00:00+00:00",
        "title": row["title"],
        "description": row["desc"],
        "operation": "rent",
        "propertyType": "apartment",
        "postingType": "PROPERTY",
        "price": {"amount": row["price"], "currency": cur, "raw": f"{cur} {row['price']}", "onRequest": False},
        "expenses": {"amount": row["exp"], "currency": "ARS"} if row["exp"] else None,
        "totalAreaM2": None,
        "coveredAreaM2": int(row["covered"]) if row["covered"] else None,
        "rooms": int(row["rooms"]) if row["rooms"] else None,
        "location": {
            "address": row["addr"],
            "addressVisibility": "EXACT",
            "neighborhood": by_level.get("BARRIO"),
            "subNeighborhood": by_level.get("ZONA"),
            "city": by_level.get("CIUDAD"),
            "province": None,
            "country": "AR",
            "latitude": row["lat"],
            "longitude": row["lon"],
            "hierarchy": [{"level": lvl, "name": name, "id": lid} for lvl, name, lid in row["chain"]],
        },
        "images": [],
        "contact": {"agencyName": row["publisher"], "publisherId": None,
                    "whatsapp": "5491100000000" if int(row["id"]) % 5 == 0 else None},
        "modifiedAt": "2026-11-25T11:48:25-0300",
        "isDuplicate": False,
        "status": "ONLINE",
    }
    if with_extras:
        item["attributes"] = fake_attributes(f"{row['title']}. {row['desc']}", row.get("site") or {})
        item["geo"] = fake_geo(row)
    return item


def corpus_items(with_extras: bool = True) -> list[dict]:
    rows = [json.loads(line) for line in CORPUS.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [to_item(r, with_extras) for r in rows]
