"""Convierte un posting crudo de /rplis-api/postings al schema unificado.

Base: el schema del actor juanoox/zonaprop-ar (precio normalizado con onRequest,
dedupe por ID), corregido: ID real de Zonaprop como clave, coordenadas, expensas,
superficie cubierta, antigüedad, fecha de modificación, publisherId, duplicados y
jerarquía completa de ubicación.
"""
from __future__ import annotations

import html
import re
import unicodedata
from datetime import datetime, UTC
from typing import Any

from .attributes import normalize_text
from .geo import in_argentina

BASE_URL = "https://www.zonaprop.com.ar"

CURRENCY = {"USD": "USD", "U$S": "USD", "US$": "USD", "$": "ARS", "ARS": "ARS"}
# currencyId del endpoint: "1" pesos, "2" dólares
CURRENCY_BY_ID = {"1": "ARS", "2": "USD"}

OPERATION_BY_ID = {"1": "sale", "2": "rent", "4": "temporary_rent"}
OPERATION_BY_NAME = {"venta": "sale", "alquiler": "rent", "alquiler temporal": "temporary_rent"}

PROPERTY_TYPE = {
    "1": "house", "2": "apartment", "2001": "ph", "26": "land", "5": "retail",
    "4": "office", "14": "farm", "11": "vacation_home", "32": "garage",
    "8": "warehouse", "99": "business", "38": "hotel", "45": "storage",
    "10": "medical_office", "7": "building",
}

# mainFeatures: ids estables observados en el endpoint
FEATURE_IDS = {
    "CFT1": "rooms",
    "CFT2": "bedrooms",
    "CFT3": "bathrooms",
    "CFT4": "toilets",
    "CFT5": "ageYears",
    "CFT7": "parkingSpaces",
    "CFT100": "totalAreaM2",
    "CFT101": "coveredAreaM2",
}
FEATURE_LABELS = {  # respaldo por si cambian los ids
    "ambientes": "rooms", "dormitorios": "bedrooms", "baños": "bathrooms",
    "toilettes": "toilets", "antigüedad": "ageYears", "cocheras": "parkingSpaces",
    "superficie total": "totalAreaM2", "superficie cubierta": "coveredAreaM2",
}


TAG_RE = re.compile(r"<[^>]{0,200}>")


def clean_text(value: Any, max_len: int = 200) -> str | None:
    """Texto escrito por el anunciante: es dato NO confiable. Se le quitan caracteres de
    control (secuencias de terminal, saltos) y se acota el largo antes de guardarlo o
    devolverlo a un agente."""
    if value is None:
        return None
    text = html.unescape(str(value))
    text = TAG_RE.sub(" ", text)  # la descripción viene con <br>, <b>, etc.
    text = "".join(" " if unicodedata.category(ch)[0] == "C" else ch for ch in text)
    text = " ".join(text.split())
    return text[:max_len] or None


