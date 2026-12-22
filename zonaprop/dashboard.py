"""Dashboard proptech autocontenido: explorador mapa + fichas fotográficas, Subte CABA offline, POIs Overpass en vivo,
comparador lado a lado, favoritos, modo claro/oscuro y estudio de mercado con títulos de acción.

Un solo archivo HTML: los datos viajan en <script type="application/json"> y toda la UI se construye en el navegador
con createElement/textContent/createElementNS (jamás innerHTML con datos). Depende de la red sólo para Leaflet (unpkg,
versión fija con SRI), tiles y capas opcionales de entorno (Overpass API); sin red, todo el explorador, los filtros,
la red de Subte CABA, el comparador y los gráficos funcionan igual.

Frontera de confianza: título, dirección, anunciante y evidencia los escribe el anunciante. Pasan por `clean_text`,
el JSON se escapa para no cerrar `<script>`, los links externos sólo apuntan a zonaprop.com.ar o coordenadas numéricas
en Google Maps, y las fotos sólo al CDN de Zonaprop. La Content-Security-Policy fija el hash SHA-256 del script propio.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import math
import os
import re
from collections import Counter
from datetime import datetime, UTC
from typing import Any

from .fsutil import atomic_write
from .geo import in_argentina
from .normalize import clean_text
from .tracker import (
    ATTRIBUTE_LABELS,
    DEAL_MAX,
    ENTRY_DEFAULT,
    MIN_ZONE_N,
    PRICEY_MIN,
    _months,
    area_m2,
    attr_value,
    condition_texts,
    detected_deposit,
    flag_labels,
    kind_of,
    listing_url,
    money,
    nearest_subte,
    subte_network,
    suspicious_price,
    vs_zona,
    zone_medians,
    zone_of,
)

LEAFLET_VERSION = "1.9.4"
LEAFLET_CSS = f"https://unpkg.com/leaflet@{LEAFLET_VERSION}/dist/leaflet.css"
LEAFLET_JS = f"https://unpkg.com/leaflet@{LEAFLET_VERSION}/dist/leaflet.js"
LEAFLET_CSS_SRI = "sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY="  # pragma: allowlist secret (SRI público)
LEAFLET_JS_SRI = "sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo="  # pragma: allowlist secret (SRI público)
TILE_URL = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}"
IMG_RE = re.compile(r"https://imgar\.zonapropcdn\.com/[A-Za-z0-9\-._~/%]{1,300}")
GMAPS_KEY_RE = re.compile(r"AIza[0-9A-Za-z_-]{20,60}")
MAX_AREA_POINTS = 20_000


# -- datos -----------------------------------------------------------------------------------------------------------
def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _coord(lat: Any, lon: Any) -> tuple[float, float] | None:
    try:
        la, lo = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(la) and math.isfinite(lo) and -90 <= la <= 90 and -180 <= lo <= 180) or (la == 0 and lo == 0):
        return None
    return round(la, 6), round(lo, 6)


def _image(item: dict[str, Any]) -> str | None:
    for url in item.get("images") or []:
        if isinstance(url, str) and IMG_RE.fullmatch(url):
            return url
    return None


def _attrs(item: dict[str, Any]) -> tuple[dict[str, str], dict[str, str]]:
    values, evidence = {}, {}
    for key in ATTRIBUTE_LABELS:
        value, _, ev = attr_value(item, key)
        if value != "?":
            values[key] = value
            if ev:
                evidence[key] = ev[:160]
    return values, evidence


def _geo(item: dict[str, Any]) -> dict[str, Any] | None:
    g = item.get("geo")
    if not isinstance(g, dict):
        return None
    dist = _finite(g.get("distance_m"))
    inside = g.get("inside")
    return {"in": inside if isinstance(inside, bool) else None, "d": round(dist) if dist is not None else None,
            "b": clean_text(g.get("barrio"), 60)}


UNCONFIRMED_EXPENSES = frozenset({"sin_expensas", "expensas_dudosas"})  # el total con expensas no se puede confirmar


def _dup_of(item: dict[str, Any]) -> str | None:
    """Id del aviso original si éste es un posible duplicado (sólo numérico: va a un texto de la ficha)."""
    dup = str(item.get("posibleDuplicadoDe") or "")
    return dup if dup.isdigit() and len(dup) <= 20 else None


def _record(item: dict[str, Any], medians: dict[str, float]) -> dict[str, Any] | None:
    pid = clean_text(item.get("id"), 40)
    if not pid:
        return None
    loc = item.get("location") or {}
    m = money(item)
    bad = suspicious_price(item)
    flags = item.get("flags") if isinstance(item.get("flags"), list) else []
    unconfirmed = bool(UNCONFIRMED_EXPENSES.intersection(f for f in flags if isinstance(f, str)))
    if bad:
        m.update(price=None, total=None)
    if unconfirmed:
        m["total"] = None  # no se muestra un total que el aviso no respalda
    m2 = area_m2(item)
    point = _coord(loc.get("latitude"), loc.get("longitude"))
    values, evidence = _attrs(item)
    modified = str(item.get("modifiedAt") or "")[:10]
    return {
        "id": pid,
        "t": clean_text(item.get("title")) or f"Aviso {pid}",
        "u": listing_url(item),
        "z": zone_of(item),
        "a": clean_text(loc.get("address"), 120),
        "c": m["currency"],
        "p": m["price"],
        # Como en el Excel: en pesos, o en la moneda del precio (`ec` sólo viaja cuando no son pesos).
        "e": m["expenses"] if m["expenses_currency"] in ("ARS", m["currency"]) else None,
        **({"ec": "USD"} if m["expenses"] is not None and m["expenses_currency"] == m["currency"] == "USD" else {}),
        "tot": m["total"],
        "m2": m2,
        "ppm2": round(m["price"] / m2) if m["price"] and m2 else None,
        "r": item.get("rooms") if isinstance(item.get("rooms"), int) else None,
        "lat": point[0] if point else None,
        "lon": point[1] if point else None,
        "subte": nearest_subte(point),
        "img": _image(item),
        "at": values,
        "ev": evidence,
        "pub": clean_text((item.get("contact") or {}).get("agencyName"), 120),
        "g": _geo(item),
        "bad": bad or None,
        "f": modified if re.fullmatch(r"\d{4}-\d{2}-\d{2}", modified) else None,
        "vz": vs_zona(item, medians),  # exacto: el dashboard y el Excel cuentan las mismas oportunidades
        "fl": flag_labels(item),
        "ux": unconfirmed,
        "sp": "solo_profesional" in flags or None,  # no sirve para vivir: va al final del orden por puntaje
        "cd": condition_texts(item),  # lo que el aviso dice del contrato (ya saneado por el tracker)
        "dm": detected_deposit(item),
        "op": item.get("operation") if item.get("operation") in ("rent", "temporary_rent", "sale") else None,
        "dup": _dup_of(item),
    }


def _rings(coords: Any, depth: int) -> list[Any]:
    if not isinstance(coords, list):
        return []
    if depth == 0:
        pts = [p for p in (_coord(c[1], c[0]) for c in coords if isinstance(c, list) and len(c) >= 2) if p]
        return [list(p) for p in pts] if len(pts) >= 3 else []
    return [r for r in (_rings(c, depth - 1) for c in coords) if r]


def _polygons(geojson: Any) -> list[Any]:
    if not isinstance(geojson, dict):
        return []
    kind = geojson.get("type")
    if kind == "FeatureCollection":
        return [p for f in geojson.get("features") or [] for p in _polygons(f)]
    if kind == "Feature":
        return _polygons(geojson.get("geometry"))
    if kind == "Polygon":
        poly = _rings(geojson.get("coordinates"), 1)
        return [poly] if poly else []
    if kind == "MultiPolygon":
        return _rings(geojson.get("coordinates"), 2)
    return []


def _clean_area(area: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(area, dict):
        return None
    if area.get("type") in ("Feature", "FeatureCollection", "Polygon", "MultiPolygon"):
        area = {"geometry": area}
    try:
        margin = min(max(float(area.get("margin_m") or 0), 0.0), 20_000.0)
    except (TypeError, ValueError):
        margin = 0.0
    out: dict[str, Any] = {"label": clean_text(area.get("label"), 120), "margin": round(margin)}
    circle = area.get("circle")
    if isinstance(circle, dict):
        center = _coord(circle.get("lat"), circle.get("lon"))
        radius = _finite(circle.get("radius_m"))
        if center and radius and 0 < radius <= 50_000:
            out["circle"] = {"lat": center[0], "lon": center[1], "r": round(radius)}
    polys, margin_polys = _polygons(area.get("geometry")), _polygons(area.get("margin_geometry"))
    if sum(len(ring) for poly in polys + margin_polys for ring in poly) <= MAX_AREA_POINTS:
        out["polys"], out["marginPolys"] = polys, margin_polys
    if not (out.get("circle") or out.get("polys")):
        return None
    return out


def embed_json(data: Any) -> str:
    """JSON seguro dentro de <script type="application/json">: sin '<', '>', '&' ni separadores Unicode."""
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    for raw, esc in (("<", "\\u003c"), (">", "\\u003e"), ("&", "\\u0026"), ("\u2028", "\\u2028"), ("\u2029", "\\u2029")):
        text = text.replace(raw, esc)
    return text


def _gmaps_key(google_maps_key: str | None = None) -> str | None:
    raw = google_maps_key if google_maps_key is not None else os.getenv("ZP_GOOGLE_MAPS_KEY")
    if raw is None or not raw.strip():
        return None
    key = raw.strip()
    if not GMAPS_KEY_RE.fullmatch(key):
        raise ValueError("Clave de Google Maps inválida (formato esperado: AIza...).")
    return key


def _near(near: Any) -> dict[str, float] | None:
    """Punto de referencia del usuario (lat, lon): sólo si es numérico y cae en Argentina; si no, se ignora."""
    try:
        lat, lon = near
        if not in_argentina(lat, lon):
            return None
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    return {"lat": lat, "lon": lon} if math.isfinite(lat) and math.isfinite(lon) else None


def _payload(items: list[dict[str, Any]], title: str, area: dict[str, Any] | None,
             gmaps_key: str | None = None, near: Any = None,
             entry: tuple[float, float] = ENTRY_DEFAULT) -> dict[str, Any]:
    records, seen = [], set()
    medians = zone_medians(items)
    for item in items:
        rec = _record(item, medians)
        if rec and rec["id"] not in seen:
            seen.add(rec["id"])
            records.append(rec)
    present = Counter(k for r in records for k in r["at"])
    return {
        "title": title,
        "tiles": TILE_URL,
        "gmapsKey": gmaps_key,
        "subte": subte_network()[0],
        "attributes": [[k, label] for k, label in ATTRIBUTE_LABELS.items() if present[k]],
        "hasGeo": any(r["g"] for r in records),
        "area": _clean_area(area),
        "near": _near(near),
        "entry": {"dep": _months(entry[0]), "fee": _months(entry[1])},
        "zoneMed": medians,
        "minZoneN": MIN_ZONE_N,
        "dealMax": DEAL_MAX,
        "priceyMin": PRICEY_MIN,
        "items": records,
    }


# -- interfaz: arquitectura de tokens (interface-design + ui-ux-pro-max + make-interfaces-feel-better) ---------------
STYLE = """
:root{
  --canvas:#FAF7F2;
  --surface-1:#FFFFFF;
  --surface-2:#F2ECE4;
  --surface-inset:#E7DFD3;
  --ink-1:#1C1917;
  --ink-2:#4A433E;
  --ink-3:#6B635D;
  --ink-4:#A8A29E;
  --border-subtle:rgba(28,25,23,.07);
  --border-default:rgba(28,25,23,.13);
  --border-strong:rgba(28,25,23,.26);
  --brand-vivid:#FF5500;
  --accent:#C2410C;
  --accent-ink:#FFFFFF;
  --accent-soft:rgba(194,65,12,.11);
  --deal:#0F766E;
  --deal-soft:rgba(15,118,110,.11);
  --over:#B91C1C;
  --over-soft:rgba(185,28,28,.10);
  --fav:#B45309;
  --fav-soft:rgba(180,83,9,.14);
  --warn:#92400E;
  --warn-soft:rgba(245,158,11,.18);
  --shadow-card:0 1px 2px rgba(28,25,23,.05),0 4px 12px rgba(28,25,23,.03);
  --shadow-hover:0 2px 6px rgba(194,65,12,.10),0 10px 24px rgba(28,25,23,.07);
  --r-xl:14px;--r-lg:11px;--r-md:8px;--r-sm:6px;
  --font-sans:"Plus Jakarta Sans",-apple-system,BlinkMacSystemFont,"Segoe UI",system-ui,sans-serif;
  --font-mono:"JetBrains Mono","SF Mono",ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
}
[data-theme="dark"]{
  --canvas:#12100E;
  --surface-1:#1B1816;
  --surface-2:#25211E;
  --surface-inset:#0C0A09;
  --ink-1:#F7F4F0;
  --ink-2:#D6CFC7;
  --ink-3:#A69D94;
  --ink-4:#78716C;
  --border-subtle:rgba(255,255,255,.07);
  --border-default:rgba(255,255,255,.13);
  --border-strong:rgba(255,255,255,.26);
  --brand-vivid:#FF5500;
  --accent:#FF6B2B;
  --accent-ink:#160802;
  --accent-soft:rgba(255,107,43,.16);
  --deal:#2DD4BF;
  --deal-soft:rgba(45,212,191,.14);
  --over:#F87171;
  --over-soft:rgba(248,113,113,.14);
  --fav:#FBBF24;
  --fav-soft:rgba(251,191,36,.16);
  --warn:#FBBF24;
  --warn-soft:rgba(251,191,36,.16);
  --shadow-card:0 1px 2px rgba(0,0,0,.4);
  --shadow-hover:0 6px 20px rgba(0,0,0,.5);
}
*{box-sizing:border-box}
[hidden]{display:none !important}
/* sin transiciones hasta el primer cuadro: el tema oscuro no se ve "entrar" al abrir la página */
:root:not(.ready) *,:root:not(.ready) *::before,:root:not(.ready) *::after{transition:none !important}
html{-webkit-font-smoothing:antialiased;-moz-osx-font-smoothing:grayscale}
body{margin:0;font:14.5px/1.5 var(--font-sans);color:var(--ink-1);background:var(--canvas)}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
:focus-visible{outline:2px solid var(--accent) !important;outline-offset:2px}
.skip-link{position:absolute;left:8px;top:-60px;z-index:1000;display:inline-flex;align-items:center;min-height:44px;
 padding:0 16px;border-radius:var(--r-md);background:var(--accent);color:var(--accent-ink);font-weight:600}
.skip-link:focus{top:8px;text-decoration:none}
.map-jump{display:none;align-items:center;min-height:44px;font-size:.84rem;font-weight:600}
.mono{font-family:var(--font-mono);font-variant-numeric:tabular-nums}

/* Barra superior */
.topbar{position:sticky;top:0;z-index:500;background:var(--surface-1);border-top:3px solid var(--accent);
 border-bottom:1px solid var(--border-default);padding:10px 20px;display:flex;flex-wrap:wrap;gap:12px;
 align-items:center;justify-content:space-between}
.brand{display:flex;align-items:center;gap:12px;min-width:0}
.brand-mark{width:38px;height:38px;border-radius:10px;background:var(--brand-vivid);color:#FFFFFF;
 display:inline-flex;align-items:center;justify-content:center;flex-shrink:0;
 box-shadow:0 2px 8px rgba(194,65,12,.28)}
.brand h1{margin:0;font-size:1.06rem;font-weight:700;letter-spacing:-.015em;text-wrap:balance}
.brand-search{margin:1px 0 0;font-size:.84rem;font-weight:500;color:var(--ink-2);overflow-wrap:anywhere}
.brand-sub{margin:1px 0 0;font-size:.8rem;color:var(--ink-3);font-variant-numeric:tabular-nums}
.top-actions{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.search-box{position:relative;display:inline-flex;align-items:center}
.search-box svg{position:absolute;left:10px;color:var(--ink-3);pointer-events:none}
.search-box input{width:230px;padding:7px 10px 7px 32px;border-radius:var(--r-md);border:1px solid var(--border-default);
 background:var(--surface-2);color:var(--ink-1);font:inherit;font-size:.86rem;
 transition:border-color 150ms ease-out,background-color 150ms ease-out}
.search-box input:focus{outline:none;border-color:var(--accent);background:var(--surface-1)}

button,select,input{font:inherit;color:var(--ink-1)}
.btn{display:inline-flex;align-items:center;gap:6px;padding:7px 11px;min-height:34px;border-radius:var(--r-md);
 border:1px solid var(--border-default);background:var(--surface-1);color:var(--ink-1);font-size:.83rem;font-weight:500;
 cursor:pointer;white-space:nowrap;
 transition:background-color 150ms ease-out,border-color 150ms ease-out,transform 120ms ease-out}
.btn:hover{background:var(--surface-2);border-color:var(--border-strong)}
.btn:active{transform:scale(.97)}
.btn[aria-pressed="true"],.btn.active{background:var(--accent);color:var(--accent-ink);border-color:var(--accent)}
.badge-cnt{font-family:var(--font-mono);font-size:.73rem;padding:1px 6px;border-radius:99px;background:var(--surface-2);
 color:var(--ink-2);font-variant-numeric:tabular-nums}
.btn[aria-pressed="true"] .badge-cnt{background:rgba(255,255,255,.22);color:inherit}

/* Shell Container */
.shell{max-width:1640px;margin:0 auto;padding:14px 20px 28px}

/* Executive KPI Ribbon (dashboard-design: one card, hairline dividers, wordless baselines) */
.kpi-strip{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));background:var(--surface-1);
 border:1px solid var(--border-default);border-radius:var(--r-xl);box-shadow:var(--shadow-card);
 margin-bottom:10px;overflow:hidden}
