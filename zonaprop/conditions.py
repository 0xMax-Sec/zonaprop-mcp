"""Condiciones del alquiler que el aviso dice explícitamente: ajuste, contrato, depósito, garantías, disponibilidad,
piso, ascensor y orientación. Es lo que Zonaprop no deja filtrar ni comparar.

    extract("Ajuste trimestral por ICL. Un mes de depósito. 4° piso al frente por ascensor.")
    -> {"ajuste_indice": "ICL", "ajuste_meses": 3, "deposito_meses": 1.0, "piso": 4, "ascensor": "si",
        "orientacion": "frente", "garantia": [], "evidence": {...}}

Sólo lo explícito: lo que no se dice no aparece. El texto es de terceros (no confiable): se recorta a MAX_TEXT, se
busca sobre una copia plegada (minúsculas, sin tildes, 1 a 1) con patrones de cuantificadores acotados, y la evidencia
es un recorte literal del original. Medido contra tests/fixtures/gold_conditions.jsonl (≥ 95 % por campo).
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from .attributes import MAX_TEXT, _fold

FIELDS = ("ajuste_indice", "ajuste_meses", "contrato_meses", "deposito_meses", "garantia", "disponible", "piso",
          "ascensor", "orientacion")
EVIDENCE_MAX = 120
RECENT_MONTHS = 3
_GAP = r"(?:(?!hasta\b)[a-z0-9]+:?\s+){0,4}?"   # hasta 4 palabras en el medio ("del alquiler: "), nunca "hasta"
_NUM = {"un": 1, "uno": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "doce": 12}
_FREQ = {"mensual": 1, "bimestral": 2, "trimestral": 3, "cuatrimestral": 4, "semestral": 6, "anual": 12}
_FREQ_RX = "(" + "|".join(_FREQ) + ")(?:es|mente)?"
_UPD = r"(?:ajust|actualiz|aument|increment|escalonam)[a-z]{0,10}\s*:?"
_MONTHS = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
           "noviembre", "diciembre")
_ORD = {"primer": 1, "primero": 1, "segundo": 2, "tercer": 3, "tercero": 3, "cuarto": 4, "quinto": 5, "sexto": 6,
        "septimo": 7, "octavo": 8, "noveno": 9, "decimo": 10}
_NUMW = r"(?<![a-z0-9])(\d{1,2}|un|uno|una|dos|tres|cuatro|cinco|seis|doce)(?:\s+\(\d{1,2}\))?"


_rx = re.compile

INDEX_RX = (
    # sin límite de palabra a la derecha: es común "ipcmes de depósito" (renglones pegados)
    ("ICL", _rx(r"(?<![a-z])icl|(?<![a-z])i\.\s?c\.\s?l\b|indice\s+(?:de\s+)?contratos?\s+de\s+locacion")),
    ("IPC", _rx(r"(?<![a-z])ipc|(?<![a-z])i\.\s?p\.\s?c\b|indice\s+de\s+precios\s+al\s+consumidor"
                r"|(?:segun|por)\s+(?:la\s+)?inflacion")),
    ("CASA_PROPIA", _rx(r"\bcasa\s+propia\b")),
    ("otro", _rx(_UPD + r"\s+" + _GAP + r"(?:por|segun|con)\s+(?:indice\s+)?(?:cer|uva|cvs|ripte|dolar)\b")),
)
FREQ_RX = (  # en orden de confianza: gana el primero que aparece, no el que está antes en el texto
    _rx(_UPD + r"\s+" + _GAP + _FREQ_RX + r"\s+(?:por\s+|segun\s+|con\s+)?(?:el\s+)?(?:indice\s+)?(?:icl|ipc)"),
    _rx(_UPD + r"\s+" + _GAP + _FREQ_RX),
    _rx(r"(?<![a-z])(?:icl|ipc)\s+" + _GAP + _FREQ_RX),
    _rx(r"\b" + _FREQ_RX + r"\s+" + _GAP + r"(?:icl|ipc)\b"),
)
EVERY_RX = _rx(_UPD + r"\s+" + _GAP + r"cada\s+" + _NUMW + r"\s+mes")
CONTRACT_RX = (
    _rx(r"contrato\s+" + _GAP + r"(?:de|por|a)\s+" + _NUMW + r"\s+(ano|mes)"),
    _rx(r"contrato\s*:?\s*" + _NUMW + r"\s+(ano|mes)"),
    _rx(_NUMW + r"\s+(ano|mes)[a-z]{0,2}\s+de\s+contrato"),
    _rx(r"alquil[a-z]{0,5}\s+(?:es\s+)?(?:por\s+|a\s+)?" + _NUMW + r"\s+(ano|mes)"),
    _rx(r"contrato\s+()(anual)"),
    _rx(r"plazo\s*:?\s*" + _GAP + _NUMW + r"\s+(ano|mes)"),
)
HALF_AFTER_RX = _rx(r"(?:es)?\s+y\s+medio\b")
DEPOSIT_NONE_RX = _rx(r"\bsin\s+deposito\b")
DEPOSIT_HALF_RX = _rx(r"\bmes\s+y\s+medio\s+(?:de\s+)?deposito|deposito\s*:?\s*(?:de\s+)?(?:un\s+)?mes\s+y\s+medio")
_DEP_N = r"(?<![0-9])(\d(?:[.,]5)?|\b(?:un|uno|dos|tres))"
DEPOSIT_RX = (
    _rx(_DEP_N + r"\s+mes(?:es)?\s+(?:de\s+)?deposito"),
    _rx(r"deposito\s*:?\s*(?:(?:en|de)\s+(?:garantia|seguridad)\s*[:,]?\s*)?(?:de\s+|equivalente\s+a\s+)?"
        + _DEP_N + r"\s+mes"),
    _rx(r"()mes\s+de\s+deposito"),
)
GUARANTEE_RX = (
    # sin límite de palabra a la derecha: los renglones vienen pegados ("propietariaContrato"). La terminación es
    # opcional y sólo sirve para que la evidencia muestre la palabra entera.
    ("propietaria", _rx(r"(?:garantias?|gtia\.?)(?:\s+(?:[a-z]+\s+){0,3}?)?(?:(?:propietari|propiertari|propietati)[ao]?s?"
                         r"|inmueble|propiedad|caba|capital)|propietaria\s+(?:en|de)\s+(?:caba|capital)|(?:inmueble|propiedad)\s+(?:de|en)\s+garantia"
                         r"|(?:propiedad|inmueble)\s+(?:[a-z]+\s+){0,2}?como\s+garantia|propiedad\s+de\s+(?:un\s+)?familiar"
                         r"|garante\s+(?:[a-z]+\s+){0,2}?(?:caba|capital|propietario|propiedad)"
                         r"|titulo\s+de\s+propiedad\s+(?:[a-z]+\s+){0,3}?garant")),
    ("caucion", _rx(r"caucion|seguros?\s+de\s+cancion")),   # "canción": autocorrector
    ("recibos", _rx(r"recibos?\s+de\s+(?:sueldo|haberes|ingresos)|relacion\s+de\s+dependencia|garantia\s+laboral"
                     r"|ingresos\s+(?:formales\s+)?(?:comprobables|demostrables|verificables)|certificaciones\s+laborales"
                     r"|(?:demostra|certifica|acredita|justifica|comproba)[a-z]+\s+(?:de\s+)?(?:ingresos|haberes)"
                     r"|presentar\s+ingresos|(?:ingresos|recibos)\s+(?:que\s+)?(?:dupliqu|tripliqu)")),
    ("otra", _rx(r"aval\s+bancario|\ba?fianza|garantia\s+bancaria|garantia\s?ya\b|finaer|hoggax")),
)
# Finaer, Hoggax, Garantía Ya... nombrados a continuación de "caución" son quién emite esa caución, no otra garantía.
# Cada palabra es `[a-z]+` y cada separador `[^a-z0-9]{1,4}`: no se solapan, así que no hay backtracking explosivo
# (con `[a-z.]+` y el punto también como separador, "caución" + 30 puntos no terminaba: review de capa 2).
_WORD_SEP = r"[a-z]+[^a-z0-9]{1,4}"
_BRAND = r"(?:finaer|hoggax|garantia\s?ya|fianza)"
CAUCION_BRANDS_RX = _rx(r"caucion[^a-z0-9]{0,4}(?:" + _WORD_SEP + r"){0,8}?" + _BRAND
                        + r"(?:[^a-z0-9]{1,4}(?:" + _WORD_SEP + r"){0,6}?" + _BRAND + r"){0,3}")
NO_OWNER_RX = _rx(r"\b(?:sin|no\s+(?:se\s+)?acept[a-z]{1,4})\s+garantia\s+propietaria"
                  r"|\bno\s+(?:se\s+)?(?:requiere|pide|necesita)[a-z]{0,2}\s+garantia")
_NEG = r"(?:\bno\b|\bsin\b|\bni\b)\s+(?:se\s+)?(?:acept[a-z]{0,5}\s+|admit[a-z]{0,5}\s+|tom[a-z]{0,5}\s+)?(?:seguros?\s+de\s+)?"
NO_CAUCION_RX = _rx(_NEG + r"caucion")
NO_OTHER_RX = _rx(r"\b(?:no|sin|ni)\s+(?:[a-z]+\s+){0,2}?(?:garantias?\s+bancarias?|aval(?:es)?\s+bancarios?|a?fianza[a-z]*)")
NOW_RX = _rx(r"\bdisponib[a-z]+\s+(?:ya\b|hoy\b|inmediat[a-z]+|de\s+inmediato)|\b(?:entrega|ocupacion|posesion|ingreso)"
             r"\s+inmediat[ao]|\binmediata\s+(?:ocupacion|entrega|disponibilidad|posesion)|\bdisponibilidad\s+inmediata"
             r"|\blist[oa]\s+para\s+mudar(?:se|te)|\bmudarte\s+ya\b|\ba\s+partir\s+de\s+hoy\b"
             r"|\bingreso\s+(?:[a-z]+\s+){0,4}?de\s+inmediato|\bhabitar\s+de\s+inmediato")
_WHEN = (r"\b(?:disponib[a-z]+|a\s+partir|desde|ingreso|entrega|libre|se\s+desocupa|se\s+entrega"
         r"|a\s+(?:fines|mediados|principios|comienzos))\s*:?\s*")
_ABBR = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")
_MONTH_RX = "|".join(_MONTHS) + "|setiembre|" + "|".join(a + r"\b" for a in _ABBR)
DATE_RX = _rx(_WHEN + r"(?:(?!hasta\b)[a-z]+\s+){0,3}?(?:del?\s+)?(?:\d{1,2}[°o]?\s+(?:de\s+)?)?(" + _MONTH_RX + r")"
              r"(?:\s+(?:de\s+|del\s+)?(20\d{2}))?")
DATE_NUM_RX = _rx(_WHEN + r"(?:(?!hasta\b)[a-z]+\s+){0,2}?(?:del?\s+)?\d{1,2}\s*/\s*(\d{1,2})(?:\s*/\s*(\d{2,4}))?")
_SUF = r"(?:[°o]|er|ro|do|to|vo|mo|no|a|ta|va)?"   # "º" se pliega a "o": 5º -> "5o"
_ORD_RX = "|".join(_ORD)
FLOOR_RX = (  # gana la mención que aparece antes en el texto: el aviso suele empezar por la unidad
    _rx(r"(?<![a-z0-9])(\d{1,2})\.?\s?" + _SUF + r"\.?\s+(?:y\s+ultimo\s+)?piso\b"),
    _rx(r"\b(" + _ORD_RX + r")\s+piso\b"),
    _rx(r"\bpiso\s+(" + _ORD_RX + r")\b"),
    # "deptos por piso: 5" y "piso 7 y 8 en dúplex" no dicen en qué piso está
    _rx(r"(?<!por )(?<!semi)piso\s*:?\s*(?:n[o°]?\.?\s*)?(\d{1,2})" + _SUF
        + r"\b(?!\s*(?:amb|m2|mts|metros|dorm|%|y\s+\d|/\s*\d))"),
)
# La planta baja casi siempre es del edificio (cocheras, SUM, pileta): sólo cuenta si habla de la unidad.
GROUND_RX = _rx(r"\b(?:depto|departamento|unidad|ph|interno|ambientes?)\s+(?:[a-z]+\s+){0,3}?(?:en|por)\s+"
                r"(?:planta\s+baja|pb)\b|\b(?:planta\s+baja|pb)\s+(?:al\s+)?(?:frente|contrafrente|interno|con\s+patio)")
NO_LIFT_RX = _rx(r"\b(?:sin|no\s+(?:tiene|posee|hay|cuenta\s+con))\s+ascensor|\bpor\s+escaleras?\b")
LIFT_RX = _rx(r"\bascensor(?:es)?\b")
BACK_RX = _rx(r"(?<!jardin al )(?<!patio al )\bcontra\s?[/-]?\s?(?:frente|fte)|\bcfte\b")   # el jardín, no la unidad
FRONT_RX = _rx(r"(?<!patio )(?<!jardin )\bal\s+frente(?!\s+(?:a|al|del)\b|\s+de\s+(?!\d))"   # "de 42 m2" sí, "de la plaza" no
               r"|\b(?:vista|orientacion|ubicacion|disposicion)\s+(?:al\s+)?frente\b"
               r"|\bfrente\s+(?:con\s+(?:[a-z]+\s+)?balcon|y\s+contra\s?frente)|\bambientes?\s+frente\b(?!\s+(?:a|al|de|del)\b)")
_UNIT = r"(?:ubicacion|disposicion|vista|orientacion|depto|departamento|unidad|ambientes?|monoambiente)"
INNER_RX = _rx(r"\b" + _UNIT + r"\s+(?:es\s+)?intern[oa]\b|(?<!jardin )(?<!patio )(?<!balcon )\binterno\b"
               r"|(?<!balcon )(?<!balcon al )\blateral\b(?!\s*/)|\bpulmon\s+de\s+manzana\b|\ba\s+pulmon\b")


def _n(word: str) -> float | None:
    word = word.replace(",", ".")
    try:
        return _NUM[word] if word in _NUM else float(word)
    except ValueError:
        return None


def _first(patterns, folded: str) -> re.Match[str] | None:
    """Primer patrón que aparece: van ordenados del más confiable al menos."""
    return next((m for rx in patterns if (m := rx.search(folded))), None)


def _span(m: re.Match[str], original: str) -> str:
    return " ".join(original[m.start():m.end()].split())[:EVIDENCE_MAX]


def _update(folded: str) -> dict[str, tuple[Any, re.Match[str]]]:
    out: dict[str, tuple[Any, re.Match[str]]] = {}
    for name, rx in INDEX_RX:
        if m := rx.search(folded):
            out["ajuste_indice"] = (name, m)
            break
    if m := _first(FREQ_RX, folded):
        out["ajuste_meses"] = (_FREQ[m.group(1)], m)
    elif (m := EVERY_RX.search(folded)) and (n := _n(m.group(1))) and 1 <= n <= 12:
        out["ajuste_meses"] = (int(n), m)
    return out


def _contract_deposit(folded: str) -> dict[str, tuple[Any, re.Match[str]]]:
    out: dict[str, tuple[Any, re.Match[str]]] = {}
    if (m := _first(CONTRACT_RX, folded)) and (n := 1 if m.group(2) == "anual" else _n(m.group(1))):
        months = int(n * 12) if m.group(2) in ("ano", "anual") else int(n)
        if 6 <= months <= 60:
            out["contrato_meses"] = (months, m)
    if m := DEPOSIT_NONE_RX.search(folded):
        out["deposito_meses"] = (0.0, m)
    elif m := DEPOSIT_HALF_RX.search(folded):
        out["deposito_meses"] = (1.5, m)
    elif m := _first(DEPOSIT_RX, folded):
        n = _n(m.group(1)) if m.group(1) else 1.0
        if n is not None and HALF_AFTER_RX.match(folded, m.end()):  # "un mes y medio"
            n += 0.5
        if n is not None and n <= 6:
            out["deposito_meses"] = (float(n), m)
    return out


def _available(folded: str, ref: date) -> tuple[str, re.Match[str]] | None:
    now = NOW_RX.search(folded)
    if m := DATE_RX.search(folded):
        name = "septiembre" if m.group(1) == "setiembre" else m.group(1)
        month = (_MONTHS.index(name) if name in _MONTHS else _ABBR.index(name)) + 1
        year = int(m.group(2)) if m.group(2) else None
    elif (m := DATE_NUM_RX.search(folded)) and 1 <= int(m.group(1)) <= 12:
        month = int(m.group(1))
        year = (int(m.group(2)) % 100 + 2000) if m.group(2) else None
    else:
        return ("inmediata", now) if now else None
    if year is None and 0 < (ref.month - month) % 12 <= RECENT_MONTHS:
        # "a partir del 25 de octubre" leído a fines de noviembre: esa fecha ya pasó, no es un dato a futuro
        return ("inmediata", now) if now else None
    if year is None:  # sin año: la próxima vez que cae ese mes
        year = ref.year + (month < ref.month)
    return f"{year:04d}-{month:02d}", m


def _building(folded: str) -> dict[str, tuple[Any, re.Match[str]]]:
    out: dict[str, tuple[Any, re.Match[str]]] = {}
    hits = [m for rx in FLOOR_RX if (m := rx.search(folded))]
    if m := min(hits, key=lambda h: h.start(), default=None):
        n = _ORD.get(m.group(1)) or int(m.group(1))
        if n <= 60:
            out["piso"] = (n, m)
    elif m := GROUND_RX.search(folded):
        out["piso"] = (0, m)
    if m := NO_LIFT_RX.search(folded):
        out["ascensor"] = ("no", m)
    elif m := LIFT_RX.search(folded):
        out["ascensor"] = ("si", m)
    front, back = FRONT_RX.search(folded), BACK_RX.search(folded)
    if front:
        out["orientacion"] = ("frente", front)
    elif back:
        out["orientacion"] = ("contrafrente", back)
    elif m := INNER_RX.search(folded):
        out["orientacion"] = ("interno", m)
    return out


def extract(text: str | None, ref: date | None = None) -> dict[str, Any]:
    """Condiciones explícitas del texto (título + descripción). `ref`: fecha de referencia para "desde marzo"."""
    # Espacios colapsados antes de buscar: con miles de espacios seguidos los `\s+` encadenados se vuelven cuadráticos.
    original = " ".join((text or "")[:MAX_TEXT].split())
    folded = _fold(original)
    found = {**_update(folded), **_contract_deposit(folded), **_building(folded)}
    if when := _available(folded, ref or date.today()):
        found["disponible"] = when
    plain = CAUCION_BRANDS_RX.sub(lambda m: "caucion" + " " * (len(m.group()) - 7), folded)  # misma longitud
    plain = NO_OTHER_RX.sub(lambda m: " " * len(m.group()), plain)   # "ni garantía bancaria", "no se aceptan fianzas"
    guarantees = [(name, m) for name, rx in GUARANTEE_RX if (m := rx.search(plain))]
    if NO_CAUCION_RX.search(folded):
        guarantees = [g for g in guarantees if g[0] != "caucion"]
    if NO_OWNER_RX.search(folded):
        guarantees = [g for g in guarantees if g[0] != "propietaria"]
    out: dict[str, Any] = {key: value for key, (value, _) in found.items()}
    out["garantia"] = [name for name, _ in guarantees]
    out["evidence"] = {key: _span(m, original) for key, (_, m) in found.items()}
    if guarantees:
        out["evidence"]["garantia"] = _span(guarantees[0][1], original)
    return out
