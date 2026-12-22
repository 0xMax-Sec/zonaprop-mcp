"""Excel ejecutivo de seguimiento inmobiliario (contrato: docs/DISENO.md § tracker.py).

Tres hojas coordinadas:
  1. `Avisos`: base operativa con fórmulas en vivo (`Total con expensas`, `Precio por m²`, `Vs. Zona (%)`), estación de
     Subte CABA más cercana, link clickeable al aviso, a Google Maps / Street View y a WhatsApp, formato condicional
     ejecutivo (estados, favoritos, semáforo de oportunidad vs. zona y barras de superficie) y 5 columnas del usuario
     que sobreviven intactas al actualizar (`Estado`, `Me gustó`, `Fecha de visita`, `Puntaje`, `Notas`).
  2. `Resumen`: tablero ejecutivo sin grilla con tarjetas KPI por fórmulas, embudo de seguimiento en vivo, panorama de
     medianas por zona, ranking Top 10 Oportunidades (`$/m²` bajo mediana zonal) y 2 gráficos nativos de Excel.
  3. `Cómo usar`: guía rápida visual.

Frontera de confianza: título, dirección, anunciante y evidencia los escribe el anunciante. Pasan por `clean_text` y
`csv_safe` (jamás se guardan como fórmula; las únicas celdas con fórmula en `Avisos` son `total`, `ppm2` y `vs_zona`).
"""
from __future__ import annotations

import json
import math
import os
import re
import statistics
import zipfile
from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import date, datetime, UTC
from functools import lru_cache
from importlib import resources
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.comments import Comment
from openpyxl.formatting.rule import DataBarRule, FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from . import geo
from .attributes import ATTRIBUTES
from .fsutil import atomic_write
from .normalize import BASE_URL, clean_text, csv_safe, is_suspicious_price

ATTRIBUTE_LABELS = ATTRIBUTES
MAX_PREVIOUS_ROWS = 20_000
MAX_PREVIOUS_COLS = 200  # las del kit (~55) más las propias del usuario, con margen
MAX_CHART_ZONES = 30  # ponytail: más zonas no se leen en un gráfico; si hace falta, pasar a Top N
MAX_EMPTY_RUN = 200
MAX_SUBTE_M = 12_000.0
EXCEL_SUBTE_M = 2_500.0
ATTR_SHOW = {"si": "Sí", "no": "No", "?": "No dice"}
SOURCE_SHOW = {
    "texto": "lo dice el texto del aviso",
    "sitio": "lo marcó la inmobiliaria en el sitio",
    "ambos": "lo dicen el texto y el sitio",
    "conflicto": "el texto contradice lo que marcó el sitio (manda el texto)",
}

ESTADOS = ["Por ver", "Contactado", "Visita agendada", "Visitado", "Descartado"]
ME_GUSTO = ["Sí", "Tal vez", "No"]
NEW, GONE, BACK = "Nuevo", "Ya no publicado", "Volvió a publicarse"
SHEET, SUMMARY_SHEET, HELP_SHEET = "Avisos", "Resumen", "Cómo usar"
FORMULA_KEYS = frozenset({"total", "ppm2", "vs_zona"})
RECOMPUTED_KEYS = frozenset({"vs_zona", "zona_med", "verificar"})  # se regeneran en cada corrida: del previo no se lee nada

# (clave, encabezado, ancho). El orden es el de la hoja; la lectura de `previous` va por encabezado, no por posición.
COLUMNS: list[tuple[str, str, int]] = [
    ("id", "ID", 11),
    ("titulo", "Aviso (abrir)", 46),
    ("total", "Total con expensas", 16),
    ("precio", "Precio", 14),
    ("expensas", "Expensas ($)", 13),
    ("m2", "m²", 8),
    ("ambientes", "Ambientes", 10),
    ("vs_zona", "Vs. Zona (%)", 13),
    ("entrada", "Para entrar (estimado)", 19),  # valor calculado en Python (entry_cost): no es una cuarta fórmula
    ("novedad", "Novedad", 22),
    ("verificar", "A verificar", 26),
    # Condiciones que el aviso dice en el texto (zonaprop.conditions); ocultas si ninguno las menciona.
    ("ajuste", "Ajuste", 18), ("deposito", "Depósito", 12), ("requisitos", "Requisitos", 30),
    ("disponible", "Disponible", 14), ("piso", "Piso", 26), ("contrato", "Contrato", 11),
    ("barrio", "Barrio (según el aviso)", 17),
    ("subbarrio", "Sub-barrio", 16),
    ("subte", "Subte más cercano", 25),
    ("near", "A tu punto (m)", 13),  # línea recta al punto de referencia (--near); oculta si no hay
    ("mapa", "Mapa / Street View", 19),
    ("estado", "Estado", 16),
    ("gusto", "Guardado", 11),
    ("visita", "Visita", 14),
    ("puntaje", "Puntaje (1-5)", 12),
    ("notas", "Notas", 36),
    ("direccion", "Dirección", 28),
    ("moneda", "Moneda", 9),
    ("ppm2", "Precio por m²", 14),
    *[(f"attr:{k}", label, max(9, min(len(label) + 2, 16))) for k, label in ATTRIBUTE_LABELS.items()],
    ("anunciante", "Anunciante", 25),
    ("tipo", "Tipo de anunciante", 16),
    ("whatsapp", "WhatsApp publicado", 17),
    ("fecha", "Publicado / modificado", 15),
    ("dentro", "Dentro del área", 14),
    ("distancia", "Distancia al área (m)", 14),
    ("barrio_real", "Barrio (según el mapa)", 17),
    ("zona_med", "Mediana $/m² de la zona", 14),  # oculta: la calcula Python (zone_medians), Vs. Zona la usa
]
USER_KEYS = ("estado", "gusto", "visita", "puntaje", "notas")
FINANCE_KEYS = frozenset({"moneda", "precio", "expensas", "total", "m2", "ppm2", "vs_zona", "ambientes", "zona_med",
                          "entrada"})
CONDITION_KEYS = ("ajuste", "deposito", "requisitos", "disponible", "piso", "contrato")
GEO_KEYS = frozenset({*CONDITION_KEYS, "novedad", "verificar", "barrio", "subbarrio", "direccion", "subte", "near",
                      "mapa", "dentro", "distancia", "barrio_real"})
VERIFY_KEYS = ("dentro", "distancia", "barrio_real")  # agrupadas al final
# Encabezados de versiones anteriores (en minúscula): el merge sigue leyendo los Excel que ya tiene el usuario.
HEADER_ALIASES = {
    "me gustó": "gusto",
    "fecha de visita": "visita",
    "barrio (según aviso)": "barrio",
    "barrio real (mapa)": "barrio_real",
}
KEY_BY_HEADER = {**{header.strip().lower(): key for key, header, _ in COLUMNS}, **HEADER_ALIASES}
COL = {key: get_column_letter(i) for i, (key, _, _) in enumerate(COLUMNS, start=1)}
COLUMNS_INDEX = {key: i for i, (key, _, _) in enumerate(COLUMNS, start=1)}
HEADER_BY_KEY = {key: header for key, header, _ in COLUMNS}
MAX_USER_COLUMNS = 20  # columnas propias del usuario que se conservan al regenerar
MAX_USER_CELL = 500

MAX_ROWS_VALIDATED = 3000
URL_RE = re.compile(r"https://www\.zonaprop\.com\.ar/[A-Za-z0-9\-._~/%]{1,300}")
MAPS_URL_RE = re.compile(r"^https://www\.google\.com/maps/search/\?api=1&query=(-?\d+\.\d+),(-?\d+\.\d+)$")
MAP_LABELS = ("Ver en Google Maps", "Zona aprox. (Maps)")
ID_RE = re.compile(r"\d{1,15}")

FONT_FAMILY = "Calibri"
NAVY_FILL = "1C1917"      # Carbón editorial Zonaprop
BRAND_ORANGE = "FF5500"   # Naranja insignia Zonaprop
FINANCE_FILL = "0F4C3A"   # Verde clasificados porteños
GEO_FILL = "3F3832"       # Piedra / bronce cálido
ATTR_FILL = "292524"      # Espresso cálido
USER_FILL = "FFF1EB"      # Terracota suave (columnas del usuario)
CARD_FILL = "FAF7F2"      # Papel diario cálido
ZEBRA_FILL = "FAF7F2"
SUBHEADER_FILL = "EFEAE2"

STATE_FILLS = {
    "Contactado": "E0F2FE",
    "Visita agendada": "FFEDD5",
    "Visitado": "DCFCE7",
    "Descartado": "E7E5E4",
}

THIN_GRAY = Side(style="thin", color="EBE5DC")
CARD_SIDE = Side(style="thin", color="E2D9CC")
ACCENT_BOTTOM = Side(style="medium", color="EA580C")
NAVY_BOTTOM = Side(style="medium", color=BRAND_ORANGE)
ROW_BORDER = Border(bottom=THIN_GRAY)
CARD_BORDER = Border(left=CARD_SIDE, right=CARD_SIDE, top=CARD_SIDE, bottom=CARD_SIDE)