.kpi{padding:10px 14px;border-right:1px solid var(--border-subtle);position:relative}
.kpi:last-child{border-right:none}
.kpi-label{font-size:.72rem;font-weight:600;text-transform:uppercase;letter-spacing:.04em;color:var(--ink-3)}
.kpi-val{font-size:1.3rem;font-weight:700;letter-spacing:-.025em;margin:2px 0 1px;font-variant-numeric:tabular-nums}
.kpi-sub{font-size:.76rem;color:var(--ink-3);font-variant-numeric:tabular-nums;white-space:nowrap;
 overflow:hidden;text-overflow:ellipsis}
.kpi.deal-kpi{cursor:pointer;transition:background-color 140ms ease-out}
.kpi.deal-kpi:hover{background:var(--surface-2)}
.kpi.deal-kpi .kpi-val{color:var(--deal)}
.kpi.deal-kpi[aria-pressed="true"]{background:var(--deal-soft);box-shadow:inset 0 0 0 1.5px var(--deal)}

/* Primary Filter Toolbar + Collapsible Advanced Drawer (oil-ui: workspace above the fold) */
.filter-bar{background:var(--surface-1);border:1px solid var(--border-default);border-radius:var(--r-lg);
 box-shadow:var(--shadow-card);padding:9px 13px;margin-bottom:10px}
.filter-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:7px 9px;align-items:end}
.field{display:flex;flex-direction:column;gap:3px}
.field label,.field .lab{font-size:.74rem;font-weight:500;color:var(--ink-2)}
.field input[type=number],.field select{width:100%;padding:5px 8px;min-height:31px;border-radius:var(--r-md);
 border:1px solid var(--border-default);background:var(--surface-2);color:var(--ink-1);font-size:.82rem;
 font-variant-numeric:tabular-nums;transition:border-color 150ms ease-out,background-color 150ms ease-out}
.field input:focus,.field select:focus{outline:none;border-color:var(--accent);background:var(--surface-1)}
.active-chips{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-top:8px;padding-top:7px;
 border-top:1px solid var(--border-subtle)}
.f-chip{display:inline-flex;align-items:center;gap:5px;padding:2px 9px;border-radius:99px;font-size:.75rem;
 font-weight:600;background:var(--accent-soft);color:var(--accent);border:1px solid rgba(194,65,12,.22);cursor:pointer}
.f-chip:hover{background:var(--accent);color:var(--accent-ink)}
.adv-drawer{margin-top:8px;border-top:1px solid var(--border-subtle);padding-top:6px}
.adv-drawer > summary{list-style:none;cursor:pointer;display:flex;align-items:center;justify-content:space-between;
 font-weight:600;font-size:.81rem;color:var(--ink-2);user-select:none;padding:2px 0}
.adv-drawer > summary::-webkit-details-marker{display:none}
.summary-left{display:inline-flex;align-items:center;gap:7px}
.sub-panels{display:grid;grid-template-columns:1.75fr 1fr;gap:12px;margin-top:8px;padding-top:8px;
 border-top:1px solid var(--border-subtle)}
.attr-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(188px,1fr));gap:4px 10px}
.attr-row{display:grid;grid-template-columns:1fr 112px;align-items:center;gap:5px;font-size:.8rem}
.attr-row select{padding:3px 6px;border-radius:var(--r-sm);border:1px solid var(--border-default);background:var(--surface-2);
 font-size:.77rem}
.weights-box{background:var(--surface-2);border-radius:var(--r-md);padding:8px 11px}
.weights{display:grid;grid-template-columns:1fr 1fr;gap:8px 12px}
.weights input[type=range]{width:100%;accent-color:var(--accent);padding:0}
.hint{font-size:.78rem;color:var(--ink-3);margin:2px 0 6px}

/* Split-Screen Explorer */
.explorer{display:grid;grid-template-columns:minmax(0,1.06fr) minmax(400px,.94fr);gap:14px;align-items:start;margin-bottom:16px}
.list-col{min-width:0}
.list-head{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:8px}
.list-head h2{margin:0;font-size:.96rem;font-weight:700;letter-spacing:-.01em}
.list-controls{display:flex;align-items:center;gap:8px;font-size:.82rem;color:var(--ink-2)}
.list-controls select{padding:5px 9px;border-radius:var(--r-md);border:1px solid var(--border-default);
 background:var(--surface-1)}

/* Property Cards (#ranking) */
#ranking{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:10px}
.prop-card{display:grid;grid-template-columns:176px minmax(0,1fr);gap:14px;background:var(--surface-1);
 border:1px solid var(--border-default);border-radius:var(--r-xl);padding:10px;box-shadow:var(--shadow-card);
 transition:border-color 150ms ease-out,box-shadow 150ms ease-out,transform 150ms ease-out}
.prop-card:hover{border-color:var(--accent);box-shadow:var(--shadow-hover)}
.prop-media{position:relative;border-radius:var(--r-md);overflow:hidden;background:var(--surface-inset);min-height:132px;
 display:flex;align-items:center;justify-content:center}
.prop-media img{width:100%;height:100%;object-fit:cover;display:block;outline:1px solid rgba(0,0,0,.08);outline-offset:-1px}
.prop-placeholder{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:4px;padding:10px;
 color:var(--ink-3);text-align:center;font-size:.75rem}
.rank-pill{position:absolute;top:7px;left:7px;background:rgba(15,23,42,.82);color:#fff;font-family:var(--font-mono);
 font-size:.72rem;font-weight:600;padding:2px 7px;border-radius:var(--r-sm);font-variant-numeric:tabular-nums}
.score-pill{position:absolute;bottom:7px;left:7px;background:rgba(15,23,42,.82);color:#fff;font-family:var(--font-mono);
 font-size:.71rem;padding:2px 6px;border-radius:var(--r-sm);font-variant-numeric:tabular-nums}

.prop-body{display:flex;flex-direction:column;gap:5px;min-width:0}
.price-row{display:flex;flex-wrap:wrap;align-items:baseline;justify-content:space-between;gap:6px}
.price-main{font-size:1.12rem;font-weight:700;letter-spacing:-.02em;font-variant-numeric:tabular-nums}
.price-sub{font-size:.8rem;color:var(--ink-3);font-variant-numeric:tabular-nums}
.deal-pill{font-family:var(--font-mono);font-size:.72rem;font-weight:600;padding:2px 8px;border-radius:99px;
 font-variant-numeric:tabular-nums;border:1px solid transparent}
.deal-pill.good{background:var(--deal-soft);color:var(--deal);border-color:rgba(15,118,110,.25)}
.deal-pill.high{background:var(--over-soft);color:var(--over);border-color:rgba(185,28,28,.22)}
.deal-pill.mid{background:var(--surface-2);color:var(--ink-2)}

.prop-title{font-size:.93rem;font-weight:600;line-height:1.35;text-wrap:balance}
.prop-title a{color:var(--ink-1);display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;
 padding:13px 0;margin:-7px 0}
.prop-title a:hover{color:var(--accent)}
.prop-loc{font-size:.8rem;color:var(--ink-2)}
.specs-strip{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-top:1px}
.spec-pill{font-family:var(--font-mono);font-size:.76rem;padding:2px 7px;border-radius:var(--r-sm);
 background:var(--surface-2);color:var(--ink-1);font-variant-numeric:tabular-nums}
.spec-pill.owner{background:var(--deal-soft);color:var(--deal);font-family:var(--font-sans);font-weight:600}

.transit-row{display:flex;flex-wrap:wrap;gap:6px;align-items:center;font-size:.78rem;color:var(--ink-2)}
.subte-pill{display:inline-flex;align-items:center;gap:5px;padding:1px 8px 1px 4px;border-radius:99px;
 background:var(--surface-2);font-weight:500;font-variant-numeric:tabular-nums}
.entry-line{font-size:.8rem;font-weight:600;color:var(--ink-2);font-variant-numeric:tabular-nums;cursor:help}
.avail-field{max-width:220px;margin-bottom:8px}
.near-pill{display:inline-flex;align-items:center;gap:5px;padding:1px 8px;border-radius:99px;background:var(--surface-2);
 font-weight:500;font-variant-numeric:tabular-nums}
