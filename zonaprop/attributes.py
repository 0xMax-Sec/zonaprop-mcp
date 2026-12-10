"""Detector de atributos de un aviso a partir de su texto (título + descripción).

Los filtros del sitio son binarios: sólo incluyen lo que el anunciante tildó. Acá cada atributo queda en tres
estados ("si" / "no" / "?") con la frase que lo prueba, para poder pedir, por ejemplo, "excluí sólo los que dicen
que NO aceptan mascotas".

Cómo decide, por atributo:

1. **Negaciones primero.** Una palabra clave precedida por una partícula negativa ("no se aceptan", "no apto",
   "no cuenta con", "sin", "s/", "ni") o seguida de ": no", o una negación propia del atributo
   ("mascotas prohibidas", "destino vivienda única") → "no".
2. **Afirmaciones.** Frases fuertes (siempre cuentan) y débiles (se anulan si el contexto cercano las veta:
   "terraza" del edificio, "pileta" de cocina, "cochera" a una cuadra...) → "si".
3. **Negaciones blandas.** Sólo cuentan si no hubo afirmación ("preinstalación para aire", "corredor
   responsable" para dueño directo, "sólo garantía propietaria" para caución) → "no".
4. Si nada aplica → "?" (el aviso no dice nada).

El texto es del anunciante y no es confiable: sólo se le aplican expresiones regulares precompiladas y acotadas
(sin cuantificadores anidados sobre texto libre), se recorta a ``MAX_TEXT`` caracteres y la evidencia devuelta
se limpia de caracteres de control y se acota a ``EVIDENCE_MAX`` caracteres.
"""
from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Literal, TypedDict

AttrValue = Literal["si", "no", "?"]
Source = Literal["texto", "sitio", "ambos", "conflicto"]
Mode = Literal["si", "si_o_desconocido", "no_descartar", "no_confirmado"]


class Attr(TypedDict):
    value: AttrValue          # "?" = el aviso no dice nada
    source: Source | None
    evidence: str | None      # fragmento (≤ 160 caracteres) del texto que lo prueba


ATTRIBUTES: dict[str, str] = {
    "balcon": "Balcón",
    "terraza": "Terraza propia",
    "mascotas": "Acepta mascotas",
    "aire": "Aire acondicionado",
    "cochera": "Cochera",
    "dueno_directo": "Dueño directo",
    "apto_profesional": "Apto profesional",
    "amoblado": "Amoblado",
    "luminoso": "Luminoso",
    "pileta": "Pileta",
    "seguridad": "Seguridad / encargado",
    "lavadero": "Lavadero",
    "apto_credito": "Apto crédito",
    "seguro_caucion": "Acepta seguro de caución",
}

MODES: tuple[str, ...] = ("si", "si_o_desconocido", "no_descartar", "no_confirmado")
# Claves de `site` que usa el corpus / el servicio con otro nombre.
SITE_ALIASES = {"dueno": "dueno_directo"}
EVIDENCE_MAX = 160
MAX_TEXT = 20_000

# ---------------------------------------------------------------------------------------------------------------
# Normalización: minúsculas, sin tildes, espacios colapsados, con mapa de posiciones al texto original.
# ---------------------------------------------------------------------------------------------------------------


def _fold_char(ch: str) -> str:
    """Un carácter -> exactamente un carácter (minúscula y sin diacríticos), para conservar las posiciones."""
    if unicodedata.category(ch)[0] in "CZ":
        return " "
    low = ch.lower()
    base = "".join(c for c in unicodedata.normalize("NFKD", low) if not unicodedata.combining(c))
    if len(base) == 1:
        return base
    return low if len(low) == 1 else ch


def _build_fold_table() -> dict[int, str]:
    ranges = (range(0x00, 0x250), range(0x1E00, 0x1F00), range(0x2000, 0x2070), range(0x3000, 0x3001))
    table = {}
    for rng in ranges:
        for cp in rng:
            folded = _fold_char(chr(cp))
            if folded != chr(cp):
                table[cp] = folded
    table.update({0xFEFF: " ", 0x200B: " "})
    return table


_FOLD = _build_fold_table()
_NOT_PRINTABLE_ASCII = re.compile(r"[^\x20-\x7e]")


def _fold_sub(m: re.Match[str]) -> str:
    ch = m.group()
    return _FOLD.get(ord(ch), ch)


def _fold(text: str) -> str:
    """Plegado 1 a 1. Camino rápido: lower() en C y tabla sólo para lo que no es ASCII imprimible."""
    low = text.lower()
    if len(low) != len(text):   # p. ej. "İ" -> 2 caracteres: se pliega carácter por carácter
        return text.translate(_FOLD)
    return _NOT_PRINTABLE_ASCII.sub(_fold_sub, low)