def _font(size: int = 10, *, bold: bool = False, italic: bool = False,
          color: str = "1C1917", underline: str | None = None) -> Font:
    return Font(name=FONT_FAMILY, size=size, bold=bold, italic=italic, color=color, underline=underline)


LINK_FONT = _font(10, color="B43B00", underline="single")
INPUT_FONT = _font(10, color="1D4ED8")              # Azul: carga manual del usuario
CROSS_LINK_FONT = _font(10, bold=True, color="15803D")  # Verde: vínculo/fórmula entre hojas (estándar xlsx/audit-xls)
BASE_FONT = _font(10, color="1C1917")              # Negro: datos y fórmulas dentro de la misma hoja
DOUBLE_BOTTOM = Side(style="double", color="1C1917")


# -- subte offline compartido con dashboard.py ----------------------------------------------------------------------
@lru_cache(maxsize=1)
def subte_network() -> tuple[list[dict[str, Any]], tuple[tuple[str, str, float, float], ...]]:
    raw = json.loads((resources.files("zonaprop") / "data" / "subte_caba.json").read_text(encoding="utf-8"))
    lines = raw["lines"]
    flat = tuple(
        (ln["line"], st["name"], float(st["lat"]), float(st["lon"]))
        for ln in lines
        for st in ln["stations"]
    )
    return lines, flat


def nearest_subte(point: tuple[float, float] | None, max_m: float = MAX_SUBTE_M) -> dict[str, Any] | None:
    if point is None:
        return None
    lat, lon = point
    best_d = math.inf
    best_line, best_name = "", ""
    for line, name, slat, slon in subte_network()[1]:
        d = geo.distance_m(lat, lon, slat, slon)
        if d < best_d:
            best_d, best_line, best_name = d, line, name
    if best_d > max_m:
        return None
    return {"s": best_name, "l": best_line, "d": round(best_d)}


# -- lectura de un aviso (compartido con dashboard.py) -------------------------------------------------------------
def listing_url(item: dict[str, Any]) -> str | None:
    """Link al aviso sólo si apunta a zonaprop.com.ar; si no, el link corto armado con el id (o nada)."""
    url = str(item.get("url") or "")
    if URL_RE.fullmatch(url):
        return url
    pid = str(item.get("id") or "")
    return f"{BASE_URL}/propiedades/-{pid}.html" if ID_RE.fullmatch(pid) else None


KIND_TEXT = {"sale": "ventas", "rent": "alquileres", "temporary_rent": "alquileres temporarios"}


def kind_of(items: Iterable[dict[str, Any]]) -> str:
    """Cómo nombrar la búsqueda según la operación mayoritaria. Sin operación: por moneda (USD = venta)."""
    rows = list(items)
    ops = {op: sum(1 for i in rows if i.get("operation") == op) for op in ("rent", "sale", "temporary_rent")}
    if not any(ops.values()):
        usd = sum(1 for i in rows if (i.get("price") or {}).get("currency") == "USD")
        return "ventas" if usd * 2 > len(rows) else "alquileres"
    return KIND_TEXT[max(ops, key=ops.get)]  # type: ignore[arg-type]


def zone_of(item: dict[str, Any]) -> str:
    """Zona para agrupar: el sub-barrio si el aviso lo trae, si no el barrio."""
    loc = item.get("location") or {}
    return clean_text(loc.get("subNeighborhood") or loc.get("neighborhood"), 60) or "Sin zona"


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if value == value and abs(value) < 1e12 else None


def money(item: dict[str, Any]) -> dict[str, Any]:
    """Moneda, precio, expensas y total. El total sólo se calcula si precio y expensas están en la misma moneda."""
    pr = item.get("price") or {}
    exp = item.get("expenses") or {}
    cur = pr.get("currency") if pr.get("currency") in ("ARS", "USD") else None
    price = None if pr.get("onRequest") else _number(pr.get("amount"))
    price = price if price and price > 0 else None
    expenses = _number(exp.get("amount"))
    exp_cur = exp.get("currency") or "ARS"
    can_sum = price is not None and (exp_cur == cur if expenses is not None else cur == "ARS")
    total = price + (expenses or 0) if can_sum else None  # type: ignore[operator]
    return {"currency": cur, "price": price, "expenses": expenses, "expenses_currency": exp_cur, "total": total}


def suspicious_price(item: dict[str, Any]) -> bool:
    """Precio casi seguro mal cargado ("Reservado" a $1): mismo criterio que la búsqueda."""
    m = money(item)
    if m["price"] is None or m["currency"] is None:
        return False
    probe = {"operation": item.get("operation"), "price": {"amount": m["price"], "currency": m["currency"], "onRequest": False}}
    return is_suspicious_price(probe)


def area_m2(item: dict[str, Any]) -> float | None:
    m2 = _number(item.get("coveredAreaM2")) or _number(item.get("totalAreaM2"))
    return m2 if m2 and m2 > 0 else None


MIN_ZONE_N = 5  # con menos avisos, la mediana de una zona no dice nada: no se compara contra ella


def zone_medians(items: Iterable[dict[str, Any]]) -> dict[str, float]:
    """Mediana de $/m² (precio sin expensas) por "MONEDA:zona". La usan el Excel y el dashboard: un solo número.

    Sólo zonas con al menos MIN_ZONE_N avisos con precio, m² y precio creíble.
    """
    groups: dict[str, list[float]] = defaultdict(list)
    for item in items:
        m, m2 = money(item), area_m2(item)
        if m["price"] and m["currency"] and m2 and not suspicious_price(item):
            groups[f"{m['currency']}:{zone_of(item)}"].append(m["price"] / m2)
    return {key: statistics.median(vals) for key, vals in groups.items() if len(vals) >= MIN_ZONE_N}


GUARANTEE_TEXT = {"propietaria": "garantía propietaria", "caucion": "seguro de caución", "recibos": "recibos de sueldo",
                  "otra": "otra garantía"}
INDEX_TEXT = {"ICL": "ICL", "IPC": "IPC", "CASA_PROPIA": "Casa Propia", "otro": "otro índice"}
ORIENTATION_TEXT = {"frente": "al frente", "contrafrente": "contrafrente", "interno": "interno"}
LIFT_TEXT = {"si": "con ascensor", "no": "sin ascensor"}


def _whole(value: Any, low: int, high: int) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high else None


def _months_plain(n: float) -> str:
    return f"{n:g}".replace(".", ",") + (" mes" if n == 1 else " meses")


def detected_deposit(item: dict[str, Any]) -> float | None:
    """Meses de depósito que dice el aviso (zonaprop.conditions), si los dice y son creíbles."""
    cond = item.get("conditions")
    dep = cond.get("deposito_meses") if isinstance(cond, dict) else None
    ok = isinstance(dep, (int, float)) and not isinstance(dep, bool) and 0 <= dep <= MAX_ENTRY_MONTHS
    return float(dep) if ok else None


def _floor_text(cond: dict[str, Any]) -> str:
    floor = _whole(cond.get("piso"), 0, 60)
    parts = [None if floor is None else "planta baja" if floor == 0 else f"{floor}° piso",
             ORIENTATION_TEXT.get(cond.get("orientacion")) if isinstance(cond.get("orientacion"), str) else None,
             LIFT_TEXT.get(cond.get("ascensor")) if isinstance(cond.get("ascensor"), str) else None]
    return " · ".join(p for p in parts if p)


def _available_text(value: Any) -> str | None:
    if value == "inmediata":
        return "ya"
    m = re.fullmatch(r"(20\d{2})-(0[1-9]|1[0-2])", value) if isinstance(value, str) else None
    return f"desde {m[2]}/{m[1]}" if m else None


def condition_texts(item: dict[str, Any]) -> dict[str, str]:
    """Condiciones del alquiler en palabras, sólo las que el aviso dice. Para Excel, dashboard y comparador.

    Lee `item["conditions"]` como dato no confiable (puede venir de una base vieja): sólo valores conocidos.
    """
    cond = item.get("conditions")
    if not isinstance(cond, dict):
        return {}
    index = INDEX_TEXT.get(cond.get("ajuste_indice")) if isinstance(cond.get("ajuste_indice"), str) else None
    every = _whole(cond.get("ajuste_meses"), 1, 12)
    contract, deposit = _whole(cond.get("contrato_meses"), 1, 120), detected_deposit(item)
    kinds = cond.get("garantia") if isinstance(cond.get("garantia"), list) else []
    out = {
        "ajuste": " ".join(p for p in (index, f"cada {every} meses" if every else None) if p),
        "contrato": f"{contract} meses" if contract else "",
        "deposito": "" if deposit is None else "sin depósito" if deposit == 0 else _months_plain(deposit),
        "requisitos": ", ".join(GUARANTEE_TEXT[k] for k in kinds if isinstance(k, str) and k in GUARANTEE_TEXT),
        "disponible": _available_text(cond.get("disponible")) or "",
        "piso": _floor_text(cond),
    }
    return {k: v for k, v in out.items() if v}


ENTRY_DEFAULT = (1.0, 0.0)  # meses de depósito y de comisión: lo habitual en vivienda en CABA (la comisión la paga el dueño)
MAX_ENTRY_MONTHS = 6