.subte-dot{display:inline-flex;align-items:center;justify-content:center;width:17px;height:17px;border-radius:50%;
 font-size:.69rem;font-weight:800;color:#fff}

.chips-row{display:flex;flex-wrap:wrap;gap:4px}
.chip{display:inline-block;font-size:.72rem;font-weight:500;padding:1px 7px;border-radius:99px;
 background:var(--deal-soft);color:var(--deal)}
.chip.no{background:var(--over-soft);color:var(--over)}
.chip.unk{background:var(--surface-2);color:var(--ink-3)}
.chip.cond{background:var(--surface-2);color:var(--ink-2);max-width:100%;overflow-wrap:anywhere}
.cond-row{display:flex;flex-wrap:wrap;gap:4px}
.chip.warn{background:var(--warn-soft);color:var(--warn);border:1px solid rgba(146,64,14,.28)}
.verify-row{display:flex;flex-wrap:wrap;gap:4px;align-items:center}
.verify-lab{font-size:.72rem;font-weight:700;color:var(--warn)}
.fresh{font-size:.76rem;color:var(--ink-3)}
.score-bar{display:flex;height:6px;border-radius:99px;background:var(--surface-inset);overflow:hidden;margin-top:2px}
.score-bar .seg{display:block;height:100%}
.seg-p{background:#1757ac}.seg-q{background:#6aabf1}.seg-m{background:#A8A29E}.seg-a{background:#c2410c}.seg-n{background:#0E7490}
.st-row{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.st-sel,.st-note{min-height:34px;padding:4px 8px;border-radius:var(--r-sm);border:1px solid var(--border-default);
 background:var(--surface-2);font-size:.8rem}
.st-note{flex:1 1 180px;min-width:0}
.prop-card.st-descartado{opacity:.62}
.prop-card.st-descartado .prop-title a{text-decoration:line-through}

.card-foot{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;margin-top:auto;
 padding-top:6px;border-top:1px solid var(--border-subtle)}
.card-btns{display:flex;flex-wrap:wrap;gap:5px}
.icon-btn{display:inline-flex;align-items:center;gap:4px;padding:4px 8px;min-height:28px;border-radius:var(--r-sm);
 border:1px solid var(--border-default);background:var(--surface-1);color:var(--ink-2);font-size:.76rem;cursor:pointer;
 transition:background-color 150ms ease-out,border-color 150ms ease-out,color 150ms ease-out}
.icon-btn:hover{background:var(--surface-2);color:var(--ink-1)}
.icon-btn.fav-on{background:var(--fav-soft);border-color:var(--fav);color:var(--fav);font-weight:600}
.icon-btn.cmp-on{background:var(--accent-soft);border-color:var(--accent);color:var(--accent);font-weight:600}
.ext-links{display:flex;flex-wrap:wrap;gap:8px;font-size:.78rem;font-weight:500}

/* Sticky Map Studio */
.map-col{position:sticky;top:132px;background:var(--surface-1);border:1px solid var(--border-default);
 border-radius:var(--r-xl);padding:10px;box-shadow:var(--shadow-card)}
.map-bar{display:flex;flex-wrap:wrap;gap:5px;align-items:center;margin-bottom:8px}
.map-bar select,.map-bar input[type=number]{padding:5px 8px;min-height:30px;border-radius:var(--r-sm);
 border:1px solid var(--border-default);background:var(--surface-2);font-size:.78rem;width:auto}
.map-bar input[type=number]{width:82px;font-variant-numeric:tabular-nums}
.tog{position:relative;display:inline-flex;align-items:center;gap:6px;padding:4px 8px;min-height:30px;
 border:1px solid var(--border-default);border-radius:var(--r-sm);background:var(--surface-1);font-size:.78rem;cursor:pointer}
.tog input{position:absolute;inset:-1px;width:calc(100% + 2px);height:calc(100% + 2px);margin:0;opacity:0;cursor:pointer}
.tog::before{content:"";width:14px;height:14px;border:1.5px solid var(--border-strong);border-radius:3px;
 background:var(--surface-1);flex:none}
.tog:has(input:checked)::before{background:var(--accent);border-color:var(--accent);
 box-shadow:inset 0 0 0 2px var(--surface-1)}
.tog:has(input:focus-visible){outline:2px solid var(--accent);outline-offset:2px}
.poi-btn{display:inline-flex;align-items:center;gap:5px;padding:4px 9px;min-height:30px;border-radius:99px;
 border:1px solid var(--border-default);background:var(--surface-1);font-size:.77rem;font-weight:500;cursor:pointer;
 transition:background-color 150ms ease-out,border-color 150ms ease-out,color 150ms ease-out}
.poi-btn:hover{background:var(--surface-2)}
.poi-btn[aria-pressed="true"],#btn-pin[aria-pressed="true"]{background:var(--accent);color:var(--accent-ink);border-color:var(--accent)}
.my-pin{background:#0E7490;border:3px solid #fff;border-radius:50%;box-shadow:0 2px 6px rgba(0,0,0,.45)}
.rank-pin{border:2px solid #1C1917;border-radius:50%;font:700 12px/22px var(--font-mono);text-align:center;
 box-shadow:0 1px 4px rgba(0,0,0,.4);cursor:pointer}
.rank-pin.hl{box-shadow:0 0 0 3px var(--accent),0 1px 4px rgba(0,0,0,.4)}
path.dim{opacity:.55}
.map{height:64vh;min-height:420px;border-radius:var(--r-lg);border:1px solid var(--border-subtle);background:var(--surface-inset)}
.notice{padding:36px 22px;color:var(--ink-3);text-align:center;font-size:.88rem}
.legend{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center;font-size:.76rem;color:var(--ink-3);margin-top:8px;
 font-variant-numeric:tabular-nums}
.sw{display:inline-block;width:11px;height:11px;border-radius:50%;border:1px solid rgba(0,0,0,.3);
 vertical-align:-1px;margin-right:4px}

/* Comparator Table */
.card-sec{background:var(--surface-1);border:1px solid var(--border-default);border-radius:var(--r-xl);
 padding:16px 18px;box-shadow:var(--shadow-card);margin-bottom:16px}
.sec-head{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:12px}
.sec-head h2{margin:0;font-size:1rem;font-weight:700}
.cmp-wrap{overflow-x:auto}
.cmp-table{width:100%;border-collapse:collapse;font-size:.83rem;font-variant-numeric:tabular-nums}
.cmp-table th,.cmp-table td{padding:8px 10px;border-bottom:1px solid var(--border-subtle);text-align:left;vertical-align:top}
.cmp-table th{width:160px;color:var(--ink-3);font-weight:600;background:var(--surface-2)}
.cmp-best{color:var(--deal);font-weight:700}

/* Market Analytics Studio */
.charts{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px}
.chart-card{background:var(--surface-1);border:1px solid var(--border-default);border-radius:var(--r-xl);
 padding:14px 16px;box-shadow:var(--shadow-card)}
.chart-kicker{font-size:.72rem;font-weight:700;text-transform:uppercase;letter-spacing:.05em;color:var(--accent);margin-bottom:2px}
.chart-card h2{font-size:.93rem;font-weight:700;margin:0 0 10px;line-height:1.35;text-wrap:balance}
svg text{font-size:11.5px;fill:var(--ink-1);font-family:var(--font-sans)}
svg .bar{fill:var(--accent);cursor:pointer;transition:opacity 140ms ease-out}
svg .bar.dim{opacity:.38}
svg .bar.few{opacity:.45}
svg .dotm.dim{opacity:.4}
svg .range{stroke:var(--ink-3);stroke-width:3;stroke-linecap:round}
svg .dotm{fill:var(--accent);stroke:var(--surface-1);stroke-width:1.5;cursor:pointer}
svg .tick{stroke:var(--ink-3);stroke-width:1}
svg .dot{stroke:var(--surface-1);stroke-width:1}
svg .bar:hover{opacity:.85}
svg .axis{stroke:var(--border-strong);stroke-width:1}
svg .grid{stroke:var(--border-subtle);stroke-width:1}
svg .ref-line{stroke:var(--deal);stroke-width:1.4;stroke-dasharray:4 4}
svg .muted{fill:var(--ink-3);font-family:var(--font-mono);font-size:11px}

/* Leaflet Popups */
.pop{max-width:270px;font:13px/1.42 var(--font-sans);color:#121820}
.pop img{width:100%;height:130px;object-fit:cover;border-radius:6px;margin-bottom:6px}
.pop strong{display:block;margin-bottom:3px;font-size:13.5px}
.empty{color:var(--ink-3);font-size:.88rem;padding:18px;text-align:center;background:var(--surface-1);
 border:1px dashed var(--border-default);border-radius:var(--r-lg)}
footer{padding:14px 20px 28px;color:var(--ink-3);font-size:.78rem;text-align:center}

@media (max-width:1120px){
  .topbar{position:static}
  .explorer{grid-template-columns:1fr}
  .map-col{position:static;order:-1}
  .map{height:50vh;min-height:320px}
  .kpi-strip{grid-template-columns:repeat(2,minmax(0,1fr))}
  .kpi{border-bottom:1px solid var(--border-subtle)}
  .charts{grid-template-columns:1fr}
  .sub-panels{grid-template-columns:1fr}
}
@media (min-width:641px){
  .basic-filters > summary{display:none}
}
@media (max-width:640px){
  .topbar{padding:8px 12px;gap:8px}
  .brand h1{font-size:1rem}
  .brand-mark{display:none}
  .top-actions{width:100%}
  .search-box{flex:0 0 100%}
  .search-box,.search-box input{width:100%}
  .adv-drawer > summary .hint{display:none}
  .search-box input{min-height:44px}
  .btn,.icon-btn,.poi-btn,.tog,.f-chip{min-height:44px}
  .icon-btn{padding:0 12px}
  .poi-btn,.tog{padding:0 12px}
  .ext-links a{display:inline-flex;align-items:center;min-height:44px;padding:0 4px}
  .field input[type=number],.field select,.map-bar select,.map-bar input[type=number],.attr-row select,
  .list-controls select,.st-sel,.st-note{min-height:44px}
  .weights input[type=range]{min-height:44px}
  .map-bar input[type=number]{width:96px}
  .prop-card{grid-template-columns:1fr}
  .prop-media{height:170px}
  .shell{padding:10px 12px 24px}
  .kpi-strip{display:flex;overflow-x:auto;scroll-snap-type:x proximity;margin-bottom:8px}
  .kpi{flex:0 0 auto;min-width:148px;padding:8px 12px;border-bottom:none;scroll-snap-align:start}
  .kpi-val{font-size:1.12rem}
  .filter-bar{padding:6px 10px}
  .basic-filters > summary{display:flex;align-items:center;gap:8px;min-height:44px;cursor:pointer;font-weight:600;
   font-size:.85rem;color:var(--ink-2);list-style:none}
  .basic-filters > summary::-webkit-details-marker{display:none}
  .basic-filters > summary::after{content:"▾";margin-left:auto}
  .basic-filters:not([open]) + .active-chips{margin-top:0}
  .map-col{order:0}
  .leaflet-touch .leaflet-bar a{width:44px;height:44px;line-height:44px}
  .list-head{flex-wrap:wrap}
  .map-jump{display:inline-flex}
}
"""

SCRIPT = r"""
(function () {
  'use strict';
  var LINK = 'https://www.zonaprop.com.ar/';
  var IMG = 'https://imgar.zonapropcdn.com/';
  var GMAPS_Q = 'https://www.google.com/maps/search/?api=1&query=';
  var GMAPS_SV = 'https://www.google.com/maps/@?api=1&map_action=pano&viewpoint=';
  var GMAPS_SDK = 'https://maps.googleapis.com/maps/api/js?key=';
  var OVERPASS = 'https://overpass-api.de/api/interpreter';
  var ESRI_BASE = 'https://server.arcgisonline.com/ArcGIS/rest/services/';
  var TILES = {
    topo: {
      urls: [ESRI_BASE + 'World_Topo_Map/MapServer/tile/{z}/{y}/{x}'],
      attr: '© Esri · OpenStreetMap contributors'
    },
    dark: {
      urls: [
        ESRI_BASE + 'Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}',
        ESRI_BASE + 'Canvas/World_Dark_Gray_Reference/MapServer/tile/{z}/{y}/{x}'
      ],
      attr: '© Esri'
    },
    sat: {
      urls: [
        ESRI_BASE + 'World_Imagery/MapServer/tile/{z}/{y}/{x}',
        ESRI_BASE + 'Reference/World_Boundaries_And_Places/MapServer/tile/{z}/{y}/{x}'
      ],
      attr: '© Esri'
    }
  };
  var SUBTE_COLORS = { A: '#00AEEF', B: '#ED1C24', C: '#0068B3', D: '#008452', E: '#762A83', H: '#D9A400' };
  var POI_DEFS = {
    bus: { label: 'Colectivos', color: '#2563EB',
      q: 'node["highway"="bus_stop"](__B__);node["public_transport"="platform"]["bus"="yes"](__B__);' },
    food: { label: 'Bares y cafés', color: '#D9480F', q: 'node["amenity"~"^(bar|cafe|pub|restaurant)$"](__B__);' },
    edu: { label: 'Escuelas y universidades', color: '#7C3AED',
      q: 'nwr["amenity"~"^(school|university|college|kindergarten)$"](__B__);' },
    parking: { label: 'Estacionamientos', color: '#0D9488', q: 'nwr["amenity"="parking"](__B__);' },
    green: { label: 'Plazas y parques', color: '#16A34A', q: 'nwr["leisure"="park"](__B__);' }
  };
  // barato -> caro frente a la mediana de la zona; tonos claros con borde oscuro, gris = sin con qué comparar
  var COLORS = ['#1757ac', '#6aabf1', '#A8A29E', '#f4a77a', '#c2410c'];
  var INK_ON = ['#FFFFFF', '#1C1917', '#1C1917', '#1C1917', '#FFFFFF'];
  var NO_COLOR = '#A8A29E';
  var PIN_COLOR = '#0E7490';
  var TOP_N = 15;
  // ponytail: sin expensas declaradas se asume 15 % del alquiler para ordenar; ajustar si hay un dato mejor
  var EXP_FALLBACK = 1.15;
  var SVG = 'http://www.w3.org/2000/svg';
  var KX = 91573, KY = 110933;
  var ICONS = {
    star: ['M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01L12 2z'],
    scale: [
      'M16 16l3-8 3 8c-.87.65-1.92 1-3 1s-2.13-.35-3-1z',
      'M2 16l3-8 3 8c-.87.65-1.92 1-3 1s-2.13-.35-3-1z',
      'M7 21h10', 'M12 3v18', 'M3 7h18'
    ],
    focus: ['M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z', 'M12 2v2', 'M12 20v2', 'M2 12h2', 'M20 12h2'],
    home: ['M3 10.5L12 3l9 7.5V21a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V10.5z', 'M9 22V12h6v10']
  };

  var DATA = JSON.parse(document.getElementById('zp-data').textContent);
  var ITEMS = DATA.items;
  var SUBTE = DATA.subte || [];
  var ATTRS = DATA.attributes;
  var MIN_N = DATA.minZoneN || 5, DEAL = DATA.dealMax, PRICEY = DATA.priceyMin;
  var LABEL = Object.create(null);
  ATTRS.forEach(function (a) { LABEL[a[0]] = a[1]; });
  var MODES = [['any', 'Indistinto'], ['si_o_desconocido', 'Sí o no dice'], ['si', 'Confirmado']];

  var map = null, tileLayer = null, layer = null, markers = Object.create(null), pinMarkers = Object.create(null);
  var RankIcon = null;
  var subteOn = false, subteLayer = null;
  var poiActive = Object.create(null), poiLayers = Object.create(null), poiPoints = Object.create(null);
  var poiCache = Object.create(null);
  // pin.has = hay punto de referencia (se ve y mide distancias); pin.on = además filtra por radio.
  var ENTRY = { dep: 1, fee: 0 };
  var pin = { has: false, on: false, lat: -34.6037, lon: -58.3816, mk: null, circle: null };
  var gmap = null, gmapLoaded = false, usingGmaps = false, gMarkers = [], gSubte = [], gPin = null, gPinCircle = null;
  var states = Object.create(null), compareIds = [], onlyDeals = false, lastFiltered = [];
  var ST_LABEL = { visitar: 'Visitar', visitado: 'Visitado', descartado: 'Descartado' };

  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }
  function sv(tag, attrs, text) {
    var n = document.createElementNS(SVG, tag);
    Object.keys(attrs || {}).forEach(function (k) { n.setAttribute(k, String(attrs[k])); });
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }
  function svgIcon(name, size) {
    var s = sv('svg', { viewBox: '0 0 24 24', width: size || 14, height: size || 14, fill: 'none',
      stroke: 'currentColor', 'stroke-width': '1.85', 'stroke-linecap': 'round', 'stroke-linejoin': 'round',
      'aria-hidden': 'true' });
    (ICONS[name] || ICONS.home).forEach(function (d) { s.appendChild(sv('path', { d: d })); });
    return s;
  }
  function clear(n) { while (n.firstChild) n.removeChild(n.firstChild); }
  function num(v) { return typeof v === 'number' && isFinite(v) ? v : null; }
  function safeUrl(u, prefix) { return typeof u === 'string' && u.indexOf(prefix) === 0 ? u : null; }
  function fold(s) {
    s = String(s || '').toLowerCase();
    return s.normalize ? s.normalize('NFD').replace(/[\u0300-\u036f]/g, '') : s;
  }
  function distM(la1, lo1, la2, lo2) {
    var dx = (lo2 - lo1) * KX, dy = (la2 - la1) * KY;
    return Math.sqrt(dx * dx + dy * dy);
  }
  function coordQuery(it) {
    if (num(it.lat) === null || num(it.lon) === null) return null;
    if (it.lat < -90 || it.lat > 90 || it.lon < -180 || it.lon > 180) return null;
    return Number(it.lat.toFixed(6)) + ',' + Number(it.lon.toFixed(6));
  }
  function extLink(href, text) {
    var a = el('a', null, text);
    a.href = href;
    a.target = '_blank';
    a.rel = 'noopener noreferrer';
    return a;
  }
  function attachPopup(mk, builder) {
    mk.bindPopup(function () { return builder(); }, { maxWidth: 290 });
  }
  function money(cur, v) {
    if (num(v) === null) return 'Consultar';
    return (cur === 'USD' ? 'US$ ' : '$ ') + Math.round(v).toLocaleString('es-AR');
  }
  function moneyShort(cur, v) {
    if (num(v) === null) return '—';
    var pfx = cur === 'USD' ? 'US$ ' : '$ ', a = Math.abs(v);
    if (a >= 1000000) return pfx + (v / 1000000).toLocaleString('es-AR', { maximumFractionDigits: 2 }) + 'M';
    if (a >= 10000) return pfx + Math.round(v / 1000).toLocaleString('es-AR') + 'k';
    return pfx + Math.round(v).toLocaleString('es-AR');
  }
  function short(text, n) { text = String(text || ''); return text.length > n ? text.slice(0, n - 1) + '…' : text; }
  function sorted(a) { return a.slice().sort(function (x, y) { return x - y; }); }
  function quantile(s, q) {
    if (!s.length) return null;
    var pos = (s.length - 1) * q, lo = Math.floor(pos), hi = Math.ceil(pos);
    return s[lo] + (s[hi] - s[lo]) * (pos - lo);
  }
  function median(a) { return quantile(sorted(a), 0.5); }
  function inputNum(id) {
    var n = $(id);
    if (!n || n.disabled || n.closest('[hidden]') || n.value === '') return null;
    var v = Number(n.value);
    return isFinite(v) && v > 0 ? v : null;
  }
  function attrOf(it, k) { return (it.at && it.at[k]) || '?'; }
  // Total con expensas para ordenar: el declarado; si no hay (o está dudoso), alquiler + 15 % (EXP_FALLBACK).
  function expCur(it) { return it.ec || 'ARS'; }
  function rankTotal(it) {
    if (num(it.p) === null) return null;
    if (it.c !== 'ARS') return num(it.e) !== null && it.c === expCur(it) && !it.ux ? it.p + it.e : it.p;
    return num(it.e) !== null && !it.ux ? it.p + it.e : it.p * EXP_FALLBACK;
  }
  function daysAgo(f) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(f || '');
    if (!m) return null;
    var now = new Date();
    var n = Math.round((new Date(now.getFullYear(), now.getMonth(), now.getDate()) -
      new Date(+m[1], +m[2] - 1, +m[3])) / 86400000);
    return n < 0 ? 0 : n;
  }
  function freshText(it) {
    var n = daysAgo(it.f);
    if (n === null) return null;
    return n === 0 ? 'actualizado hoy' : n === 1 ? 'actualizado ayer' : 'actualizado hace ' + n + ' días';
  }
  function subteText(it) {
    if (!it.subte || num(it.subte.d) === null) return null;
    return 'Subte ' + it.subte.l + ' ' + it.subte.s + ' a ' + it.subte.d + ' m';
  }

  // -- persistencia liviana (estado de cada aviso + tema); localStorage puede tirar excepción (file://, modo privado) --
  function stateOf(id) { return states[id] ? states[id].s : ''; }
  function saveStates() {
    try {
      if (!window.localStorage) return;
      var out = Object.create(null);
      Object.keys(states).forEach(function (id) { if (states[id].s || states[id].n) out[id] = states[id]; });
      window.localStorage.setItem('zp_state_v1', JSON.stringify(out));
    } catch (_) { /* sin almacenamiento: el estado vive sólo en esta sesión */ }
  }
  function setState(id, patch) {
    var cur = states[id] || { s: '', n: '' };
    states[id] = {
      s: patch.s !== undefined ? patch.s : cur.s,
      n: patch.n !== undefined ? String(patch.n).slice(0, 280) : cur.n
    };
    saveStates();
  }
  function loadState() {
    try {
      var ls = window.localStorage;
      var raw = ls && ls.getItem('zp_state_v1');
      if (raw) {
        var obj = JSON.parse(raw);
        Object.keys(obj).forEach(function (id) {
          var v = obj[id];
          if (v && typeof v === 'object') {
            var known = typeof v.s === 'string' && Object.prototype.hasOwnProperty.call(ST_LABEL, v.s);  // no "constructor"
            states[id] = { s: known ? v.s : '', n: typeof v.n === 'string' ? v.n.slice(0, 280) : '' };
          }
        });
      } else {
        var old = ls && ls.getItem('zp_favs_v1');  // v0.4: lista de ids guardados -> "Visitar", una sola vez
        if (old) {
          JSON.parse(old).forEach(function (id) { states[String(id)] = { s: 'visitar', n: '' }; });
          saveStates();
        }
      }
    } catch (_) { /* modo privado o file:// restringido */ }
  }
  // Tema: lo guardado; si nunca eligió, el del sistema.
  function loadTheme() {
    var th = null;
    try { th = window.localStorage && window.localStorage.getItem('zp_theme_v1'); } catch (_) { /* sin almacenamiento */ }
    var dark = th ? th === 'dark' : Boolean(window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches);
    if (dark) document.documentElement.setAttribute('data-theme', 'dark');
  }
  // Punto de referencia (trabajo, facultad): el que vino con la búsqueda; si no, el último que movió el usuario.
  function validPoint(lat, lon) {
    return num(lat) !== null && num(lon) !== null && lat >= -56 && lat <= -21 && lon >= -74 && lon <= -53;
  }
  function pinSave() {
    try {
      if (window.localStorage) window.localStorage.setItem('zp_pin_v1', JSON.stringify({ lat: pin.lat, lon: pin.lon }));
    } catch (_) { /* sin almacenamiento: el punto vale sólo en esta sesión */ }
  }
  function setPoint(lat, lon) {
    pin.lat = lat;
    pin.lon = lon;
    if (!pin.has) { pin.has = true; $('w-near').value = '2'; }
    pinSave();
  }
  function initPoint() {
    var p = DATA.near, saved = null;
    if (!(p && validPoint(p.lat, p.lon))) {
      try {
        var raw = window.localStorage && window.localStorage.getItem('zp_pin_v1');
        saved = raw ? JSON.parse(raw) : null;
      } catch (_) { saved = null; }
      p = saved && validPoint(saved.lat, saved.lon) ? saved : null;
    }
    if (!p) return;
    pin.has = true;
    pin.lat = p.lat;
    pin.lon = p.lon;
    $('w-near').value = '2';
  }
  // Para entrar (estimado): la misma cuenta que tracker.entry_cost. Depósito y comisión en meses de alquiler (0 a 6).
  function validMonths(v) { return typeof v === 'number' && isFinite(v) && v >= 0 && v <= 6; }
  function initEntry() {
    var d = DATA.entry || {};
    if (validMonths(d.dep)) ENTRY.dep = d.dep;
    if (validMonths(d.fee)) ENTRY.fee = d.fee;
    try {
      var raw = window.localStorage && window.localStorage.getItem('zp_entry_v1');
      var sv = raw ? JSON.parse(raw) : null;
      if (sv && validMonths(sv.dep)) ENTRY.dep = sv.dep;
      if (sv && validMonths(sv.fee)) ENTRY.fee = sv.fee;
    } catch (_) { /* sin almacenamiento: valen los supuestos de la búsqueda */ }
    $('e-dep').value = $('e-dep').defaultValue = String(ENTRY.dep);
    $('e-fee').value = $('e-fee').defaultValue = String(ENTRY.fee);
  }
  // Lo que escribió el usuario: sólo vale si es un número entre 0 y 6; si cambia, se guarda.
  function syncEntry() {
    var changed = false;
    [['e-dep', 'dep'], ['e-fee', 'fee']].forEach(function (pair) {
      var raw = $(pair[0]).value, v = Number(raw);
      if (raw !== '' && validMonths(v) && v !== ENTRY[pair[1]]) { ENTRY[pair[1]] = v; changed = true; }
    });
    if (!changed) return;
    try {
      if (window.localStorage) window.localStorage.setItem('zp_entry_v1', JSON.stringify(ENTRY));
    } catch (_) { /* idem */ }
  }
  function roundHalfEven(v) {  // igual que round() de Python: las cuentas con 1,5 meses caen en .5
    var r = Math.round(v);
    return Math.abs(v % 1) === 0.5 && r % 2 !== 0 ? r - 1 : r;
  }
  function entryCost(it) {
    if ((it.op !== 'rent' && it.op !== 'temporary_rent') || num(it.p) === null) return null;
    var exp = num(it.e) !== null && it.c === expCur(it) && !it.ux ? it.e : 0;  // expensas dudosas o en otra moneda: no se suman
    return roundHalfEven(it.p * (1 + depOf(it) + ENTRY.fee) + exp);
  }
  // Si el aviso declara su depósito, vale ése y no el supuesto del usuario.
  function depOf(it) { return num(it.dm) !== null ? it.dm : ENTRY.dep; }
  function monthsText(n, what) { return n.toLocaleString('es-AR') + (n === 1 ? ' mes' : ' meses') + ' de ' + what; }
  function entryHow(it) {
    var dep = depOf(it), by = num(it.dm) !== null ? ' según el aviso' : '';
    var t = 'primer mes' + (dep ? ' + ' + monthsText(dep, 'depósito') + by : '') +
      (ENTRY.fee ? ' + ' + monthsText(ENTRY.fee, 'comisión') : '');
    return t + (dep ? '' : ', sin depósito' + by) + (ENTRY.fee ? '' : ', sin comisión');
  }
  function entryLine(it) {
    var v = entryCost(it);
    if (v === null) return null;
    var noExp = num(it.e) === null || it.ux || it.c !== expCur(it);
    var line = el('div', 'entry-line', 'Para entrar: ≈ ' + money(it.c, v) + (noExp ? ' (sin contar expensas)' : ''));
    line.title = 'Lo que hay que tener para firmar: ' + entryHow(it) +
      (noExp ? ', sin las expensas' : ', más las expensas del primer mes') + ' · estimado';
    return line;
  }
  function nearText(it) {
    if (num(it._nearD) === null) return null;
    var d = it._nearD;
    return 'a ' + (d >= 2000 ? (d / 1000).toLocaleString('es-AR', { maximumFractionDigits: 1 }) + ' km'
      : d.toLocaleString('es-AR') + ' m') + ' de tu punto';
  }

  // -- vs. zona: lo calcula Python (mismo número que el Excel); acá sólo se colorea y se cuenta ------------------
  function dealDelta(it) { return num(it.vz); }
  function isDeal(it) {
    var d = dealDelta(it);
    return d !== null && d <= DEAL;
  }
  function bucketOf(it) {
    var d = dealDelta(it);
    if (d === null) return -1;
    return d <= DEAL ? 0 : d <= -0.03 ? 1 : d < 0.05 ? 2 : d < PRICEY ? 3 : 4;
  }
  function colorOf(it) { var b = bucketOf(it); return b < 0 ? NO_COLOR : COLORS[b]; }
  function pct(x) { return Math.round(Math.abs(x) * 100); }
  function drawLegend() {
    var box = $('legend');
    clear(box);
    box.appendChild(el('span', null, 'Precio por m² frente a su zona:'));
    var names = [pct(DEAL) + ' % o más barato', '3 a ' + pct(DEAL) + ' % más barato', 'parecido a la zona',
      '5 a ' + pct(PRICEY) + ' % más caro', pct(PRICEY) + ' % o más caro'];
    names.forEach(function (name, i) {
      var item = el('span');
      var sw = el('span', 'sw');
      sw.style.background = COLORS[i];
      item.appendChild(sw);
      item.appendChild(document.createTextNode(name));
      box.appendChild(item);
    });
    var none = el('span');
    var sn = el('span', 'sw');
    sn.style.background = NO_COLOR;
    sn.style.opacity = '0.45';
    none.appendChild(sn);
    none.appendChild(document.createTextNode('zona con menos de ' + MIN_N + ' avisos'));
    box.appendChild(none);
  }

  function activePoiCats() {
    return Object.keys(POI_DEFS).filter(function (k) { return poiActive[k] && poiPoints[k] && poiPoints[k].length; });
  }
  function recomputePoiDist() {
    var cats = activePoiCats();
    ITEMS.forEach(function (it) {
      if (!cats.length || num(it.lat) === null || num(it.lon) === null) { it._poiD = null; it._poiLabel = null; return; }
      var best = Infinity, bestName = '';
      cats.forEach(function (c) {
        poiPoints[c].forEach(function (p) {
          var d = distM(it.lat, it.lon, p.lat, p.lon);
          if (d < best) { best = d; bestName = p.name || POI_DEFS[c].label; }
        });
      });
      it._poiD = isFinite(best) ? Math.round(best) : null;
      it._poiLabel = bestName;
    });
  }

  // -- controles -------------------------------------------------------------------------------------------------
  function option(sel, value, text, def) {
    var o = el('option', null, text);
    o.value = value;
    if (def) o.defaultSelected = true;
    sel.appendChild(o);
  }
  function buildControls() {
    var counts = { ARS: 0, USD: 0 };
    ITEMS.forEach(function (it) { if (counts[it.c] !== undefined) counts[it.c]++; });
    var cur = $('f-cur'), defCur = counts.USD > counts.ARS ? 'USD' : 'ARS';
    if (counts.ARS) option(cur, 'ARS', 'Pesos ARS (' + counts.ARS + ')', defCur === 'ARS');
    if (counts.USD) option(cur, 'USD', 'Dólares USD (' + counts.USD + ')', defCur === 'USD');
    if (!cur.options.length) option(cur, 'ARS', 'Pesos ARS', true);
    cur.value = defCur;
    $('row-cur').hidden = cur.options.length < 2;

    var zones = Object.create(null);
    ITEMS.forEach(function (it) { zones[it.z] = (zones[it.z] || 0) + 1; });
    var zsel = $('f-zone');
    option(zsel, '', 'Todas las zonas');
    Object.keys(zones).sort(function (a, b) { return zones[b] - zones[a] || a.localeCompare(b); })
      .forEach(function (z) { option(zsel, z, z + ' (' + zones[z] + ')'); });

    $('row-loc').hidden = !DATA.hasGeo;
    if (DATA.gmapsKey) $('btn-gmaps').hidden = false;
    ITEMS.forEach(function (it) {
      it._q = fold([it.t, it.a, it.z, it.pub].filter(Boolean).join(' '));
      it._rt = rankTotal(it);
    });

    var grid = $('attr-grid');
    if (!ATTRS.length) grid.appendChild(el('p', 'hint', 'Este relevamiento no trae atributos por texto.'));
    ATTRS.forEach(function (a) {
      var row = el('div', 'attr-row');
      var lab = el('label', null, a[1]);
      lab.htmlFor = 'f-attr-' + a[0];
      var sel = el('select');
      sel.id = 'f-attr-' + a[0];
      sel.setAttribute('data-attr', a[0]);
      MODES.forEach(function (m) { option(sel, m[0], m[1]); });
      row.appendChild(lab);
      row.appendChild(sel);
      grid.appendChild(row);
    });
  }
  function currentBounds() {
    if (usingGmaps && gmap && gmap.getBounds()) {
      var gb = gmap.getBounds(), ne = gb.getNorthEast(), sw = gb.getSouthWest();
      return { s: sw.lat(), w: sw.lng(), n: ne.lat(), e: ne.lng() };
    }
    if (map) {
      var b = map.getBounds();
      return { s: b.getSouth(), w: b.getWest(), n: b.getNorth(), e: b.getEast() };
    }
    return null;
  }
  function readFilters() {
    var cur = $('f-cur').value;
    $('row-total').hidden = cur !== 'ARS';
    $('row-poi').hidden = activePoiCats().length === 0;
    var want = [];
    ATTRS.forEach(function (a) {
      var mode = $('f-attr-' + a[0]).value;
      if (mode !== 'any') want.push([a[0], mode]);
    });
    var qRaw = ($('f-q').value || '').trim();
    return {
      cur: cur, price: inputNum('f-price'), total: inputNum('f-total'), m2: inputNum('f-m2'),
      rooms: inputNum('f-rooms'), q: qRaw ? fold(qRaw) : '',
      zone: $('f-zone').value, loc: DATA.hasGeo ? $('f-loc').value : 'all',
      subte: inputNum('f-subte'), poiDist: inputNum('f-poi-dist'),
      hasPoi: activePoiCats().length > 0,
      pinOn: pin.on, pinR: pin.on ? inputNum('f-pin-r') : null,
      bbox: $('f-bbox').checked ? currentBounds() : null,
      avail: $('f-avail').value, state: $('f-state').value, hideDups: $('f-dups').checked, onlyDeals: onlyDeals,
      want: want
    };
  }
  function passes(it, f) {
    if (it.c && it.c !== f.cur) return false;
    if (f.hideDups && it.dup) return false;
    if (f.avail) {
      var av = it.cd && it.cd.disponible;
      if (f.avail === 'nodice' ? av : f.avail === 'ya' ? av !== 'ya' : !(av && av !== 'ya')) return false;
    }
    if (f.state === 'sin' ? stateOf(it.id) !== '' : f.state && stateOf(it.id) !== f.state) return false;
    if (f.onlyDeals && !isDeal(it)) return false;
    if (f.price !== null && !(num(it.p) !== null && it.p <= f.price)) return false;
    // total sin confirmar (sin expensas / mal cargadas): se deja pasar marcado, igual que en la búsqueda
    if (f.total !== null && !(it.ux || (num(it.tot) !== null && it.tot <= f.total))) return false;
    if (f.m2 !== null && !(num(it.m2) !== null && it.m2 >= f.m2)) return false;
    if (f.rooms !== null && !(num(it.r) !== null && it.r >= f.rooms)) return false;
    if (f.q && (!it._q || it._q.indexOf(f.q) === -1)) return false;
    if (f.zone && it.z !== f.zone) return false;
    if (f.loc === 'in' && !(it.g && it.g.in === true)) return false;
    if (f.loc === 'in_or_unknown' && it.g && it.g.in === false) return false;
    if (f.subte !== null && !(it.subte && num(it.subte.d) !== null && it.subte.d <= f.subte)) return false;
    if (f.poiDist !== null && f.hasPoi && !(num(it._poiD) !== null && it._poiD <= f.poiDist)) return false;
    if (f.pinOn && f.pinR !== null) {
      if (num(it.lat) === null || num(it.lon) === null) return false;
      if (distM(it.lat, it.lon, pin.lat, pin.lon) > f.pinR) return false;
    }
    if (f.bbox) {
      if (num(it.lat) === null || num(it.lon) === null) return false;
      if (it.lat < f.bbox.s || it.lat > f.bbox.n || it.lon < f.bbox.w || it.lon > f.bbox.e) return false;
    }
    for (var i = 0; i < f.want.length; i++) {
      var v = attrOf(it, f.want[i][0]);
      if (f.want[i][1] === 'si' && v !== 'si') return false;
      if (f.want[i][1] === 'si_o_desconocido' && v === 'no') return false;
    }
    return true;
  }

  // -- piezas visuales y fichas ricas ----------------------------------------------------------------------------
  function listingLink(it) {
    var url = safeUrl(it.u, LINK);
    if (!url) return el('span', null, it.t);
    return extLink(url, it.t);
  }
  function mapLinksRow(it, includeListing) {
    var box = el('div', 'ext-links');
    var links = [];
    var url = includeListing ? safeUrl(it.u, LINK) : null;
    if (url) links.push(extLink(url, 'Ver aviso ↗'));
    var cq = coordQuery(it);
    if (cq) {
      links.push(extLink(GMAPS_Q + cq, 'Google Maps ↗'));
      links.push(extLink(GMAPS_SV + cq, 'Street View 360° ↗'));
    }
    links.forEach(function (node) { box.appendChild(node); });
    return links.length ? box : null;
  }
  function chips(it, keys) {
    var box = el('div', 'chips-row');
    keys.forEach(function (k) {
      if (!LABEL[k]) return;
      var v = attrOf(it, k);
      var chip = el('span', 'chip' + (v === 'no' ? ' no' : v === '?' ? ' unk' : ''),
        (v === 'si' ? '✓ ' : v === 'no' ? '✗ ' : '· ') + LABEL[k]);
      if (it.ev && it.ev[k]) chip.title = it.ev[k];
      box.appendChild(chip);
    });
    return box;
  }
  function subteBadge(it) {
    if (!it.subte || num(it.subte.d) === null) return null;
    var pill = el('span', 'subte-pill');
    var dot = el('span', 'subte-dot', it.subte.l);
    dot.style.background = SUBTE_COLORS[it.subte.l] || '#0F4C81';
    pill.appendChild(dot);
    pill.appendChild(document.createTextNode('Subte ' + it.subte.l + ' ' + it.subte.s + ' · ' + it.subte.d + ' m'));
    pill.title = 'Distancia en línea recta, no caminando';
    return pill;
  }
  function priceLine(it) {
    var text = it.bad ? 'Precio dudoso (error de carga)' : money(it.c, it.p);
    if (num(it.e) !== null && !it.ux) text += ' + exp. ' + money(expCur(it), it.e);
    return text;
  }
  function popup(it) {
    var box = el('div', 'pop');
    var img = safeUrl(it.img, IMG);
    if (img) {
      var im = el('img');
      im.alt = '';
      im.loading = 'lazy';
      im.referrerPolicy = 'no-referrer';
      im.src = img;
      box.appendChild(im);
    }
    box.appendChild(el('strong', null, it.t));
    box.appendChild(el('div', 'mono', priceLine(it)));
    if (num(it.tot) !== null && num(it.e) !== null) {
      box.appendChild(el('div', 'mono', 'Total con expensas: ' + money(it.c, it.tot)));
    }
    var size = [];
    if (num(it.m2) !== null) size.push(it.m2 + ' m²');
    if (num(it.ppm2) !== null) size.push(money(it.c, it.ppm2) + '/m²');
    if (num(it.r) !== null) size.push(it.r + ' amb.');
    if (size.length) box.appendChild(el('div', 'mono', size.join(' · ')));
    box.appendChild(el('div', 'hint', [it.z, it.a].filter(Boolean).join(' · ')));
    var st = subteText(it);
    if (st) box.appendChild(el('div', 'hint', st));
    var keys = Object.keys(it.at || {}).filter(function (k) { return LABEL[k]; }).slice(0, 6);
    if (keys.length) box.appendChild(chips(it, keys));
    var links = mapLinksRow(it, true);
    if (links) box.appendChild(links);
    return box;
  }

  function focusOnMap(it) {
    if (num(it.lat) === null || num(it.lon) === null) return;
    if (usingGmaps && gmap) {
      gmap.panTo({ lat: it.lat, lng: it.lon });
      gmap.setZoom(Math.max(gmap.getZoom() || 14, 15));
      return;
    }
    var mk = pinMarkers[it.id] || markers[it.id];
    if (map && mk) {
      map.setView([it.lat, it.lon], Math.max(map.getZoom(), 15), { animate: true });
      mk.openPopup();
    }
  }
  function highlightMarker(it, on) {
    if (!map) return;
    var pm = pinMarkers[it.id];
    if (pm) {
      var node = pm.getElement();
      if (node) node.classList.toggle('hl', on);
      return;
    }
    var mk = markers[it.id];
    if (!mk) return;
    mk.setStyle(on ? { radius: 11, weight: 2.8, color: '#C2410C' } : { radius: 7.5, weight: 1.2, color: '#1E293B' });
    if (on && mk.bringToFront) mk.bringToFront();
  }

  // -- mapa, subte, pin y POIs -----------------------------------------------------------------------------------
  function setStatus(text) { $('poi-status').textContent = text || ''; }
  function mapNotice(text) {
    var box = $('map');
    clear(box);
    box.appendChild(el('p', 'notice', text));
  }
  function drawArea(bounds) {
    var area = DATA.area;
    if (!area) return;
    var main = { color: '#C2410C', weight: 2.3, fill: false, interactive: false };
    var margin = { color: '#C2410C', weight: 1.5, dashArray: '6 6', fill: false, interactive: false };
    if (area.circle) {
      var c = [area.circle.lat, area.circle.lon];
      L.circle(c, Object.assign({ radius: area.circle.r }, main)).addTo(map);
      bounds.push(L.latLng(c).toBounds(2 * (area.circle.r + (area.margin || 0))));
      if (area.margin) L.circle(c, Object.assign({ radius: area.circle.r + area.margin }, margin)).addTo(map);
    }
    if (area.polys && area.polys.length) bounds.push(L.polygon(area.polys, main).addTo(map).getBounds());
    if (area.marginPolys && area.marginPolys.length) L.polygon(area.marginPolys, margin).addTo(map);
  }
  function applyBaseLayers(key) {
    if (!map) return;
    if (!tileLayer) tileLayer = L.layerGroup().addTo(map);
    tileLayer.clearLayers();
    var info = TILES[key] || TILES.topo;
    info.urls.forEach(function (u) {
      L.tileLayer(u, {
        maxZoom: 19,
        maxNativeZoom: info.maxNativeZoom || 19,
        tms: Boolean(info.tms),
        attribution: info.attr
      }).addTo(tileLayer);
    });
  }
  function initMap() {
    if (!window.L || typeof window.L.map !== 'function') {
      mapNotice('No se pudo cargar el mapa (hace falta conexión a internet). ' +
        'Los filtros, las fichas, el comparador y los gráficos funcionan igual.');
      return;
    }
    try {
      map = L.map($('map'), { scrollWheelZoom: false }).setView([-34.6037, -58.3816], 12);
      var initBase = document.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'topo';
      $('m-base').value = initBase;
      applyBaseLayers(initBase);
      layer = L.layerGroup().addTo(map);
      // Pin numerado del top 15: divIcon con className + CSS; el número se escribe con textContent, nunca como HTML.
      RankIcon = L.DivIcon.extend({
        createIcon: function (old) {
          var node = L.DivIcon.prototype.createIcon.call(this, old);
          node.textContent = String(this.options.n);
          node.style.background = this.options.bg;
          node.style.color = this.options.fg;
          return node;
        }
      });
      map.on('click', function (ev) {
        if (!pin.on) return;
        setPoint(ev.latlng.lat, ev.latlng.lng);
        if (pin.mk) pin.mk.setLatLng(ev.latlng);
        if (pin.circle) pin.circle.setLatLng(ev.latlng);
        schedule();
      });
      ITEMS.forEach(function (it) {
        if (num(it.lat) === null || num(it.lon) === null) return;
        var mk = L.circleMarker([it.lat, it.lon], {
          radius: 7.5, weight: 1.2, color: '#1E293B', fillColor: colorOf(it), fillOpacity: bucketOf(it) < 0 ? 0.55 : 0.92,
          className: 'dim', bubblingMouseEvents: false
        });
        attachPopup(mk, function () { return popup(it); });
        markers[it.id] = mk;
      });
      var bounds = [];
      drawArea(bounds);
      var pts = ITEMS.filter(function (it) { return markers[it.id]; }).map(function (it) { return [it.lat, it.lon]; });
      var all = L.latLngBounds(pts);
      bounds.forEach(function (b) { all.extend(b); });
      if (pin.has) all.extend([pin.lat, pin.lon]);
      if (all.isValid()) map.fitBounds(all, { padding: [22, 22], maxZoom: 16 });
      map.on('moveend', function () { if ($('f-bbox').checked) schedule(); });
    } catch (err) {
      map = null;
      if (window.console) window.console.warn('mapa:', err && err.message);
      mapNotice('No se pudo dibujar el mapa. Las fichas, los filtros y los gráficos funcionan igual.');
    }
  }
  function switchBaseMap() {
    applyBaseLayers($('m-base').value);
  }
  function renderSubteLeaflet() {
    if (!map) return;
    if (!subteOn) {
      if (subteLayer) map.removeLayer(subteLayer);
      return;
    }
    if (!subteLayer) {
      subteLayer = L.layerGroup();
      SUBTE.forEach(function (ln) {
        var coords = ln.stations.map(function (s) { return [s.lat, s.lon]; });
        L.polyline(coords, { color: ln.color, weight: 4, opacity: 0.88, interactive: false }).addTo(subteLayer);
        ln.stations.forEach(function (st) {
          var sm = L.circleMarker([st.lat, st.lon], {
            radius: 5, weight: 2, color: ln.color === '#FFD100' ? '#444' : ln.color, fillColor: '#fff', fillOpacity: 1,
            bubblingMouseEvents: false
          });
          attachPopup(sm, function () {
            var b = el('div', 'pop');
            b.appendChild(el('strong', null, 'Estación ' + st.name));
            b.appendChild(el('div', null, 'Subte Línea ' + ln.line));
            return b;
          });
          sm.addTo(subteLayer);
        });
      });
    }
    subteLayer.addTo(map);
  }
  function renderSubteGmaps() {
    gSubte.forEach(function (o) { o.setMap(null); });
    gSubte = [];
    if (!usingGmaps || !gmap || !subteOn) return;
    SUBTE.forEach(function (ln) {
      var path = ln.stations.map(function (s) { return { lat: s.lat, lng: s.lon }; });
      gSubte.push(new window.google.maps.Polyline({
        path: path, strokeColor: ln.color, strokeOpacity: 0.88, strokeWeight: 4, map: gmap
      }));
    });
  }
  function toggleSubte() {
    subteOn = !subteOn;
    $('layer-subte').setAttribute('aria-pressed', subteOn ? 'true' : 'false');
    renderSubteLeaflet();
    renderSubteGmaps();
    setStatus(subteOn ? 'Subte CABA: ' + SUBTE.length + ' líneas activas.' : '');
  }
  function syncPinOverlays() {
    var r = inputNum('f-pin-r') || 800;
    if (map) {
      if (!pin.has) {
        if (pin.mk) { map.removeLayer(pin.mk); pin.mk = null; }
      } else if (!pin.mk) {
        pin.mk = L.marker([pin.lat, pin.lon], {
          draggable: true, keyboard: false, zIndexOffset: 1000,
          icon: L.divIcon({ className: 'my-pin', iconSize: [18, 18], iconAnchor: [9, 9] })
        }).addTo(map);
        attachPopup(pin.mk, function () {
          var b = el('div', 'pop');
          b.appendChild(el('strong', null, 'Tu punto de referencia'));
          b.appendChild(el('div', null, 'Arrastralo para moverlo. Con el filtro por distancia activado, también con un clic ' +
            'en el mapa. Las distancias son en línea recta.'));
          return b;
        });
        pin.mk.on('drag', function (ev) {
          var ll = ev.target.getLatLng();
          setPoint(ll.lat, ll.lng);
          if (pin.circle) pin.circle.setLatLng(ll);
          schedule();
        });
      }
      if (!pin.on) {
        if (pin.circle) { map.removeLayer(pin.circle); pin.circle = null; }
      } else if (!pin.circle) {
        pin.circle = L.circle([pin.lat, pin.lon],
          { radius: r, color: PIN_COLOR, weight: 2, dashArray: '5 5', fillOpacity: 0.08, interactive: false }).addTo(map);
      } else {
        pin.circle.setLatLng([pin.lat, pin.lon]);
        pin.circle.setRadius(r);
      }
    }
    if (gmap && window.google && window.google.maps) {
      var pos = { lat: pin.lat, lng: pin.lon };
      if (!pin.has) {
        if (gPin) { gPin.setMap(null); gPin = null; }
      } else if (!gPin) {
        gPin = new window.google.maps.Marker({ position: pos, map: gmap, draggable: true, title: 'Tu punto de referencia' });
        gPin.addListener('drag', function () {
          var p = gPin.getPosition();
          setPoint(p.lat(), p.lng());
          if (gPinCircle) gPinCircle.setCenter(p);
          schedule();
        });
      } else { gPin.setPosition(pos); }
      if (!pin.on) {
        if (gPinCircle) { gPinCircle.setMap(null); gPinCircle = null; }
      } else if (!gPinCircle) {
        gPinCircle = new window.google.maps.Circle({
          center: pos, radius: r, map: gmap, strokeColor: PIN_COLOR, strokeWeight: 2, fillOpacity: 0.08
        });
      } else { gPinCircle.setCenter(pos); gPinCircle.setRadius(r); }
    }
  }
  function togglePin() {
    pin.on = !pin.on;
    $('btn-pin').setAttribute('aria-pressed', pin.on ? 'true' : 'false');
    $('f-pin-r').disabled = !pin.on;
    if (pin.on && !pin.has) {  // sin punto previo nace en el centro del mapa visible
      var first = ITEMS.filter(function (it) { return num(it.lat) !== null; })[0];
      if (usingGmaps && gmap) { var gc = gmap.getCenter(); setPoint(gc.lat(), gc.lng()); }
      else if (map) { var c = map.getCenter(); setPoint(c.lat, c.lng); }
      else if (first) setPoint(first.lat, first.lon);
    }
    syncPinOverlays();
    schedule();
  }
  function poiBbox() {
    var b = currentBounds();
    if (!b) {
      var lats = sorted(ITEMS.map(function (i) { return i.lat; }).filter(function (x) { return num(x) !== null; }));
      var lons = sorted(ITEMS.map(function (i) { return i.lon; }).filter(function (x) { return num(x) !== null; }));
      if (!lats.length) return { s: -34.62, w: -58.46, n: -34.55, e: -58.37 };
      b = { s: lats[0] - 0.01, w: lons[0] - 0.01, n: lats[lats.length - 1] + 0.01, e: lons[lons.length - 1] + 0.01 };
    }
    var clat = (b.s + b.n) / 2, clon = (b.w + b.e) / 2;
    var hs = Math.min(Math.max((b.n - b.s) / 2, 0.008), 0.04);
    var ws = Math.min(Math.max((b.e - b.w) / 2, 0.008), 0.04);
    return { s: Number((clat - hs).toFixed(3)), w: Number((clon - ws).toFixed(3)),
      n: Number((clat + hs).toFixed(3)), e: Number((clon + ws).toFixed(3)) };
  }
  function drawPoiCat(cat, list) {
    poiPoints[cat] = list;
    if (map) {
      if (poiLayers[cat]) map.removeLayer(poiLayers[cat]);
      var lg = L.layerGroup();
      var def = POI_DEFS[cat];
      list.forEach(function (p) {
        var mk = L.circleMarker([p.lat, p.lon],
          { radius: 5, weight: 1.5, color: '#fff', fillColor: def.color, fillOpacity: 0.92, bubblingMouseEvents: false });
        attachPopup(mk, function () {
          var b = el('div', 'pop');
          b.appendChild(el('strong', null, p.name || def.label));
          b.appendChild(el('div', 'hint', def.label + (p.kind ? ' · ' + p.kind : '')));
          if (p.routes) b.appendChild(el('div', null, 'Líneas: ' + p.routes));
          return b;
        });
        mk.addTo(lg);
      });
      poiLayers[cat] = lg;
      if (poiActive[cat]) lg.addTo(map);
    }
    recomputePoiDist();
    schedule();
  }
  function togglePoi(cat, btn) {
    var def = POI_DEFS[cat];
    if (!def) return;
    poiActive[cat] = !poiActive[cat];
    btn.setAttribute('aria-pressed', poiActive[cat] ? 'true' : 'false');
    if (!poiActive[cat]) {
      if (map && poiLayers[cat]) map.removeLayer(poiLayers[cat]);
      recomputePoiDist();
      setStatus('');
      schedule();
      return;
    }
    var bb = poiBbox(), key = cat + ':' + bb.s + ',' + bb.w + ',' + bb.n + ',' + bb.e;
    if (poiCache[key]) {
      drawPoiCat(cat, poiCache[key]);
      setStatus(def.label + ': ' + poiCache[key].length + ' puntos en zona.');
      return;
    }
    if (!window.fetch) {
      poiActive[cat] = false;
      btn.setAttribute('aria-pressed', 'false');
      setStatus('Navegador sin soporte fetch para Overpass.');
      return;
    }
    setStatus('Consultando ' + def.label.toLowerCase() + '…');
    var bboxStr = bb.s + ',' + bb.w + ',' + bb.n + ',' + bb.e;
    var query = '[out:json][timeout:12];(' + def.q.replace(/__B__/g, bboxStr) + ');out center 250;';
    window.fetch(OVERPASS + '?data=' + encodeURIComponent(query)).then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    }).then(function (data) {
      var pts = [];
      (data.elements || []).forEach(function (e) {
        var la = num(e.lat !== undefined ? e.lat : e.center && e.center.lat);
        var lo = num(e.lon !== undefined ? e.lon : e.center && e.center.lon);
        if (la === null || lo === null) return;
        var t = e.tags || {};
        pts.push({
          lat: la, lon: lo,
          name: short(t.name || t.operator || '', 80),
          routes: short(t.route_ref || t.ref || '', 80),
          kind: short(t.amenity || t.leisure || t.highway || '', 40)
        });
      });
      poiCache[key] = pts;
      if (poiActive[cat]) {
        drawPoiCat(cat, pts);
        setStatus(def.label + ': ' + pts.length + ' puntos cargados.');
      }
    }).catch(function () {
      poiActive[cat] = false;
      btn.setAttribute('aria-pressed', 'false');
      setStatus('Sin conexión a Overpass para cargar ' + def.label.toLowerCase() + '.');
    });
  }
  function updateGmaps(list) {
    if (!usingGmaps || !gmap || !window.google || !window.google.maps) return 0;
    gMarkers.forEach(function (m) { m.setMap(null); });
    gMarkers = [];
    var shown = 0;
    list.forEach(function (it) {
      if (num(it.lat) === null || num(it.lon) === null) return;
      var gmk = new window.google.maps.Marker({
        position: { lat: it.lat, lng: it.lon }, map: gmap, title: it.t,
        icon: { path: window.google.maps.SymbolPath.CIRCLE, scale: 7, fillColor: colorOf(it),
          fillOpacity: 0.92, strokeColor: '#1E293B', strokeWeight: 1.2 }
      });
      gmk.addListener('click', function () {
        var iw = new window.google.maps.InfoWindow({ content: popup(it) });
        iw.open({ map: gmap, anchor: gmk });
      });
      gMarkers.push(gmk);
      shown++;
    });
    return shown;
  }
  function toggleGoogleMaps() {
    if (!DATA.gmapsKey) return;
    if (usingGmaps) {
      usingGmaps = false;
      $('gmap').hidden = true;
      $('map').hidden = false;
      $('btn-gmaps').textContent = 'Google Maps SDK';
      if (map) map.invalidateSize();
      schedule();
      return;
    }
    var mount = function () {
      usingGmaps = true;
      $('map').hidden = true;
      $('gmap').hidden = false;
      $('btn-gmaps').textContent = 'Mapa libre (Leaflet)';
      if (!gmap) {
        var c = map ? map.getCenter() : { lat: -34.6037, lng: -58.3816 };
        var z = map ? map.getZoom() : 13;
        gmap = new window.google.maps.Map($('gmap'), {
          center: { lat: c.lat, lng: c.lng }, zoom: z, streetViewControl: true, mapTypeControl: true
        });
        gmap.addListener('idle', function () { if ($('f-bbox').checked) schedule(); });
      }
      renderSubteGmaps();
      syncPinOverlays();
      schedule();
    };
    if (window.google && window.google.maps && window.google.maps.Map) { mount(); return; }
    if (gmapLoaded) return;
    gmapLoaded = true;
    setStatus('Cargando Google Maps SDK…');
    var s = document.createElement('script');
    s.src = GMAPS_SDK + encodeURIComponent(DATA.gmapsKey);
    s.async = true;
    s.onload = function () { setStatus(''); mount(); };
    s.onerror = function () { gmapLoaded = false; setStatus('No se pudo cargar Google Maps SDK.'); };
    document.head.appendChild(s);
  }
  function makePin(it, n) {
    var b = bucketOf(it);
    var mk = L.marker([it.lat, it.lon], {
      icon: new RankIcon({ className: 'rank-pin', iconSize: [26, 26], n: n, bg: colorOf(it), fg: b < 0 ? '#1C1917' : INK_ON[b] }),
      keyboard: false, riseOnHover: true
    });
    attachPopup(mk, function () { return popup(it); });
    return mk;
  }
  // El top 15 de la lista (en el orden que se ve) va numerado; el resto, atenuado.
  function updateMap(list, ordered) {
    if (usingGmaps) return updateGmaps(list);
    if (!map) return 0;
    layer.clearLayers();
    pinMarkers = Object.create(null);
    var top = Object.create(null);
    ordered.slice(0, TOP_N).forEach(function (it, i) { top[it.id] = i + 1; });
    var shown = 0;
    list.forEach(function (it) {
      if (!markers[it.id]) return;
      if (top[it.id]) {
        pinMarkers[it.id] = makePin(it, top[it.id]);
        layer.addLayer(pinMarkers[it.id]);
      } else {
        layer.addLayer(markers[it.id]);
      }
      shown++;
    });
    return shown;
  }

  // -- KPIs en vivo y chips de filtros activos (dashboard-design: wordless baselines + active chips) -----------
  function renderKpis(list, ofCur, cur, onMap) {
    var ps = sorted(list.map(function (i) { return i.p; }).filter(function (v) { return num(v) !== null; }));
    var tots = sorted(list.map(function (i) { return i.tot; }).filter(function (v) { return num(v) !== null; }));
    var exps = sorted(list.map(function (i) { return i.e; }).filter(function (v) { return num(v) !== null; }));
    var ppms = sorted(list.map(function (i) { return i.ppm2; }).filter(function (v) { return num(v) !== null; }));
    var m2s = sorted(list.map(function (i) { return i.m2; }).filter(function (v) { return num(v) !== null; }));
    var dealsCount = list.filter(isDeal).length;
    var off = list.length - onMap;

    $('kpi-count').textContent = list.length + ' / ' + ofCur;
    $('kpi-count-sub').textContent = ofCur
      ? onMap + ' en mapa' + (off > 0 ? ' · ' + off + ' sin ubicación' : '')
      : '—';
    $('kpi-med-p').textContent = ps.length ? money(cur, quantile(ps, 0.5)) : '—';
    $('kpi-med-p-sub').textContent = ps.length >= 2
      ? 'P25 ' + moneyShort(cur, quantile(ps, 0.25)) + ' · P75 ' + moneyShort(cur, quantile(ps, 0.75))
      : '—';
    // Fuera de pesos no hay total con expensas: la ficha pasa a mostrar el tamaño, con su propio rótulo.
    $('kpi-med-tot-label').textContent = cur === 'ARS' ? 'Total con expensas' : 'Tamaño típico';
    $('kpi-med-tot').textContent = cur === 'ARS' && tots.length ? money('ARS', quantile(tots, 0.5))
      : (m2s.length ? Math.round(quantile(m2s, 0.5)) + ' m²' : '—');
    $('kpi-med-tot-sub').textContent = cur === 'ARS'
      ? (exps.length ? 'Exp. med. ' + moneyShort('ARS', quantile(exps, 0.5)) : 'Con expensas')
      : 'Sup. cubierta';
    $('kpi-med-ppm2').textContent = ppms.length ? money(cur, quantile(ppms, 0.5)) + '/m²' : '—';
    $('kpi-med-ppm2-sub').textContent = m2s.length ? 'Tamaño típico: ' + Math.round(quantile(m2s, 0.5)) + ' m²' : '—';
    $('kpi-deals').textContent = String(dealsCount);
    $('kpi-deal-tile').setAttribute('aria-pressed', onlyDeals ? 'true' : 'false');
    $('cnt-deals').textContent = String(dealsCount);
  }
  var AVAIL_LABEL = { ya: 'ya', fecha: 'con fecha', nodice: 'no dice' };
  function renderActiveChips(f) {
    var box = $('active-chips'), items = [];
    clear(box);
    if (f.q) items.push(['Texto: ' + short(f.q, 18), function () { $('f-q').value = ''; }]);
    if (f.price !== null) items.push(['Precio ≤ ' + moneyShort(f.cur, f.price), function () { $('f-price').value = ''; }]);
    if (f.total !== null) items.push(['Total ≤ ' + moneyShort('ARS', f.total), function () { $('f-total').value = ''; }]);
    if (f.m2 !== null) items.push(['≥ ' + f.m2 + ' m²', function () { $('f-m2').value = ''; }]);
    if (f.rooms !== null) items.push(['≥ ' + f.rooms + ' amb.', function () { $('f-rooms').value = ''; }]);
    if (f.zone) items.push(['Zona: ' + f.zone, function () { $('f-zone').value = ''; }]);
    if (f.subte !== null) items.push(['Subte ≤ ' + f.subte + ' m', function () { $('f-subte').value = ''; }]);
    if (f.poiDist !== null && f.hasPoi) items.push(['Capa ≤ ' + f.poiDist + ' m', function () { $('f-poi-dist').value = ''; }]);
    if (f.avail) items.push(['Disponible: ' + AVAIL_LABEL[f.avail], function () { $('f-avail').value = ''; }]);
    if (f.state) items.push(['Lista: ' + (ST_LABEL[f.state] || 'Sin marcar'), function () { $('f-state').value = ''; }]);
    if (f.onlyDeals) items.push(['Sólo oportunidades', function () {
      onlyDeals = false; $('btn-deals-only').setAttribute('aria-pressed', 'false');
    }]);
    f.want.forEach(function (w) {
      var lbl = (LABEL[w[0]] || w[0]) + (w[1] === 'si' ? ' (Sí)' : ' (No niega)');
      items.push([lbl, function () { $('f-attr-' + w[0]).value = 'any'; }]);
    });
    $('cnt-adv').textContent = String(f.want.length);
    box.hidden = items.length === 0;
    items.forEach(function (pair) {
      var b = el('button', 'f-chip', pair[0] + ' ×');
      b.type = 'button';
      b.addEventListener('click', function () { pair[1](); schedule(); });
      box.appendChild(b);
    });
  }

  // -- gráficos con títulos de acción estilo McKinsey (data-analysis skill) --------------------------------------
  function byZone(list) {
    var groups = Object.create(null);
    list.forEach(function (it) { (groups[it.z] = groups[it.z] || []).push(it); });
    return Object.keys(groups).map(function (z) { return { z: z, items: groups[z] }; })
      .sort(function (a, b) { return b.items.length - a.items.length; }).slice(0, 10);
  }
  function pickZone(zone) {
    $('f-zone').value = $('f-zone').value === zone ? '' : zone;
    schedule();
  }
  function hbars(box, rows, label) {
    clear(box);
    if (!rows.length) { box.appendChild(el('p', 'empty', 'Sin datos suficientes con estos filtros.')); return; }
    var W = 430, rowH = 26, left = 118, right = 152, H = rows.length * rowH + 10;
    var max = Math.max.apply(null, rows.map(function (r) { return r.v; }));
    var s = sv('svg', { viewBox: '0 0 ' + W + ' ' + H, width: '100%', role: 'img', 'aria-label': label });
    var activeZone = $('f-zone').value;
    rows.forEach(function (r, i) {
      var y = i * rowH + 4, w = max > 0 ? (W - left - right) * r.v / max : 0;
      s.appendChild(sv('text', { x: left - 7, y: y + 16, 'text-anchor': 'end' }, short(r.label, 18)));
      var barCls = 'bar' + (r.few ? ' few' : '') + (activeZone && activeZone !== r.rawZone ? ' dim' : '');
      var rect = sv('rect', { x: left, y: y + 4, width: Math.max(w, 2), height: rowH - 9, rx: 3, 'class': barCls });
      rect.appendChild(sv('title', {}, r.label + ': ' + r.text + ' (clic para filtrar)'));
      rect.addEventListener('click', function () { pickZone(r.rawZone); });
      s.appendChild(rect);
      s.appendChild(sv('text', { x: left + w + 6, y: y + 16, 'class': 'muted' }, r.text));
    });
    box.appendChild(s);
  }
  function chartZones(list, cur) {
    var rows = byZone(list).map(function (g) {
      var p = g.items.map(function (it) { return it.p; }).filter(function (v) { return num(v) !== null; });
      var med = median(p), n = g.items.length, few = n < MIN_N;
      return { rawZone: g.z, label: g.z, v: med || 0, few: few, n: n,
        text: few ? moneyShort(cur, med) + ' · pocos avisos' : money(cur, med) + ' · ' + n + ' av.' };
    }).sort(function (a, b) { return a.v - b.v; });
    var priced = rows.filter(function (r) { return r.v > 0 && !r.few; });  // las zonas con pocos avisos no entran al título
    $('title-zone').textContent = priced.length >= 2
      ? priced[0].label + ' tiene la mediana más accesible (' + money(cur, priced[0].v) + ')'
      : 'Mediana de precio y oferta por zona';
    hbars($('chart-zone'), rows, 'Mediana de precio y cantidad de avisos por zona');
  }
  // Precio por m² por zona: punto = mediana, línea = del 25 al 75 % de los avisos; eje sin cero (sólo zonas con 5+ avisos).
  function chartPpm2(list, cur) {
    var box = $('chart-ppm2');
    clear(box);
    var groups = Object.create(null);
    list.forEach(function (it) { if (num(it.ppm2) !== null) (groups[it.z] = groups[it.z] || []).push(it.ppm2); });
    var rows = Object.keys(groups).filter(function (z) { return groups[z].length >= MIN_N; })
      .sort(function (a, b) { return groups[b].length - groups[a].length; }).slice(0, 12)
      .map(function (z) {
        var v = sorted(groups[z]);
        return { z: z, n: v.length, med: quantile(v, 0.5), lo: quantile(v, 0.25), hi: quantile(v, 0.75) };
      }).sort(function (a, b) { return a.med - b.med; });
    if (!rows.length) {
      $('title-ppm2').textContent = 'Precio por metro cuadrado por zona';
      box.appendChild(el('p', 'empty', 'Ninguna zona tiene ' + MIN_N + ' avisos o más con estos filtros.'));
      return;
    }
    $('title-ppm2').textContent = rows.length >= 2
      ? rows[0].z + ' tiene el menor precio por m² (' + money(cur, rows[0].med) + '/m²)'
      : 'Precio por metro cuadrado en ' + rows[0].z;
    var globalMed = median(list.map(function (i) { return i.ppm2; }).filter(function (v) { return num(v) !== null; }));
    var lo = Math.min.apply(null, rows.map(function (r) { return r.lo; }));
    var hi = Math.max.apply(null, rows.map(function (r) { return r.hi; }));
    var axMin = Math.max(1, Math.floor(lo * 0.9)), axMax = Math.ceil(hi * 1.05);
    if (axMax <= axMin) axMax = axMin + 1;
    var W = 410, rowH = 28, left = 118, right = 14, top = 4, H = rows.length * rowH + top + 22;
    function px(v) { return left + (v - axMin) / (axMax - axMin) * (W - left - right); }
    var svg = sv('svg', { viewBox: '0 0 ' + W + ' ' + H, width: '100%', role: 'img', 'data-axis-min': axMin,
      'aria-label': 'Precio por m² por zona: mediana y rango del 25 al 75 %' });
    var activeZone = $('f-zone').value;
    [axMin, (axMin + axMax) / 2, axMax].forEach(function (t, i) {
      var x = px(t).toFixed(1);
      svg.appendChild(sv('line', { x1: x, y1: top, x2: x, y2: H - 20, 'class': 'grid' }));
      svg.appendChild(sv('text', { x: x, y: H - 6, 'text-anchor': i === 0 ? 'start' : i === 2 ? 'end' : 'middle',
        'class': 'muted' }, moneyShort(cur, t)));
    });
    if (globalMed) {
      var gx = px(globalMed).toFixed(1);
      svg.appendChild(sv('line', { x1: gx, y1: top, x2: gx, y2: H - 20, 'class': 'ref-line' }));
    }
    rows.forEach(function (r, i) {
      var y = top + i * rowH + rowH / 2;
      var tip = r.z + ': típico ' + money(cur, r.med) + '/m², entre ' + money(cur, r.lo) + ' y ' + money(cur, r.hi) +
        ' (' + r.n + ' avisos)';
      svg.appendChild(sv('text', { x: left - 7, y: y + 4, 'text-anchor': 'end' }, short(r.z, 18)));
      svg.appendChild(sv('line', { x1: px(r.lo).toFixed(1), y1: y, x2: px(r.hi).toFixed(1), y2: y, 'class': 'range' }));
      var dot = sv('circle', { cx: px(r.med).toFixed(1), cy: y, r: 5.5,
        'class': 'dotm' + (activeZone && activeZone !== r.z ? ' dim' : '') });
      dot.appendChild(sv('title', {}, tip + ' (clic para filtrar)'));
      dot.addEventListener('click', function () { pickZone(r.z); });
      svg.appendChild(dot);
    });
    box.appendChild(svg);
  }
  function chartScatter(list, cur) {
    var box = $('chart-scatter');
    clear(box);
    var pts = list.filter(function (it) { return num(it.p) !== null && num(it.m2) !== null; });
    if (pts.length < 2) {
      $('title-scatter').textContent = 'Relación superficie vs. precio';
      box.appendChild(el('p', 'empty', 'Hacen falta al menos dos avisos con precio y m².'));
      return;
    }
    var medPpm = median(pts.map(function (i) { return i.ppm2; }).filter(function (v) { return num(v) !== null; }));
    $('title-scatter').textContent = medPpm
      ? 'Debajo de la recta punteada (' + money(cur, medPpm) + '/m²) rinde más m² por peso'
      : 'Relación superficie (m²) contra precio';
    var xs = sorted(pts.map(function (it) { return it.m2; })), ys = sorted(pts.map(function (it) { return it.p; }));
    var x0 = quantile(xs, 0.02), x1 = quantile(xs, 0.98), y0 = quantile(ys, 0.02), y1 = quantile(ys, 0.98);
    if (x1 <= x0) x1 = x0 + 1;
    if (y1 <= y0) y1 = y0 + 1;
    var W = 410, H = 250, L0 = 72, R0 = 12, T0 = 12, B0 = 34;
    function clamp(v, lo, hi) { return Math.max(lo, Math.min(v, hi)); }
    function px(v) { return L0 + (clamp(v, x0, x1) - x0) / (x1 - x0) * (W - L0 - R0); }
    function py(v) { return H - B0 - (clamp(v, y0, y1) - y0) / (y1 - y0) * (H - T0 - B0); }
    var s = sv('svg', { viewBox: '0 0 ' + W + ' ' + H, width: '100%', role: 'img', 'aria-label': 'Precio contra m²' });
    s.appendChild(sv('line', { x1: L0, y1: (T0 + H - B0) / 2, x2: W - R0, y2: (T0 + H - B0) / 2, 'class': 'grid' }));
    s.appendChild(sv('line', { x1: L0, y1: H - B0, x2: W - R0, y2: H - B0, 'class': 'axis' }));
    s.appendChild(sv('line', { x1: L0, y1: T0, x2: L0, y2: H - B0, 'class': 'axis' }));
    if (medPpm) {
      s.appendChild(sv('line', {
        x1: px(x0).toFixed(1), y1: py(medPpm * x0).toFixed(1),
        x2: px(x1).toFixed(1), y2: py(medPpm * x1).toFixed(1), 'class': 'ref-line'
      }));
    }
    for (var m = Math.ceil(x0 / 10) * 10; m <= x1; m += 10) {
      var tx = px(m).toFixed(1);
      s.appendChild(sv('line', { x1: tx, y1: H - B0, x2: tx, y2: H - B0 + 5, 'class': 'tick' }));
    }
    s.appendChild(sv('text', { x: L0, y: H - B0 + 15, 'class': 'muted' }, Math.round(x0) + ' m²'));
    s.appendChild(sv('text', { x: W - R0, y: H - B0 + 15, 'text-anchor': 'end', 'class': 'muted' }, Math.round(x1) + ' m²'));
    s.appendChild(sv('text', { x: (W + L0) / 2, y: H - 4, 'text-anchor': 'middle' }, 'Superficie cubierta (m²)'));
    s.appendChild(sv('text', { x: L0 - 5, y: H - B0, 'text-anchor': 'end', 'class': 'muted' }, moneyShort(cur, y0)));
    s.appendChild(sv('text', { x: L0 - 5, y: (T0 + H - B0) / 2 + 4, 'text-anchor': 'end', 'class': 'muted' },
      moneyShort(cur, (y0 + y1) / 2)));
    s.appendChild(sv('text', { x: L0 - 5, y: T0 + 10, 'text-anchor': 'end', 'class': 'muted' }, moneyShort(cur, y1)));
    pts.forEach(function (it) {
      var out = it.m2 > x1 || it.p > y1 || it.m2 < x0 || it.p < y0;
      var c = sv('circle', { cx: px(it.m2).toFixed(1), cy: py(it.p).toFixed(1), r: 4.5, fill: colorOf(it),
        'class': 'dot', 'fill-opacity': out ? 0.45 : bucketOf(it) < 0 ? 0.6 : 0.92, style: 'cursor:pointer' });
      c.appendChild(sv('title', {}, it.t + ' · ' + money(cur, it.p) + ' · ' + it.m2 + ' m²'));
      c.addEventListener('click', function () { focusOnMap(it); });
      s.appendChild(c);
    });
    box.appendChild(s);
  }

  // -- comparador lado a lado ------------------------------------------------------------------------------------
  function toggleCompare(id) {
    var idx = compareIds.indexOf(id);
    if (idx >= 0) compareIds.splice(idx, 1);
    else if (compareIds.length < 4) compareIds.push(id);
    else compareIds = compareIds.slice(1).concat([id]);
    schedule();
  }
  function renderComparator() {
    var sec = $('compare-sec'), wrap = $('compare-wrap');
    clear(wrap);
    var selected = compareIds.map(function (id) {
      return ITEMS.filter(function (i) { return i.id === id; })[0];
    }).filter(Boolean);
    sec.hidden = selected.length === 0;
    if (!selected.length) return;

    var tbl = el('table', 'cmp-table');
    var headTr = el('tr');
    headTr.appendChild(el('th', null, 'Propiedad (' + selected.length + '/4)'));
    selected.forEach(function (it) {
      var td = el('td');
      td.appendChild(el('div', 'prop-title', '')).appendChild(listingLink(it));
      td.appendChild(el('div', 'hint', [it.z, it.a].filter(Boolean).join(' · ')));
      var st = states[it.id];
      if (st && (st.s || st.n)) {
        td.appendChild(el('div', 'hint', [ST_LABEL[st.s], st.n].filter(Boolean).join(' · ')));
      }
      var rm = el('button', 'icon-btn', 'Quitar');
      rm.type = 'button';
      rm.setAttribute('data-act', 'rm');
      rm.setAttribute('data-id', it.id);
      rm.addEventListener('click', function () { toggleCompare(it.id); });
      td.appendChild(rm);
      headTr.appendChild(td);
    });
    tbl.appendChild(headTr);

    // Las filas iguales en todos los avisos no ayudan a elegir: se ocultan y se cuentan.
    var hiddenRows = 0, many = selected.length > 1;
    function allSame(texts) { return many && texts.every(function (t) { return t === texts[0]; }); }
    function metricRow(title, getter, fmtFn, bestMin) {
      var vals = selected.map(getter);
      var texts = selected.map(function (it, i) { return fmtFn(it, vals[i]); });
      if (allSame(texts)) { hiddenRows++; return; }
      var tr = el('tr');
      tr.appendChild(el('th', null, title));
      var nums = vals.filter(function (v) { return num(v) !== null; });
      var target = nums.length >= 2 ? (bestMin ? Math.min.apply(null, nums) : Math.max.apply(null, nums)) : null;
      selected.forEach(function (it, i) {
        var isBest = target !== null && vals[i] === target && nums.some(function (v) { return v !== target; });
        tr.appendChild(el('td', 'mono' + (isBest ? ' cmp-best' : ''), texts[i]));
      });
      tbl.appendChild(tr);
    }
    metricRow('Precio base', function (i) { return i.p; }, function (i, v) { return money(i.c, v); }, true);
    metricRow('Total con expensas', function (i) { return i.tot; },
      function (i, v) { return num(v) !== null ? money(i.c, v) : 'sin confirmar'; }, true);
    metricRow('Superficie (m²)', function (i) { return i.m2; },
      function (_, v) { return num(v) !== null ? v + ' m²' : '—'; }, false);
    metricRow('Precio por m²', function (i) { return i.ppm2; },
      function (i, v) { return num(v) !== null ? money(i.c, v) + '/m²' : '—'; }, true);
    metricRow('Subte más cercano', function (i) { return i.subte && i.subte.d; },
      function (i) { return subteText(i) || '—'; }, true);
    if (selected.some(function (i) { return entryCost(i) !== null; })) {
      metricRow('Para entrar (estimado)', entryCost, function (i, v) { return num(v) !== null ? money(i.c, v) : '—'; }, true);
    }
    COND_LABEL.forEach(function (c) {
      if (selected.some(function (i) { return i.cd && i.cd[c[0]]; })) {
        metricRow(c[1], function (i) { return i.cd && i.cd[c[0]] ? i.cd[c[0]] : null; },
          function (_, v) { return v || '—'; }, true);
      }
    });
    if (pin.has) {
      metricRow('A tu punto', function (i) { return i._nearD; },
        function (i) { return nearText(i) ? nearText(i).replace(' de tu punto', '') : '—'; }, true);
    }

    ATTRS.forEach(function (a) {
      var vals = selected.map(function (it) { return attrOf(it, a[0]); });
      if (allSame(vals)) { hiddenRows++; return; }
      var tr = el('tr');
      tr.appendChild(el('th', null, a[1]));
      selected.forEach(function (it, i) {
        var v = vals[i];
        var td = el('td', v === 'si' ? 'cmp-best' : '');
        td.textContent = v === 'si' ? '✓ Sí' : v === 'no' ? '✗ No' : '· No dice';
        if (it.ev && it.ev[a[0]]) td.title = it.ev[a[0]];
        tr.appendChild(td);
      });
      tbl.appendChild(tr);
    });
    $('cmp-hint').textContent = hiddenRows ? '· se ocultan las filas iguales (' + hiddenRows + ')' : '';
    wrap.appendChild(tbl);
  }

  // -- ranking y tarjetas proptech (#ranking li) -----------------------------------------------------------------
  function scale(list, key, invert) {
    var v = sorted(list.map(function (it) { return it[key]; }).filter(function (x) { return num(x) !== null; }));
    // Entre el percentil 5 y el 95: con mínimo y máximo, un solo aviso carísimo dejaba a todos los demás empatados.
    var lo = quantile(v, 0.05), hi = quantile(v, 0.95);
    return function (it) {
      var x = num(it[key]);
      if (x === null || !v.length) return 0;
      var t = hi > lo ? Math.min(1, Math.max(0, (x - lo) / (hi - lo))) : 1;
      return invert ? 1 - t : t;
    };
  }
  function weight(id) { var v = Number($(id).value); return isFinite(v) && v > 0 ? v : 0; }
  function rank(list, f) {
    var w = { p: weight('w-price'), ppm2: weight('w-ppm2'), m2: weight('w-m2'), at: f.want.length ? weight('w-attrs') : 0,
      near: pin.has ? weight('w-near') : 0 };
    var sum = w.p + w.ppm2 + w.m2 + w.at + w.near;
    var sp = scale(list, '_rt', true), sq = scale(list, 'ppm2', true), sm = scale(list, 'm2', false);
    var sn = scale(list, '_nearD', true);
    var proOk = f.want.some(function (x) { return x[0] === 'apto_profesional'; });
    return list.map(function (it) {
      var at = 0;
      f.want.forEach(function (x) { var v = attrOf(it, x[0]); at += v === 'si' ? 1 : v === '?' ? 0.4 : 0; });
      if (f.want.length) at /= f.want.length;
      var parts = sum ? [w.p * sp(it) / sum, w.ppm2 * sq(it) / sum, w.m2 * sm(it) / sum, w.at * at / sum,
        w.near * sn(it) / sum] : [0, 0, 0, 0, 0];
      return { it: it, parts: parts, score: parts[0] + parts[1] + parts[2] + parts[3] + parts[4] };
    }).sort(function (a, b) {
      return (!proOk && (a.it.sp ? 1 : 0) - (b.it.sp ? 1 : 0)) || b.score - a.score ||
        (a.it._rt === null ? Infinity : a.it._rt) - (b.it._rt === null ? Infinity : b.it._rt);
    });
  }
  // Orden en pantalla: por puntaje, o por actualización más reciente si se pidió.
  function order(list, f) {
    var ranked = rank(list, f);
    if ($('f-show').value !== 'newest') return ranked;
    return ranked.sort(function (a, b) {
      return (b.it.f || '').localeCompare(a.it.f || '');
    });
  }
  var SEGS = [['p', 'Total con expensas'], ['q', 'Precio por m²'], ['m', 'Superficie'], ['a', 'Lo que pediste'],
    ['n', 'Cerca de tu punto']];
  function scoreBar(r) {
    var bar = el('div', 'score-bar');
    var segs = pin.has ? SEGS : SEGS.slice(0, 4);  // sin punto, el puntaje es el de siempre
    var tip = segs.map(function (sg, i) { return sg[1] + ' ' + Math.round(r.parts[i] * 100); }).join(' · ');
    bar.title = tip + ' = ' + Math.round(r.score * 100) + ' pts';
    bar.setAttribute('role', 'img');
    bar.setAttribute('aria-label', 'Puntaje: ' + bar.title);
    segs.forEach(function (sg, i) {
      var seg = el('span', 'seg seg-' + sg[0]);
      seg.style.width = (r.parts[i] * 100).toFixed(1) + '%';
      bar.appendChild(seg);
    });
    return bar;
  }
  function actBtn(cls, act, icon, text, onClick) {
    var b = el('button', cls);
    b.type = 'button';
    b.setAttribute('data-act', act);
    if (icon) b.appendChild(svgIcon(icon, 13));
    b.appendChild(document.createTextNode(text));
    b.addEventListener('click', onClick);
    return b;
  }
  function verifyRow(it) {
    var labels = (it.fl || []).filter(function (l) { return !(it.dup && l === 'Posible duplicado'); });
    if (!labels.length && !it.dup) return null;
    var row = el('div', 'verify-row');
    row.appendChild(el('span', 'verify-lab', 'A verificar:'));
    labels.forEach(function (l) { row.appendChild(el('span', 'chip warn', l)); });
    if (it.dup) row.appendChild(el('span', 'chip warn', 'Posible duplicado de #' + it.dup));
    return row;
  }
  var COND_LABEL = [['ajuste', 'Ajuste'], ['contrato', 'Contrato'], ['deposito', 'Depósito'], ['requisitos', 'Requisitos'],
    ['disponible', 'Disponible'], ['piso', 'Piso']];
  function condRow(it) {
    var cd = it.cd || {}, row = el('div', 'cond-row');
    COND_LABEL.forEach(function (c) {
      if (typeof cd[c[0]] === 'string' && cd[c[0]]) row.appendChild(el('span', 'chip cond', c[1] + ': ' + cd[c[0]]));
    });
    return row.firstChild ? row : null;
  }
  function stateRow(it) {
    var cur = states[it.id];
    var row = el('div', 'st-row');
    var sel = el('select', 'st-sel');
    sel.setAttribute('aria-label', 'Estado de la visita');
    sel.setAttribute('data-act', 'state');
    Object.keys(ST_LABEL).forEach(function (k) { option(sel, k, ST_LABEL[k]); });
    sel.value = cur.s;
    sel.addEventListener('change', function () { setState(it.id, { s: sel.value }); schedule(); });
    var note = el('input', 'st-note');
    note.type = 'text';
    note.maxLength = 280;
    note.placeholder = 'Nota (ej. llamar el lunes)';
    note.value = cur.n;
    note.setAttribute('aria-label', 'Nota sobre este aviso');
    note.setAttribute('data-act', 'note');
    note.addEventListener('input', function () { setState(it.id, { n: note.value }); });
    row.appendChild(sel);
    row.appendChild(note);
    return row;
  }
  function priceBlock(it) {
    var pRow = el('div', 'price-row');
    var pLeft = el('div');
    var hasTot = num(it.tot) !== null && num(it.e) !== null && !it.ux;
    pLeft.appendChild(el('span', 'price-main', hasTot ? money(it.c, it.tot) + ' total' : priceLine(it)));
    if (hasTot) pLeft.appendChild(el('div', 'price-sub', priceLine(it)));
    else if (it.ux && it.c === 'ARS') pLeft.appendChild(el('div', 'price-sub', 'Total con expensas: sin confirmar'));
    pRow.appendChild(pLeft);
    var delta = dealDelta(it);
    if (delta !== null) {
      var p = Math.round(delta * 100);
      var cls = delta <= DEAL ? 'good' : delta >= PRICEY ? 'high' : 'mid';
      var arrow = delta <= DEAL ? '▼ ' : delta >= PRICEY ? '▲ ' : '';
      pRow.appendChild(el('span', 'deal-pill ' + cls, arrow + (p > 0 ? '+' : '') + p + '% vs ' + short(it.z, 14)));
    } else if (num(it.ppm2) !== null) {
      var none = el('span', 'deal-pill mid', 'zona con pocos avisos');
      none.title = 'Menos de ' + MIN_N + ' avisos con precio y m² en ' + it.z + ': no hay con qué comparar';
      pRow.appendChild(none);
    }
    return pRow;
  }
  function mediaBlock(it, idx, r) {
    var media = el('div', 'prop-media');
    var imgUrl = safeUrl(it.img, IMG);
    if (imgUrl) {
      var im = el('img');
      im.alt = '';
      im.loading = 'lazy';
      im.referrerPolicy = 'no-referrer';
      im.src = imgUrl;
      media.appendChild(im);
    } else {
      var ph = el('div', 'prop-placeholder');
      ph.appendChild(svgIcon('home', 26));
      ph.appendChild(el('span', null, it.z));
      media.appendChild(ph);
    }
    media.appendChild(el('span', 'rank-pill', '#' + (idx + 1)));
    media.appendChild(el('span', 'score-pill', Math.round(r.score * 100) + ' pts'));
    return media;
  }

  function buildCard(r, idx, f) {
    var it = r.it, stv = stateOf(it.id);
    var li = el('li', 'prop-card' + (stv === 'descartado' ? ' st-descartado' : ''));
    li.setAttribute('data-id', it.id);
    li.addEventListener('mouseenter', function () { highlightMarker(it, true); });
    li.addEventListener('mouseleave', function () { highlightMarker(it, false); });
    li.appendChild(mediaBlock(it, idx, r));

    var body = el('div', 'prop-body');
    body.appendChild(priceBlock(it));
    var entry = entryLine(it);
    if (entry) body.appendChild(entry);
    var titleEl = el('div', 'prop-title');
    titleEl.appendChild(listingLink(it));
    body.appendChild(titleEl);
    body.appendChild(el('div', 'prop-loc', [it.z, it.a].filter(Boolean).join(' · ')));

    var specs = el('div', 'specs-strip');
    if (num(it.m2) !== null) specs.appendChild(el('span', 'spec-pill', it.m2 + ' m²'));
    if (num(it.ppm2) !== null) specs.appendChild(el('span', 'spec-pill', money(it.c, it.ppm2) + '/m²'));
    if (num(it.r) !== null) specs.appendChild(el('span', 'spec-pill', it.r + ' amb.'));
    if (attrOf(it, 'dueno_directo') === 'si') specs.appendChild(el('span', 'spec-pill owner', 'Dueño directo'));
    if (it.g && it.g.in === false && num(it.g.d) !== null) {
      specs.appendChild(el('span', 'spec-pill', 'a ' + it.g.d + ' m del borde'));
    }
    var fresh = freshText(it);
    if (fresh) specs.appendChild(el('span', 'fresh', fresh));
    body.appendChild(specs);
    body.appendChild(scoreBar(r));
    var vr = verifyRow(it);
    if (vr) body.appendChild(vr);
    var cr = condRow(it);
    if (cr) body.appendChild(cr);

    var tr = el('div', 'transit-row');
    var sb = subteBadge(it);
    if (sb) tr.appendChild(sb);
    var nt = nearText(it);
    if (nt) tr.appendChild(el('span', 'near-pill', nt));
    if (num(it._poiD) !== null) tr.appendChild(el('span', 'mono', 'A ' + it._poiD + ' m de la capa activa'));
    if (tr.childNodes.length) body.appendChild(tr);

    var chipKeys = f.want.length
      ? f.want.map(function (x) { return x[0]; })
      : Object.keys(it.at || {}).filter(function (k) { return it.at[k] === 'si' && k !== 'dueno_directo'; }).slice(0, 5);
    if (chipKeys.length) body.appendChild(chips(it, chipKeys));
    if (stv) body.appendChild(stateRow(it));

    var foot = el('div', 'card-foot');
    var btns = el('div', 'card-btns');
    var saved = actBtn('icon-btn' + (stv ? ' fav-on' : ''), 'save', 'star', stv ? 'Guardado' : 'Guardar', function () {
      setState(it.id, { s: stv ? '' : 'visitar' });
      schedule();
    });
    btns.appendChild(saved);
    var inCmp = compareIds.indexOf(it.id) >= 0;
    btns.appendChild(actBtn('icon-btn' + (inCmp ? ' cmp-on' : ''), 'cmp', 'scale', inCmp ? 'En comparador' : 'Comparar',
      function () { toggleCompare(it.id); }));
    if (num(it.lat) !== null && num(it.lon) !== null) {
      btns.appendChild(actBtn('icon-btn', 'map', 'focus', 'Mapa', function () { focusOnMap(it); }));
    }
    foot.appendChild(btns);
    var ext = mapLinksRow(it, false);
    if (ext) foot.appendChild(ext);
    body.appendChild(foot);
    li.appendChild(body);
    return li;
  }

  function drawRanking(ordered, f) {
    var box = $('ranking');
    clear(box);
    var showVal = $('f-show').value;
    var limit = showVal === 'all' ? Infinity : showVal === 'newest' ? 50 : Number(showVal) || 15;
    var shown = ordered.slice(0, limit);
    $('ranking-empty').hidden = shown.length > 0;
    shown.forEach(function (r, idx) { box.appendChild(buildCard(r, idx, f)); });
  }

  // -- exportar CSV de lo filtrado -------------------------------------------------------------------------------
  function exportCsv() {
    if (!lastFiltered.length) return;
    var cols = [
      'ID', 'Zona', 'Direccion', 'Moneda', 'Precio', 'Expensas',
      'Total', 'm2', 'Precio_m2', 'Ambientes', 'Subte', 'URL', 'Estado', 'Nota'
    ];
    if (pin.has) cols.splice(cols.indexOf('Estado'), 0, 'A tu punto (m)');
    cols.splice(cols.indexOf('Estado'), 0, 'Para entrar (estimado)', 'Ajuste', 'Depósito', 'Requisitos', 'Disponible', 'Piso',
      'Contrato');
    function esc(v) {
      // Sin caracteres de control (un \r abre otra fila) y sin fórmulas ni al inicio ni después de un ';':
      // en la configuración regional de Argentina el ';' separa columnas, así que comillas solas no alcanzan.
      var s = (v === null || v === undefined ? '' : String(v)).replace(/[\u0000-\u001f\u007f]+/g, ' ');
      s = s.replace(/(^|;)(\s*[=+\-@])/g, "$1'$2");
      return /[",;]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
    }
    var lines = [cols.join(',')];
    lastFiltered.forEach(function (it) {
      lines.push([
        it.id, it.z, it.a || '', it.c || '', it.p || '', it.e || '', it.tot || '',
        it.m2 || '', it.ppm2 || '', it.r || '', subteText(it) || '', safeUrl(it.u, LINK) || ''
      ].concat(pin.has ? [num(it._nearD) !== null ? it._nearD : ''] : [])
        .concat([entryCost(it) === null ? '' : entryCost(it)])
        .concat(['ajuste', 'deposito', 'requisitos', 'disponible', 'piso', 'contrato'].map(function (k) {
          return it.cd && it.cd[k] ? it.cd[k] : '';
        }))
        .concat([stateOf(it.id), states[it.id] ? states[it.id].n : ''])
        .map(esc).join(','));
    });
    var blob = new Blob(['\uFEFF' + lines.join('\n')], { type: 'text/csv;charset=utf-8' });
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url;
    a.download = 'zonaprop-filtrados.csv';
    a.click();
    setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  }

  // -- actualización ---------------------------------------------------------------------------------------------
  // Un redibujado reemplaza las fichas: se guarda qué botón tenía el foco y se lo devuelve al mismo botón de la misma ficha.
  function captureFocus() {
    var a = document.activeElement;
    var act = a && a.getAttribute ? a.getAttribute('data-act') : null;
    if (!act || !/^[a-z]+$/.test(act)) return null;
    var holder = a.closest('[data-id]');
    return { act: act, id: holder ? holder.getAttribute('data-id') : null };
  }
  function restoreFocus(snap) {
    if (!snap) return;
    var cands = document.querySelectorAll('[data-act="' + snap.act + '"]');
    for (var i = 0; i < cands.length; i++) {
      var h = cands[i].closest('[data-id]');
      if ((h ? h.getAttribute('data-id') : null) === snap.id) { cands[i].focus(); return; }
    }
  }
  var pending = false;
  function update() {
    pending = false;
    var snap = captureFocus();
    syncEntry();
    syncPinOverlays();
    $('row-near').hidden = !pin.has;
    ITEMS.forEach(function (it) {
      it._nearD = pin.has && num(it.lat) !== null && num(it.lon) !== null
        ? Math.round(distM(it.lat, it.lon, pin.lat, pin.lon)) : null;
    });
    var f = readFilters();
    var list = ITEMS.filter(function (it) { return passes(it, f); });
    lastFiltered = list;
    var ofCur = ITEMS.filter(function (it) {
      return (!it.c || it.c === f.cur) && !(f.hideDups && it.dup);
    }).length;
    $('zp-visible').textContent = String(list.length);
    $('zp-total').textContent = String(ofCur);
    var ordered = order(list, f);
    var onMap = updateMap(list, ordered.map(function (r) { return r.it; }));
    var off = list.length - onMap;
    $('zp-nomap').textContent = (map || usingGmaps) && off ? ' (' + off + ' sin ubicación exacta)' : '';
    renderKpis(list, ofCur, f.cur, onMap);
    renderActiveChips(f);
    drawLegend();
    renderComparator();
    chartZones(list, f.cur);
    chartPpm2(list, f.cur);
    chartScatter(list, f.cur);
    drawRanking(ordered, f);
    restoreFocus(snap);
  }
  function schedule() {
    if (pending) return;
    pending = true;
    (window.requestAnimationFrame || setTimeout)(update);
  }
  function isNote(ev) { return ev.target && ev.target.classList && ev.target.classList.contains('st-note'); }

  loadState();
  loadTheme();
  initPoint();
  initEntry();
  buildControls();
  initMap();

  $('m-base').addEventListener('change', switchBaseMap);
  $('layer-subte').addEventListener('click', toggleSubte);
  $('btn-pin').addEventListener('click', togglePin);
  $('btn-gmaps').addEventListener('click', toggleGoogleMaps);
  $('btn-csv').addEventListener('click', exportCsv);
  function syncThemeButton() {
    var dark = document.documentElement.getAttribute('data-theme') === 'dark';
    $('btn-theme').setAttribute('aria-pressed', dark ? 'true' : 'false');
  }
  syncThemeButton();
  $('btn-theme').addEventListener('click', function () {
    var dark = document.documentElement.getAttribute('data-theme') === 'dark';
    if (dark) document.documentElement.removeAttribute('data-theme');
    else document.documentElement.setAttribute('data-theme', 'dark');
    syncThemeButton();
    if (!dark && $('m-base').value === 'topo') { $('m-base').value = 'dark'; switchBaseMap(); }
    else if (dark && $('m-base').value === 'dark') { $('m-base').value = 'topo'; switchBaseMap(); }
    try { if (window.localStorage) window.localStorage.setItem('zp_theme_v1', dark ? 'light' : 'dark'); } catch (_) {}
  });
  function toggleDealsOnly() {
    onlyDeals = !onlyDeals;
    $('btn-deals-only').setAttribute('aria-pressed', onlyDeals ? 'true' : 'false');
    $('kpi-deal-tile').setAttribute('aria-pressed', onlyDeals ? 'true' : 'false');
    schedule();
  }
  $('btn-deals-only').addEventListener('click', toggleDealsOnly);
  $('kpi-deal-tile').addEventListener('click', toggleDealsOnly);
  $('kpi-deal-tile').addEventListener('keydown', function (ev) {
    if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); toggleDealsOnly(); }
  });
  $('btn-clear-cmp').addEventListener('click', function () { compareIds = []; schedule(); });
  Array.prototype.forEach.call(document.querySelectorAll('[data-poi]'), function (btn) {
    btn.addEventListener('click', function () { togglePoi(btn.getAttribute('data-poi'), btn); });
  });
  document.addEventListener('input', function (ev) { if (!isNote(ev)) schedule(); });
  document.addEventListener('change', function (ev) { if (!isNote(ev)) schedule(); });
  // En el celular los filtros básicos arrancan plegados para que se vea el primer aviso; al agrandar, vuelven abiertos.
  var narrow = window.matchMedia ? window.matchMedia('(max-width: 640px)') : null;
  function syncBasicFilters() { $('zp-basic').open = !(narrow && narrow.matches); }
  syncBasicFilters();
  if (narrow && narrow.addEventListener) narrow.addEventListener('change', syncBasicFilters);
  $('zp-form').addEventListener('submit', function (ev) { ev.preventDefault(); });
  $('f-reset').addEventListener('click', function () {
    $('zp-form').reset();
    $('f-q').value = '';
    $('f-bbox').checked = false;
    onlyDeals = false;
    $('btn-deals-only').setAttribute('aria-pressed', 'false');
    $('kpi-deal-tile').setAttribute('aria-pressed', 'false');
    if (pin.on) togglePin();
    schedule();
  });
  update();
  var raf = window.requestAnimationFrame || function (fn) { setTimeout(fn, 16); };
  raf(function () { raf(function () { document.documentElement.classList.add('ready'); }); });
})();
"""

TEMPLATE = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="__CSP__"> __HASH_NOTE__
<meta name="referrer" content="no-referrer">
<title>Radar de __KIND__ · datos de Zonaprop · __TITLE__</title>
<link rel="stylesheet" href="__LEAFLET_CSS__" integrity="__CSS_SRI__" crossorigin="anonymous"> __HASH_NOTE__
<style>__STYLE__</style>
</head>
<body>
<a class="skip-link" href="#map">Ir al mapa</a>
<header class="topbar">
  <div class="brand">
    <span class="brand-mark" aria-hidden="true">
      <svg viewBox="0 0 24 24" width="21" height="21" fill="none" stroke="currentColor"
           stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <path d="M12 2C7.58 2 4 5.58 4 10c0 5.5 8 12 8 12s8-6.5 8-12c0-4.42-3.58-8-8-8z"></path>
        <path d="M8.5 10.8L12 7.8l3.5 3V14h-7v-3.2z"></path>
      </svg>
    </span>
    <div>
      <h1>Radar de __KIND__ · datos de Zonaprop</h1>
      <p class="brand-search">__TITLE__</p>
      <p class="brand-sub">Relevado el __DATE__ ·
        <span id="zp-count" role="status">Mostrando <b id="zp-visible">0</b> de <span id="zp-total">0</span> avisos</span>
        <span id="zp-nomap"></span>
      </p>
    </div>
  </div>
  <div class="top-actions">
    <div class="search-box">
      <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
        <circle cx="11" cy="11" r="8"></circle><path d="M21 21l-4.35-4.35"></path>
      </svg>
      <input id="f-q" type="search" maxlength="80" aria-label="Buscar en título o dirección"
             placeholder="Calle, barrio o palabra clave…">
    </div>
    <button type="button" class="btn" id="btn-deals-only" aria-pressed="false">
      <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
        <path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z"></path>
      </svg>
      Oportunidades <span class="badge-cnt" id="cnt-deals">0</span>
    </button>
    <button type="button" class="btn" id="btn-csv">
      <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
        <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path>
        <polyline points="7 10 12 15 17 10"></polyline><line x1="12" y1="15" x2="12" y2="3"></line>
      </svg>
      Bajar CSV
    </button>
    <button type="button" class="btn" id="btn-theme" aria-pressed="false" aria-label="Modo oscuro">
      <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
        <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"></path>
      </svg>
      Tema
    </button>
  </div>
</header>

<main class="shell">
  <section class="kpi-strip" aria-label="Indicadores clave">
    <div class="kpi" title="Avisos que cumplen todos los filtros actuales frente al total de esta moneda">
      <div class="kpi-label">En vista</div>
      <div class="kpi-val mono" id="kpi-count">0</div><div class="kpi-sub" id="kpi-count-sub">—</div>
    </div>
    <div class="kpi" title="Precio publicado típico (mediana) y rango entre el 25 % y el 75 % de los avisos">
      <div class="kpi-label">Precio típico</div>
      <div class="kpi-val mono" id="kpi-med-p">—</div><div class="kpi-sub" id="kpi-med-p-sub">—</div>
    </div>
    <div class="kpi" title="Mediana de alquiler + expensas ordinarias declaradas en pesos">
      <div class="kpi-label" id="kpi-med-tot-label">Total con expensas</div>
      <div class="kpi-val mono" id="kpi-med-tot">—</div><div class="kpi-sub" id="kpi-med-tot-sub">—</div>
    </div>
    <div class="kpi" title="Valor típico (mediana) por metro cuadrado cubierto">
      <div class="kpi-label">Precio por m²</div>
      <div class="kpi-val mono" id="kpi-med-ppm2">—</div><div class="kpi-sub" id="kpi-med-ppm2-sub">—</div>
    </div>
    <div class="kpi deal-kpi" id="kpi-deal-tile" role="button" tabindex="0" aria-pressed="false"
         title="Avisos con el precio por m² al menos 10 % por debajo de lo típico de su zona (zonas con 5 avisos o más).
         Clic para filtrar.">
      <div class="kpi-label">Oportunidades</div>
      <div class="kpi-val mono" id="kpi-deals">0</div><div class="kpi-sub">10 % bajo su zona · filtrar</div>
    </div>
  </section>

  <section class="filter-bar" aria-label="Filtros de búsqueda">
    <form id="zp-form" autocomplete="off">
      <details class="basic-filters" id="zp-basic" open>
        <summary>Filtros: moneda, precio, superficie, zona</summary>
        <div class="filter-grid">
          <div class="field" id="row-cur"><label for="f-cur">Moneda</label><select id="f-cur"></select></div>
          <div class="field"><label for="f-price">Precio máx.</label>
            <input id="f-price" type="number" min="0" step="1000" inputmode="numeric" placeholder="Sin tope"></div>
          <div class="field" id="row-total"><label for="f-total">Total con expensas máx.</label>
            <input id="f-total" type="number" min="0" step="1000" inputmode="numeric" placeholder="Sin tope"></div>
          <div class="field"><label for="f-m2">Superficie mín. (m²)</label>
            <input id="f-m2" type="number" min="0" step="1" inputmode="numeric" placeholder="Ej. 42"></div>
          <div class="field"><label for="f-rooms">Ambientes mín.</label>
            <input id="f-rooms" type="number" min="1" step="1" inputmode="numeric" placeholder="Ej. 2"></div>
          <div class="field"><label for="f-zone">Zona</label><select id="f-zone"></select></div>
          <div class="field" id="row-loc"><label for="f-loc">Dentro del área</label>
            <select id="f-loc"><option value="all">Todas</option><option value="in">Sólo dentro del área</option>
            <option value="in_or_unknown">Dentro o sin coord. exacta</option></select></div>
          <div class="field"><label for="f-subte">Subte a menos de (m)</label>
            <input id="f-subte" type="number" min="50" step="50" inputmode="numeric" placeholder="Ej. 500"></div>
          <div class="field" id="row-poi" hidden><label for="f-poi-dist">Capa activa a menos de (m)</label>
            <input id="f-poi-dist" type="number" min="50" step="50" inputmode="numeric" placeholder="Ej. 300"></div>
          <div class="field"><label for="f-state">Mi lista</label>
            <select id="f-state"><option value="">Todos</option><option value="visitar">Visitar</option>
            <option value="visitado">Visitado</option><option value="descartado">Descartados</option>
            <option value="sin">Sin marcar</option></select></div>
          <div class="field"><span class="lab">Duplicados</span>
            <label class="tog" title="Avisos que parecen el mismo depto publicado por otra inmobiliaria">
              <input type="checkbox" id="f-dups" checked> Ocultar duplicados</label></div>
          <div class="field"><span class="lab">&nbsp;</span><button type="button" class="btn" id="f-reset">Limpiar</button></div>
        </div>
      </details>

      <div class="active-chips" id="active-chips" hidden></div>

      <details class="adv-drawer" id="zp-filters">
        <summary>
          <span class="summary-left">
            <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
              <line x1="4" y1="21" x2="4" y2="14"></line><line x1="4" y1="10" x2="4" y2="3"></line>
              <line x1="12" y1="21" x2="12" y2="12"></line><line x1="12" y1="8" x2="12" y2="3"></line>
              <line x1="20" y1="21" x2="20" y2="16"></line><line x1="20" y1="12" x2="20" y2="3"></line>
            </svg>
            Qué tiene el depto y cómo ordenar
            <span class="badge-cnt" id="cnt-adv">0</span>
          </span>
          <span class="hint" style="margin:0">Más opciones ▾</span>
        </summary>
        <div class="sub-panels">
          <div>
            <div class="field avail-field"><label for="f-avail">Disponible</label>
              <select id="f-avail"><option value="">Todos</option><option value="ya">Ya</option>
              <option value="fecha">Con fecha</option><option value="nodice">No dice</option></select></div>
            <div class="lab" style="font-size:.79rem;font-weight:600;margin-bottom:2px">
              Lo que dice el texto del aviso («Sí o no dice» descarta los que lo niegan; «Confirmado» exige que lo mencionen)
            </div>
            <div class="attr-grid" id="attr-grid"></div>
          </div>
          <div class="weights-box">
            <div class="lab" style="font-size:.79rem;font-weight:600;margin-bottom:6px">Qué pesa más al ordenar (0 a 5)</div>
            <div class="weights">
              <div class="field">
                <label for="w-price">Total con expensas bajo</label><input id="w-price" type="range" min="0" max="5" value="3">
              </div>
              <div class="field">
                <label for="w-ppm2">Mejor precio por m²</label><input id="w-ppm2" type="range" min="0" max="5" value="2">
              </div>
              <div class="field">
                <label for="w-m2">Más superficie</label><input id="w-m2" type="range" min="0" max="5" value="2">
              </div>
              <div class="field">
                <label for="w-attrs">Lo que pediste</label><input id="w-attrs" type="range" min="0" max="5" value="2">
              </div>
              <div class="field">
                <label for="e-dep">Depósito (meses de alquiler)</label>
                <input id="e-dep" type="number" min="0" max="6" step="0.5" inputmode="decimal" value="1">
              </div>
              <div class="field">
                <label for="e-fee">Comisión (meses de alquiler)</label>
                <input id="e-fee" type="number" min="0" max="6" step="0.5" inputmode="decimal" value="0">
              </div>
              <div class="field" id="row-near" hidden>
                <label for="w-near">Cerca de tu punto</label><input id="w-near" type="range" min="0" max="5" value="0">
              </div>
            </div>
          </div>
        </div>
      </details>
    </form>
  </section>

  <section class="card-sec" id="compare-sec" hidden>
    <div class="sec-head">
      <h2>Comparación lado a lado <span class="hint" id="cmp-hint"></span></h2>
      <button type="button" class="btn" id="btn-clear-cmp">Vaciar comparador</button>
    </div>
    <div class="cmp-wrap" id="compare-wrap"></div>
  </section>

  <section class="explorer">
    <div class="list-col">
      <div class="list-head">
        <h2>Candidatos ordenados por tu prioridad</h2>
        <a class="map-jump" href="#map">Ver el mapa ↓</a>
        <div class="list-controls">
          <label for="f-show">Mostrar</label>
          <select id="f-show">
            <option value="15">Top 15 mejores</option>
            <option value="50">Top 50</option>
            <option value="all">Todos los filtrados</option>
            <option value="newest">Más nuevos primero</option>
          </select>
        </div>
      </div>
      <p class="empty" id="ranking-empty" hidden>Ningún aviso cumple todos los filtros actuales.</p>
      <ol id="ranking"></ol>
    </div>

    <aside class="map-col">
      <div class="map-bar" role="toolbar" aria-label="Capas y herramientas del mapa">
        <select id="m-base" aria-label="Mapa base">
          <option value="topo">Mapa claro</option>
          <option value="dark">Mapa oscuro</option>
          <option value="sat">Satélite</option>
        </select>
        <button type="button" class="btn" id="btn-gmaps" hidden>Google Maps SDK</button>
        <label class="tog"><input type="checkbox" id="f-bbox"> Sólo lo que veo en el mapa</label>
        <button type="button" class="poi-btn" id="btn-pin" aria-pressed="false">
          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
            <path d="M21 10c0 7-9 13-9 13S3 17 3 10a9 9 0 0 1 18 0z"></path><circle cx="12" cy="10" r="3"></circle>
          </svg>
          Mi punto de referencia
        </button>
        <input id="f-pin-r" type="number" min="100" step="100" value="800" disabled
               aria-label="Radio desde mi punto (m)"
               title="Radio en metros desde tu punto: con el filtro activado, sólo se ven los avisos dentro del radio">
        <button type="button" class="poi-btn" id="layer-subte" aria-pressed="false">
          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
            <rect x="4" y="3" width="16" height="15" rx="3"></rect><path d="M4 11h16"></path>
            <path d="M8 18l-2 3"></path><path d="M16 18l2 3"></path>
          </svg>
          Subte CABA
        </button>
        <button type="button" class="poi-btn" data-poi="bus" aria-pressed="false">Colectivos</button>
        <button type="button" class="poi-btn" data-poi="food" aria-pressed="false">Bares y cafés</button>
        <button type="button" class="poi-btn" data-poi="edu" aria-pressed="false">Educación</button>
        <button type="button" class="poi-btn" data-poi="parking" aria-pressed="false">Estacionamientos</button>
        <button type="button" class="poi-btn" data-poi="green" aria-pressed="false">Parques</button>
        <span id="poi-status" class="hint" style="margin:0"></span>
      </div>
      <div id="map" class="map" role="region" aria-label="Mapa interactivo de propiedades" tabindex="-1"></div>
      <div id="gmap" class="map" role="region" aria-label="Google Maps interactivo" hidden></div>
      <div id="legend" class="legend"></div>
    </aside>
  </section>

  <section class="charts" aria-label="Análisis de mercado">
    <div class="chart-card">
      <div class="chart-kicker">Precio por zona · clic para filtrar</div>
      <h2 id="title-zone">Mediana de precio y cantidad por zona</h2>
      <div id="chart-zone"></div>
    </div>
    <div class="chart-card">
      <div class="chart-kicker">Precio por m² · punto = típico, línea = rango habitual</div>
      <h2 id="title-ppm2">Precio por m² por zona</h2>
      <div id="chart-ppm2"></div>
    </div>
    <div class="chart-card">
      <div class="chart-kicker">Superficie y precio · clic en un punto</div>
      <h2 id="title-scatter">Precio contra m²</h2>
      <div id="chart-scatter"></div>
    </div>
  </section>
</main>

<footer>Datos publicados en Zonaprop y declarados por cada anunciante: verificalos antes de señar.
Herramienta independiente, sin vínculo con Zonaprop · Cartografía © Esri / OSM · Subte © GCBA.</footer>
<script type="application/json" id="zp-data">__DATA__</script>
<script src="__LEAFLET_JS__" integrity="__JS_SRI__" crossorigin="anonymous"></script> __HASH_NOTE__
<script>__SCRIPT__</script>
</body>
</html>
"""


