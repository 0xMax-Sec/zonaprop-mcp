"""Ubicación real de los avisos: barrios oficiales de CABA, áreas con margen y qué consultar a Zonaprop.

Zonaprop filtra por el barrio que cargó el anunciante, no por dónde está el depto, y su taxonomía no es la
oficial (tiene Abasto, Barrio Norte, Once; no tiene Agronomía). Este módulo ubica cada aviso por sus
coordenadas contra los 48 barrios oficiales (`data/barrios_caba.geojson`) y dice qué barrios de Zonaprop
hay que consultar para cubrir un área con margen.

Contrato:
    load_barrios() -> dict[str, Polygon]       nombre oficial -> polígono (cargado una vez, cacheado)
    Area                                       barrios oficiales y/o círculos + margen en metros
    area_from_spec(spec) -> Area               "belgrano+300m", "belgrano,nunez+200m", "-34.56,-58.45 r=1200m"
    locate(lat, lon, area) -> dict             {"inside": bool|None, "distance_m": float|None, "barrio": str|None}
    query_scope(area) -> QueryScope            .fields [("city", "1003652"), ...] + .warnings

Geometría sin dependencias: proyección equirectangular local centrada en CABA (radios de curvatura WGS84 en
la latitud de referencia; error < 0,2 % dentro de CABA y < 1 % hasta ~40 km), punto en polígono por ray
casting (MultiPolygon y agujeros) y distancia punto-segmento. Las aristas se agrupan en bloques con su
caja envolvente para descartar rápido (10.000 `locate` en bastante menos de 1 s).

Zonas sin polígono oficial (barrios de Zonaprop como Abasto u Once, sub-barrios como Las Cañitas o
Belgrano R) se resuelven como círculos APROXIMADOS definidos en `data/zonas_aproximadas.json`, con su
criterio documentado ahí. No son límites oficiales.
"""
from __future__ import annotations

import difflib
import json
import math
import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import resources
from typing import Any

MAX_MARGIN_M = 3000.0
MAX_RADIUS_M = 5000.0
MAX_CENTER_KM = 40.0        # un círculo a más de esto del centro de CABA es casi seguro lat/lon invertidos
TOUCH_M = 20.0              # dos barrios a menos de esto se consideran vecinos (bordes del GeoJSON a ~1 m)
EDGE_M = 60.0               # vértice sin otro barrio a esta distancia = borde de CABA (río o provincia)
OUT_M = 100.0               # punto a más de esto de todo barrio = fuera de CABA (un dique de Puerto Madero mide ~160 m de ancho)
_CHUNK = 24                 # aristas por bloque del índice
EJEMPLOS = ('Ejemplos: "belgrano", "belgrano+300m", "belgrano,nunez+200m", "palermo, colegiales + 0.5km", '
            '"las canitas+200m", "-34.56,-58.45 r=1200m".')

# ---- proyección local ---------------------------------------------------------------------------------
_LAT0, _LON0 = -34.6131, -58.4400            # centro aproximado de CABA
_A, _E2 = 6378137.0, 6.69437999014e-3        # WGS84
_S2 = math.sin(math.radians(_LAT0)) ** 2
_KY = math.radians(1) * _A * (1 - _E2) / (1 - _E2 * _S2) ** 1.5             # m por grado de latitud
_KX = math.radians(1) * _A / math.sqrt(1 - _E2 * _S2) * math.cos(math.radians(_LAT0))  # m por grado de lon