# Caracteres de control / formato / separadores invisibles que no deben salir en la evidencia.
# Incluye los "tag characters" (U+E0000–E007F) y U+061C / U+180E: sirven para esconder texto (ASCII smuggling).
_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f\u00ad\u061c\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f"
                      "\ufeff\ufff9-\ufffb\U000e0000-\U000e007f]")

# Palabras pegadas antes de una negación: "2027no se aceptan", "ventiladorno acepta", "mascotasno apto".
_GLUE = re.compile(
    r"(?<=[a-z0-9])no\s(?=(?:se\s|es\s)?(?:acept|admit|permit|apt[oa]s?\b|incluye|tiene|posee|cuenta\scon|hay\b|dispone))"
)
_GLUE_ONLY_AFTER_DIGIT = ("tiene", "posee", "cuenta", "hay", "dispone")
# Palabras que terminan en "no" y pueden ir seguidas de "acepta / apto / incluye ..." sin que haya negación.
_KEEP_NO = frozenset({
    "ano", "bano", "dueno", "duena", "inquilino", "uno", "alguno", "ninguno", "plano", "entorno", "contorno",
    "retorno", "adorno", "bueno", "pleno", "moderno", "destino", "terreno", "horno", "invierno", "verano", "interno",
    "externo", "alterno", "eterno", "gobierno", "mano", "piano", "sano", "lleno", "sereno", "ameno", "estreno",
    "pequeno", "diseno", "sueno", "vecino", "camino", "termino", "chino", "fino", "otono", "alumno", "humano",
    "urbano", "cercano", "lejano", "mediano", "temprano", "argentino", "porteno",
})


def _split_points(norm: str) -> list[int]:
    points = []
    for m in _GLUE.finditer(norm):
        p = m.start()
        token = norm[norm.rfind(" ", 0, p) + 1:p + 2]
        follow = norm[m.end():m.end() + 8]
        after_digit = norm[p - 1].isdigit()
        if after_digit or (token not in _KEEP_NO and not follow.startswith(_GLUE_ONLY_AFTER_DIGIT)):
            points.append(p)
    return points


class _OffsetMap:
    """Traduce posiciones del texto normalizado a posiciones del original (por token: el plegado es 1 a 1)."""

    __slots__ = ("norm_starts", "orig_starts")

    def __init__(self, norm_starts: list[int], orig_starts: list[int]) -> None:
        self.norm_starts = norm_starts
        self.orig_starts = orig_starts

    def orig(self, pos: int) -> int:
        i = max(0, bisect_right(self.norm_starts, pos) - 1)
        if not self.orig_starts:
            return pos
        return self.orig_starts[i] + (pos - self.norm_starts[i])


def _apply_splits(tokens: list[str], starts: list[int], norm_starts: list[int], points: list[int]) -> None:
    """Parte en su lugar los tokens en las posiciones `points` del texto normalizado ("2027no" -> "2027", "no")."""
    for p in reversed(points):
        i = bisect_right(norm_starts, p) - 1
        k = p - norm_starts[i]
        tok = tokens[i]
        tokens[i:i + 1] = [tok[:k], tok[k:]]
        starts[i:i + 1] = [starts[i], starts[i] + k]


def _join(tokens: list[str]) -> tuple[str, list[int]]:
    norm_starts, pos = [], 0
    for tok in tokens:
        norm_starts.append(pos)
        pos += len(tok) + 1
    return " ".join(tokens), norm_starts


def _normalize(text: str) -> tuple[str, _OffsetMap]:
    """Devuelve (texto normalizado, mapa de posiciones al texto `text`)."""
    folded = _fold(text)
    tokens, starts, pos = [], [], 0
    for piece in folded.split(" "):   # _FOLD deja todo espacio/control como " "
        if piece:
            tokens.append(piece)
            starts.append(pos)
        pos += len(piece) + 1
    norm, norm_starts = _join(tokens)
    points = _split_points(norm)
    if points:
        _apply_splits(tokens, starts, norm_starts, points)
        norm, norm_starts = _join(tokens)
    return norm, _OffsetMap(norm_starts, starts)


def normalize_text(text: str) -> str:
    """Normalización pública (la misma que usa `classify`): útil para tests y depuración."""
    return _normalize(unicodedata.normalize("NFC", text))[0]


# ---------------------------------------------------------------------------------------------------------------
# Reglas
# ---------------------------------------------------------------------------------------------------------------