def _sha256(text: str) -> str:
    return "sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii")


def content_security_policy(google_maps_key: str | None = None) -> str:
    gkey = _gmaps_key(google_maps_key) if google_maps_key is not None else None
    script = f"script-src '{_sha256(SCRIPT)}' {LEAFLET_JS}"
    style = f"style-src 'unsafe-inline' {LEAFLET_CSS}"
    connect = "connect-src https://overpass-api.de/"
    img = (
        "img-src https://server.arcgisonline.com/ https://imgar.zonapropcdn.com data:"
    )
    extra: list[str] = []
    if gkey:
        script += " https://maps.googleapis.com"
        style += " https://fonts.googleapis.com"
        connect += " https://maps.googleapis.com https://*.googleapis.com https://*.gstatic.com"
        img = img[:-5] + "https://*.googleapis.com https://*.gstatic.com data:"
        extra.append("font-src https://fonts.gstatic.com")
    return "; ".join([
        "default-src 'none'",
        script,
        style,
        connect,
        img,
        *extra,
        "base-uri 'none'",
        "form-action 'none'",
    ])


def render_dashboard(items: list[dict[str, Any]], title: str, area: dict[str, Any] | None = None,
                     google_maps_key: str | None = None, near: tuple[float, float] | None = None,
                     entry: tuple[float, float] = ENTRY_DEFAULT) -> str:
    title = clean_text(title, 120) or "Avisos de Zonaprop"
    gkey = _gmaps_key(google_maps_key)
    parts = {
        "CSP": content_security_policy(gkey),
        "HASH_NOTE": "<!-- pragma: allowlist secret -->",
        "TITLE": html.escape(title),
        "KIND": kind_of(items),  # el mismo criterio que el Excel
        "DATE": datetime.now(UTC).astimezone().strftime("%d/%m/%Y %H:%M"),
        "LEAFLET_CSS": LEAFLET_CSS,
        "CSS_SRI": LEAFLET_CSS_SRI,
        "LEAFLET_JS": LEAFLET_JS,
        "JS_SRI": LEAFLET_JS_SRI,
        "STYLE": STYLE,
        "SCRIPT": SCRIPT,
        "DATA": embed_json(_payload(items, title, area, gkey, near, entry)),
    }
    return re.sub(r"__([A-Z_]+?)__", lambda m: parts[m.group(1)], TEMPLATE)


def build_dashboard(items: list[dict[str, Any]], path: str, title: str, area: dict[str, Any] | None = None,
                    google_maps_key: str | None = None, near: tuple[float, float] | None = None,
                    entry: tuple[float, float] = ENTRY_DEFAULT) -> str:
    """Escribe el dashboard en `path` y devuelve `path`."""
    page = render_dashboard(items, title, area, google_maps_key=google_maps_key, near=near, entry=entry)

    def write(tmp: str) -> None:
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(page)

    atomic_write(path, write)
    return path
