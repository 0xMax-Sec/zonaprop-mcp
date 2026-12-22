"""Lógica de alto nivel: resolver búsquedas, paginar, normalizar, persistir."""
from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from . import geo
from .attributes import ATTRIBUTES, classify, matches
from .client import ZonapropClient, ZonapropError, BlockedError
from .conditions import extract as extract_conditions
from .normalize import BUDGET_FLAGS, normalize, is_complete, is_suspicious_price
from .store import Store, now
from .urlparse import PROPERTY_SLUGS, ROOM_TYPES, STATIC_LOCATIONS, parse_url, slugify

log = logging.getLogger("zonaprop.service")

# Nivel del locationId (V1-<letra>-<n>) -> campo del body. Verificado 2026-11-25:
#   B (provincia / CABA) -> province, C (barrio / ciudad) -> city, D (sub-barrio / zona) -> zone.
# Se manda UN solo campo: si van juntos, el endpoint ignora el más específico.
LEVEL_FIELDS = {"B": "province", "C": "city", "D": "zone"}
LOCATION_FIELDS = ("province", "city", "zone", "subZone", "valueZone")
# Para niveles no mapeados (p. ej. E / SUBZONA) se prueban estos.
CANDIDATE_LOCATION_FIELDS = ["subZone", "valueZone", "zone", "city"]
AUTO_LEARN_PAGES = 8

SORTS = {"relevance": "relevance", "newest": "more_recent", "more_recent": "more_recent",
         "price_asc": "price_asc", "price_desc": "price_desc"}
OPERATIONS = {"sale": "1", "venta": "1", "rent": "2", "alquiler": "2",
              "temporary_rent": "4", "alquiler-temporal": "4", "any": ""}
CURRENCIES = {"ars": "1", "pesos": "1", "usd": "2", "dolares": "2"}
PROPERTY_OPTIONS = {
    **PROPERTY_SLUGS,
    "departamento": "2", "depto": "2", "deptos": "2",
    "casa": "1",
    "galpon": "8", "galpones": "8", "bodega": "8",
    "deposito": "45",
    "local": "5", "local-comercial": "5", "locales": "5",
    "oficina": "4", "oficina-comercial": "4", "oficinas": "4",
    "consultorio": "10",
    "cochera": "32",
    "terreno": "26", "lote": "26", "lotes": "26",
    "quinta": "11", "quintas": "11",
    "campo": "14",
    "edificio": "7",
    "hotel": "38",
    "fondo-de-comercio": "99",
    "todos": "", "cualquiera": "",
}
USAGES = {
    "habitacional": "habitacional", "vivienda": "habitacional", "residencial": "habitacional",
    "profesional": "profesional", "apto-profesional": "profesional",
    "comercial": "comercial",
}
COMMERCIAL_TYPE_IDS = frozenset({"4", "5", "6", "7", "8", "10", "12", "13", "14", "32", "38", "44", "45", "99"})
LOCATION_ID_RE = re.compile(r"v1-([a-z])-(\d+)")


def _pick(options: dict[str, str], value: str, what: str) -> str:
    """Traduce un valor de entrada (del usuario o de un agente) a su código del endpoint.
    Un valor desconocido se rechaza acá, con la lista de válidos, en vez de viajar al sitio."""
    key = slugify(value).replace("-", "_") if what in ("operation", "sort") else slugify(value)
    for cand in (value.lower(), key, key.replace("_", "-")):
        if cand in options:
            return options[cand]
    raise ValueError(f"{what} inválido: {value[:40]!r}. Válidos: {', '.join(sorted(options))}")


@dataclass
class ResolvedSearch:
    filters: dict[str, Any]
    referer: str = "/inmuebles.html"
    post_filter_location: str | None = None  # locationId a exigir en la jerarquía
    # El sitio convierte monedas: una búsqueda en ARS trae avisos en USD. Se descartan.
    strict_currency: str | None = None
    # Orden pedido por el usuario. Al sitio SIEMPRE se le pide "more_recent": paginar por relevancia
    # devuelve avisos repetidos entre páginas y pierde otros (medido: 83 de 643, 13 %).
    local_sort: str | None = None
    # Modo área (v0.4): se consulta un campo de ubicación por request y se filtra por el polígono oficial.
    area: geo.Area | None = None
    near: tuple[float, float] | None = None  # punto de referencia del usuario: no filtra ni cambia la clave
    scope_fields: list[tuple[str, str]] = field(default_factory=list)
    scope_names: list[str] = field(default_factory=list)
    # Atributos pedidos, filtrados en casa con el texto del aviso: {"balcon": "si", "mascotas": "no_descartar"}
    want: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    m2_min: int | None = None
    m2_max: int | None = None
    expenses_max: int | None = None
    total_max: int | None = None

    @property
    def key(self) -> str:
        parts: list[Any] = [self.filters, self.post_filter_location, self.strict_currency]
        if self.area:  # lo que define el área, no cómo se escribió ("belgrano+300m" == "Belgrano + 0.3 km")
            a = self.area
            parts += [sorted(a.barrios), sorted((c.lat, c.lon, c.radius_m) for c in a.circles), a.margin_m,
                      self.scope_fields]
        if self.want:
            parts.append(self.want)
        if self.total_max is not None:
            parts.append({"total_max": self.total_max})
        raw = json.dumps(parts, sort_keys=True, default=str)
        return hashlib.sha256(raw.encode()).hexdigest()[:16]  # identificador, no es un control de seguridad


