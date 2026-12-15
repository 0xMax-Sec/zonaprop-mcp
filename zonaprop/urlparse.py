"""Traduce una URL de listado de Zonaprop a filtros del endpoint.

Ejemplos soportados:
    /inmuebles-venta.html
    /inmuebles-alquiler-capital-federal.html
    /departamentos-venta-palermo-pagina-3.html
    /departamentos-alquiler-palermo-2-ambientes.html
    /departamentos-alquiler-capital-federal-menos-900000-pesos.html

Lo que no se reconoce se devuelve en `unparsed` para no fallar en silencio.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from urllib.parse import urlparse

ALLOWED_HOSTS = ("zonaprop.com.ar", "www.zonaprop.com.ar")
SLUG_RE = re.compile(r"[a-z0-9-]+")

# slug de tipo -> tipoDePropiedad ("" = todos)
PROPERTY_SLUGS = {
    "inmuebles": "",
    "departamentos": "2",
    "casas": "1",
    "ph": "2001",
    "terrenos": "26",
    "locales-comerciales": "5",
    "oficinas-comerciales": "4",
    "campos": "14",
    "quintas-vacacionales": "11",
    "cocheras": "32",
    "galpones": "8",
    "bodegas-galpones": "8",
    "fondos-de-comercio": "99",
    "hoteles": "38",
    "depositos": "45",
    "consultorios": "10",
    "edificios": "7",
}

# slug de operación -> tipoDeOperacion. venta=1 y alquiler=2 verificados contra el sitio;
# alquiler-temporal=4 NO verificado (correr `zonaprop probe-filters`).
OPERATION_SLUGS = {"alquiler-temporal": "4", "venta": "1", "alquiler": "2"}

SORT_SLUGS = {
    "orden-publicado-descendente": "more_recent",
    "orden-precio-ascendente": "price_asc",
    "orden-precio-descendente": "price_desc",
}

# Ubicaciones verificadas contra el sitio (2026-11-25): (campo del body, id).
# El resto se aprende de los avisos.
STATIC_LOCATIONS = {
    "capital-federal": ("province", "6"),
    "caba": ("province", "6"),
    "santa-fe": ("province", "25"),
    "palermo": ("city", "1003694"),
    "belgrano": ("city", "1003652"),
    "nunez": ("city", "1003697"),
    "villa-devoto": ("city", "1003658"),
    "las-canitas": ("zone", "1199839"),
    "palermo-hollywood": ("zone", "1003680"),
    "vicente-lopez": ("city", "1005064"),  # partido, GBA Norte
}

# Tipos de ambiente (moreFilters.roomType del endpoint) -> body.roomType
ROOM_TYPES = {
    "balcon": "1000100",
    "cocina": "1000133",
    "living-comedor": "1000132",
    "lavadero": "1000110",
    "toilette": "1000117",
    "dependencia": "1000105",
    "suite": "1000106",
}


@dataclass
class ParsedUrl:
    filters: dict = field(default_factory=dict)
    location_slug: str | None = None
    page: int = 1
    unparsed: list[str] = field(default_factory=list)
    path: str = "/inmuebles.html"


def slugify(text: str) -> str:
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")


def parse_url(url: str) -> ParsedUrl:
    if "://" in url:
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname not in ALLOWED_HOSTS:
            raise ValueError(f"Sólo se aceptan URLs https de zonaprop.com.ar: {url[:80]!r}")
        path = parsed.path
    else:
        path = url.split("?", 1)[0]
    slug = path.rsplit("/", 1)[-1]
    if not slug.endswith(".html"):
        raise ValueError(f"No parece una URL de listado de Zonaprop: {url[:80]!r}")
    slug = slug[: -len(".html")]
    # El slug termina en el header Referer: sólo [a-z0-9-] (sin CR/LF, %, espacios).
    if not SLUG_RE.fullmatch(slug):
        raise ValueError(f"URL de listado con caracteres no permitidos: {url[:80]!r}")
    out = ParsedUrl()

    m = re.search(r"-pagina-(\d+)$", slug)
    if m:
        out.page = int(m.group(1))
        slug = slug[: m.start()]
    out.path = "/" + slug + ".html"

    # tipo de propiedad (el más largo que matchee)
    for ps in sorted(PROPERTY_SLUGS, key=len, reverse=True):
        if slug == ps or slug.startswith(ps + "-"):
            out.filters["tipoDePropiedad"] = PROPERTY_SLUGS[ps]
            slug = slug[len(ps):].lstrip("-")
            break
    else:
        raise ValueError(f"Tipo de propiedad no reconocido en: {path}")

    for os_ in sorted(OPERATION_SLUGS, key=len, reverse=True):
        if slug == os_ or slug.startswith(os_ + "-"):
            out.filters["tipoDeOperacion"] = OPERATION_SLUGS[os_]
            slug = slug[len(os_):].lstrip("-")
            break

    rest = slug
    for s, v in SORT_SLUGS.items():
        if s in rest:
            out.filters["sort"] = v
            rest = rest.replace(s, "").strip("-")

    patterns = [
        # «mas-de-N» va antes que «N-ambientes»: si no, la regla general se queda con el número y deja «mas-de» como ubicación
        (r"(?:^|-)mas-de-(\d+)-ambientes?(?=-|$)", lambda m: {"ambientesminimo": int(m[1]) + 1}),
        (r"(?:^|-)(\d+)-ambientes?(?=-|$)", lambda m: {"ambientesminimo": int(m[1]), "ambientesmaximo": int(m[1])}),
        (r"(?:^|-)(\d+)-habitacion(?:es)?(?=-|$)", lambda m: {"habitacionesminimo": int(m[1]), "habitacionesmaximo": int(m[1])}),
        (r"(?:^|-)menos-(\d+)-(pesos|dolar(?:es)?)(?=-|$)",
         lambda m: {"preciomax": int(m[1]), "moneda": "1" if m[2] == "pesos" else "2"}),
        (r"(?:^|-)mas-(\d+)-(pesos|dolar(?:es)?)(?=-|$)",
         lambda m: {"preciomin": int(m[1]), "moneda": "1" if m[2] == "pesos" else "2"}),
        (r"(?:^|-)(\d+)-(\d+)-(pesos|dolar(?:es)?)(?=-|$)",
         lambda m: {"preciomin": int(m[1]), "preciomax": int(m[2]), "moneda": "1" if m[3] == "pesos" else "2"}),
    ]
    for pat, fn in patterns:
        m = re.search(pat, rest)
        if m:
            out.filters.update(fn(m))
            rest = (rest[: m.start()] + "-" + rest[m.end():]).strip("-")
            rest = re.sub(r"-{2,}", "-", rest)

    if re.search(r"(?:^|-)(?:mas-de|desde|hasta)(?:-|$)", rest):
        # Un rango que no conocemos no puede quedar como nombre de ubicación: saldría a buscarla al sitio.
        raise ValueError(f"Filtro de rango no reconocido en la URL ({rest!r}): pasalo con flags, p. ej. --rooms-min/--rooms-max")
    if rest:
        out.location_slug = rest
    return out