_VERBS = (
    r"(?:se\s+)?(?:acept\w{0,15}|admit\w{0,15}|permit\w{0,15})|(?:es\s+|son\s+|esta\s+)?apt[oa]s?|tienen?|poseen?|"
    r"cuentan?\s+con|disponen?\s+de|incluyen?|hay|ofrece|lleva|esta|es|son|se\s+entrega|se\s+alquila"
)
_FILLER = (
    r"(?:(?:para|de|del|el|la|los|las|un|una|su|sus|con|ningun|ninguna|tipo|tenencia|tener|uso|equipos?|"
    r"seguros?|ninos\s+ni|chicos\s+ni|menores\s+ni|ni)\s+){0,4}"
)
_NEG_BEFORE = re.compile(rf"(?:\bno\s+(?:{_VERBS})\s+|\bsin\s+|\bs/\s*){_FILLER}$")
_NI_BEFORE = re.compile(rf"\b(?:no|sin)\b[^.;:!?]{{0,60}}\bni\s+{_FILLER}$")
_NEG_AFTER = re.compile(r"\s*:\s*no\b")
_DELIM = re.compile(r"[.;!?]\s|\s[-–]\s|[•*|]")
_NEG_WINDOW = 70
_NI_WINDOW = 100
_REGION_PAD = 120


@dataclass(frozen=True)
class _Weak:
    pattern: re.Pattern[str]
    veto: re.Pattern[str] | None = None        # contexto que anula la afirmación
    span: int = 80                             # caracteres de contexto a cada lado (cortado en la oración)


@dataclass(frozen=True)
class _Rule:
    neg_kw: re.Pattern[str]                    # palabra clave que, negada, da "no"
    pos: re.Pattern[str] | None = None         # afirmación fuerte
    weak: tuple[_Weak, ...] = ()               # afirmaciones débiles, cada una con su veto de contexto
    neg: re.Pattern[str] | None = None         # negaciones explícitas propias del atributo
    neg_veto: re.Pattern[str] | None = None    # contexto que anula una negación ("con o sin muebles")
    soft_neg: re.Pattern[str] | None = None    # "no" sólo si no hubo afirmación
    # Prefiltro: todo match de cualquier patrón de la regla contiene alguno de estos literales (lo verifica un
    # test). Si el texto no tiene ninguno, el atributo es "?" sin correr regex: es lo que hace rápido al detector.
    anchors: tuple[str, ...] = ()

    def patterns(self) -> list[re.Pattern[str]]:
        found = [self.neg_kw, self.pos, self.neg, self.soft_neg, *(w.pattern for w in self.weak)]
        return [p for p in found if p is not None]


def _rx(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern)


_NO_GUARANTEE = _rx(r"sin\s+garantia|no\s+(?:se\s+)?(?:requiere|pide|solicita|exige)n?\s+garantia")