def _months(value: Any) -> float:
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= MAX_ENTRY_MONTHS
    if not ok:
        raise ValueError(f"Depósito y comisión van en meses de alquiler, entre 0 y {MAX_ENTRY_MONTHS}: {value!r}")
    return float(value)


def entry_cost(item: dict[str, Any], deposit_months: float = ENTRY_DEFAULT[0],
               fee_months: float = ENTRY_DEFAULT[1]) -> float | None:
    """Plata para entrar a un alquiler: primer mes (alquiler + expensas declaradas) + depósito + comisión.

    Es una estimación: depósito y comisión se expresan en meses de alquiler y los fija quien exporta, salvo que el
    aviso diga cuánto depósito pide (`conditions.deposito_meses`): ahí vale lo que dice el aviso. Las expensas
    sólo se suman si están en la misma moneda que el alquiler y no están marcadas como dudosas. None si no es un
    alquiler o no hay precio creíble.
    """
    deposit, fee = _months(deposit_months), _months(fee_months)
    stated = detected_deposit(item)
    if stated is not None:  # si el aviso dice cuánto depósito pide, vale eso y no el supuesto
        deposit = stated
    m = money(item)
    if item.get("operation") not in ("rent", "temporary_rent") or not m["price"] or suspicious_price(item):
        return None
    flags = item.get("flags")
    dubious = isinstance(flags, list) and "expensas_dudosas" in flags  # "$1" o más que el alquiler: no es un dato
    same = m["expenses"] is not None and m["expenses_currency"] == m["currency"] and not dubious
    return m["price"] * (1 + deposit + fee) + (m["expenses"] if same else 0)


def _months_text(n: float, what: str) -> str:
    if not n:
        return f"sin {what}"
    return f"{n:g} {'mes' if n == 1 else 'meses'} de {what}"


def vs_zona(item: dict[str, Any], medians: dict[str, float]) -> float | None:
    """$/m² del aviso contra la mediana de su zona (−0.12 = 12 % más barato). None si no hay con qué comparar."""
    m, m2 = money(item), area_m2(item)
    median = medians.get(f"{m['currency']}:{zone_of(item)}")
    if not (m["price"] and m2 and median) or suspicious_price(item):
        return None
    return m["price"] / m2 / median - 1


DEAL_MAX, PRICEY_MIN = -0.10, 0.15  # oportunidad: vs_zona ≤ −10 %; cara: ≥ +15 %
# Lo que el buscador marca para verificar a mano (normalize._flags y service.mark_duplicates), en palabras de inquilino.
FLAG_LABELS = {
    "precio_a_consultar": "Precio a consultar",
    "sin_expensas": "No declara expensas",
    "expensas_dudosas": "Expensas mal cargadas",
    "ubicacion_invalida": "Ubicación sin datos confiables",
    "posible_duplicado": "Posible duplicado",
    "solo_profesional": "Sólo uso profesional",
}


def flag_labels(item: dict[str, Any]) -> list[str]:
    """Sólo flags conocidos: lo que venga de más (base vieja, Excel previo) no se muestra."""
    flags = item.get("flags")
    return [FLAG_LABELS[f] for f in flags if isinstance(f, str) and f in FLAG_LABELS] if isinstance(flags, list) else []


def verify_text(item: dict[str, Any]) -> str | None:
    """Lo que el buscador marcó para chequear a mano, en una celda: flags conocidos y de qué aviso parece copia."""
    labels = flag_labels(item)
    dup = str(item.get("posibleDuplicadoDe") or "")
    if ID_RE.fullmatch(dup):
        labels = [t for t in labels if t != FLAG_LABELS["posible_duplicado"]] + [f"duplicado de {dup}"]
    return "; ".join(labels) or None


def attr_value(item: dict[str, Any], key: str) -> tuple[str, str | None, str | None]:
    """(valor "si"|"no"|"?", fuente, evidencia). Sin atributos = "?"."""
    attr = (item.get("attributes") or {}).get(key) or {}
    value = attr.get("value") if attr.get("value") in ATTR_SHOW else "?"
    return value, attr.get("source"), clean_text(attr.get("evidence"), 300)


def whatsapp_digits(item: dict[str, Any]) -> str | None:
    digits = re.sub(r"\D", "", str((item.get("contact") or {}).get("whatsapp") or ""))
    return digits if 8 <= len(digits) <= 15 else None


def _text(value: Any, max_len: int = 200) -> str | None:
    """Texto del anunciante para una celda: limpio y nunca interpretable como fórmula."""
    return csv_safe(clean_text(value, max_len))


def _parse_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


# -- fila del Excel a partir de un aviso ---------------------------------------------------------------------------
def _coords(loc: dict[str, Any]) -> tuple[float, float] | None:
    lat, lon = _number(loc.get("latitude")), _number(loc.get("longitude"))
    if lat is None or lon is None or (lat == 0 and lon == 0):
        return None
    return (lat, lon) if -90 <= lat <= 90 and -180 <= lon <= 180 else None


def _map_links(lat: float, lon: float) -> tuple[str, str]:
    query = f"{lat:.6f},{lon:.6f}"
    maps = f"https://www.google.com/maps/search/?api=1&query={query}"
    pano = f"https://www.google.com/maps/@?api=1&map_action=pano&viewpoint={query}"
    return maps, f"Coordenadas: {query}\nStreet View 360°: {pano}"


def _geo_cells(item: dict[str, Any]) -> dict[str, Any]:
    g = item.get("geo")
    if not isinstance(g, dict):
        return {}
    inside = g.get("inside")
    dist = _number(g.get("distance_m"))
    return {
        "dentro": {True: "Sí", False: "No"}.get(inside, "Sin ubicación exacta"),
        "distancia": round(dist) if dist is not None else None,
        "barrio_real": _text(g.get("barrio"), 60),
    }


def _attr_cells(item: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    cells: dict[str, Any] = {}
    comments: dict[str, str] = {}
    for key in ATTRIBUTE_LABELS:
        value, source, evidence = attr_value(item, key)
        cells[f"attr:{key}"] = ATTR_SHOW[value]
        if evidence or source in SOURCE_SHOW:
            note = f"«{evidence}»" if evidence else ""
            if source in SOURCE_SHOW:
                note = f"{note}\n({SOURCE_SHOW[source]})".strip()
            comments[f"attr:{key}"] = note
    return cells, comments


def _row_from_item(item: dict[str, Any]) -> dict[str, Any]:
    loc = item.get("location") or {}
    m = money(item)
    pid = clean_text(item.get("id"), 40) or ""
    wa = whatsapp_digits(item)
    owner = attr_value(item, "dueno_directo")[0]
    coords = _coords(loc)
    exact_addr = loc.get("addressVisibility") in (None, "EXACT")
    maps_url, maps_note = _map_links(*coords) if coords else (None, None)
    st = nearest_subte(coords, max_m=EXCEL_SUBTE_M)
    subte_str = f"Línea {st['l']} · {st['s']} ({st['d']} m)" if st else None
    bad = suspicious_price(item)
    row: dict[str, Any] = {
        "id": int(pid) if ID_RE.fullmatch(pid) else csv_safe(pid),
        "titulo": _text(item.get("title")) or f"Aviso {pid}",
        "barrio": _text(loc.get("neighborhood"), 60),
        "subbarrio": _text(loc.get("subNeighborhood"), 60),
        "direccion": _text(loc.get("address"), 120),
        "subte": subte_str,
        "near": _number(item.get("nearM")),
        **condition_texts(item),
        "mapa": (MAP_LABELS[0] if exact_addr else MAP_LABELS[1]) if coords else None,
        "moneda": m["currency"],
        "precio": m["price"],
        # En pesos, o en la moneda del precio: si se suman al total tienen que estar en la celda que suma la fórmula.
        "expensas": m["expenses"] if m["expenses_currency"] in ("ARS", m["currency"]) else None,
        "m2": area_m2(item),
        "ambientes": item.get("rooms") if isinstance(item.get("rooms"), int) else None,
        "anunciante": _text((item.get("contact") or {}).get("agencyName"), 120),
        "tipo": {"si": "Dueño directo", "no": "Inmobiliaria"}.get(owner, "No dice"),
        "whatsapp": wa,
        "fecha": _parse_date(item.get("modifiedAt")),
        "_link": listing_url(item),
        "_map": maps_url,
        "_wa": f"https://wa.me/{wa}" if wa else None,
        "_sum": m["total"] is not None,
        "_exp_usd": m["expenses"] is not None and m["expenses_currency"] == m["currency"] == "USD",
        "_bad": bad,
        "_zone": zone_of(item),
        "verificar": verify_text(item),
    }
    attrs, comments = _attr_cells(item)
    row.update(attrs)
    row.update(_geo_cells(item))
    if maps_note:
        comments["mapa"] = maps_note
    if bad:
        comments["precio"] = "Precio dudoso: parece un error de carga del anunciante. Confirmalo antes de comparar."
    if m["price"] is not None and not row["_sum"]:
        comments["total"] = ("El precio está en dólares y las expensas en pesos (o no se informan): "
                             "no se suman monedas distintas.")
    row["_comments"] = comments
    return row


def _row_id(row: dict[str, Any]) -> str | None:
    value = row.get("id")
    if value is None or value == "":
        return None
    return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)


