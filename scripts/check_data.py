#!/usr/bin/env python3
"""Gate de datos: los JSON del kit validan contra sus schemas y api/catalogs.json refleja el código."""
import json
import re
import pathlib
import sys
import unicodedata

from jsonschema import Draft202012Validator

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from zonaprop.urlparse import PROPERTY_SLUGS, ROOM_TYPES, STATIC_LOCATIONS  # noqa: E402


def load(rel):
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def schema_errors(schema_rel, docs):
    validator = Draft202012Validator(load(schema_rel))
    return [f"{schema_rel}: {e.message[:120]}" for d in docs for e in validator.iter_errors(d)]


HANDLE = re.compile(r"(?<![\w.])@[\w.]{3,30}")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PHONE = re.compile(r"(?<!\d)(?:\+?54[\s-]?)?(?:9[\s-]?)?(?:11|15)[\s.-]?\d{4}[\s.-]?\d{4}(?!\d)")
LICENSE = re.compile(r"(?i)\b(?:c\.?\s?u\.?\s?c\.?\s?i\.?\s?c\.?\s?b\.?\s?a\.?|cmcpsi|cpi|matr[ií]culas?|mat\.?)"
                     r"\s*[:.]?\s*(?:n[°ºo.]*\s*)?[:.]?\s*(\d[\d.]{1,7})")
STREET_NUMBER = re.compile(r"\b\d{3,5}\b")
# En un título, un número de 3 a 5 cifras que no es una medida ni un precio es una altura de calle.
TITLE_NUMBER = re.compile(r"(?<![\d.$])\b(\d{3,5})\b(?!\s*(?:m2|m²|mts|metros|usd|u\$s|pesos|amb))")


# Tomo, libro y folio equivalen a una matrícula; también abreviados ("Tº 1 - Fº 26", que sin tildes queda "to1 - fo26")
REGISTRY = re.compile(r"\b(?:tomo|libro|folio)\s*:?\s*(?:n[°ºo.]*\s*)?\d*[1-9]"
                      r"|\bt[o°.]\s*\d*[1-9]\d*\s*[-,/]?\s*f[o°.]\s*\d|\bt[o°.]\s*\d+\s*[-,/]?\s*f[o°.]\s*\d*[1-9]")
OFFICE = re.compile(r"\b(?:oficina|of\.)\s+\d{2,4}\b(?!\s*m)")
AVENUE = re.compile(r"(?<![a-z])(?:av\.?|avda\.?|avenida|calle|pte\.?|pres\.?|presidente)\s+(?:[a-z.]+\s+){1,4}?(?:al\s+)?"
                    r"(\d{3,5})(?!\d)")
# "Calle 1234, Oficina", "Calle 1234 caba", "Calle 1234 piso 8": lo que sigue al número delata una dirección
SUFFIXED = re.compile(r"(?<![a-z0-9])[a-z]{2,}\s+(\d{3,5})\s*[,.]?\s*(?:caba\b|capital\b|oficina\b|of\.|piso\b|\d{1,2}\s*[°º])")
_PREFIX = re.compile(r"^(?:(?:av|avda|avenida|calle|dr|gral|general|tte|pres|presidente|ing|cnel)\.?\s+)+")
UNIT = re.compile(r"\d\s*[°º]|\b(?:piso|depto|dpto|unidad|uf)\b|(?=\w*\d)(?=\w*[a-z])\w{6,}")


def _fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))


def street_names(addresses) -> re.Pattern:
    """Las calles de las direcciones del kit, sin tildes ni "Av."/"Dr.": así "Húsares 2200" también cubre "Husares al"."""
    cores = {_PREFIX.sub("", _fold(_street(a) or "")) for a in addresses}
    cores = sorted((c for c in cores if len(c) >= 4), key=len, reverse=True)
    if not cores:  # sin calles conocidas, una alternancia vacía tomaría cualquier número de 3 a 5 cifras por altura
        return re.compile(r"(?!)")
    return re.compile(r"(?<![a-z])(?:" + "|".join(map(re.escape, cores)) + r")\s*,?\s*(?:al\s+|n[°ºo.]*\s*)?(\d{3,5})(?!\d)")


def _exact_number(address: str | None) -> bool:
    return any(int(n) % 100 for n in STREET_NUMBER.findall(address or ""))


def _street(address: str | None) -> str | None:
    m = re.match(r"\s*(.*?)\s*(?:al\s+)?\d{3,5}\b", address or "")
    name = (m.group(1) if m else (address or "")).strip(" ,.-")
    return name if len(name) >= 4 else None  # un nombre de calle, no una sigla


def personal_text_errors(text: str, street: str | None = None, streets: re.Pattern | None = None) -> list[str]:
    """Qué dato personal o ubicación exacta queda en un texto libre (título, descripción, frase de evidencia)."""
    found = []
    if HANDLE.search(text) or EMAIL.search(text) or PHONE.search(text):
        found.append("usuario, email o teléfono")
    if any(n.strip("0.") for n in LICENSE.findall(text)):
        found.append("matrícula con número")
    if street:
        numbers = re.findall(re.escape(street) + r"\s*(?:al\s+|n[°ºo.]*\s*)?(\d{3,5})\b", text, flags=re.I)
        if any(int(n) % 100 for n in numbers):
            found.append("altura exacta de su calle")
    folded = _fold(text)
    # cualquier calle conocida o "Av./Calle X 1234": también el domicilio de la oficina del anunciante lo identifica
    numbers = AVENUE.findall(folded) + SUFFIXED.findall(folded) + (streets.findall(folded) if streets else [])
    if any(int(n) % 100 for n in numbers):
        found.append("altura exacta de una calle")
    if REGISTRY.search(folded) or OFFICE.search(folded):
        found.append("tomo, folio u oficina con número")
    return found