_RULES: dict[str, _Rule] = {
    "balcon": _Rule(
        anchors=("balcon",),
        neg_kw=_rx(r"balcon\w{0,15}"),
        pos=_rx(r"balcon\w{0,15}(?!\s+frances)"),     # el balcón francés es una baranda, no un balcón usable
    ),
    "terraza": _Rule(
        anchors=("terraz", "patio"),   # el patio propio de la unidad cuenta como terraza
        neg_kw=_rx(r"terrazas?\b"),
        pos=_rx(
            r"terrazas?\s+(?:propia|privada|exclusiva|de\s+uso\s+exclusivo|individual)|c/\s*(?:terraza|patio)"
            r"|patios?\s+(?:propios?|privados?|exclusivos?)"
            r"|(?:salida|acceso\s+directo)\s+(?:a|al)\s+(?:(?:la|una|un|su|amplia|gran|hermosa|linda|enorme)\s+){0,2}terraza"
            r"|se\s+abre\s+a\s+(?:(?:la|una|amplia|gran)\s+){0,2}terraza"
            r"|\d+\s*(?:m2|mts2?|metros(?:\s+cuadrados)?)?\s+de\s+terraza|(?<!balcon )terraza\s+de\s+\d+\s*(?:m|x)"
        ),
        weak=(_Weak(_rx(r"(?<!balcon )(?<!\ba)terrazas?\b|\bpatios?\b"), _rx(
            r"terrazas\s+(?:al|del|de)\s|patios?\s+(?:de\s+luz|interno|ingles|central|comun|del\s+edificio|de\s+juegos)"
            r"|ventana|vista|\bda\s+a|hacia|\bal\s+patio|juegos|patio\s+en\s+terraza"
            r"|amenit|edificio|\bcomun|compartid|solarium|\bsum\b|s\.\s?u\.\s?m|piscina|pileta|gimnasio|\bgym\b|laundry"
            r"|quincho|ultimo\s+piso|azotea|\ben\s+(?:la\s+|el\s+sector\s+|sector\s+)?terraza|sector\s+terraza"
            r"|transitable|parquizada"
            r"|colgar\s+ropa|tender|vigilancia|ascensor|bicicletero|encargado|lavadero|cochera"
            r"|\b\d+\s*(?:vo|o|°)\s+piso"
        )),),
    ),
    "mascotas": _Rule(
        anchors=("mascot", "animal", "pet", "gat", "perr"),
        neg_kw=_rx(r"mascot\w{0,15}|animal\w{0,15}|\bpets?\b"),
        pos=_rx(
            r"(?:acept\w{0,15}|admit\w{0,15}|permit\w{0,15})\s+(?:(?:la|el|todo|tipo|de|tenencia|ingreso|su|tu|una|un)\s+){0,3}"
            r"(?:mascot|gat[oa]s?\b|perr[oa]s?\b|animal)"
            r"|apt[oa]s?\s+(?:para\s+)?(?:mascot|animal)|pet[\s-]*friendly|\bpets?\s+(?:allowed|welcome|ok\b)"
            r"|mascot\w{0,15}\s+(?:bienvenid|permitid|aceptad|admitid|si\b)|mascot\w{0,15}\s*:\s*(?:si\b|se\s+aceptan|aceptad|permitid)"
        ),
        neg=_rx(
            r"mascot\w{0,15}\s+no\s+(?:permitid|aceptad|admitid)|prohibid[oa]s?\s+(?:(?:las|tener)\s+)?mascot"
            r"|mascot\w{0,15}\s+prohibid|\bno\s+pets?\b|\bno\s+mascot|mascot\w{0,15}\s+no\b(?=\s*[.,;!)]|\s*$)"
        ),
    ),
    "aire": _Rule(
        anchors=("aire", "acondicion", "a/a", "aa", "a.a.", "split", "splt", "frio", "f/c", "ac "),
        neg_kw=_rx(r"\baires?\b(?!\s+(?:libre|y\s+luz|luz|fresco|puro|natural))|acondicionad\w{0,15}|\ba/a\b|\baa\b|split"),
        # aire mencionado sólo en los amenities del edificio (gym, SUM, hall) no es aire de la unidad
        weak=(_Weak(_rx(
            r"\baires?\s*acondicionad|aireacondicionad|\ba/a\b|\baa\b|\ba\.a\.(?!\w)|split|\bsplt\b"
            r"|\bfrio\s*[-/]?\s*calor|\bf/c\b|\baires?\s+(?:frio|f/c|split|inverter)"
            r"|equipos?\s+(?:de\s+)?(?:aire|a/a|aa)\b|equipos?\s+(?:de\s+)?ac\s|\bac\s+(?:frio|instalad|split)"
        ), _rx(
            r"\bgym\b|gimnasio|\bsum\b|s\.\s?u\.\s?m|\bhall\s+(?:de\s+entrada|del\s+edificio)|amenit|salon|\bspa\b|cowork|(?:areas?|espacios?)\s+comun"
        ), 90),),
        # "No se incluyen: mobiliarios, artefactos eléctricos, luminarias o de aire" (leyenda de inmobiliaria)
        soft_neg=_rx(
            r"no\s+se\s+incluyen?\s*:?[^.;]{0,80}?(?:\baires?\b|a/a|split)|"
            r"(?:pre\s*-?\s*instalaci?on|preinstalaci?on|preparad[oa]|instalacion\s+preparada|canerias?|canos|espacio"
            r"|lugar|toma|conexion|listo|lista)\s+(?:para\s+|de\s+)?(?:(?:colocar|instalar|equipos?|un|el|los|de)\s+){0,3}"
            r"(?:\baires?\b|a/a|split|\bac\s)"
        ),
    ),
    "cochera": _Rule(
        anchors=("cocher", "garag", "garaj", "estacionam", "parking"),
        neg_kw=_rx(r"cocheras?\b|garages?\b|garajes?\b|estacionamiento"),
        pos=_rx(
            r"(?:con|c/|incluye|incluida|cuenta\s+con|tiene|posee)\s*(?:una\s+|1\s+|su\s+|amplia\s+)?cochera\b"
            r"|cochera\s+(?:fija|cubierta|descubierta|propia|individual|incluida|privada)"
            r"|(?:con|incluye)\s+(?:garage|garaje|estacionamiento)\b|espacio\s+de\s+parking"
        ),
        weak=(_Weak(_rx(
            r"cochera\b|cocheras?\s+(?:opcional|optativ|disponible|cubierta|descubierta|fija)\w{0,15}|opcional\s*:?\s*cochera"
            r"|(?:opcion|posibilidad)(?:es)?\s+(?:de\s+|a\s+)?(?:alquilar\s+|adquirir\s+|alquiler\s+de\s+)?(?:una\s+)?cocheras?"
            r"|\bgarage\b|\bgaraje\b|estacionamiento\s+(?:propio|fijo|incluido|cubierto|privado)"
        ), _rx(
            r"cortesia|visita|a\s+(?:una|\d+|pocas)\s+cuadras?|a\s+la\s+vuelta|en\s+la\s+zona|cerca|edificios?\s+de\s+"
            r"(?:cocheras|estacionamiento)|concebido|niveles|cocheras\s+y\s+bauleras|ubicada\s+a"
        )),),
        neg_veto=_rx(r"usd|u\$s|\$|valor|precio|incluid"),
    ),
    "dueno_directo": _Rule(
        anchors=("duen", "direct", "intermediari", "inmobiliari", "particular", "corredor", "matricul", "mat.", "cucicba",
                 "cmcpsi", "cpi", "martiller", "2340", "corretaje", "comision", "administramos", "tasa", "sucursal"),
        neg_kw=_rx(r"duen[oa]s?\s+direct[oa]s?"),
        pos=_rx(
            r"duen[oa]s?\s+(?:direct[oa]|alquila|vende)|(?:alquila|vende)\s+(?:el\s+|la\s+)?duen[oa]"
            r"|direct[oa]\s+(?:de|del|con)\s+(?:el\s+|la\s+)?(?:duen[oa]|propietari[oa])|propietari[oa]\s+direct[oa]"
            r"|trato\s+directo|sin\s+intermediari|abstenerse\s+inmobiliarias|particular\s+alquila"
        ),
        soft_neg=_rx(
            r"corredor\w{0,15}\s+(?:inmobiliari[oa]|responsable|public[oa]|matriculad)|asesores\s+inmobiliari"
            r"|monto\s+maximo\s+de\s+comision|administramos|tasamos|tasaciones|\bsucursal(?:es)?\b|\bmatricula(?:do|da)?\b|\bmat\.\s*\d"
            r"|cucicba|cmcpsi|\bcpi\b|martiller|ley\s+2340|corretaje"
            r"|(?:la|nuestra|esta|grupo|red\s+de|oficina)\s+inmobiliaria|inmobiliaria\s+y\s+turismo"
            r"|comisiones\s+inmobiliarias\s+y\s+(?:gastos|honorarios)\s+de\s+gestoria|intermediacion\s+inmobiliaria"
        ),
    ),
    "apto_profesional": _Rule(
        anchors=("prof", "comercial", "oficina", "consultorio", "vivienda", "habitacional"),
        neg_kw=_rx(r"profesional|prof\b|comercial"),
        pos=_rx(
            r"apt[oa]s?\s+(?:para\s+)?(?:uso\s+)?(?:profesional|prof\b|comercial|oficina|consultorio)"
            r"|(?:uso|destino)\s+(?:exclusivamente\s+)?(?:profesional|comercial)"
            r"|(?:vivienda|estudio)\s*(?:y|o|/)\s*(?:uso\s+)?profesional"
        ),
        neg=_rx(
            r"vivienda\s+unica|(?:uso|destino)\s+exclusiv[oa]\s+(?:de|como|para)\s+vivienda"
            r"|exclusiv(?:o|a|amente)\s+(?:para\s+|de\s+|como\s+)?(?:uso\s+)?(?:vivienda|habitacional)"
            r"|(?:solo|solamente|unicamente)\s+(?:para\s+)?(?:uso\s+)?(?:vivienda|habitacional)"
        ),
        # "Requisitos (para uso exclusivo como vivienda): ..." encabeza los requisitos de ese destino: no excluye otros
        neg_veto=_rx(r"requisitos\s*\("),
    ),
    "amoblado": _Rule(
        anchors=("amobl", "amuebl", "muebles", "mobiliario", "vacio"),
        neg_kw=_rx(r"amobl\w{0,15}|amuebl\w{0,15}|muebles\b"),
        weak=(
            _Weak(_rx(r"(?:semi\s*-?\s*)?(?:amoblad|amueblad)\w{0,15}"),
                  _rx(r"placard|placares|interiores|bajo\s*mesada|alacena|no\s+se\s+incluye"), 20),
            _Weak(_rx(
                r"con\s+o\s+sin\s+muebles|\bmobiliario\b|(?:con|sus)\s+(?:los\s+)?(?:siguientes\s+)?muebles\b"
                r"(?!\s+(?:de\s+(?:cocina|melamina|madera)|bajo|sobre))"
            ), _rx(
                r"placard|interiores|bajo\s*mesada|melamin|alacena|foto|imagen|ilustrativ|no\s+se\s+incluye"
                r"|cocina[^.]{0,30}con\s+muebles"
            ), 40),
        ),
        neg_veto=_rx(r"con\s+o\s+sin|sin\s+muebles\s+o\s+con|amoblado\s+o\s+sin"),
        soft_neg=_rx(
            r"(?:inmueble|departamento|depto|unidad)\s+(?:se\s+entrega\s+)?vacio\b"
            r"|no\s+se\s+incluyen?\s*:?[^.;]{0,80}?(?:\bmobiliario|muebles|amoblamiento)"
        ),
    ),
    "luminoso": _Rule(
        anchors=("lumin", "luz", "solead", " sol", "oscur", "iluminacion"),
        neg_kw=_rx(r"luminos\w{0,15}"),
        pos=_rx(
            r"luminos\w{0,15}|luz\s+natural|mucha\s+luz|(?:buena|excelente|gran|abundante|increible)\s+(?:entrada\s+de\s+)?"
            r"(?:luz|iluminacion|luminosidad)|entrada\s+de\s+luz|todo\s+luz|solead\w{0,15}|mucho\s+sol\b|todo\s+sol\b"
            r"|\ssol\s+(?:de|por|durante)\s+(?:la|las|toda|todo|el)\s+(?:manana|tarde|dia)|iluminacion\s+natural|luz\s+solar"
        ),
        neg=_rx(
            r"poco\s+luminos|(?:es|algo|un\s+poco|bastante|muy)\s+oscur[oa]\b|sin\s+(?:luz\s+natural|sol)\b"
            r"|no\s+(?:tiene|entra|le\s+da\s+el)\s+(?:luz|sol)\b"
        ),
    ),
    "pileta": _Rule(
        anchors=("piscina", "pileta", "natatorio"),
        neg_kw=_rx(r"piscinas?\b|piletas?\b|natatorio"),
        pos=_rx(
            r"piscina|natatorio|pileta\s+(?:de\s+natacion|climatizada|cubierta|descubierta|olimpica|semi|exterior"
            r"|en\s+(?:la\s+)?terraza|en\s+(?:planta\s+baja|el\s+ultimo))"
        ),
        weak=(_Weak(
            _rx(r"piletas?(?:\b|(?=parrilla|solarium|sum\b|gimnasio|laundry))"),   # "PiletaParrilla" pegados
            _rx(r"lavar|lavadero|cocina|bano|acero|bacha|mesada|doble"), 25),),
    ),
    "seguridad": _Rule(
        anchors=("encargad", "porter", "vigila", "seguridad", "conserje", "recepcion"),
        neg_kw=_rx(r"encargad[oa]s?\b|porter[oi]a?\b|vigilancia|seguridad\b"),
        pos=_rx(
            r"encargad[oa]s?\b|porteria|portero\b(?!\s*(?:visor|electrico|automatico))|vigilancia|vigilador|seguridad\s+(?:las\s+)?24"
            r"|seguridad\s+(?:permanente|privada|por\s+totem|con\s+vigilancia|y\s+(?:porteria|recepcion|control|vigilancia))"
            r"|(?:garita|totem)\s+de\s+(?:seguridad|vigilancia)|(?:edificio|torre|complejo|predio)\s+con\s+seguridad"
            r"|conserje|recepcion\s+(?:las\s+)?24"   # cámaras, alarma o control de accesos solos no cuentan
        ),
    ),
    "lavadero": _Rule(
        # Lavadero = ambiente o espacio de lavado (propio o laundry del edificio). "Lavarropas", "conexión / espacio
        # para lavarropas" o "lavarropas en la cocina" no alcanzan: quedan en "?".
        anchors=("lavadero", "laundry", "landry", "lavanderia"),
        neg_kw=_rx(r"lavadero|laundry|lavanderia"),
        pos=_rx(r"lavadero|laundry|\blandry\b|lavanderia"),
    ),
    "apto_credito": _Rule(
        anchors=("credito", "banco", "hipoteca"),
        neg_kw=_rx(r"credito\b"),
        pos=_rx(r"apt[oa]s?\s+(?:para\s+)?(?:credito|banco|hipoteca)|acepta\s+credito|credito\s+hipotecario\s+(?:aceptado|apto)"),
    ),
    "seguro_caucion": _Rule(
        # Estricto: el texto acepta "seguro de caución". Las empresas de fianza (Finaer, Hoggax, Respaldar, Garantía Ya,
        # "seguro de fianza / de alquiler") quedan en "?": son candidatas a un atributo propio ("fianza") más adelante.
        anchors=("caucion", "garantia"),
        neg_kw=_rx(r"caucion"),
        # "sin garantía propietaria ni seguro de caución" = no piden garantía: ni la aceptan ni la rechazan -> "?"
        weak=(_Weak(_rx(r"caucion"), _NO_GUARANTEE),),
        neg_veto=_NO_GUARANTEE,
        soft_neg=_rx(
            r"(?:solo|solamente|unicamente|exclusivamente)\s+(?:con\s+)?garantia\s+propietaria"
            r"|garantia\s+propietaria(?:\s+(?:en|de)\s+\w+)?\s+(?:excluyente|exclusivamente|unicamente|obligatoria|solamente)"
        ),
    ),
}