# -- Excel anterior ------------------------------------------------------------------------------------------------
def _safe_maps_hyperlink(cell) -> tuple[str, str] | None:
    if not cell.value or cell.hyperlink is None:
        return None
    target = cell.hyperlink if isinstance(cell.hyperlink, str) else getattr(cell.hyperlink, "target", None)
    if not isinstance(target, str) or len(target) > 120:
        return None
    match = MAPS_URL_RE.fullmatch(target)
    if not match:
        return None
    lat, lon = float(match.group(1)), float(match.group(2))
    if (lat == 0 and lon == 0) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return _map_links(lat, lon)


def _user_cell(value: Any) -> Any:
    """Valor de una columna propia del usuario: números y fechas tal cual; el resto texto acotado y sin fórmulas."""
    if isinstance(value, (bool, date)):
        return value
    if isinstance(value, (int, float)):
        return _number(value)
    return _text(getattr(value, "text", value), MAX_USER_CELL)  # ArrayFormula & co. traen el texto en .text


def _user_headers(headers: list[Any], keys: list[str | None]) -> dict[int, str]:
    """Posición -> encabezado de las columnas que el usuario agregó (sin clave conocida), hasta MAX_USER_COLUMNS."""
    found: dict[int, str] = {}
    for idx, (header, key) in enumerate(zip(headers, keys, strict=True)):
        name = _text(header, 60) if header not in (None, "") and key is None else None
        if name and name.lower() not in KEY_BY_HEADER and name not in found.values() and len(found) < MAX_USER_COLUMNS:
            found[idx] = name
    return found


def _parse_previous_row(keys: list[str | None], cells: tuple[Any, ...],
                        extras: dict[int, str] | None = None) -> dict[str, Any] | None:
    row: dict[str, Any] = {"_comments": {}}
    map_cell = None
    for key, cell in zip(keys, cells, strict=False):
        if key is None or key in RECOMPUTED_KEYS:
            continue
        row[key] = _text(cell.value, 80) if key == "subte" and cell.value else cell.value
        if key == "expensas":  # la moneda de las expensas no tiene columna: se relee del formato de la celda
            row["_exp_usd"] = str(cell.number_format).startswith('"US$"')
        if key == "mapa":
            map_cell = cell
        elif cell.comment is not None and key.startswith(("attr:", "total")):
            row["_comments"][key] = cell.comment.text
    if map_cell is not None:
        verified = _safe_maps_hyperlink(map_cell)
        if verified:
            row["mapa"] = map_cell.value if map_cell.value in MAP_LABELS else MAP_LABELS[0]
            row["_map"], row["_comments"]["mapa"] = verified
        else:
            row["mapa"] = None
    row["_extra"] = {name: v for idx, name in (extras or {}).items()
                     if idx < len(cells) and (v := _user_cell(cells[idx].value)) not in (None, "")}
    if not (any(row.get(k) not in (None, "") for k, _, _ in COLUMNS if k not in FORMULA_KEYS) or row["_extra"]):
        return None
    row["_link"] = listing_url({"id": _row_id(row)}) if _row_id(row) else None
    wa = re.sub(r"\D", "", str(row.get("whatsapp") or ""))
    row["_wa"] = f"https://wa.me/{wa}" if 8 <= len(wa) <= 15 else None
    total = row.get("total")
    row["_sum"] = isinstance(total, str) and total.startswith("=")
    return row