RESIDENTIAL_TYPES = frozenset({PROPERTY_SLUGS[k] for k in ("departamentos", "casas", "ph")})
# Avisos que el sitio lista como depto/casa/PH y son otra cosa (habitaciones por persona, residencias, cocheras).
# Se mira sólo el título, ya pasado por slugify, con patrones acotados: "depto de 2 habitaciones" no cae.
_OTHER_KIND_RE = re.compile(
    r"(?:^|-)alquil[a-z]{0,6}-(?:de-)?habitaci(?:on|ones)(?:-|$)"
    r"|(?:^|-)habitaci(?:on|ones)-(?:p-|para-|individual|compartid|en-(?:ph|casa|depto|departamento)(?:-|$))"
    r"|(?:^|-)pax(?:-|$)|(?:^|-)residencia-(?:estudiantil|universitaria)|(?:^|-)coliving(?:-|$)"
    r"|(?:^|-)(?:depto|departamento|ph|casa|piso)-compartid[oa]|^cochera(?:-|$)")


def is_other_kind(title: str | None) -> bool:
    return bool(_OTHER_KIND_RE.search(slugify(title or "")))


def mark_duplicates(items: list[dict[str, Any]]) -> int:
    """Mismo precio + expensas + m² + lugar = el mismo inmueble publicado dos veces. Marca los repetidos; no los saca."""
    first: dict[tuple[Any, ...], str] = {}
    marked = 0
    for it in items:
        pr, loc = it["price"], it["location"]
        m2 = it.get("coveredAreaM2") or it.get("totalAreaM2")
        place = ((round(loc["latitude"], 4), round(loc["longitude"], 4)) if loc.get("latitude") is not None
                 else slugify(loc.get("address") or "") or None)
        if pr["onRequest"] or not m2 or place is None:
            continue
        key = (pr["currency"], pr["amount"], (it.get("expenses") or {}).get("amount"), m2, place)
        if key not in first:
            first[key] = it["id"]
            continue
        it["posibleDuplicadoDe"] = first[key]
        if "posible_duplicado" not in it["flags"]:
            it["flags"].append("posible_duplicado")
        marked += 1
    return marked


def sort_items(items: list[dict[str, Any]], how: str | None) -> list[dict[str, Any]]:
    """Orden local. "relevance" y "more_recent" conservan el orden de llegada (más recientes primero)."""
    if how not in ("price_asc", "price_desc"):
        return items
    priced = [i for i in items if i["price"]["amount"] is not None]
    rest = [i for i in items if i["price"]["amount"] is None]
    return sorted(priced, key=lambda i: i["price"]["amount"], reverse=how == "price_desc") + rest