def _xy(lat: float, lon: float) -> tuple[float, float]:
    return (lon - _LON0) * _KX, (lat - _LAT0) * _KY


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distancia en metros entre dos puntos (proyección local; pensada para escala de ciudad)."""
    x1, y1 = _xy(lat1, lon1)
    x2, y2 = _xy(lat2, lon2)
    return math.hypot(x2 - x1, y2 - y1)


# ---- polígonos ----------------------------------------------------------------------------------------
class _Ring:
    """Anillo cerrado en metros, con las aristas agrupadas en bloques (minx, miny, maxx, maxy, i0, i1)."""

    __slots__ = ("chunks", "xs", "ys")

    def __init__(self, coords: list[list[float]]):
        pts = [_xy(float(c[1]), float(c[0])) for c in coords]
        if pts[0] != pts[-1]:
            pts.append(pts[0])
        self.xs = [p[0] for p in pts]
        self.ys = [p[1] for p in pts]
        n = len(pts) - 1
        self.chunks = []
        for s in range(0, n, _CHUNK):
            e = min(s + _CHUNK, n)
            cx, cy = self.xs[s:e + 1], self.ys[s:e + 1]
            self.chunks.append((min(cx), min(cy), max(cx), max(cy), s, e))

    def has(self, x: float, y: float) -> bool:
        """Ray casting hacia +x."""
        inside = False
        xs, ys = self.xs, self.ys
        for _x0, y0, x1, y1, s, e in self.chunks:
            if y < y0 or y >= y1 or x > x1:
                continue
            for i in range(s, e):
                yi, yj = ys[i], ys[i + 1]
                if (yi > y) != (yj > y):
                    xi = xs[i]
                    if x < xi + (y - yi) * (xs[i + 1] - xi) / (yj - yi):
                        inside = not inside
        return inside


def _seg_d2(ring: _Ring, s: int, e: int, x: float, y: float, best: float) -> float:
    xs, ys = ring.xs, ring.ys
    for i in range(s, e):
        ax, ay = xs[i], ys[i]
        dx, dy = xs[i + 1] - ax, ys[i + 1] - ay
        l2 = dx * dx + dy * dy
        t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / l2))
        qx, qy = ax + t * dx - x, ay + t * dy - y
        d2 = qx * qx + qy * qy
        if d2 < best:
            best = d2
    return best


def _box_d2(box: tuple[float, ...], x: float, y: float) -> float:
    dx = max(box[0] - x, 0.0, x - box[2])
    dy = max(box[1] - y, 0.0, y - box[3])
    return dx * dx + dy * dy


@dataclass(frozen=True, eq=False)
class Polygon:
    """Barrio oficial. `parts` = partes del MultiPolygon, cada una (anillo exterior, *agujeros)."""

    name: str
    comuna: int | None
    geometry: dict = field(repr=False)        # GeoJSON original (lon, lat), para dibujar
    parts: tuple = field(repr=False)
    bbox: tuple = field(repr=False)           # en metros (minx, miny, maxx, maxy)

    @classmethod
    def from_geojson(cls, name: str, geometry: dict, comuna: int | None = None) -> Polygon:
        if geometry.get("type") == "Polygon":
            raw = [geometry["coordinates"]]
        elif geometry.get("type") == "MultiPolygon":
            raw = geometry["coordinates"]
        else:
            raise ValueError(f"{name}: geometría no soportada {geometry.get('type')!r}")
        parts = tuple(tuple(_Ring(r) for r in poly if len(r) >= 3) for poly in raw if poly)
        xs = [v for p in parts for v in p[0].xs]
        ys = [v for p in parts for v in p[0].ys]
        return cls(name, comuna, geometry, parts, (min(xs), min(ys), max(xs), max(ys)))

    def contains(self, lat: float, lon: float) -> bool:
        return self._contains_xy(*_xy(lat, lon))

    def distance_m(self, lat: float, lon: float) -> float:
        """0 si el punto está adentro; si no, metros al borde."""
        return self._dist_xy(*_xy(lat, lon))

    def _contains_xy(self, x: float, y: float) -> bool:
        b = self.bbox
        if not (b[0] <= x <= b[2] and b[1] <= y <= b[3]):
            return False
        return any(outer.has(x, y) and not any(h.has(x, y) for h in holes) for outer, *holes in self.parts)

    def _dist_xy(self, x: float, y: float, best: float = math.inf) -> float:
        if self._contains_xy(x, y):
            return 0.0
        cands = sorted(((_box_d2(c, x, y), ring, c[4], c[5]) for part in self.parts for ring in part
                        for c in ring.chunks), key=lambda t: t[0])
        best2 = best * best
        for lb, ring, s, e in cands:
            if lb >= best2:
                break
            best2 = _seg_d2(ring, s, e, x, y, best2)
        return math.sqrt(best2)

    def _vertices(self):
        for part in self.parts:
            for ring in part:
                yield from zip(ring.xs[:-1], ring.ys[:-1], strict=True)


def _poly_gap(a: Polygon, b: Polygon, limit: float) -> float:
    """Distancia entre dos polígonos que no se superponen (vértice de uno contra el otro, en los dos
    sentidos). Exacta si es < `limit`; si no, devuelve algo >= `limit` (corta antes por cajas)."""
    ba, bb = a.bbox, b.bbox
    gx = max(ba[0] - bb[2], bb[0] - ba[2], 0.0)
    gy = max(ba[1] - bb[3], bb[1] - ba[3], 0.0)
    if math.hypot(gx, gy) >= limit:
        return math.hypot(gx, gy)
    best = limit
    for p, q in ((a, b), (b, a)):
        for x, y in p._vertices():
            if _box_d2(q.bbox, x, y) >= best * best:
                continue
            best = min(best, q._dist_xy(x, y, best))
            if best == 0:
                return 0.0
    return best


# ---- datos --------------------------------------------------------------------------------------------
def _data(name: str) -> Any:
    return json.loads((resources.files("zonaprop") / "data" / name).read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _barrios() -> dict[str, Polygon]:
    out = {}
    for f in _data("barrios_caba.geojson")["features"]:
        p = f["properties"]
        out[p["nombre"]] = Polygon.from_geojson(p["nombre"], f["geometry"], p.get("comuna"))
    return out


def load_barrios() -> dict[str, Polygon]:
    """Los 48 barrios oficiales de CABA: nombre oficial (como en el GeoJSON, ej. "Nuñez") -> Polygon.
    El archivo se lee una sola vez; cada llamada devuelve un dict nuevo con los mismos polígonos."""
    return dict(_barrios())


def norm(text: str) -> str:
    """Clave de comparación: sin tildes, minúsculas, sólo [a-z0-9] separados por un espacio."""
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return " ".join(re.findall(r"[a-z0-9]+", t))


# Diferencias oficial <-> Zonaprop / usuario (clave normalizada -> nombre oficial).
_ALIASES = {
    "villa general mitre": "Villa Gral. Mitre",
    "pompeya": "Nueva Pompeya",
    "la paternal": "Paternal",
    "boca": "La Boca",
    "montserrat": "Monserrat",
    "velez sarfield": "Velez Sarsfield",
    "villa ortuzar": "Villa Ortuzar",
}
# Alias de zonas sin polígono (clave normalizada -> nombre en zonas_aproximadas.json).
_ZONE_ALIASES = {
    "centro": "Centro / Microcentro",
    "microcentro": "Centro / Microcentro",
    "canitas": "Las Cañitas",
    "soho": "Palermo Soho",
    "hollywood": "Palermo Hollywood",
    "barrio parque": "Palermo Chico",
    "jardin botanico": "Botánico",
    "palermo botanico": "Botánico",
}


@dataclass(frozen=True)
class _Zone:
    name: str
    lat: float
    lon: float
    radius_m: float
    kind: str           # "barrio_zonaprop" | "zona"
    reference: str
    official: str


@lru_cache(maxsize=1)
def _tables() -> dict[str, Any]:
    """Índices de nombres (cacheados): oficiales, zonas aproximadas, partes e ids de Zonaprop."""
    barrios = _barrios()
    official = {norm(n): n for n in barrios}
    official.update({k: v for k, v in _ALIASES.items() if v in barrios})
    approx = _data("zonas_aproximadas.json")
    zones = {name: _Zone(name, z["lat"], z["lon"], float(z["radio_m"]), z["tipo"], z["referencia"], z["oficial"])
             for name, z in approx["circulos"].items()}
    zone_idx = {norm(n): n for n in zones}
    zone_idx.update({norm(k): v for k, v in _ZONE_ALIASES.items()})
    parts = {norm(k): (k, v) for k, v in approx["partes"].items()}
    ids = _data("zonaprop_location_ids.json")["barrios"]
    city_of: dict[str, tuple[str, str]] = {}       # nombre oficial -> (nombre Zonaprop, número)
    unofficial: dict[str, str] = {}                # barrio de Zonaprop sin polígono -> número
    for zp_name, loc in ids.items():
        num = loc.rsplit("-", 1)[-1]
        off = official.get(norm(zp_name))
        if off:
            city_of[off] = (zp_name, num)
        else:
            unofficial[zp_name] = num
    return {"official": official, "zones": zones, "zone_idx": zone_idx, "parts": parts,
            "city_of": city_of, "unofficial": unofficial}


# ---- área ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Circle:
    """Círculo (centro lat/lon, radio en m). `approx=True` = zona sin polígono oficial, centro aproximado."""

    lat: float
    lon: float
    radius_m: float
    name: str = ""
    approx: bool = False

    def _gap_xy(self, x: float, y: float) -> float:
        cx, cy = _xy(self.lat, self.lon)
        return math.hypot(x - cx, y - cy) - self.radius_m


@dataclass(frozen=True)
class Area:
    """Núcleo = barrios oficiales (nombres exactos de `load_barrios()`) y/o círculos; `margin_m` lo agranda.

    `locate` mide la distancia al núcleo; un punto está "inside" si esa distancia es <= margin_m.
    """

    barrios: tuple[str, ...] = ()
    circles: tuple[Circle, ...] = ()
    margin_m: float = 0.0
    notes: tuple[str, ...] = field(default=(), compare=False)
    spec: str = field(default="", compare=False)

    def __post_init__(self):
        object.__setattr__(self, "barrios", tuple(dict.fromkeys(self.barrios)))
        object.__setattr__(self, "circles", tuple(self.circles))
        object.__setattr__(self, "notes", tuple(self.notes))
        if not self.barrios and not self.circles:
            raise ValueError("Área vacía: indicá al menos un barrio o un círculo. " + EJEMPLOS)
        missing = [b for b in self.barrios if b not in _barrios()]
        if missing:
            raise ValueError(f"Barrios no oficiales en Area: {missing}. Usá area_from_spec para nombres libres.")
        if not 0 <= self.margin_m <= MAX_MARGIN_M:
            raise ValueError(f"Margen fuera de rango (0 a {MAX_MARGIN_M:.0f} m): {self.margin_m}")
        for c in self.circles:
            if not 0 < c.radius_m <= MAX_RADIUS_M:
                raise ValueError(f"Radio fuera de rango (0 a {MAX_RADIUS_M:.0f} m): {c.radius_m}")

    def _dist_xy(self, x: float, y: float) -> float:
        bar = _barrios()
        d = min((bar[b]._dist_xy(x, y) for b in self.barrios), default=math.inf)
        for c in self.circles:
            d = min(d, max(0.0, c._gap_xy(x, y)))
        return d

    def distance_m(self, lat: float, lon: float) -> float:
        """Metros desde el punto al núcleo del área (0 si está adentro del núcleo)."""
        return self._dist_xy(*_xy(lat, lon))

    def to_dict(self) -> dict:
        return {"barrios": list(self.barrios), "margin_m": self.margin_m, "notes": list(self.notes),
                "circles": [{"lat": c.lat, "lon": c.lon, "radius_m": c.radius_m, "name": c.name, "approx": c.approx}
                            for c in self.circles], "spec": self.spec}


_NUM = r"(\d+(?:[.,]\d+)?)"
_UNIT = r"(km|mts|metros|metro|m)?"
_MARGIN_RE = re.compile(r"\+\s*" + _NUM + r"\s*" + _UNIT + r"\s*$")
_CIRCLE_RE = re.compile(r"^(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s+r\s*=\s*" + _NUM + r"\s*" + _UNIT + r"$")


def _meters(num: str, unit: str | None, what: str) -> float:
    if not unit:
        raise ValueError(f"Falta la unidad del {what} ({num}): usá por ejemplo 300m o 0.5km. " + EJEMPLOS)
    return float(num.replace(",", ".")) * (1000.0 if unit == "km" else 1.0)


def _suggest(key: str) -> str:
    t = _tables()
    names = {**t["official"], **t["zone_idx"], **{k: v[0] for k, v in t["parts"].items()}}
    close = difflib.get_close_matches(key, list(names), n=4, cutoff=0.6)
    sug = list(dict.fromkeys(names[c] for c in close))
    return f" ¿Quisiste decir: {', '.join(sug)}?" if sug else ""


def _resolve(raw: str) -> tuple[str | None, Circle | None, str | None]:
    """Nombre libre -> (barrio oficial, círculo aproximado, nota)."""
    t = _tables()
    key = norm(raw)
    if key in t["official"]:
        return t["official"][key], None, None
    if key in t["zone_idx"]:
        z = t["zones"][t["zone_idx"][key]]
        note = (f"{z.name}: sin polígono oficial; círculo aproximado de {z.radius_m:.0f} m alrededor de "
                f"{z.reference} (zonaprop/data/zonas_aproximadas.json).")
        return None, Circle(z.lat, z.lon, z.radius_m, z.name, approx=True), note
    if key in t["parts"]:
        name, official = t["parts"][key]
        return official, None, f"{name}: se usa el barrio oficial completo {official} (cubre de más)."
    raise ValueError(f"Barrio o zona desconocida: {raw.strip()!r}.{_suggest(key)} "
                     "Si es un sub-barrio sin centro conocido, usá el barrio oficial o un círculo "
                     "\"lat,lon r=800m\". " + EJEMPLOS)


def _circle_from(m: re.Match) -> Circle:
    lat, lon = float(m[1]), float(m[2])
    radius = _meters(m[3], m[4], "radio")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError(f"Coordenadas inválidas: {lat},{lon}. " + EJEMPLOS)
    if distance_m(lat, lon, _LAT0, _LON0) > MAX_CENTER_KM * 1000:
        raise ValueError(f"El centro {lat},{lon} está a más de {MAX_CENTER_KM:.0f} km de CABA. "
                         "¿Invertiste lat y lon? Va primero la latitud (-34.x) y después la longitud (-58.x).")
    if not 0 < radius <= MAX_RADIUS_M:
        raise ValueError(f"Radio fuera de rango (hasta {MAX_RADIUS_M / 1000:.0f} km): {m[3]}{m[4]}")
    return Circle(lat, lon, radius, f"{lat},{lon} r={radius:.0f}m")


def area_from_spec(spec: str) -> Area:
    """Texto -> Area. Nombres sin tildes ni mayúsculas, separados por coma; margen opcional al final
    ("+300m", "+ 0.5km", máx. 3 km); o un círculo "lat,lon r=1200m". ValueError con ejemplos si no se entiende."""
    if not isinstance(spec, str) or not spec.strip():
        raise ValueError("Área vacía. " + EJEMPLOS)
    if len(spec) > 300:
        raise ValueError("Área demasiado larga (máx. 300 caracteres). " + EJEMPLOS)
    s = spec.strip().lower()
    margin = 0.0
    m = _MARGIN_RE.search(s)
    if m:
        margin = _meters(m[1], m[2], "margen")
        s = s[:m.start()].strip()
        if margin > MAX_MARGIN_M:
            raise ValueError(f"Margen demasiado grande ({margin:.0f} m): el máximo es {MAX_MARGIN_M / 1000:.0f} km.")
    if "+" in s or not s:
        raise ValueError(f"No entiendo el área {spec.strip()!r}: el margen va una sola vez al final. " + EJEMPLOS)
    m = _CIRCLE_RE.match(s)
    if m:
        return Area(circles=(_circle_from(m),), margin_m=margin, spec=spec.strip())
    if re.match(r"^-?\d", s):
        raise ValueError(f"Círculo mal escrito: {spec.strip()!r}. Formato: \"-34.56,-58.45 r=1200m\". " + EJEMPLOS)
    barrios, circles, notes = [], [], []
    for raw in s.split(","):
        if not raw.strip():
            continue
        barrio, circle, note = _resolve(raw)
        if barrio:
            barrios.append(barrio)
        if circle and circle not in circles:
            circles.append(circle)
        if note and note not in notes:
            notes.append(note)
    return Area(tuple(barrios), tuple(circles), margin, tuple(notes), spec.strip())


# Caja que contiene a la Argentina continental e insular. Fuera de esto, la coordenada de un aviso es un error de carga.
AR_BOX = (-56.0, -21.0, -74.0, -53.0)  # lat mín, lat máx, lon mín, lon máx


def in_argentina(lat: Any, lon: Any) -> bool:
    point = _coerce(lat, lon)
    return point is not None and AR_BOX[0] <= point[0] <= AR_BOX[1] and AR_BOX[2] <= point[1] <= AR_BOX[3]


_POINT_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")


def parse_point(text: str | None) -> tuple[float, float]:
    """ "lat,lon" -> (lat, lon). Es el punto de referencia del usuario (trabajo, facultad): tiene que caer en Argentina."""
    m = _POINT_RE.match(text or "")
    if not m or not in_argentina(m[1], m[2]):
        raise ValueError('Punto inválido: usá "lat,lon" dentro de Argentina, primero la latitud. '
                         'Ejemplo: "-34.5627,-58.4563".')
    return float(m[1]), float(m[2])


def set_near(items: list[dict[str, Any]], point: tuple[float, float] | None) -> None:
    """Deja en cada aviso `nearM`: metros en línea recta hasta `point`. Sin punto o sin coordenadas, lo quita."""
    for it in items:
        loc = it.get("location") or {}
        here = _coerce(loc.get("latitude"), loc.get("longitude"))
        if point and here:
            it["nearM"] = round(distance_m(here[0], here[1], point[0], point[1]))
        else:
            it.pop("nearM", None)


# ---- locate -------------------------------------------------------------------------------------------
def _coerce(lat: Any, lon: Any) -> tuple[float, float] | None:
    if lat is None or lon is None or isinstance(lat, bool) or isinstance(lon, bool):
        return None
    try:
        la, lo = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(la) and math.isfinite(lo)) or not (-90 <= la <= 90 and -180 <= lo <= 180):
        return None
    if la == 0 and lo == 0:           # "sin coordenadas" en muchos portales
        return None
    return la, lo


def _barrio_xy(x: float, y: float) -> str | None:
    for name, poly in _barrios().items():
        if poly._contains_xy(x, y):
            return name
    return None


def barrio_at(lat: Any, lon: Any) -> str | None:
    """Nombre oficial del barrio de CABA que contiene el punto, o None (fuera de CABA o sin coordenadas)."""
    p = _coerce(lat, lon)
    return _barrio_xy(*_xy(*p)) if p else None


def locate(lat: Any, lon: Any, area: Area, *, exact: bool = True) -> dict:
    """{"inside", "distance_m", "barrio"} de un punto respecto del área.

    - distance_m: metros al núcleo del área (0 = adentro del barrio / círculo), redondeado a 0,1 m.
    - inside: distance_m <= area.margin_m.
    - barrio: barrio oficial que contiene el punto (None fuera de CABA).
    Coordenadas faltantes, no numéricas, fuera de rango o (0, 0): todo None (marcar, no descartar).
    `exact=False` (aviso con dirección aproximada, `addressVisibility` no exacta): inside None, pero se
    informan distancia y barrio como referencia.
    """
    p = _coerce(lat, lon)
    if p is None:
        return {"inside": None, "distance_m": None, "barrio": None}
    x, y = _xy(*p)
    d = area._dist_xy(x, y)
    return {"inside": d <= area.margin_m if exact else None, "distance_m": round(d, 1), "barrio": _barrio_xy(x, y)}


# ---- query_scope --------------------------------------------------------------------------------------
@dataclass
class QueryScope:
    """Qué consultar a Zonaprop para cubrir área + margen.

    fields:   campos de ubicación del body, uno por request: [("city", "1003652"), ...] (o ("province", "6")).
    warnings: avisos para el usuario (zonas aproximadas, barrios sin id, partes fuera de CABA).
    barrios:  barrios oficiales que tocan el área con margen (primero los del núcleo, después por distancia).
    names:    nombre de Zonaprop de cada campo, en el mismo orden que `fields`.
    """

    fields: list[tuple[str, str]]
    warnings: list[str]
    barrios: list[str]
    names: list[str]


def _gap_to_area(poly: Polygon, area: Area) -> float:
    """Separación entre un barrio y el núcleo del área; negativa si se superpone con un círculo."""
    bar = _barrios()
    gap = math.inf
    for c in area.circles:
        gap = min(gap, poly._dist_xy(*_xy(c.lat, c.lon)) - c.radius_m)
    for b in area.barrios:
        gap = min(gap, _poly_gap(poly, bar[b], max(area.margin_m, TOUCH_M)))
    return gap


def _leaves_caba(area: Area) -> bool:
    """¿El área con margen se sale de CABA (río o provincia)? Por muestreo."""
    bar = _barrios()
    for c in area.circles:
        r = c.radius_m + area.margin_m
        cx, cy = _xy(c.lat, c.lon)
        pts = [(cx, cy)] + [(cx + r * math.cos(a), cy + r * math.sin(a))
                            for a in (k * math.pi / 12 for k in range(24))]
        if any(_barrio_xy(x, y) is None for x, y in pts):
            return True
    if area.margin_m <= 0:
        return False
    reach = area.margin_m + OUT_M
    ring = [(area.margin_m * math.cos(a), area.margin_m * math.sin(a)) for a in (k * math.pi / 6 for k in range(12))]
    for b in area.barrios:
        others = [p for p in bar.values() if p is not bar[b] and _poly_gap(p, bar[b], reach) < reach]
        for x, y in bar[b]._vertices():
            if all(p._dist_xy(x, y, EDGE_M) >= EDGE_M for p in others):  # el barrio toca el borde de CABA
                return True
            # O el margen llega más allá del borde: un punto a `margen` del vértice queda lejos de todo barrio.
            if area.margin_m > OUT_M and any(all(p._dist_xy(x + dx, y + dy, OUT_M) >= OUT_M for p in (bar[b], *others))
                                             for dx, dy in ring):
                return True
    return False


@lru_cache(maxsize=64)
def _scope(area: Area) -> tuple[tuple, tuple, tuple, tuple]:
    t = _tables()
    bar = _barrios()
    hits = [(0, 0.0, b) for b in area.barrios]
    for name, poly in bar.items():
        if name not in area.barrios:
            gap = _gap_to_area(poly, area)
            if gap < area.margin_m:
                hits.append((1, gap, name))
    hits.sort(key=lambda h: h[:2])
    covered = [h[2] for h in hits]
    warnings = list(area.notes)
    fields: dict[tuple[str, str], str] = {}
    for name in covered:
        if name in t["city_of"]:
            zp_name, num = t["city_of"][name]
            fields.setdefault(("city", num), zp_name)
            continue
        neigh = [n for n, p in bar.items() if n != name and n in t["city_of"] and _poly_gap(p, bar[name], TOUCH_M) < TOUCH_M]
        for n in neigh:
            zp_name, num = t["city_of"][n]
            fields.setdefault(("city", num), zp_name)
        if neigh:
            warnings.append(f"{name} no existe como barrio en Zonaprop: se consultan sus vecinos "
                            f"({', '.join(neigh)}), donde suelen cargarse esos avisos. Filtrá por coordenadas.")
        else:
            fields.setdefault(("province", "6"), "Capital Federal")
            warnings.append(f"{name} no tiene id en Zonaprop ni vecinos con id: se consulta CABA entera.")
    for zp_name, num in t["unofficial"].items():
        z = t["zones"].get(zp_name)
        if z is None:
            warnings.append(f"{zp_name} (barrio de Zonaprop) no tiene centro aproximado: no se evalúa.")
            continue
        if area._dist_xy(*_xy(z.lat, z.lon)) - z.radius_m < area.margin_m:
            fields.setdefault(("city", num), zp_name)
            warnings.append(f"Se suma {zp_name}: Zonaprop lo trata como barrio aparte (no oficial) y se superpone "
                            f"con el área según un círculo aproximado de {z.radius_m:.0f} m.")
    if not covered:
        warnings.append("El área no toca ningún barrio de CABA: query_scope sólo cubre CABA.")
    elif _leaves_caba(area):
        warnings.append("Parte del área (con margen) cae fuera de CABA (río o provincia): esa parte no se consulta.")
    return tuple(fields), tuple(warnings), tuple(covered), tuple(fields.values())


def query_scope(area: Area) -> QueryScope:
    """Campos de ubicación de Zonaprop a consultar (uno por request) para cubrir el área con su margen.

    Incluye los barrios oficiales que se superponen con el área expandida (distancia < margen; con margen 0,
    sólo los del núcleo y los que se superponen con sus círculos), traducidos al id `city` de Zonaprop, más
    los barrios propios de Zonaprop (Abasto, Once, Congreso...) cuyo círculo aproximado toca el área. Un barrio
    oficial sin id (Agronomía) se cubre con sus vecinos. Resultado cacheado por área.
    """
    f, w, b, n = _scope(area)
    return QueryScope(list(f), list(w), list(b), list(n))


def area_drawing(area: Area) -> dict:
    """El área en el formato que dibuja `dashboard.build_dashboard`: polígonos oficiales del núcleo y un círculo.

    El margen de los polígonos no se dibuja (no se calcula el buffer); el dashboard lo informa en la etiqueta.
    """
    feats = [f for f in _data("barrios_caba.geojson")["features"] if f["properties"]["nombre"] in area.barrios]
    out: dict = {"label": area.spec or ", ".join(area.barrios), "margin_m": area.margin_m}
    if feats:
        out["geometry"] = {"type": "FeatureCollection", "features": feats}
    if area.circles:
        c = area.circles[0]
        out["circle"] = {"lat": c.lat, "lon": c.lon, "radius_m": c.radius_m}
    return out