# ---------------------------------------------------------------------------------------------------------------
# Motor
# ---------------------------------------------------------------------------------------------------------------

Span = tuple[int, int]


def _negation_start(norm: str, start: int, end: int) -> int | None:
    """Si la palabra clave en [start, end) está negada, devuelve dónde empieza la negación."""
    lo = max(0, start - _NEG_WINDOW)
    m = _NEG_BEFORE.search(norm, lo, start)
    if m:
        return m.start()
    lo = max(0, start - _NI_WINDOW)
    m = _NI_BEFORE.search(norm, lo, start)
    if m:
        return m.start()
    if _NEG_AFTER.match(norm, end):
        return start
    return None


def _context(norm: str, start: int, end: int, span: int) -> str:
    """Contexto alrededor de [start, end), cortado en los límites de oración."""
    lo = max(0, start - span)
    for m in _DELIM.finditer(norm, lo, start):
        lo = m.end()
    hi = min(len(norm), end + span)
    m = _DELIM.search(norm, end, hi)
    if m:
        hi = m.start()
    return norm[lo:hi]


def _regions(norm: str, anchors: tuple[str, ...]) -> list[Span]:
    """Zonas del texto alrededor de cada aparición de un ancla (unidas si se tocan). Las regex de la regla sólo
    recorren estas zonas: todo match contiene un ancla y empieza/termina a menos de _REGION_PAD de ella."""
    spans: list[Span] = []
    for anchor in anchors:
        i = norm.find(anchor)
        while i != -1:
            spans.append((max(0, i - _REGION_PAD), min(len(norm), i + len(anchor) + _REGION_PAD)))
            i = norm.find(anchor, i + 1)
    spans.sort()
    merged: list[Span] = []
    for lo, hi in spans:
        if merged and lo <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], hi))
        else:
            merged.append((lo, hi))
    return merged