def personal_data_errors() -> list[str]:
    """El repo es público: los fixtures no llevan nombres de anunciantes, matrículas, usuarios ni alturas exactas."""
    errors = []
    fixtures = ROOT / "tests" / "fixtures"
    corpus = [json.loads(line) for line in (fixtures / "corpus_belgrano_2amb.jsonl").read_text("utf-8").splitlines()]
    streets = {row["id"]: _street(row.get("addr")) for row in corpus}
    dataset = load("data/2026-11-25_deptos-2amb-balcon/listings.json")
    known = street_names([row.get("addr") for row in corpus] + [row.get("direccion") for row in dataset])
    texts = {row["id"]: " ".join(_fold(f'{row["title"]}\n{row["desc"]}').split()) for row in corpus}
    for row in corpus:
        rid = row["id"]
        if not re.fullmatch(r"Anunciante \d+", row["publisher"] or ""):
            errors.append(f"corpus {rid}: anunciante sin anonimizar")
        problems = personal_text_errors(f'{row["title"]}\n{row["desc"]}', streets[rid], known)
        if any(int(n) % 100 for n in TITLE_NUMBER.findall(row["title"])):
            problems.append("altura exacta en el título")
        height = STREET_NUMBER.search(row.get("addr") or "")
        if (height and row["addr"][height.end():].strip(" .,")) or UNIT.search(_fold(row.get("addr") or "")):
            problems.append("piso, unidad o entrecalles en la dirección")
        exact_point = any(isinstance(row.get(k), float) and round(row[k], 3) != row[k] for k in ("lat", "lon"))
        if _exact_number(row.get("addr")) or exact_point:
            problems.append("altura o coordenadas exactas")
        errors += [f"corpus {rid}: {p}" for p in problems]
    for name in ("gold_attributes.jsonl", "gold_conditions.jsonl"):  # sus frases de evidencia son citas del corpus
        for line in (fixtures / name).read_text("utf-8").splitlines():
            gold = json.loads(line)
            quotes = [q for q in (gold.get("evidence") or {}).values() if isinstance(q, str)]
            problems = sorted({p for q in quotes for p in personal_text_errors(q, streets.get(gold["id"]), known)})
            if "notes" in gold:
                problems.append("notas libres del etiquetador (no se pueden controlar: van fuera del repo)")
            if any(" ".join(_fold(q).split()) not in texts[gold["id"]] for q in quotes):
                problems.append("evidencia que no es cita del corpus anonimizado")
            errors += [f"{name} {gold['id']}: {p}" for p in problems]
    for rel in ("api/response.example.json", "api/normalized.example.json"):
        doc = load(rel)
        post = doc["listPostings"][0] if "listPostings" in doc else doc
        name = (post.get("publisher") or post.get("contact") or {}).get("name") or (post.get("contact") or {}).get("agencyName")
        if not re.fullmatch(r"Anunciante \d+", name or ""):
            errors.append(f"{rel}: anunciante sin anonimizar")
    for row in dataset:
        address = row.get("direccion") or ""
        height = STREET_NUMBER.search(address)
        if _exact_number(address):
            errors.append(f"data {row['id']}: altura exacta")
        if (height and address[height.end():].strip(" .,")) or UNIT.search(_fold(address)):
            errors.append(f"data {row['id']}: piso, unidad o código en la dirección")
    return errors


def main():
    errors = schema_errors("schemas/listing.schema.json", [load("api/normalized.example.json")])
    for folder in sorted((ROOT / "data").iterdir()):
        rel = folder.relative_to(ROOT)
        rows = load(rel / "listings.json")
        errors += schema_errors("schemas/snapshot-listing.schema.json", rows)
        errors += schema_errors("schemas/search.schema.json", [load(rel / "search.json")])
        if len({r["id"] for r in rows}) != len(rows):
            errors.append(f"{rel}: ids repetidos")
        if any(not r["url"].startswith("https://www.zonaprop.com.ar/") for r in rows):
            errors.append(f"{rel}: url fuera de zonaprop.com.ar")

    errors += personal_data_errors()

    cat = load("api/catalogs.json")
    in_sync = (
        {x["slug"]: x["value"] for x in cat["tipoDePropiedad"]} == PROPERTY_SLUGS
        and {x["slug"]: x["value"] for x in cat["roomType"]} == ROOM_TYPES
        and {x["slug"]: (x["field"], x["value"]) for x in cat["locations"]} == STATIC_LOCATIONS
    )
    if not in_sync:
        errors.append("api/catalogs.json no coincide con zonaprop/urlparse.py (regenerar)")

    for e in errors[:20]:
        print("  ✗", e)
    print(f"datos: {'OK' if not errors else f'{len(errors)} errores'}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