class ZonapropService:
    def __init__(self, store: Store | None = None, client: ZonapropClient | None = None,
                 on_progress: Callable[..., None] | None = None) -> None:
        self.store = store or Store()
        self.client = client or ZonapropClient()
        self.on_progress = on_progress
        self._learn_attempted: set[str] = set()

    def _progress(self, line: str | None, context: str = "", done: int = 0, total: int = 0) -> None:
        if self.on_progress:
            self.on_progress(line, context, done, total)

    def learn(self, filters: dict[str, Any], max_pages: int, stop_when: str | None = None) -> int:
        """Lee páginas sólo para poblar el índice de ubicaciones (y de paso guarda avisos)."""
        pages = 0
        who = f"aprendiendo '{stop_when}'" if stop_when else "aprendiendo ubicaciones"
        self._progress(f"{who} (hasta {max_pages} pág.)…", f"{who} · pág 1/{max_pages}", 0, max_pages)
        try:
            for _, data in self.client.iter_pages(filters, max_pages=max_pages):
                pages += 1
                items = [it for it in map(normalize, data["listPostings"]) if is_complete(it)]
                self.store.upsert(items)
                found = bool(stop_when and self.store.find_location(stop_when))
                eff = pages if (found or not items) else max_pages
                self._progress(f"[{who}] pág {pages}/{eff} · {len(items)} avisos",
                               f"{who} · pág {min(pages + 1, eff)}/{eff}", pages, eff)
                if found:
                    break
        finally:
            self._progress(None)
        return pages

    # -- resolución --------------------------------------------------------
    @staticmethod
    def _set_location(rs: ResolvedSearch, fld: str, val: str, label: str | None = None) -> None:
        for f in LOCATION_FIELDS:
            rs.filters.pop(f, None)
        rs.filters[fld] = val
        if label:
            rs.scope_names = [label]

    def _location_filters(self, slug: str, rs: ResolvedSearch) -> None:
        if slug in STATIC_LOCATIONS:
            self._set_location(rs, *STATIC_LOCATIONS[slug], label=slug)
            return
        by_id = LOCATION_ID_RE.fullmatch(slug)  # id explícito, p. ej. "V1-C-1003694"
        if by_id and by_id[1].upper() in LEVEL_FIELDS:
            self._set_location(rs, LEVEL_FIELDS[by_id[1].upper()], by_id[2], label=slug.upper())
            return
        matches = self.store.find_location(slug)
        if not matches and slug not in self._learn_attempted:
            # Las ubicaciones se aprenden de los propios avisos. Un intento por ubicación:
            # barrer CABA ordenado por recientes (diversidad de barrios) y reintentar.
            self._learn_attempted.add(slug)
            rs.notes.append(f"'{slug}' no estaba en la base: aprendí ubicaciones leyendo {AUTO_LEARN_PAGES} páginas de CABA.")
            self.learn({"province": "6", "sort": "more_recent"}, AUTO_LEARN_PAGES, stop_when=slug)
            matches = self.store.find_location(slug)
        if not matches:
            raise ZonapropError(
                f"Ubicación '{slug}' todavía no aprendida. Corré una búsqueda del área que la contiene "
                f"(p. ej. `zonaprop learn https://www.zonaprop.com.ar/inmuebles-venta-capital-federal.html`) "
                f"o usá directamente la URL de la provincia."
            )
        if len(matches) > 1:
            options = "; ".join(f"{m['name']} en {self._parent_name(m)} = {m['location_id']}" for m in matches[:8])
            raise ZonapropError(f"'{slug}' es ambiguo. Pasá el id como ubicación: {options}")
        loc = matches[0]
        letter, num = loc["location_id"].split("-")[1], loc["location_id"].split("-")[-1]
        fld = LEVEL_FIELDS.get(letter) or self.store.get_config(f"field_{letter}")
        if fld:
            self._set_location(rs, fld, num, label=loc["name"])
            return
        # Fallback correcto pero más lento: filtrar por la provincia padre y descartar del lado cliente.
        ancestor = self._province_ancestor(loc["location_id"])
        if not ancestor:
            raise ZonapropError(f"No encuentro la provincia que contiene a '{slug}'.")
        self._set_location(rs, "province", ancestor.split("-")[-1], label=loc["name"])
        rs.post_filter_location = loc["location_id"]
        rs.notes.append(
            f"Nivel de ubicación {letter} sin mapear: busco en la provincia y filtro '{loc['name']}' del lado cliente. "
            f"Corré `zonaprop probe-location {slug}` una vez para que sea directo."
        )

    def _parent_name(self, loc: dict[str, Any]) -> str:
        r = self.store.db.execute("SELECT name FROM locations WHERE location_id=? LIMIT 1",
                                  (loc["parent_id"],)).fetchone()
        return r["name"] if r else "?"

    def _province_ancestor(self, location_id: str) -> str | None:
        seen = set()
        cur = location_id
        while cur and cur not in seen:
            seen.add(cur)
            if cur.split("-")[1] == "B":
                return cur
            r = self.store.db.execute("SELECT parent_id FROM locations WHERE location_id=? LIMIT 1", (cur,)).fetchone()
            cur = r["parent_id"] if r else None
        return None

    def _apply_url(self, rs: ResolvedSearch, url: str) -> None:
        p = parse_url(url)
        rs.filters.update(p.filters)
        rs.referer = p.path
        if p.location_slug:
            self._location_filters(p.location_slug, rs)
        if p.page > 1:
            rs.notes.append(f"La URL apunta a la página {p.page}; arranco desde la 1.")

    @staticmethod
    def _apply_numeric(rs: ResolvedSearch, pairs: tuple[tuple[str, int | None], ...]) -> None:
        for field_name, val in pairs:
            if val is not None:
                rs.filters[field_name] = val

    @staticmethod
    def _apply_currency(rs: ResolvedSearch, *, currency: str | None, has_price_bound: bool) -> None:
        if rs.total_max is not None and rs.filters.get("preciomax") is None:
            rs.filters["preciomax"] = rs.total_max
        if currency:
            rs.filters["moneda"] = _pick(CURRENCIES, currency, "currency")
        if has_price_bound and not rs.filters.get("moneda"):
            # Zonaprop publica ventas en USD y alquileres en ARS
            rs.filters["moneda"] = "2" if rs.filters.get("tipoDeOperacion") == "1" else "1"
            rs.notes.append("Moneda no indicada: asumo USD para venta y ARS para alquiler.")
        if rs.filters.get("moneda") and (rs.filters.get("preciomin") is not None or rs.filters.get("preciomax") is not None):
            rs.strict_currency = {"1": "ARS", "2": "USD"}.get(rs.filters["moneda"])

    @staticmethod
    def _apply_usage(rs: ResolvedSearch, usage: str, *, explicit_type: bool) -> None:
        use = _pick(USAGES, usage, "usage")
        has_type = explicit_type or bool(rs.filters.get("tipoDePropiedad"))
        if use == "habitacional" and not has_type:
            rs.filters["tipoDePropiedad"] = "2"
            rs.notes.append("Uso habitacional sin tipo indicado: busco departamentos (podés pedir casa o ph).")
        elif use == "profesional" and rs.filters.get("tipoDePropiedad") not in COMMERCIAL_TYPE_IDS:
            rs.want["apto_profesional"] = "si"
        elif use == "comercial" and not has_type:
            rs.notes.append(
                "Uso comercial sin tipo específico: incluí todos los inmuebles; "
                "podés acotar con property_type (local, oficina, galpon, deposito, consultorio)."
            )

    def resolve(
        self, url: str | None = None, *, operation: str | None = None, property_type: str | None = None,
        location: str | None = None, price_min: int | None = None, price_max: int | None = None,
        currency: str | None = None, rooms_min: int | None = None, rooms_max: int | None = None,
        sort: str | None = None, room_types: list[str] | None = None, area: str | None = None,
        need: list[str] | None = None, avoid_no: list[str] | None = None, exclude: list[str] | None = None,
        usage: str | None = None, m2_min: int | None = None, m2_max: int | None = None,
        bedrooms_min: int | None = None, bedrooms_max: int | None = None, bathrooms_min: int | None = None,
        garages_min: int | None = None, expenses_max: int | None = None, total_max: int | None = None,
        near: str | None = None,
    ) -> ResolvedSearch:
        rs = ResolvedSearch(
            filters={}, m2_min=m2_min, m2_max=m2_max, expenses_max=expenses_max, total_max=total_max,
        )
        if url:
            self._apply_url(rs, url)
        if operation:
            rs.filters["tipoDeOperacion"] = _pick(OPERATIONS, operation, "operation")
        if property_type:
            rs.filters["tipoDePropiedad"] = _pick(PROPERTY_OPTIONS, property_type, "property_type")
        if location:
            self._location_filters(slugify(location), rs)
        self._apply_numeric(rs, (
            ("preciomin", price_min), ("preciomax", price_max),
            ("ambientesminimo", rooms_min), ("ambientesmaximo", rooms_max),
            ("metroscuadradomin", m2_min), ("metroscuadradomax", m2_max),
            ("habitacionesminimo", bedrooms_min), ("habitacionesmaximo", bedrooms_max),
            ("banos", bathrooms_min), ("garages", garages_min), ("expensasmaximo", expenses_max),
        ))
        self._apply_currency(rs, currency=currency,
                             has_price_bound=any(v is not None for v in (price_min, price_max, total_max)))
        rs.local_sort = _pick(SORTS, sort, "sort") if sort else rs.filters.get("sort")
        rs.filters["sort"] = "more_recent"
        if room_types:
            rs.filters["roomType"] = ",".join(_pick(ROOM_TYPES, r, "room_type") for r in room_types)
        if area:
            self._set_area(rs, area)
        rs.want = self._want(need, avoid_no, exclude)
        rs.near = geo.parse_point(near) if near else None
        if usage:
            self._apply_usage(rs, usage, explicit_type=bool(property_type))
        return rs

    @staticmethod
    def _want(need: list[str] | None, avoid_no: list[str] | None,
              exclude: list[str] | None = None) -> dict[str, str]:
        """Traduce listas de atributos a modos. Precedencia: avoid_no < exclude < need."""
        want: dict[str, str] = {}
        for keys, mode in ((avoid_no, "no_descartar"), (exclude, "no_confirmado"), (need, "si")):
            for raw in keys or []:
                key = slugify(raw).replace("-", "_")
                if key not in ATTRIBUTES:
                    raise ValueError(f"atributo inválido: {raw[:40]!r}. Válidos: {', '.join(ATTRIBUTES)}")
                want[key] = mode
        return want

    @staticmethod
    def _site_flags(rs: ResolvedSearch) -> dict[str, bool]:
        """Atributos que el sitio ya filtró en esta consulta (todo aviso que vuelve los tiene según el sitio)."""
        room_types = set(str(rs.filters.get("roomType") or "").split(","))
        return {"balcon": True} if ROOM_TYPES.get("balcon") in room_types else {}

    @staticmethod
    def _set_area(rs: ResolvedSearch, spec: str) -> None:
        if any(rs.filters.get(f) for f in LOCATION_FIELDS) or rs.post_filter_location:
            raise ValueError("Usá location (o una URL con barrio) o area, no las dos.")
        rs.area = geo.area_from_spec(spec)
        scope = geo.query_scope(rs.area)
        if not scope.fields:
            raise ValueError("El área no cubre ningún barrio que Zonaprop conozca: " + "; ".join(scope.warnings))
        rs.scope_fields = list(scope.fields)
        rs.scope_names = list(scope.names)
        rs.notes += list(dict.fromkeys([*rs.area.notes, *scope.warnings]))
        rs.notes.append(f"Área {rs.area.spec!r}: consulto {len(scope.fields)} zona(s) de Zonaprop "
                        f"({', '.join(scope.names)}) y me quedo con lo que cae adentro del polígono oficial.")

    # -- operaciones -------------------------------------------------------
    def _collect(self, rs: ResolvedSearch, filters: dict[str, Any], max_pages: int, max_items: int | None,
                 acc: dict[str, Any], progress_ctx: tuple[int, list[int], str] | None = None) -> None:
        """Pagina una consulta y suma a `acc` los avisos válidos, sin repetir ids."""
        acc["totals"].append(None)
        acc["site_pages"].append(None)
        acc["done"].append(False)
        start = {"start_page": acc["start_page"]} if acc["start_page"] != 1 else {}  # los clientes de test no lo conocen
        for page_num, data in self.client.iter_pages(filters, max_pages=max_pages, referer_path=rs.referer, **start):
            acc["pages"] += 1
            paging = data.get("paging") or {}
            acc["totals"][-1] = paging.get("total", acc["totals"][-1])
            acc["site_pages"][-1] = paging.get("totalPages", acc["site_pages"][-1])
            acc["done"][-1] = bool(paging.get("lastPage") or not data.get("listPostings"))
            before = len(acc["items"])
            stopped = False
            for raw in data["listPostings"]:
                reason = self._accept(rs, normalize(raw, operation_id=rs.filters.get("tipoDeOperacion") or None),
                                      acc)
                if reason:
                    acc["skipped"][reason] += 1
                if max_items and len(acc["items"]) >= max_items:
                    stopped = True
                    break
            if progress_ctx:
                idx, budgets, zlabel = progress_ctx
                site_pages = paging.get("totalPages")
                eff = (page_num if (stopped or paging.get("lastPage") or not data.get("listPostings"))
                       else min(max_pages, site_pages) if isinstance(site_pages, int) and site_pages > page_num
                       else max_pages)
                budgets[idx] = eff
                site = acc["totals"][-1]
                tot_s = f" · {site} en sitio" if site is not None else ""
                nxt = f"{zlabel} · pág {page_num + 1}/{eff}" if page_num < eff else zlabel
                self._progress(f"[{zlabel}] pág {page_num}/{eff} · +{len(acc['items']) - before} avisos "
                               f"({len(acc['items'])} guardados{tot_s})", nxt, sum(budgets[:idx]) + page_num, sum(budgets))
            if stopped:
                return

    @staticmethod
    def _accept(rs: ResolvedSearch, it: dict[str, Any], acc: dict[str, Any]) -> str | None:
        """None si el aviso entra (y lo agrega) o ya se vio; si no, el motivo del descarte.

        Todo aviso evaluado queda en `seen`: el mismo aviso puede volver desde otra zona y no debe contar dos veces.
        """
        if not is_complete(it) or it["id"] in acc["seen"]:
            return None
        if rs.post_filter_location and rs.post_filter_location not in {h["id"] for h in it["location"]["hierarchy"]}:
            return None  # no se marca como visto: es de otra ubicación, no un descarte
        acc["seen"].add(it["id"])
        reason = ZonapropService._reject(rs, it)
        if reason:
            return reason
        if rs.area and it["geo"]["inside"] is None:
            acc["skipped"]["unverified"] += 1  # se conserva, marcado: sin coordenadas o dirección aproximada
        if rs.total_max is not None and BUDGET_FLAGS.intersection(it["flags"]):
            acc["skipped"]["unverified_budget"] += 1  # idem: el total con expensas no se puede confirmar
        acc["items"].append(it)
        return None

    @staticmethod
    def _out_of_m2(rs: ResolvedSearch, it: dict[str, Any]) -> bool:
        cov = it.get("coveredAreaM2")
        m2 = cov if cov is not None else it.get("totalAreaM2")
        if m2 is None:
            return False
        return bool((rs.m2_min is not None and m2 < rs.m2_min) or (rs.m2_max is not None and m2 > rs.m2_max))

    @staticmethod
    def _over_budget(rs: ResolvedSearch, it: dict[str, Any]) -> bool:
        raw_exp = it.get("expenses")
        exp_cur = raw_exp.get("currency") if isinstance(raw_exp, dict) else "ARS"
        exp_val = (raw_exp.get("amount") if isinstance(raw_exp, dict) else raw_exp) or 0
        if rs.expenses_max is not None and exp_cur in (None, "ARS") and exp_val > rs.expenses_max:
            return True
        if rs.total_max is None:
            return False
        price = it.get("price") or {}
        amount = price.get("amount")
        if amount is None or price.get("onRequest"):
            return False
        price_cur = price.get("currency")
        expenses = exp_val if (price_cur is None or exp_cur in (None, price_cur)) else 0
        return bool(amount + expenses > rs.total_max)

    @staticmethod
    def _reject(rs: ResolvedSearch, it: dict[str, Any]) -> str | None:
        """Motivo para descartar el aviso, o None. Deja `attributes` (y `geo` en modo área) en el aviso."""
        if rs.strict_currency and not it["price"]["onRequest"] and it["price"]["currency"] != rs.strict_currency:
            return "currency"
        if is_suspicious_price(it):  # "$ 1", "Reservado": con o sin filtro de moneda
            return "suspicious"
        if rs.filters.get("tipoDePropiedad") in RESIDENTIAL_TYPES and is_other_kind(it.get("title")):
            return "not_requested"
        if ZonapropService._over_budget(rs, it):
            return "budget"
        if ZonapropService._out_of_m2(rs, it):
            return "m2"
        text = f"{it.get('title') or ''}\n{it.get('description') or ''}"
        it["attributes"] = classify(text, site=ZonapropService._site_flags(rs))
        if rs.want.get("apto_profesional") == "si" and "solo_profesional" in it["flags"]:
            it["flags"].remove("solo_profesional")  # es lo que se pidió: no hay nada que advertir
        it["conditions"] = extract_conditions(text)  # ajuste, depósito, garantías, disponibilidad, piso...
        if rs.area:
            loc = it["location"]
            exact = loc.get("addressVisibility") in (None, "EXACT")
            it["geo"] = geo.locate(loc.get("latitude"), loc.get("longitude"), rs.area, exact=exact)
            if it["geo"]["inside"] is False:
                return "outside"
        if rs.want and not matches(it["attributes"], rs.want):
            return "attributes"
        return None

    @staticmethod
    def _coverage(acc: dict[str, Any], zones: int, max_pages: int) -> tuple[dict[str, Any], str | None]:
        """Cuánto del listado se leyó. El sitio se recorre siempre del aviso más nuevo al más viejo."""
        known = [t for t in acc["site_pages"] if isinstance(t, int)]
        cov = {"pagesRead": acc["pages"], "pagesTotal": sum(known) if known else None,
               "complete": len(acc["done"]) == zones and all(acc["done"])}
        if cov["complete"]:
            return cov, None
        total = cov["pagesTotal"] if cov["pagesTotal"] is not None else "?"
        return cov, (f"Cobertura parcial: leí {acc['pages']} de {total} páginas (del aviso más nuevo al más viejo). "
                     f"Para seguir donde quedó: start_page={acc['start_page'] + max_pages}.")

    def run(self, rs: ResolvedSearch, max_pages: int = 1, max_items: int | None = None,
            track: bool = True, start_page: int = 1) -> dict[str, Any]:
        """Corre la búsqueda. En modo área, `max_pages` y `start_page` son por cada zona consultada."""
        acc: dict[str, Any] = {"items": [], "seen": set(), "pages": 0, "totals": [], "site_pages": [], "done": [],
                               "start_page": max(1, int(start_page)),
                               "skipped": {"currency": 0, "suspicious": 0, "outside": 0, "unverified": 0,
                                           "attributes": 0, "m2": 0, "budget": 0, "not_requested": 0,
                                           "unverified_budget": 0}}
        targets = [{**rs.filters, fld: val} for fld, val in rs.scope_fields] or [rs.filters]
        zones = len(targets)
        names = rs.scope_names if len(rs.scope_names) == zones else ["búsqueda"] * zones
        budgets = [max_pages] * zones
        if zones > 1:
            preview = ", ".join(names[:6]) + ("…" if zones > 6 else "")
            self._progress(f"buscando en {zones} zonas ({preview}) · hasta {max_pages} pág/zona", "", 0, sum(budgets))
        try:
            for idx, (filters, zname) in enumerate(zip(targets, names, strict=False)):
                zlabel = f"{zname} ({idx + 1}/{zones})" if zones > 1 else zname
                self._progress(None, f"{zlabel} · pág 1/{max_pages}", sum(budgets[:idx]), sum(budgets))
                self._collect(rs, filters, max_pages, max_items, acc, (idx, budgets, zlabel))
                if max_items and len(acc["items"]) >= max_items:
                    break
        finally:
            self._progress(None)
        duplicates = mark_duplicates(acc["items"])
        geo.set_near(acc["items"], rs.near)
        coverage, partial_note = self._coverage(acc, zones, max_pages)
        items = sort_items(acc["items"], rs.local_sort)
        had_history = self.store.search_has_history(rs.key)
        new_ids = self.store.upsert(items, search_key=rs.key if track else None)
        if rs.area and track:  # para rehacer `geo` al exportar: el store guarda el último estado del aviso
            self.store.set_config(f"area:{rs.key}", rs.area.spec)
        res = {
            "searchKey": rs.key,
            # En modo área es la suma por zona: un aviso puede contar en dos zonas.
            "totalOnSite": sum(t for t in acc["totals"] if t) if any(t is not None for t in acc["totals"]) else None,
            "pagesRead": acc["pages"] or None,
            "coverage": coverage,
            "siteOrder": rs.filters.get("sort"),  # orden en que se leyó el sitio; `sort` sólo ordena lo devuelto
            "returned": len(items),
            "skippedOtherCurrency": acc["skipped"]["currency"],
            "skippedSuspiciousPrice": acc["skipped"]["suspicious"],
            "skippedNotRequested": acc["skipped"]["not_requested"],
            "possibleDuplicates": duplicates,
            "newIds": new_ids if had_history else [],
            "firstRun": not had_history,
            "notes": [*rs.notes, partial_note] if partial_note else rs.notes,
            "items": items,
        }
        if rs.want:
            res["want"] = rs.want
            res["skippedByAttributes"] = acc["skipped"]["attributes"]
        if rs.m2_min is not None or rs.m2_max is not None:
            res["skippedByM2"] = acc["skipped"]["m2"]
        if rs.total_max is not None:
            res["skippedBudget"] = acc["skipped"]["budget"]
            res["unverifiedBudget"] = acc["skipped"]["unverified_budget"]
        if rs.near:
            res["near"] = {"lat": rs.near[0], "lon": rs.near[1]}
        if rs.area:
            res["area"] = rs.area.to_dict()
            res["skippedOutsideArea"] = acc["skipped"]["outside"]
            res["unverifiedLocation"] = acc["skipped"]["unverified"]
        return res

    def new_listings(self, rs: ResolvedSearch, max_pages: int = 3) -> dict[str, Any]:
        """Ordena por más recientes y devuelve sólo lo que esta búsqueda no había visto."""
        rs.filters["sort"] = "more_recent"
        res = self.run(rs, max_pages=max_pages)
        new = set(res["newIds"])
        res["items"] = [i for i in res["items"] if i["id"] in new]
        # Acá leer sólo las primeras páginas es lo esperado: el aviso de cobertura parcial sería ruido.
        res["notes"] = [n for n in res["notes"] if not n.startswith("Cobertura parcial")]
        if res["firstRun"]:
            res["notes"].append("Primera corrida de esta búsqueda: quedó como línea de base; "
                                "los nuevos aparecen desde la próxima.")
        return res

    # -- búsquedas guardadas ("watch") -------------------------------------
    MAX_WATCHES = 10  # cada una son requests al sitio en cada chequeo

    def watches(self) -> dict[str, Any]:
        """nombre -> filtros guardados (los argumentos de `resolve`). Una entrada ilegible queda como texto."""
        out: dict[str, Any] = {}
        for name, raw in self.store.config_prefix("watch:").items():
            # La base es un archivo del usuario: nombres con la forma que da watch_save y nunca más que el tope.
            if not re.fullmatch(r"[a-z0-9-]{1,40}", name) or len(out) >= self.MAX_WATCHES:
                continue
            try:
                out[name] = json.loads(raw)
            except (ValueError, RecursionError):
                out[name] = raw
        return out

    def watch_save(self, name: str, params: dict[str, Any]) -> str:
        """Guarda una búsqueda para `check_updates`. Valida los filtros ahora, no en cada chequeo."""
        slug = slugify(name or "")[:40]
        if not slug:
            raise ValueError("nombre inválido para la búsqueda guardada: usá letras o números")
        clean = {k: v for k, v in params.items() if v not in (None, "", [], ())}
        self.resolve(**clean)
        saved = self.store.config_prefix("watch:")
        if slug not in saved and len(saved) >= self.MAX_WATCHES:
            raise ValueError(f"tope de {self.MAX_WATCHES} búsquedas guardadas: quitá alguna antes de sumar otra")
        self.store.set_config(f"watch:{slug}", json.dumps(clean, ensure_ascii=False))
        return slug

    def watch_remove(self, name: str) -> bool:
        return self.store.del_config(f"watch:{slugify(name or '')[:40]}")

    def check_updates(self, pages: Callable[[ResolvedSearch], int] = lambda rs: 3) -> dict[str, Any]:
        """Corre cada búsqueda guardada y junta lo nuevo y las bajas de precio detectadas en este chequeo.

        `pages(rs)` decide cuántas páginas leer de cada una (el tope lo pone quien llama). Una búsqueda rota
        se informa como error y no frena a las demás.
        """
        since = now()
        searches: list[dict[str, Any]] = []
        for name, params in self.watches().items():
            try:
                if not isinstance(params, dict):
                    raise ValueError("la búsqueda guardada no se puede leer")
                rs = self.resolve(**params)
                res = self.new_listings(rs, max_pages=pages(rs))
            except (ZonapropError, ValueError, TypeError, AttributeError, KeyError) as e:
                # un aviso o un filtro guardado con forma inesperada no frena a las demás búsquedas
                searches.append({"name": name, "error": str(e) or type(e).__name__})
                continue
            searches.append({"name": name, "firstRun": res["firstRun"], "new": res["items"]})
        return {"searches": searches, "priceDrops": self.store.price_changes(since=since)}

    # -- diagnóstico -------------------------------------------------------
    def probe(self) -> dict[str, Any]:
        """Verifica que el endpoint responda fuera del navegador."""
        self._progress(None, "probe · verificando endpoint", 0, 1)
        try:
            data = self.client.fetch_page({"tipoDeOperacion": "2", "province": "6"}, 1,
                                          "/inmuebles-alquiler-capital-federal.html")
        except BlockedError as e:
            return {"ok": False, "blocked": True, "error": str(e)}
        except Exception as e:
            return {"ok": False, "blocked": False, "error": f"{type(e).__name__}: {e}"}
        finally:
            self._progress(None)
        first = normalize(data["listPostings"][0]) if data["listPostings"] else None
        return {"ok": True, "total": (data.get("paging") or {}).get("total"),
                "sample": {k: first[k] for k in ("id", "title", "price", "url")} if first else None}

    def probe_location_field(self, slug: str) -> dict[str, Any]:
        """Descubre qué campo del body filtra un nivel de ubicación (C, D, ...)."""
        matches = self.store.find_location(slug)
        if not matches:
            raise ZonapropError(f"'{slug}' no está aprendida todavía; corré `zonaprop learn` sobre su provincia.")
        loc = matches[0]
        letter, num = loc["location_id"].split("-")[1], loc["location_id"].split("-")[-1]
        if letter in LEVEL_FIELDS:
            return {"level": letter, "field": LEVEL_FIELDS[letter], "note": "Nivel ya verificado: no hace falta calibrar."}
        province = self._province_ancestor(loc["location_id"])
        base = {"tipoDeOperacion": "", "province": province.split("-")[-1] if province else None}
        total_cands = len(CANDIDATE_LOCATION_FIELDS)
        self._progress(f"calibrando '{slug}' ({total_cands} campos)…", f"calibrando '{slug}'", 0, total_cands)
        try:
            base_total = self.client.fetch_page(base, 1)["paging"]["total"]
            tried = []
            for idx, fld in enumerate(CANDIDATE_LOCATION_FIELDS, start=1):
                self._progress(f"probando campo {fld} ({idx}/{total_cands})…", f"calibrando '{slug}'", idx, total_cands)
                try:
                    data = self.client.fetch_page({"tipoDeOperacion": "", fld: num}, 1)
                except ZonapropError as e:
                    tried.append({"field": fld, "error": str(e)})
                    continue
                total = data["paging"]["total"]
                hits = sum(1 for p in data["listPostings"]
                           if loc["location_id"] in {h["id"] for h in normalize(p)["location"]["hierarchy"]})
                ok = total < base_total and data["listPostings"] and hits == len(data["listPostings"])
                tried.append({"field": fld, "total": total, "matching": f"{hits}/{len(data['listPostings'])}", "ok": bool(ok)})
                if ok:
                    self.store.set_config(f"field_{letter}", fld)
                    return {"level": letter, "field": fld, "provinceTotal": base_total, "tried": tried}
        finally:
            self._progress(None)
        return {"level": letter, "field": None, "provinceTotal": base_total, "tried": tried,
                "note": "Ningún campo filtró; se sigue usando el filtrado del lado cliente."}