def _finditer(pattern: re.Pattern[str], norm: str, regions: list[Span]) -> Iterator[re.Match[str]]:
    for lo, hi in regions:
        yield from pattern.finditer(norm, lo, hi)


def _find_negation(norm: str, rule: _Rule, regions: list[Span]) -> Span | None:
    for m in _finditer(rule.neg_kw, norm, regions):
        neg_start = _negation_start(norm, m.start(), m.end())
        if neg_start is None:
            continue
        if rule.neg_veto and rule.neg_veto.search(_context(norm, neg_start, m.end(), 40)):
            continue
        return neg_start, m.end()
    if rule.neg:
        for m in _finditer(rule.neg, norm, regions):
            if rule.neg_veto and rule.neg_veto.search(_context(norm, m.start(), m.end(), 40)):
                continue
            return m.span()
    return None


def _overlaps(span: Span, others: list[Span]) -> bool:
    return any(span[0] < o_end and span[1] > o_start for o_start, o_end in others)


def _find_positive(norm: str, rule: _Rule, regions: list[Span], blocked: list[Span]) -> Span | None:
    if rule.pos:
        for m in _finditer(rule.pos, norm, regions):
            if not _overlaps(m.span(), blocked):
                return m.span()
    for weak in rule.weak:
        for m in _finditer(weak.pattern, norm, regions):
            if _overlaps(m.span(), blocked):
                continue
            if weak.veto and weak.veto.search(_context(norm, m.start(), m.end(), weak.span)):
                continue
            return m.span()
    return None