def csv_safe(value: Any) -> Any:
    """Evita inyección de fórmulas al abrir un CSV en Excel/Sheets: una celda de texto que
    empieza con = + - @ se antepone con comilla simple."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def _num(v: Any) -> float | int | None:
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return v
    s = str(v).strip()
    if s.lower() in {"a estrenar", "en construcción", "en construccion"}:
        return 0
    s = re.sub(r"[^\d,.\-]", "", s)
    if not s:
        return None
    # formato AR: 1.234,5
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    elif s.count(".") >= 1 and len(s.split(".")[-1]) == 3:
        s = s.replace(".", "")
    try:
        f = float(s)
    except ValueError:
        return None
    return int(f) if f.is_integer() else f


def _currency(cur: Any, cur_id: Any = None) -> str | None:
    if cur_id is not None and str(cur_id) in CURRENCY_BY_ID:
        return CURRENCY_BY_ID[str(cur_id)]
    if cur is None:
        return None
    return CURRENCY.get(str(cur).strip(), str(cur).strip() or None)


ON_REQUEST = {"amount": None, "currency": None, "raw": None, "onRequest": True}


def _price(p: dict[str, Any], operation_id: str | None = None) -> tuple[str | None, dict[str, Any]]:
    """Un aviso puede traer varias operaciones (venta y alquiler). Se toma la que se buscó
    (operation_id); si no se indicó o no está, la primera."""
    ops = p.get("priceOperationTypes") or []
    if not ops:
        return None, dict(ON_REQUEST)
    op = next((o for o in ops if operation_id
               and str((o.get("operationType") or {}).get("operationTypeId")) == str(operation_id)), ops[0])
    op_type = op.get("operationType") or {}
    op_name = (op_type.get("name") or "").strip().lower()
    operation = OPERATION_BY_ID.get(str(op_type.get("operationTypeId"))) or OPERATION_BY_NAME.get(op_name, op_name or None)
    prices = op.get("prices") or []
    if not prices or prices[0].get("amount") in (None, 0, "0"):
        return operation, dict(ON_REQUEST)
    pr = prices[0]
    return operation, {
        "amount": _num(pr.get("amount")),
        "currency": _currency(pr.get("currency"), pr.get("currencyId")),
        "raw": f"{pr.get('currency', '')} {pr.get('formattedAmount', '')}".strip(),
        "onRequest": False,
    }


def _features(p: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for fid, f in (p.get("mainFeatures") or {}).items():
        if not isinstance(f, dict):  # el sitio a veces manda null: ese dato falta, el aviso sigue
            continue
        key = FEATURE_IDS.get(fid) or FEATURE_LABELS.get(str(f.get("label", "")).strip().lower())
        if key and key not in out:
            out[key] = _num(f.get("value"))
    return out


def _location(p: dict[str, Any]) -> dict[str, Any]:
    pl = p.get("postingLocation") or {}
    chain = []
    node = pl.get("location")
    while node:
        chain.append({"level": node.get("label"), "name": node.get("name"), "id": node.get("locationId")})
        node = node.get("parent")
    by_level = {c["level"]: c["name"] for c in chain if c.get("level")}
    geo = ((pl.get("postingGeolocation") or {}).get("geolocation")) or {}
    addr = pl.get("address") or {}
    located = in_argentina(geo.get("latitude"), geo.get("longitude"))
    return {
        "address": clean_text(addr.get("name")),
        "addressVisibility": addr.get("visibility"),
        "neighborhood": by_level.get("BARRIO") or by_level.get("ZONA") or by_level.get("SUBZONA"),
        # sub-barrio (p. ej. Las Cañitas dentro de Palermo, Olivos dentro de Vicente López)
        "subNeighborhood": (by_level.get("ZONA") if by_level.get("BARRIO") else None) or by_level.get("SUBZONA"),
        "city": by_level.get("CIUDAD"),
        "province": by_level.get("PROVINCIA"),
        "country": "AR",
        # Coordenadas fuera de Argentina = error de carga: el aviso queda sin ubicar (flag `ubicacion_invalida`).
        "latitude": float(geo["latitude"]) if located else None,
        "longitude": float(geo["longitude"]) if located else None,
        "hierarchy": chain,
    }


def _images(p: dict[str, Any]) -> list[str]:
    pics = ((p.get("visiblePictures") or {}).get("pictures")) or []
    urls: list[str] = []
    for pic in pics:
        if isinstance(pic, str):
            urls.append(pic)
            continue
        # se prefiere la resolución más grande disponible
        cands = [v for k, v in sorted(pic.items(), reverse=True) if isinstance(v, str) and v.startswith("http")]
        if cands:
            urls.append(cands[0])
    return urls


def _is_duplicate(p: dict[str, Any]) -> bool:
    # avisoDuplicado viene como string: "aviso_sinduplicado_<id>" cuando NO es duplicado
    if p.get("duplicated"):
        return True
    ad = p.get("avisoDuplicado")
    return bool(ad) and "sinduplicado" not in str(ad)


def _listing_url(p: dict[str, Any], pid: str) -> str:
    """Sólo se aceptan URLs del propio sitio; cualquier otra cosa (otro host, javascript:)
    se reemplaza por el link corto armado con el id."""
    url = str(p.get("url") or "").split("?")[0]
    if url.startswith("/") and not url.startswith("//"):
        return BASE_URL + url
    if url.startswith(BASE_URL + "/"):
        return url
    return f"{BASE_URL}/propiedades/-{pid}.html"


def normalize(p: dict[str, Any], scraped_at: str | None = None, operation_id: str | None = None) -> dict[str, Any]:
    pid = str(p.get("postingId"))
    operation, price = _price(p, operation_id)
    exp = p.get("expenses") or {}
    exp_amount = _num(exp.get("amount"))
    rt = p.get("realEstateType") or {}
    publisher = p.get("publisher") or {}
    feats = _features(p)
    item = {
        "id": pid,  # postingId de Zonaprop: estable, clave primaria
        "url": _listing_url(p, pid),
        "source": "zonaprop",
        "country": "AR",
        "scrapedAt": scraped_at or datetime.now(UTC).isoformat(timespec="seconds"),
        "title": clean_text(p.get("title") or p.get("generatedTitle")),
        # Texto completo del aviso (viene en el listado): insumo del detector de atributos.
        "description": clean_text(p.get("descriptionNormalized") or p.get("description"), 4000),
        "operation": operation,
        "propertyType": PROPERTY_TYPE.get(str(rt.get("realEstateTypeId")), (rt.get("name") or "").lower() or None),
        "postingType": p.get("postingType"),  # PROPERTY | DEVELOPMENT
        "price": price,
        "expenses": {"amount": exp_amount, "currency": _currency(exp.get("currency"), exp.get("currencyId"))}
        if exp_amount else None,
        "totalAreaM2": feats.get("totalAreaM2"),
        "coveredAreaM2": feats.get("coveredAreaM2"),
        "rooms": feats.get("rooms"),
        "bedrooms": feats.get("bedrooms"),
        "bathrooms": feats.get("bathrooms"),
        "parkingSpaces": feats.get("parkingSpaces"),
        "ageYears": feats.get("ageYears"),
        "location": _location(p),
        "images": _images(p),
        "contact": {
            "agencyName": clean_text(publisher.get("name"), 120),
            "publisherId": str(publisher["publisherId"]) if publisher.get("publisherId") else None,
            "whatsapp": clean_text(p.get("whatsApp"), 30),
        },
        "modifiedAt": p.get("modified_date"),
        "isDuplicate": _is_duplicate(p),
        "status": p.get("status"),
    }
    raw_geo = (((p.get("postingLocation") or {}).get("postingGeolocation") or {}).get("geolocation")) or {}
    item["flags"] = quality_flags(item, had_coords=raw_geo.get("latitude") is not None)
    return item


# Expensas por debajo de esto en un alquiler son un error de carga ("$1", "$164"), no un dato. Tampoco lo son
# las que superan al alquiler mismo (caso real: $ 20.720.000 de expensas para un alquiler de $ 850.000).
DUBIOUS_EXPENSES_ARS = 5_000
BUDGET_FLAGS = frozenset({"precio_a_consultar", "expensas_dudosas", "sin_expensas"})  # el total no es confiable


HOMES = frozenset({"apartment", "house", "ph"})


def _dubious_expenses(item: dict[str, Any]) -> bool:
    exp, pr = item["expenses"], item["price"]
    if exp["currency"] not in (None, "ARS"):
        return False
    # En una oficina grande las expensas pueden superar al alquiler; en una vivienda es un error de carga.
    over_rent = (item["propertyType"] in HOMES and pr["currency"] == "ARS" and not pr["onRequest"]
                 and exp["amount"] > (pr["amount"] or 0))
    return exp["amount"] < DUBIOUS_EXPENSES_ARS or over_rent


# "Exclusivo para uso profesional": publicado como vivienda, pero no se puede vivir ahí. Pide "uso"/"destino" porque
# "sólo profesionales" habla del inquilino, y deja pasar "uso profesional o vivienda".
PROFESSIONAL_ONLY_RE = re.compile(
    r"\b(?:exclusiv(?:o|a|amente)|solo|solamente|unicamente)\s+(?:para\s+|de\s+|a\s+)?(?:uso|destino)\s+(?:profesional|comercial)\b"
    r"(?!\s*(?:o|y|/)\s*(?:de\s+|para\s+)?(?:vivienda|habitacional|residencial|familiar))"
    r"|\b(?:uso|destino)\s+(?:exclusiv(?:o|amente)|solamente|unicamente)\s+(?:profesional|comercial)\b"
    r"|\bno\s+(?:es\s+)?apt[oa]\s+(?:para\s+|a\s+)?(?:uso\s+)?(?:vivienda|habitacional)\b")


def _professional_only(item: dict[str, Any]) -> bool:
    text = f"{item.get('title') or ''}\n{item.get('description') or ''}"
    return item["propertyType"] in HOMES and bool(PROFESSIONAL_ONLY_RE.search(normalize_text(text)))


def quality_flags(item: dict[str, Any], *, had_coords: bool = False) -> list[str]:
    """Lo que hay que verificar a mano. El aviso se conserva: marcar, no descartar (como `geo.inside = None`)."""
    flags = []
    if item["price"]["onRequest"]:
        flags.append("precio_a_consultar")
    if item["operation"] in ("rent", "temporary_rent"):
        if item["expenses"] is None:
            # Sólo en deptos en alquiler: casas y PH muchas veces no tienen, y en temporarios suelen estar incluidas.
            if item["operation"] == "rent" and item["propertyType"] == "apartment":
                flags.append("sin_expensas")
        elif _dubious_expenses(item):
            flags.append("expensas_dudosas")
    if had_coords and item["location"]["latitude"] is None:
        flags.append("ubicacion_invalida")
    if item.get("isDuplicate"):
        flags.append("posible_duplicado")
    if _professional_only(item):
        flags.append("solo_profesional")
    return flags


# Debajo de esto el precio es casi seguro un error de carga ("Reservado" a $1, USD cargado como ARS)
SUSPICIOUS_RENT = {"ARS": 100_000, "USD": 100}
SUSPICIOUS_SALE = {"ARS": 5_000_000, "USD": 5_000}
# Una cochera vale mucho menos que una vivienda: pisos propios para no descartarlas todas.
SUSPICIOUS_GARAGE_RENT = {"ARS": 10_000, "USD": 10}
SUSPICIOUS_GARAGE_SALE = {"ARS": 1_000_000, "USD": 1_000}
# Por encima de esto un "alquiler" es una venta mal categorizada (caso real: US$ 245.000 entre alquileres).
SUSPICIOUS_RENT_MAX = {"USD": 20_000}


def is_suspicious_price(item: dict[str, Any]) -> bool:
    pr = item["price"]
    if pr["onRequest"] or pr["amount"] is None:
        return False
    sale = item["operation"] == "sale"
    if item.get("propertyType") == "garage":
        floor = (SUSPICIOUS_GARAGE_SALE if sale else SUSPICIOUS_GARAGE_RENT).get(pr["currency"])
    else:
        floor = (SUSPICIOUS_SALE if sale else SUSPICIOUS_RENT).get(pr["currency"])
    top = None if sale else SUSPICIOUS_RENT_MAX.get(pr["currency"])
    return (floor is not None and pr["amount"] < floor) or (top is not None and pr["amount"] > top)


def is_complete(item: dict[str, Any]) -> bool:
    """Igual que el actor de referencia: sin título no se guarda.
    A diferencia de él, los 'a consultar' se guardan (con onRequest=True)."""
    return bool(item.get("id") and item["id"] != "None" and item.get("title"))


def _short_conditions(cond: Any) -> dict[str, Any]:
    """Condiciones del alquiler que el texto dice (zonaprop.conditions), sin la evidencia."""
    if not isinstance(cond, dict):
        return {}
    return {k: v for k, v in cond.items() if k != "evidence" and v not in (None, [], "")}


def compact(item: dict[str, Any]) -> dict[str, Any]:
    """Versión corta para respuestas del MCP (ahorra tokens)."""
    pr = item["price"]
    loc = item["location"]
    exp = item.get("expenses") or {}
    return {
        "id": item["id"],
        "title": item["title"],
        "op": item["operation"],
        "type": item["propertyType"],
        "price": None if pr["onRequest"] else f'{pr["currency"]} {pr["amount"]:,}'.replace(",", "."),
        "expenses": f'{exp["currency"]} {exp["amount"]:,}'.replace(",", ".") if exp else None,
        "m2": item["coveredAreaM2"] or item["totalAreaM2"],
        "rooms": item["rooms"],
        "barrio": loc["neighborhood"],
        "subBarrio": loc.get("subNeighborhood"),
        "city": loc["city"],
        "lat": loc["latitude"],
        "lon": loc["longitude"],
        "agency": item["contact"]["agencyName"],
        "url": item["url"],
        **({"flags": item["flags"]} if item.get("flags") else {}),
        **({"dupOf": item["posibleDuplicadoDe"]} if item.get("posibleDuplicadoDe") else {}),
        **({"nearM": item["nearM"]} if item.get("nearM") is not None else {}),  # metros en línea recta a "tu punto"
        **({"cond": cond} if (cond := _short_conditions(item.get("conditions"))) else {}),
        **({"attrs": {k: v["value"] for k, v in item["attributes"].items() if v["value"] != "?"}}
           if item.get("attributes") else {}),
        **({"distanceM": item["geo"]["distance_m"], "realBarrio": item["geo"]["barrio"],
            "inArea": item["geo"]["inside"]} if item.get("geo") else {}),
    }