def _read_previous(path: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Filas de un Excel generado antes, en el orden en que las dejó el usuario (incluye filas ocultas por filtro),
    y los encabezados de las columnas propias que el usuario agregó."""
    try:
        wb = load_workbook(path)
    except (zipfile.BadZipFile, KeyError, OSError, ValueError) as e:
        raise ValueError(f"{path}: no se puede leer como Excel ({type(e).__name__}). Si se rompió, usá el .bak "
                         "que queda al lado o generá uno con otro nombre.") from e
    if SHEET not in wb.sheetnames:
        raise ValueError(f"{path}: no tiene la hoja '{SHEET}'; no parece un Excel generado por zonaprop-mcp")
    ws = wb[SHEET]
    # Ancho acotado: una celda perdida en XFD1 no puede hacer leer 16.384 columnas por fila.
    headers = [c.value for c in next(ws.iter_rows(min_row=1, max_row=1, max_col=MAX_PREVIOUS_COLS))]
    keys, taken = [], set()
    for h in headers:  # si un encabezado se repite gana la primera columna: una propia no pisa las del kit
        key = KEY_BY_HEADER.get(str(h or "").strip().lower())
        keys.append(None if key in taken else key)
        taken.add(key)
    if "id" not in keys:
        raise ValueError(f"{path}: la hoja '{SHEET}' no tiene la columna 'ID'; no se pueden conservar tus datos")
    extras = _user_headers(headers, keys)
    rows = []
    empty_run = 0
    width = max([i for i, k in enumerate(keys) if k] + list(extras), default=0) + 1
    for cells in ws.iter_rows(min_row=2, max_row=min(ws.max_row, MAX_PREVIOUS_ROWS + 1), max_col=width):
        if all(c.value in (None, "") for c in cells):
            empty_run += 1
            if empty_run > MAX_EMPTY_RUN:
                break
            continue
        empty_run = 0
        parsed = _parse_previous_row(keys, cells, extras)
        if parsed is not None:
            rows.append(parsed)
    return rows, list(extras.values())


def _price_note(old: dict[str, Any], new: dict[str, Any]) -> str | None:
    before, after = old.get("precio"), new.get("precio")
    if not isinstance(before, (int, float)) or after is None or old.get("moneda") != new.get("moneda") or before == after:
        return None
    sign = "US$" if new.get("moneda") == "USD" else "$"
    verb = "Bajó" if after < before else "Subió"
    return f"{verb} de precio (antes {sign} {before:,.0f})".replace(",", ".")


def _merge(fresh: list[dict[str, Any]], previous: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    by_id = {_row_id(r): r for r in fresh}
    seen: set[str] = set()
    rows: list[dict[str, Any]] = []
    updated = 0
    for old in previous:
        rid = _row_id(old)
        if rid is None:
            rows.append(old)
            continue
        if rid in seen:
            continue
        seen.add(rid)
        new = by_id.get(rid)
        if new is None:
            old["novedad"] = GONE
            rows.append(old)
            continue
        updated += 1
        for key in USER_KEYS:
            if old.get(key) not in (None, ""):
                new[key] = old[key]
        new["_extra"] = old.get("_extra") or {}
        new["novedad"] = BACK if old.get("novedad") == GONE else _price_note(old, new)
        rows.append(new)
    added = [r for r in fresh if _row_id(r) not in seen]
    for row in added:
        row["novedad"] = NEW
    rows.extend(added)
    gone = sum(1 for r in rows if r.get("novedad") == GONE)
    return rows, {"nuevos": len(added), "actualizados": updated, "ya_no_publicados": gone, "total": len(rows)}


# -- escritura de Avisos -------------------------------------------------------------------------------------------
def _header_style(key: str) -> tuple[Font, PatternFill, Border]:
    if key in USER_KEYS:
        return _font(10, bold=True, color="9A3412"), PatternFill("solid", fgColor=USER_FILL), Border(bottom=ACCENT_BOTTOM)
    if key in ("id", "titulo"):
        fill = NAVY_FILL
    elif key in FINANCE_KEYS:
        fill = FINANCE_FILL
    elif key in GEO_KEYS:
        fill = GEO_FILL
    else:
        fill = ATTR_FILL
    return _font(10, bold=True, color="FFFFFF"), PatternFill("solid", fgColor=fill), Border(bottom=NAVY_BOTTOM)


def _header(ws, columns: Iterable[tuple[str, str, int]]) -> None:
    centered = ("id", "estado", "gusto", "puntaje", "moneda", "m2", "ambientes", "vs_zona", "dentro")
    for i, (key, header, _) in enumerate(columns, start=1):
        cell = ws.cell(row=1, column=i, value=header)
        cell.font, cell.fill, cell.border = _header_style(key)
        cell.alignment = Alignment(
            horizontal="center" if key.startswith("attr:") or key in centered else "left",
            vertical="center",
            wrap_text=True,
        )


def _put(ws, r: int, key: str, value: Any, col: int | None = None):
    cell = ws.cell(row=r, column=col or COLUMNS_INDEX[key], value=value)
    cell.font = INPUT_FONT if key in USER_KEYS or key == "extra" else BASE_FONT
    cell.border = ROW_BORDER
    align_h = "center" if key.startswith("attr:") or key in ("estado", "moneda", "gusto", "puntaje", "dentro") else None
    cell.alignment = Alignment(horizontal=align_h, vertical="center", wrap_text=key == "notas")
    if cell.data_type == "f" and key not in FORMULA_KEYS:
        # Ni los datos ni las columnas del usuario se guardan como fórmula: un Excel previo manipulado no sobrevive.
        # data_type cubre también ArrayFormula/DataTableFormula, que openpyxl carga como objeto y no como "=...".
        cell.value = str(getattr(value, "text", value))
        cell.data_type = "s"
    return cell


def _write_row(ws, r: int, row: dict[str, Any], extras: Sequence[str] = ()) -> None:
    for key, _, _ in COLUMNS:
        if key not in FORMULA_KEYS:
            _put(ws, r, key, row.get(key))
    for i, name in enumerate(extras, start=len(COLUMNS) + 1):
        _put(ws, r, "extra", (row.get("_extra") or {}).get(name), col=i)
    p, e, m = f"{COL['precio']}{r}", f"{COL['expensas']}{r}", f"{COL['m2']}{r}"
    q, z = f"{COL['ppm2']}{r}", f"{COL['zona_med']}{r}"
    if row.get("_sum") and not row.get("_bad"):
        _put(ws, r, "total", f'=IF(ISNUMBER({p}),{p}+N({e}),"")')
    if not row.get("_bad"):
        _put(ws, r, "ppm2", f'=IF(AND(ISNUMBER({p}),ISNUMBER({m}),N({m})>0),{p}/{m},"")')
        _put(ws, r, "vs_zona", f'=IF(OR({z}="",{q}=""),"",{q}/{z}-1)')

    usd, ars = '"US$" #,##0;("US$" #,##0);"-"', '"$" #,##0;("$" #,##0);"-"'
    fmt = usd if row.get("moneda") == "USD" else ars
    for key in ("precio", "total", "ppm2", "zona_med", "entrada"):
        ws[f"{COL[key]}{r}"].number_format = fmt
    ws[f"{COL['expensas']}{r}"].number_format = usd if row.get("_exp_usd") else ars
    ws[f"{COL['vs_zona']}{r}"].number_format = '+0.0%;-0.0%;"0.0%"'
    for key in ("visita", "fecha"):
        ws[f"{COL[key]}{r}"].number_format = "dd/mm/yyyy"
    for col_key, url_key in (("titulo", "_link"), ("mapa", "_map"), ("whatsapp", "_wa")):
        if row.get(url_key) and (col_key == "titulo" or row.get(col_key)):
            cell = ws[f"{COL[col_key]}{r}"]
            cell.hyperlink = row[url_key]
            cell.font = LINK_FONT
    for key, text in (row.get("_comments") or {}).items():
        if key in COLUMNS_INDEX and text:
            comment = Comment(str(text)[:600], "zonaprop-mcp")
            comment.width, comment.height = 330, 110
            ws[f"{COL[key]}{r}"].comment = comment
    if not row.get("notas"):  # con notas largas, la fila crece sola (ajuste de texto)
        ws.row_dimensions[r].height = 22


def _validations(ws, last: int) -> None:
    rules = [
        ("estado", DataValidation(type="list", formula1='"' + ",".join(ESTADOS) + '"', allow_blank=True)),
        ("gusto", DataValidation(type="list", formula1='"' + ",".join(ME_GUSTO) + '"', allow_blank=True)),
        ("visita", DataValidation(type="date", operator="greaterThan", formula1="DATE(2020,1,1)", allow_blank=True)),
        ("puntaje", DataValidation(type="list", formula1='"1,2,3,4,5"', allow_blank=True)),
    ]
    messages = {
        "estado": "Elegí un estado de la lista.",
        "gusto": "Elegí Sí, Tal vez o No.",
        "visita": "Escribí una fecha, por ejemplo 28/11/2026.",
        "puntaje": "Elegí un puntaje del 1 al 5.",
    }
    for key, dv in rules:
        dv.error, dv.errorTitle = messages[key], "Valor no válido"
        dv.prompt, dv.promptTitle = messages[key], HEADER_BY_KEY[key]
        dv.showErrorMessage = dv.showInputMessage = True
        dv.add(f"{COL[key]}2:{COL[key]}{last}")
        ws.add_data_validation(dv)


def _cf(ws, rng: str, formula: str, color: str | None = None, font: Font | None = None) -> None:
    fill = PatternFill("solid", fgColor=color, bgColor=color) if color else None
    ws.conditional_formatting.add(rng, FormulaRule(formula=[formula], fill=fill, font=font))


def _conditional_format(ws, last: int, ncols: int = len(COLUMNS)) -> None:
    rng = f"A2:{get_column_letter(ncols)}{last}"
    estado, gusto, novedad, vs_col, m2_col = COL["estado"], COL["gusto"], COL["novedad"], COL["vs_zona"], COL["m2"]
    visita, verificar = COL["visita"], COL["verificar"]
    _cf(ws, rng, f'${novedad}2="{GONE}"', font=_font(10, italic=True, color="94A3B8"))
    gusto_rng = f"{gusto}2:{gusto}{last}"
    _cf(ws, gusto_rng, f'${gusto}2="Sí"', "DCFCE7", _font(10, bold=True, color="166534"))
    _cf(ws, gusto_rng, f'${gusto}2="No"', "FEE2E2", _font(10, color="991B1B"))
    vs_rng = f"{vs_col}2:{vs_col}{last}"
    _cf(ws, vs_rng, f"AND(ISNUMBER(${vs_col}2),${vs_col}2<={DEAL_MAX})", "DCFCE7", _font(10, bold=True, color="166534"))
    _cf(ws, vs_rng, f"AND(ISNUMBER(${vs_col}2),${vs_col}2>={PRICEY_MIN})", "FEE2E2", _font(10, color="991B1B"))
    ws.conditional_formatting.add(
        f"{m2_col}2:{m2_col}{last}",
        DataBarRule(start_type="min", end_type="max", color="FDBA74"),
    )
    for state, color in STATE_FILLS.items():
        strike = Font(name=FONT_FAMILY, size=10, color="78716C", strike=True) if state == "Descartado" else None
        _cf(ws, rng, f'${estado}2="{state}"', color, strike)
    visita_rng = f"{visita}2:{visita}{last}"
    _cf(ws, visita_rng, f"AND(ISNUMBER(${visita}2),${visita}2>=TODAY(),${visita}2<=TODAY()+7)", "FEF3C7",
        _font(10, bold=True, color="92400E"))
    _cf(ws, visita_rng, f'AND(${estado}2="Visita agendada",${visita}2="")', "FEE2E2", _font(10, bold=True, color="991B1B"))
    _cf(ws, f"{verificar}2:{verificar}{last}", f"LEN(${verificar}2)>0", "FEF3C7", _font(10, color="92400E"))
    ws.conditional_formatting.add(
        f"{novedad}2:{novedad}{last}",
        FormulaRule(formula=[f'LEFT(${novedad}2,5)="{NEW}"'], font=_font(10, bold=True, color="C2410C")),
    )
    attr_keys = list(ATTRIBUTE_LABELS)
    first_attr, last_attr = COL[f"attr:{attr_keys[0]}"], COL[f"attr:{attr_keys[-1]}"]
    attr_rng = f"{first_attr}2:{last_attr}{last}"
    _cf(ws, attr_rng, f'{first_attr}2="Sí"', font=_font(10, bold=True, color="15803D"))
    _cf(ws, attr_rng, f'{first_attr}2="No"', font=_font(10, color="B91C1C"))


def _fit_landscape(ws, *, fit_width: bool = True) -> None:
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    if fit_width:
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0


# Columnas que se ocultan solas si están vacías o si todas las filas dicen lo mismo (no aportan para decidir).
HIDE_IF_FLAT = frozenset({*CONDITION_KEYS, "ambientes", "entrada", "novedad", "verificar", "barrio", "subbarrio",
                          "subte", "near", "mapa", "direccion", "moneda", "anunciante", "tipo", "whatsapp", "fecha",
                          "dentro", "distancia", "barrio_real"})


def _is_flat(key: str, rows: list[dict[str, Any]]) -> bool:
    values = [str(row[key]) for row in rows if row.get(key) not in (None, "")]
    return not values or (len(rows) > 1 and len(values) == len(rows) and len(set(values)) == 1)


def _layout_columns(ws, rows: list[dict[str, Any]], need: Iterable[str], extras: Sequence[str]) -> None:
    """Anchos, agrupado (14 atributos y las 3 columnas de verificación) y columnas ocultas."""
    needed = {f"attr:{k}" for k in need}
    for key, _, width in COLUMNS:
        dim = ws.column_dimensions[COL[key]]
        dim.width = width
        if key.startswith("attr:") or key in VERIFY_KEYS:
            dim.outlineLevel = 1
        if key == "zona_med" or (key.startswith("attr:") and key not in needed) or (key in HIDE_IF_FLAT and _is_flat(key, rows)):
            dim.hidden = True
    for i in range(len(COLUMNS) + 1, len(COLUMNS) + len(extras) + 1):
        ws.column_dimensions[get_column_letter(i)].width = 20


def _header_extras(ws, extras: Sequence[str]) -> None:
    for i, name in enumerate(extras, start=len(COLUMNS) + 1):
        cell = ws.cell(row=1, column=i, value=name)
        cell.font, cell.fill, cell.border = _header_style("notas")  # mismo estilo que tus otras columnas
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)


def _write_listings(ws, rows: list[dict[str, Any]], need: Iterable[str] = (), extras: Sequence[str] = ()) -> None:
    _fit_landscape(ws)
    ws.print_title_rows = "1:1"
    _header(ws, COLUMNS)
    _header_extras(ws, extras)
    for r, row in enumerate(rows, start=2):
        if not row.get("estado") and _row_id(row) is not None:
            row["estado"] = ESTADOS[0]
        _write_row(ws, r, row, extras)
    _layout_columns(ws, rows, need, extras)
    ws.row_dimensions[1].height = 34
    ws.freeze_panes = "D2"
    last_row = max(len(rows) + 1, 2)
    ncols = len(COLUMNS) + len(extras)
    ws.auto_filter.ref = f"A1:{get_column_letter(ncols)}{last_row}"
    ws.print_area = f"A1:{COL['notas']}{last_row}"  # lo que se imprime: las columnas de trabajo, hasta Notas
    max_row = max(MAX_ROWS_VALIDATED, len(rows) + 1)
    _validations(ws, max_row)
    _conditional_format(ws, max_row, ncols)


# -- hoja Resumen (Tablero Ejecutivo + Gráficos Nativos) -----------------------------------------------------------
def _median(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def _row_zone(row: dict[str, Any]) -> str:
    return str(row.get("_zone") or row.get("subbarrio") or row.get("barrio") or "Sin zona")


def _summary_rows(rows: list[dict[str, Any]]) -> list[list[Any]]:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if row.get("novedad") != GONE and _row_id(row) is not None and not row.get("_bad"):
            groups[(_row_zone(row), row.get("moneda") or "Sin precio")].append(row)
    per_cur = {cur: sum(len(g) for (_, c), g in groups.items() if c == cur) for cur in ("ARS", "USD")}
    primary = max(per_cur, key=per_cur.get) if any(per_cur.values()) else None  # la moneda con más avisos va primero
    out = []
    for (zone, cur), group in sorted(groups.items(), key=lambda kv: (kv[0][1] != primary, -len(kv[1]), kv[0])):
        prices = [r["precio"] for r in group if isinstance(r.get("precio"), (int, float))]
        totals = [r["precio"] + (r.get("expensas") or 0) for r in group
                  if r.get("_sum") and isinstance(r.get("precio"), (int, float))]
        ppm2 = [r["precio"] / r["m2"] for r in group
                if isinstance(r.get("precio"), (int, float)) and isinstance(r.get("m2"), (int, float)) and r["m2"] > 0]
        out.append([zone, cur, len(group), *(round(v) if v is not None else None
                                             for v in (_median(prices), _median(totals), _median(ppm2))),
                    min(prices) if prices else None, max(prices) if prices else None])
    return out


def _top_deals(rows: list[dict[str, Any]], primary_cur: str | None = None) -> list[dict[str, Any]]:
    """Los 10 avisos más baratos frente a la mediana de su zona (la misma `zona_med` que usa la hoja Avisos)."""
    deals = []
    for row in rows:
        if row.get("novedad") == GONE or row.get("_bad") or _row_id(row) is None:
            continue
        if primary_cur and row.get("moneda") != primary_cur:
            continue
        pr, m2, med = row.get("precio"), row.get("m2"), row.get("zona_med")
        if not (isinstance(pr, (int, float)) and isinstance(m2, (int, float)) and m2 > 0 and med):
            continue
        deals.append({"row": row, "zone": _row_zone(row), "ppm2": round(pr / m2), "delta": pr / m2 / med - 1})
    deals.sort(key=lambda d: (d["delta"], d["ppm2"]))
    return deals[:10]


def _write_live_panel(ws, top: int, last: int, primary_cur: str | None) -> None:
    """Panel dinámico en columnas J:K: vínculos en verde (#15803D) conectados en vivo a `Avisos`."""
    cur = "USD" if primary_cur == "USD" else "ARS"
    sym = "US$" if cur == "USD" else "$"
    money_fmt = '"US$" #,##0' if cur == "USD" else '"$" #,##0'
    keys = ("id", "estado", "gusto", "visita", "puntaje", "moneda", "precio", "total", "vs_zona")
    next_visit = f"K{top + 1 + len(ESTADOS) + 1}"  # la celda "Próxima visita agendada" (después de los estados y los guardados)
    ref = {k: f"{SHEET}!${COL[k]}$2:${COL[k]}${last}" for k in keys}
    ref_balcon = f"{SHEET}!${COL['attr:balcon']}$2:${COL['attr:balcon']}${last}"
    ref_masc = f"{SHEET}!${COL['attr:mascotas']}$2:${COL['attr:mascotas']}${last}"
    note = ws.cell(row=top - 1, column=10, value="Vínculos entre hojas en verde (conectados en vivo a Avisos):")
    note.font = _font(9, italic=True, color="78716C")
    for col_idx, header in ((10, "Tu seguimiento en vivo"), (11, "Valor")):
        cell = ws.cell(row=top, column=col_idx, value=header)
        cell.font = _font(10, bold=True, color="9A3412")
        cell.fill = PatternFill("solid", fgColor=USER_FILL)
        cell.border = Border(bottom=ACCENT_BOTTOM, top=CARD_SIDE, left=CARD_SIDE, right=CARD_SIDE)
        cell.alignment = Alignment(horizontal="right" if col_idx == 11 else "left", vertical="center")
    metrics = [
        *((f"Estado: {st}", f'=COUNTIF({ref["estado"]},"{st}")', "#,##0") for st in ESTADOS),
        ("Guardados (Guardado = Sí)", f'=COUNTIF({ref["gusto"]},"Sí")', "#,##0"),
        ("Próxima visita agendada", f'=_xlfn.MINIFS({ref["visita"]},{ref["visita"]},">="&TODAY())', 'dd/mm/yyyy;;"Sin agendar"'),
        ("Próxima visita: aviso",
         f'=IF({next_visit}>0,IFERROR(INDEX({ref["id"]},MATCH({next_visit},{ref["visita"]},0)),""),"")', "0"),
        ("Mejor puntaje cargado", f'=MAX({ref["puntaje"]})', '0;;"Sin puntajes"'),
        (f"Precio medio de tus guardados ({sym})",
         f'=IFERROR(AVERAGEIFS({ref["precio"]},{ref["gusto"]},"Sí",{ref["moneda"]},"{cur}"),"Sin guardados")', money_fmt),
        ("Total medio c/expensas de tus guardados ($)",
         f'=IFERROR(AVERAGEIFS({ref["total"]},{ref["gusto"]},"Sí",{ref["moneda"]},"ARS"),"Sin guardados")', '"$" #,##0'),
        ("Oportunidades (≤ -10% vs zona)", f'=COUNTIF({ref["vs_zona"]},"<=-0.1")', "#,##0"),
        ("Con balcón confirmado", f'=COUNTIF({ref_balcon},"Sí")', "#,##0"),
        ("Aceptan mascotas (Sí)", f'=COUNTIF({ref_masc},"Sí")', "#,##0"),
        ("Avisos visibles (según filtro)", f'=SUBTOTAL(103,{ref["id"]})', "#,##0"),
    ]
    for idx, (label, formula, fmt) in enumerate(metrics):
        r = top + 1 + idx
        fill = PatternFill("solid", fgColor=ZEBRA_FILL if idx % 2 else "FFFFFF")
        c_lab = ws.cell(row=r, column=10, value=label)
        c_lab.font, c_lab.fill, c_lab.border = _font(10, color="1C1917"), fill, CARD_BORDER
        c_lab.alignment = Alignment(vertical="center")
        val = ws.cell(row=r, column=11, value=formula)
        val.font, val.fill, val.border = CROSS_LINK_FONT, fill, CARD_BORDER
        val.alignment = Alignment(horizontal="right", vertical="center")
        val.number_format = fmt
        ws.row_dimensions[r].height = 21
    for col, width in zip("IJK", (4, 38, 20), strict=True):
        ws.column_dimensions[col].width = width


def _write_benchmark_block(ws, start_row: int, data_start: int, primary_rows: int, primary_cur: str | None) -> int:
    """Bloque estadístico estilo `comps-analysis` (Máx, P75, Mediana, P25, Mín) sobre el bloque principal de zonas."""
    if primary_rows < 2 or not primary_cur:
        return start_row
    data_end = data_start + primary_rows - 1
    fmt = '"US$" #,##0;("US$" #,##0);"-"' if primary_cur == "USD" else '"$" #,##0;("$" #,##0);"-"'
    stats_defs = [
        ("Máximo zonal", lambda col_l: f"=MAX({col_l}{data_start}:{col_l}{data_end})"),
        ("Percentil 75", lambda col_l: f"=PERCENTILE({col_l}{data_start}:{col_l}{data_end},0.75)"),
        ("Mediana inter-barrial", lambda col_l: f"=MEDIAN({col_l}{data_start}:{col_l}{data_end})"),
        ("Percentil 25", lambda col_l: f"=PERCENTILE({col_l}{data_start}:{col_l}{data_end},0.25)"),
        ("Mínimo zonal", lambda col_l: f"=MIN({col_l}{data_start}:{col_l}{data_end})"),
    ]
    stat_fill = PatternFill("solid", fgColor=SUBHEADER_FILL)
    for idx, (label, fn) in enumerate(stats_defs):
        r = start_row + idx
        is_first, is_last = idx == 0, idx == len(stats_defs) - 1
        bdr = Border(
            top=ACCENT_BOTTOM if is_first else CARD_SIDE,
            bottom=DOUBLE_BOTTOM if is_last else CARD_SIDE,
            left=CARD_SIDE,
            right=CARD_SIDE,
        )
        for c in range(1, 9):
            cell = ws.cell(row=r, column=c)
            cell.fill = stat_fill
            cell.border = bdr
            cell.font = _font(10, bold=(label == "Mediana inter-barrial" or c == 1), color="1C1917")
            cell.alignment = Alignment(horizontal="right" if c >= 3 else "left", vertical="center")
        ws.cell(row=r, column=1, value=label)
        ws.cell(row=r, column=2, value=primary_cur)
        if is_first:
            cnt = ws.cell(row=r, column=3, value=f"=SUM(C{data_start}:C{data_end})")
            cnt.number_format = "#,##0"
        for c, col_l in ((4, "D"), (5, "E"), (6, "F"), (7, "G"), (8, "H")):
            if primary_cur != "ARS" and c == 5:
                continue
            fcell = ws.cell(row=r, column=c, value=fn(col_l))
            fcell.number_format = fmt
        ws.row_dimensions[r].height = 21
    return start_row + len(stats_defs) + 1


def _write_deals_table(ws, start_row: int, deals: list[dict[str, Any]]) -> None:
    if not deals:
        return
    title = ws.cell(row=start_row, column=1, value="Top oportunidades detectadas (menor $/m² frente a su propia zona)")
    title.font = _font(12, bold=True, color="C2410C")
    hdr_row = start_row + 1
    headers = [(1, "Rank · Zona"), (2, "Amb."), (3, "m²"), (4, "Aviso (abrir)"),
               (6, "Total c/expensas"), (7, "Precio por m²"), (8, "Vs. mediana zona")]
    ws.merge_cells(start_row=hdr_row, start_column=4, end_row=hdr_row, end_column=5)
    ws.cell(row=hdr_row, column=5).fill = PatternFill("solid", fgColor=FINANCE_FILL)
    for c, h in headers:
        cell = ws.cell(row=hdr_row, column=c, value=h)
        cell.font = _font(10, bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=FINANCE_FILL)
        cell.alignment = Alignment(horizontal="right" if c >= 6 else ("center" if c in (2, 3) else "left"), vertical="center")
    ws.row_dimensions[hdr_row].height = 26
    for idx, d in enumerate(deals, start=1):
        r = hdr_row + idx
        row = d["row"]
        cur = row.get("moneda")
        fmt = '"US$" #,##0' if cur == "USD" else '"$" #,##0'
        tot = (row["precio"] + (row.get("expensas") or 0)) if row.get("_sum") and row.get("precio") else row.get("precio")
        amb_s = f"{row.get('ambientes')} amb" if row.get("ambientes") else "—"
        m2_s = f"{round(row['m2'])} m²"
        vals = [(1, f"#{idx} · {d['zone']}"), (2, amb_s), (3, m2_s), (4, row.get("titulo")),
                (6, tot), (7, d["ppm2"]), (8, d["delta"])]
        fill = PatternFill("solid", fgColor=ZEBRA_FILL if idx % 2 == 0 else "FFFFFF")
        ws.merge_cells(start_row=r, start_column=4, end_row=r, end_column=5)
        c5 = ws.cell(row=r, column=5)
        c5.fill, c5.border = fill, CARD_BORDER
        for c, val in vals:
            cell = ws.cell(row=r, column=c, value=val)
            cell.font = BASE_FONT
            cell.fill = fill
            cell.border = CARD_BORDER
            cell.alignment = Alignment(horizontal="right" if c >= 6 else ("center" if c in (2, 3) else "left"), vertical="center")
            if c in (6, 7) and val is not None:
                cell.number_format = fmt
            elif c == 8:
                cell.number_format = '+0.0%;-0.0%;"0.0%"'
                if d["delta"] <= DEAL_MAX:
                    cell.font = _font(10, bold=True, color="166534")
                    cell.fill = PatternFill("solid", fgColor="DCFCE7")
        if row.get("_link"):
            tcell = ws.cell(row=r, column=4)
            tcell.hyperlink = row["_link"]
            tcell.font = LINK_FONT
        ws.row_dimensions[r].height = 22


def _add_summary_charts(ws, top: int, summary_rows: list[list[Any]]) -> None:
    if not summary_rows:
        return
    primary_cur = summary_rows[0][1]
    # Las filas vienen con la moneda principal primero: el bloque contiguo es el de todas sus zonas
    contiguous = 0
    for row in summary_rows[:MAX_CHART_ZONES]:
        if row[1] == primary_cur and row[3] is not None:
            contiguous += 1
        else:
            break
    if contiguous < 1:
        return
    end_row = top + contiguous
    cats = Reference(ws, min_col=1, min_row=top + 1, max_row=end_row)

    c1 = BarChart()
    c1.type = "col"
    c1.grouping = "clustered"
    c1.overlap = -15
    c1.title = f"Mediana de Precio y Total ({primary_cur}) por Zona"
    c1.y_axis.title = primary_cur
    c1.x_axis.delete = False
    c1.y_axis.delete = False
    c1.y_axis.majorGridlines = None
    c1.y_axis.scaling.min = 0
    if c1.legend is not None:
        c1.legend.position = "b"
    max_col = 5 if primary_cur == "ARS" and any(r[4] is not None for r in summary_rows[:contiguous]) else 4
    c1.add_data(Reference(ws, min_col=4, max_col=max_col, min_row=top, max_row=end_row), titles_from_data=True)
    c1.set_categories(cats)
    c1.width, c1.height = 15.8, 9.2
    if c1.series:
        c1.series[0].graphicalProperties.solidFill = "EA580C"
    if len(c1.series) > 1:
        c1.series[1].graphicalProperties.solidFill = "292524"
    ws.add_chart(c1, "J24")

    if any(r[5] is not None for r in summary_rows[:contiguous]):
        c2 = BarChart()
        c2.type = "bar"
        c2.title = f"Mediana de Precio por m² ({primary_cur}) por Zona"
        c2.legend = None
        c2.x_axis.delete = False
        c2.y_axis.delete = False
        c2.y_axis.majorGridlines = None
        c2.y_axis.scaling.min = 0
        c2.add_data(Reference(ws, min_col=6, max_col=6, min_row=top, max_row=end_row), titles_from_data=True)
        c2.set_categories(cats)
        c2.width, c2.height = 15.8, 8.8
        if c2.series:
            c2.series[0].graphicalProperties.solidFill = "0F766E"
        ws.add_chart(c2, "J43")


def _write_summary(ws, rows: list[dict[str, Any]], stats: dict[str, int], kind: str = "alquileres") -> None:
    _fit_landscape(ws, fit_width=True)
    ws.views.sheetView[0].showGridLines = False
    banner_fill = PatternFill("solid", fgColor=NAVY_FILL)
    for r in (1, 2):
        for c in range(1, 12):
            cell = ws.cell(row=r, column=c)
            cell.fill = banner_fill
            if r == 2:
                cell.border = Border(bottom=NAVY_BOTTOM)
    ws["A1"] = f"Radar de {kind} · datos de Zonaprop"
    ws["A1"].font = _font(14, bold=True, color="FFFFFF")
    ws["A1"].alignment = Alignment(vertical="center")
    stamp = datetime.now(UTC).astimezone().strftime("%d/%m/%Y %H:%M")
    ws["A2"] = f"Relevado el {stamp} · medianas por zona (se comparan con al menos {MIN_ZONE_N} avisos)"
    ws["A2"].font = _font(10, color="F5D0BA")
    ws.row_dimensions[1].height = 26
    ws.row_dimensions[2].height = 20

    srows = _summary_rows(rows)
    kpis = [
        (1, "Avisos publicados", stats["total"] - stats["ya_no_publicados"]),
        (3, "Nuevos en esta corrida", stats["nuevos"]),
        (5, "Dados de baja (conservados)", stats["ya_no_publicados"]),
        (7, "Zonas activas", len(srows)),
    ]
    ws.row_dimensions[4].height = 18
    ws.row_dimensions[5].height = 26
    kpi_fill = PatternFill("solid", fgColor=CARD_FILL)
    for col_start, label, val in kpis:
        for rr in (4, 5):
            for cc in (col_start, col_start + 1):
                cell = ws.cell(row=rr, column=cc)
                cell.fill = kpi_fill
                cell.border = CARD_BORDER
        lbl = ws.cell(row=4, column=col_start, value=label)
        lbl.font = _font(9, bold=True, color="57504A")
        num_c = ws.cell(row=5, column=col_start, value=val)
        num_c.font = _font(15, bold=True, color="C2410C")
        num_c.number_format = "#,##0"

    note = ws.cell(row=6, column=1, value="Panorama de mercado por zona (medianas sobre avisos publicados con precio válido):")
    note.font = _font(9, italic=True, color="78716C")
    headers = ["Zona", "Moneda", "Avisos", "Mediana precio", "Mediana total con expensas", "Mediana precio por m²",
               "Precio mínimo", "Precio máximo"]
    top = 7
    ws.row_dimensions[top].height = 28
    for i, header in enumerate(headers, start=1):
        cell = ws.cell(row=top, column=i, value=header)
        cell.font = _font(10, bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=NAVY_FILL)
        cell.border = Border(bottom=NAVY_BOTTOM)
        cell.alignment = Alignment(horizontal="right" if i >= 3 else "left", vertical="center", wrap_text=True)

    for idx, values in enumerate(srows):
        r = top + 1 + idx
        fmt = '"US$" #,##0;("US$" #,##0);"-"' if values[1] == "USD" else '"$" #,##0;("$" #,##0);"-"'
        fill = PatternFill("solid", fgColor=ZEBRA_FILL if idx % 2 else "FFFFFF")
        for c, value in enumerate(values, start=1):
            cell = ws.cell(row=r, column=c, value=csv_safe(value))
            cell.font = _font(10, bold=(c == 1), color="0F172A")
            cell.fill = fill
            cell.border = CARD_BORDER
            cell.alignment = Alignment(horizontal="right" if c >= 3 else "left", vertical="center")
            if c == 3:
                cell.number_format = "#,##0" if values[2] >= MIN_ZONE_N else '#,##0" (pocos avisos)"'  # sin n, no se compara
            elif c >= 4:
                cell.number_format = fmt
        ws.row_dimensions[r].height = 22

    for col, width in zip("ABCDEFGH", (26, 11, 18, 17, 24, 21, 16, 16), strict=True):
        ws.column_dimensions[col].width = width
    method = Comment(
        "Fuente: Zonaprop (/rplis-api/postings). Se excluyen avisos dados de baja y precios dudosos ($1). "
        "Convención de color: Azul = tu carga manual; Negro = fórmula en hoja; Verde = vínculo entre hojas.",
        "zonaprop-mcp",
    )
    method.width, method.height = 340, 95
    ws["A7"].comment = method
    primary_cur = srows[0][1] if srows else None
    primary_rows = 0
    for row in srows:
        if row[1] == primary_cur and row[3] is not None:
            primary_rows += 1
        else:
            break
    _write_live_panel(ws, top, max(MAX_ROWS_VALIDATED, len(rows) + 1), primary_cur)
    next_row = _write_benchmark_block(ws, top + len(srows) + 2, top + 1, primary_rows, primary_cur)
    _write_deals_table(ws, next_row + 1, _top_deals(rows, primary_cur))
    _add_summary_charts(ws, top, srows)


HELP_LINES = [
    ("Guía de lectura y seguimiento · datos de Zonaprop", True),
    ("", False),
    ("1. Navegación y links directos (hoja Avisos): tocá 'Aviso (abrir)' para ir a la publicación en Zonaprop, "
     "'Mapa / Street View' para abrir Google Maps (el comentario de celda trae el link directo a Street View 360°) "
     "o 'WhatsApp publicado' para escribirle al anunciante.", False),
    ("2. Tus columnas editables (encabezado terracota suave, texto azul): Estado, Guardado, Visita, "
     "Puntaje (1 a 5) y Notas. Usá las listas desplegables para llevar tu embudo de visitas. Podés agregar tus propias columnas "
     "a la derecha de la tabla (hasta 20, como texto): se conservan al actualizar.", False),
    ("3. Lectura rápida de oportunidades ('Vs. Zona (%)'): compara el precio por m² del aviso contra la mediana de su zona y "
     f"moneda, calculada con los avisos de esta búsqueda (verde ≤ -10 % oportunidad; coral ≥ +15 % caro). "
     f"Con menos de {MIN_ZONE_N} avisos en la zona, o sin precio o m², queda vacío. "
     "'Subte más cercano' mide la distancia en línea recta, no el recorrido.", False),
    ("4. Colores automáticos por estado: celeste Contactado, ámbar Visita agendada, verde Visitado, gris tachado Descartado. "
     "La visita de los próximos 7 días se resalta y 'Visita agendada' sin fecha sale en rojo. "
     "Guardado y los 14 atributos resaltan Sí en verde y No en rojo.", False),
    ("5. Fórmulas vivas: Total con expensas, Precio por m² y Vs. Zona (%) se recalculan solos si editás precio, expensas o m². "
     "La mediana de la zona (columna oculta) se fija en cada corrida. Si el precio está en USD y las expensas en ARS, "
     "el total queda vacío para no mezclar monedas.", False),
    ("6. Evidencia textual en atributos: los 14 atributos están agrupados (botón + del encabezado) y plegados salvo los que "
     "pediste. Pasá el mouse sobre una celda con triangulito para leer la frase exacta del aviso que confirma o niega "
     "Balcón, Mascotas, etc.", False),
    ("7. Tablero (hoja Resumen): combina el panel 'Tu seguimiento en vivo' (fórmulas conectadas a tus estados, "
     "guardados y filtros), las medianas por zona, el Top 10 de oportunidades y dos gráficos comparativos.", False),
    ("8. Actualizaciones sin perder tu trabajo: al volver a correr la búsqueda sobre este mismo archivo, tus estados, "
     "fechas, puntajes, notas y columnas propias se conservan por ID aunque hayas ordenado o filtrado las filas.", False),
    ("9. 'A verificar' junto a Novedad: lo que conviene chequear a mano antes de contactar (precio a consultar, expensas sin "
     "declarar o mal cargadas, ubicación dudosa, posible duplicado de otro aviso). Se regenera en cada corrida.", False),
    ("", False),
    ("Seguridad: los textos de avisos los escriben terceros; están saneados contra fórmulas ejecutables, pero confirmá siempre "
     "las condiciones antes de señar o contratar.", False),
]


def _write_help(ws, entry: tuple[float, float] = ENTRY_DEFAULT) -> None:
    _fit_landscape(ws, fit_width=True)
    ws.views.sheetView[0].showGridLines = False
    ws.column_dimensions["A"].width = 4
    ws.column_dimensions["B"].width = 122
    entry_line = (f"10. 'Para entrar (estimado)': lo que hay que tener para firmar = primer mes (alquiler + expensas "
                  f"declaradas) + {_months_text(entry[0], 'depósito')} + {_months_text(entry[1], 'comisión')}. Es un "
                  "estimado con esos supuestos (se eligen al exportar); no incluye seguro de caución, sellados ni "
                  "mudanza. Confirmá las condiciones con quien publica.", False)
    lines = [*HELP_LINES[:-2], entry_line, *HELP_LINES[-2:]]
    for i, (line, is_title) in enumerate(lines, start=2):
        cell = ws.cell(row=i, column=2, value=line)
        if is_title:
            cell.font = _font(14, bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor=NAVY_FILL)
            cell.border = Border(bottom=NAVY_BOTTOM)
            cell.alignment = Alignment(vertical="center")
            ws.row_dimensions[i].height = 30
        elif line:
            cell.font = _font(10, color="1E293B")
            cell.fill = PatternFill("solid", fgColor=CARD_FILL if i % 2 else "FFFFFF")
            cell.border = CARD_BORDER
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            ws.row_dimensions[i].height = 34
        else:
            ws.row_dimensions[i].height = 10


def _fill_zone_medians(rows: list[dict[str, Any]], medians: dict[str, float]) -> None:
    """Escribe en cada fila vigente la mediana de su (moneda, zona): el valor que usa `Vs. Zona (%)`."""
    for row in rows:
        skip = row.get("novedad") == GONE or row.get("_bad")
        row["zona_med"] = None if skip else medians.get(f"{row.get('moneda')}:{_row_zone(row)}")


def export_tracker(items: list[dict[str, Any]], path: str, previous: str | None = None,
                   need: Iterable[str] = (), entry: tuple[float, float] = ENTRY_DEFAULT) -> dict[str, int]:
    """Escribe el Excel de seguimiento en `path` y devuelve {"nuevos", "actualizados", "ya_no_publicados", "total"}.

    `need`: atributos pedidos con --need; el resto de los 14 queda plegado.
    `entry`: (meses de depósito, meses de comisión) para la columna "Para entrar (estimado)".
    """
    fresh, ids, unique = [], set(), []
    for item in items:
        row = _row_from_item(item)
        row["entrada"] = entry_cost(item, *entry)
        rid = _row_id(row)
        if rid is None or rid in ids:
            continue
        ids.add(rid)
        fresh.append(row)
        unique.append(item)
    extras: list[str] = []
    if previous and os.path.exists(previous):
        previous_rows, extras = _read_previous(previous)
        rows, stats = _merge(fresh, previous_rows)
    else:
        rows, stats = fresh, {"nuevos": len(fresh), "actualizados": 0, "ya_no_publicados": 0, "total": len(fresh)}
    _fill_zone_medians(rows, zone_medians(unique))
    kind = kind_of(unique)

    wb = Workbook()
    ws = wb.active
    ws.title = SHEET
    _write_listings(ws, rows, need, extras)
    ws_sum = wb.create_sheet(SUMMARY_SHEET)
    _write_summary(ws_sum, rows, stats, kind)
    _write_help(wb.create_sheet(HELP_SHEET), entry)
    wb.active = ws_sum
    wb.calculation.fullCalcOnLoad = True
    wb.properties.creator = "zonaprop-mcp"
    atomic_write(path, wb.save, backup=True)
    return stats