def _detect(norm: str, rule: _Rule, regions: list[Span] | None = None) -> tuple[AttrValue, Span | None]:
    """`regions=None` = sólo alrededor de las anclas (lo normal); los tests pasan el texto entero para verificar
    que el prefiltro no cambia ningún resultado."""
    if regions is None:
        regions = _regions(norm, rule.anchors)
    if not regions:
        return "?", None
    span = _find_negation(norm, rule, regions)
    if span:
        return "no", span
    soft = [m.span() for m in _finditer(rule.soft_neg, norm, regions)] if rule.soft_neg else []
    span = _find_positive(norm, rule, regions, soft)
    if span:
        return "si", span
    if soft:
        return "no", soft[0]
    return "?", None


def _clean_fragment(fragment: str) -> str:
    return " ".join(_CONTROL.sub(" ", fragment).split())


def _evidence(original: str, offsets: _OffsetMap, span: Span) -> str:
    """Fragmento del texto ORIGINAL alrededor del match, ≤ EVIDENCE_MAX caracteres."""
    o_start, o_end = offsets.orig(span[0]), offsets.orig(span[1] - 1) + 1
    room = max(0, (EVIDENCE_MAX - 2 - (o_end - o_start)) // 2)
    lo, hi = max(0, o_start - room), min(len(original), o_end + room)
    if lo > 0:
        cut = original.find(" ", lo, o_start)
        lo = cut + 1 if cut != -1 else lo
    if hi < len(original):
        cut = original.rfind(" ", o_end, hi)
        hi = cut if cut != -1 else hi
    text = _clean_fragment(original[lo:hi])
    text = ("…" if lo > 0 else "") + text + ("…" if hi < len(original) else "")
    return text[:EVIDENCE_MAX]


def _site_flags(site: Mapping[str, bool] | None) -> dict[str, bool]:
    if not site:
        return {}
    flags: dict[str, bool] = {}
    for key, value in site.items():
        attr = SITE_ALIASES.get(key, key)
        if attr in ATTRIBUTES and value is True:
            flags[attr] = True
    return flags


def _combine(value: AttrValue, evidence: str | None, site_says_yes: bool) -> Attr:
    if site_says_yes:
        if value == "no":
            return {"value": "no", "source": "conflicto", "evidence": evidence}
        if value == "si":
            return {"value": "si", "source": "ambos", "evidence": evidence}
        return {"value": "si", "source": "sitio", "evidence": None}
    if value == "?":
        return {"value": "?", "source": None, "evidence": None}
    return {"value": value, "source": "texto", "evidence": evidence}


def classify(text: str, site: Mapping[str, bool] | None = None) -> dict[str, Attr]:
    """Clasifica los 14 atributos de `text` (título + descripción).

    `site[attr] = True` significa que el aviso apareció en la consulta del sitio filtrada por ese atributo
    (también se acepta la clave "dueno" por "dueno_directo"). `False` o ausente no implica "no"."""
    if not isinstance(text, str):
        text = "" if text is None else str(text)
    original = unicodedata.normalize("NFC", text[:MAX_TEXT])
    norm, offsets = _normalize(original)
    flags = _site_flags(site)
    result: dict[str, Attr] = {}
    for attr, rule in _RULES.items():
        value, span = _detect(norm, rule)
        evidence = _evidence(original, offsets, span) if span else None
        result[attr] = _combine(value, evidence, flags.get(attr, False))
    return result


def _accepts(mode: str, value: str) -> bool:
    if mode == "si":
        return value == "si"
    if mode == "no_confirmado":
        return value != "si"
    # "si_o_desconocido" y "no_descartar" son alias: ambos dejan pasar todo lo que no es "no".
    return value != "no"


def matches(attrs: Mapping[str, Attr], want: Mapping[str, Mode]) -> bool:
    """¿El aviso clasificado cumple lo pedido?

    Modos:
    - "si": sólo los confirmados.
    - "si_o_desconocido" / "no_descartar": **alias** con tres estados, los dos dejan pasar "si" y "?" y descartan
      sólo los "no" (incluido "conflicto", cuyo valor es "no"). Se mantienen los dos nombres porque se leen distinto
      según el pedido ("necesito X o que no diga" vs. "excluí sólo los que dicen que no").
    - "no_confirmado": descarta únicamente los confirmados ("si"), conservando "no" y "?".

    Un atributo ausente en `attrs` cuenta como "?". Un atributo o modo desconocido → ValueError con la lista válida."""
    for key, mode in want.items():
        if key not in ATTRIBUTES:
            raise ValueError(f"atributo desconocido: {key!r}. Válidos: {', '.join(ATTRIBUTES)}")
        if mode not in MODES:
            raise ValueError(f"modo desconocido para {key!r}: {mode!r}. Válidos: {', '.join(MODES)}")
    for key, mode in want.items():
        value = (attrs.get(key) or {}).get("value", "?")
        if not _accepts(mode, value):
            return False
    return True
