"""Lógica de Python del dashboard (dashboard.py): qué datos entran al JSON de cada ficha, cómo se limpian las
coordenadas y el área, el escape del JSON embebido, la Content-Security-Policy y la clave de Google Maps.
No toca el navegador: la plantilla HTML/JS está en test_dashboard.py."""
import base64
import copy
import hashlib
import json
import re

import pytest

from zonaprop import dashboard
from zonaprop.dashboard import build_dashboard, content_security_policy, embed_json, render_dashboard

KEY = "AIzaSyA1234567890abcdefghijklmnopqrstuv"  # pragma: allowlist secret (clave de prueba con el formato válido)
DATA_RE = re.compile(r'<script type="application/json" id="zp-data">(.*?)</script>', re.S)
BASE = {
    "id": "1001", "url": "https://www.zonaprop.com.ar/propiedades/-1001.html", "title": "Depto <b>luminoso</b>",
    "operation": "rent", "price": {"amount": 1_000_000, "currency": "ARS", "onRequest": False},
    "expenses": {"amount": 100_000, "currency": "ARS"}, "coveredAreaM2": 48, "totalAreaM2": None, "rooms": 2,
    "location": {"address": "Av. Cabildo 2000", "neighborhood": "Belgrano", "latitude": -34.562, "longitude": -58.456},
    "contact": {"agencyName": "Inmobiliaria Demo"}, "modifiedAt": "2026-11-25T11:48:25-0300", "attributes": {},
}


def _item(**over):
    it = copy.deepcopy(BASE)
    for key, value in over.items():
        if key in ("location", "contact", "price", "expenses") and value:
            it[key] = {**(it[key] or {}), **value}
        else:
            it[key] = value
    return it


def _record(**over):
    return dashboard._record(_item(**over), {})


def _data(page):
    return json.loads(DATA_RE.search(page).group(1))


# ---------------------------------------------------------------------------------------------------------------
# Números y coordenadas
# ---------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("value", "expected"), [
    (5, 5.0), (2.5, 2.5), (0, 0.0), (True, None), ("5", None), (None, None),
    (float("nan"), None), (float("inf"), None), (float("-inf"), None),
])
def test_finite_only_accepts_real_finite_numbers(value, expected):
    assert dashboard._finite(value) == expected


@pytest.mark.parametrize(("lat", "lon", "expected"), [
    (-34.5, -58.4, (-34.5, -58.4)),
    ("-34.5", "-58.4", (-34.5, -58.4)),
    (-34.1234567, -58.1234567, (-34.123457, -58.123457)),          # 6 decimales
    (90, 180, (90.0, 180.0)), (-90, -180, (-90.0, -180.0)),         # los bordes valen
    (90.5, 10, None), (-90.5, 10, None), (10, 180.5, None), (10, -180.5, None),
    (0, 0, None),                                                    # (0, 0) es "sin coordenadas"
    (0, 5, (0.0, 5.0)), (5, 0, (5.0, 0.0)),
    (float("nan"), 5, None), (5, float("inf"), None),
    ("a", "b", None), (None, 5, None), (5, [1], None),
])
def test_coord_validates_range_and_rounds(lat, lon, expected):
    assert dashboard._coord(lat, lon) == expected


# ---------------------------------------------------------------------------------------------------------------
# Datos de cada ficha
# ---------------------------------------------------------------------------------------------------------------

def test_record_has_the_data_the_cards_show():
    rec = _record()
    assert {k: rec[k] for k in ("id", "t", "u", "z", "a", "c", "p", "e", "tot", "m2", "ppm2", "r", "lat", "lon", "pub",
                                "f", "op", "bad", "ux", "dup")} == {
        "id": "1001", "t": "Depto luminoso", "u": "https://www.zonaprop.com.ar/propiedades/-1001.html", "z": "Belgrano",
        "a": "Av. Cabildo 2000", "c": "ARS", "p": 1_000_000, "e": 100_000, "tot": 1_100_000, "m2": 48, "ppm2": 20_833,
        "r": 2, "lat": -34.562, "lon": -58.456, "pub": "Inmobiliaria Demo", "f": "2026-11-25", "op": "rent",
        "bad": None, "ux": False, "dup": None}
    assert rec["subte"]["s"] == "Juramento" and "ec" not in rec


@pytest.mark.parametrize(("over", "key", "expected"), [
    ({"id": "a" * 50}, "id", "a" * 40),
    ({"id": 77}, "id", "77"),
    ({"title": None}, "t", "Aviso 1001"),
    ({"title": "x" * 300}, "t", "x" * 200),
    ({"location": {"address": "c" * 200}}, "a", "c" * 120),
    ({"contact": {"agencyName": "p" * 200}}, "pub", "p" * 120),
    ({"contact": None}, "pub", None),
    ({"contact": {}}, "pub", None),
    ({"rooms": 3}, "r", 3), ({"rooms": "3"}, "r", None), ({"rooms": None}, "r", None), ({"rooms": 2.5}, "r", None),
    ({"location": {"latitude": None}}, "lat", None), ({"location": {"latitude": None}}, "lon", None),
    ({"location": {"latitude": 0, "longitude": 0}}, "lon", None),
    ({"modifiedAt": "2026-11-25"}, "f", "2026-11-25"),
    ({"modifiedAt": "2026-1-5T10:00"}, "f", None),
    ({"modifiedAt": "hoy 2026-11-25"}, "f", None),
    ({"modifiedAt": None}, "f", None), ({"modifiedAt": 20261125}, "f", None),
    ({"operation": "sale"}, "op", "sale"), ({"operation": "temporary_rent"}, "op", "temporary_rent"),
    ({"operation": "alquiler"}, "op", None), ({"operation": None}, "op", None),
    ({"coveredAreaM2": None}, "ppm2", None), ({"coveredAreaM2": None}, "m2", None),
    ({"price": {"amount": 1_000_000}, "coveredAreaM2": 7}, "ppm2", 142_857),
])
def test_record_fields_are_cleaned_and_bounded(over, key, expected):
    assert _record(**over)[key] == expected


def test_record_without_a_usable_id_is_dropped():
    assert dashboard._record(_item(id=None), {}) is None
    assert dashboard._record(_item(id="  "), {}) is None


@pytest.mark.parametrize(("currency", "expenses_currency", "e", "ec"), [
    ("ARS", "ARS", 100_000, None),
    ("USD", "USD", 100_000, "USD"),          # venta/alquiler en dólares con expensas en dólares: viaja la moneda
    ("USD", "ARS", 100_000, None),           # expensas en pesos aunque el precio sea en dólares: valen tal cual
    ("ARS", "USD", None, None),              # expensas en una moneda distinta a la del precio y no en pesos: no se muestran
])
def test_record_expenses_follow_the_currency_rules(currency, expenses_currency, e, ec):
    rec = _record(price={"currency": currency}, expenses={"currency": expenses_currency})
    assert rec["e"] == e and rec.get("ec") == ec


def test_record_hides_a_suspicious_price_and_the_total_it_would_give():
    rec = _record(price={"amount": 1})
    assert (rec["bad"], rec["p"], rec["tot"], rec["ppm2"]) == (True, None, None, None)


@pytest.mark.parametrize("flag", ["sin_expensas", "expensas_dudosas"])
def test_record_does_not_show_a_total_the_ad_does_not_back(flag):
    rec = _record(flags=[flag])
    assert rec["ux"] is True and rec["tot"] is None and rec["p"] == 1_000_000
    assert _record(flags=["posible_duplicado"])["ux"] is False


def test_record_attributes_keep_only_known_values_and_160_characters_of_evidence():
    attrs = {"balcon": {"value": "si", "source": "texto", "evidence": "x" * 200},
             "mascotas": {"value": "no", "source": "texto", "evidence": None},
             "aire": {"value": "?", "source": None, "evidence": None}}
    rec = _record(attributes=attrs)
    assert rec["at"] == {"balcon": "si", "mascotas": "no"}
    assert rec["ev"] == {"balcon": "x" * 160}


@pytest.mark.parametrize(("dup", "expected"), [
    ("12345", "12345"), (99, "99"), ("1" * 20, "1" * 20), ("1" * 21, None), ("12a", None), ("<img src=x>", None),
    ("", None), (None, None),
])
def test_record_duplicate_id_is_numeric_and_short(dup, expected):
    assert _record(posibleDuplicadoDe=dup)["dup"] == expected


@pytest.mark.parametrize(("geo", "expected"), [
    ({"inside": True, "distance_m": 12.6, "barrio": "Belgrano"}, {"in": True, "d": 13, "b": "Belgrano"}),
    ({"inside": False, "distance_m": 0.0, "barrio": None}, {"in": False, "d": 0, "b": None}),
    ({"inside": "yes", "distance_m": "lejos", "barrio": "<b>Núñez</b>"}, {"in": None, "d": None, "b": "Núñez"}),
    ({"barrio": "b" * 100}, {"in": None, "d": None, "b": "b" * 60}),
    ({}, {"in": None, "d": None, "b": None}),
])
def test_record_geo_keeps_booleans_numbers_and_a_short_barrio(geo, expected):
    assert _record(geo=geo)["g"] == expected
    assert _record(geo="Belgrano")["g"] is None and _record()["g"] is None


# ---------------------------------------------------------------------------------------------------------------
# Área del mapa
# ---------------------------------------------------------------------------------------------------------------

TRI = [[-58.46, -34.56], [-58.45, -34.56], [-58.45, -34.55], [-58.46, -34.56]]           # [lon, lat]
TRI_OUT = [[-34.56, -58.46], [-34.56, -58.45], [-34.55, -58.45], [-34.56, -58.46]]       # [lat, lon]


def test_polygons_flip_lon_lat_and_read_every_geojson_shape():
    poly = {"type": "Polygon", "coordinates": [TRI]}
    multi = {"type": "MultiPolygon", "coordinates": [[TRI], [TRI, TRI]]}
    assert dashboard._polygons(poly) == [[TRI_OUT]]
    assert dashboard._polygons(multi) == [[TRI_OUT], [TRI_OUT, TRI_OUT]]
    feature = {"type": "Feature", "geometry": poly}
    assert dashboard._polygons(feature) == [[TRI_OUT]]
    collection = {"type": "FeatureCollection", "features": [feature, {"type": "Feature", "geometry": multi}]}
    assert dashboard._polygons(collection) == [[TRI_OUT], [TRI_OUT], [TRI_OUT, TRI_OUT]]
    assert dashboard._polygons({"type": "FeatureCollection"}) == []


@pytest.mark.parametrize("geojson", [
    None, "Polygon", [], {}, {"type": "polygon", "coordinates": [TRI]}, {"type": "POLYGON", "coordinates": [TRI]},
    {"type": "multipolygon", "coordinates": [[TRI]]}, {"type": "featurecollection", "features": []},
    {"type": "Point", "coordinates": [1, 2]},
    {"type": "Polygon", "coordinates": [[[-58.46, -34.56], [-58.45, -34.56]]]},                 # 2 puntos: no es un anillo
    {"type": "Polygon", "coordinates": [[[-58.46, -34.56], [-58.45, -34.56], [999, 1]]]},       # un punto inválido
    {"type": "Polygon", "coordinates": "x"},
])
def test_polygons_ignore_everything_that_is_not_a_valid_polygon(geojson):
    assert dashboard._polygons(geojson) == []


def test_polygon_ring_needs_at_least_three_valid_points():
    three = {"type": "Polygon", "coordinates": [[[-58.46, -34.56], [-58.45, -34.56], [-58.45, -34.55]]]}
    assert dashboard._polygons(three) == [[[[-34.56, -58.46], [-34.56, -58.45], [-34.55, -58.45]]]]


@pytest.mark.parametrize("kind", ["Feature", "FeatureCollection", "Polygon", "MultiPolygon"])
def test_clean_area_accepts_a_bare_geojson_as_the_area(kind):
    shapes = {"Polygon": {"type": "Polygon", "coordinates": [TRI]},
              "MultiPolygon": {"type": "MultiPolygon", "coordinates": [[TRI]]}}
    geometry = shapes.get(kind) or {"type": kind, **({"geometry": shapes["Polygon"]} if kind == "Feature"
                                                      else {"features": [{"type": "Feature", "geometry": shapes["Polygon"]}]})}
    area = dashboard._clean_area(geometry)
    assert area == {"label": None, "margin": 0, "polys": [[TRI_OUT]], "marginPolys": []}


@pytest.mark.parametrize(("margin", "expected"), [
    (300, 300), (299.6, 300), (0, 0), (None, 0), (-50, 0), (20_000, 20_000), (25_000, 20_000), (1e9, 20_000),
    ("mucho", 0), ("150", 150),
])
def test_clean_area_margin_is_clamped_between_0_and_20_km(margin, expected):
    area = dashboard._clean_area({"geometry": {"type": "Polygon", "coordinates": [TRI]}, "margin_m": margin})
    assert area["margin"] == expected
    assert dashboard._clean_area({"geometry": {"type": "Polygon", "coordinates": [TRI]}})["margin"] == 0


@pytest.mark.parametrize(("radius", "kept"), [(1, True), (1200, True), (50_000, True), (50_001, False), (0, False),
                                              (-5, False), (None, False), ("1200", False)])
def test_clean_area_circle_radius_is_between_0_and_50_km(radius, kept):
    area = dashboard._clean_area({"circle": {"lat": -34.56, "lon": -58.45, "radius_m": radius}, "label": "x"})
    assert (area or {}).get("circle") == ({"lat": -34.56, "lon": -58.45, "r": round(radius)} if kept else None)
    assert (area is not None) is kept


def test_clean_area_circle_needs_a_valid_center_and_the_label_is_bounded():
    assert dashboard._clean_area({"circle": {"lat": 999, "lon": -58.45, "radius_m": 100}}) is None
    assert dashboard._clean_area({"circle": {"lat": -34.56, "lon": -58.45}}) is None
    assert dashboard._clean_area({"circle": {"radius_m": 100}}) is None
    area = dashboard._clean_area({"circle": {"lat": -34.56, "lon": -58.45, "radius_m": 100}, "label": "<b>" + "L" * 200})
    assert area["label"] == "L" * 120 and area["circle"]["r"] == 100 and area["polys"] == []
    assert dashboard._clean_area("belgrano") is None and dashboard._clean_area(None) is None


def _big_ring(points):
    return {"type": "Polygon", "coordinates": [[[-58.0 - i * 1e-5, -34.0 - (i % 7) * 1e-5] for i in range(points)]]}


def test_clean_area_drops_polygons_above_20000_points_but_keeps_the_circle():
    ok = dashboard._clean_area({"geometry": _big_ring(20_000)})
    assert ok is not None and sum(len(r) for p in ok["polys"] for r in p) == 20_000
    assert dashboard._clean_area({"geometry": _big_ring(20_001)}) is None
    both = dashboard._clean_area({"geometry": _big_ring(20_001), "circle": {"lat": -34.5, "lon": -58.4, "radius_m": 500}})
    assert both is not None and "polys" not in both and both["circle"]["r"] == 500


# ---------------------------------------------------------------------------------------------------------------
# JSON embebido, clave de Google Maps, punto de referencia
# ---------------------------------------------------------------------------------------------------------------

def test_embed_json_is_compact_unicode_and_escapes_html_and_line_separators():
    assert embed_json({"k": "<>&  ñ", "n": [1, 2.5, None]}) == (
        '{"k":"\\u003c\\u003e\\u0026\\u2028\\u2029ñ","n":[1,2.5,null]}')
    with pytest.raises(ValueError, match="Out of range"):
        embed_json({"x": float("nan")})


@pytest.mark.parametrize(("arg", "env", "expected"), [
    (None, None, None), ("", None, None), ("   ", None, None), (None, "  ", None),
    (KEY, None, KEY), ("  " + KEY + "\n", None, KEY),
    (None, KEY, KEY), ("", KEY, None),                         # un argumento explícito vacío no cae al entorno
])
def test_gmaps_key_comes_from_the_argument_or_the_environment(monkeypatch, arg, env, expected):
    monkeypatch.delenv("ZP_GOOGLE_MAPS_KEY", raising=False)
    if env is not None:
        monkeypatch.setenv("ZP_GOOGLE_MAPS_KEY", env)
    assert dashboard._gmaps_key(arg) == expected


@pytest.mark.parametrize("bad", ["AIza_corta", "AIza" + "x" * 61, "aiza" + "x" * 30, "XX" + KEY, KEY + '"'])
def test_gmaps_key_with_the_wrong_format_says_what_is_expected(bad):
    with pytest.raises(ValueError, match=r"^Clave de Google Maps inválida \(formato esperado: AIza\.\.\.\)\.$"):
        dashboard._gmaps_key(bad)


@pytest.mark.parametrize(("near", "expected"), [
    ((-34.6, -58.4), {"lat": -34.6, "lon": -58.4}),
    (("-34.6", "-58.4"), {"lat": -34.6, "lon": -58.4}),
    ((40.4, -3.7), None),                                      # Madrid: fuera de Argentina
    ((float("nan"), -58.4), None), ((-34.6, float("inf")), None),
    (("a", "b"), None), (None, None), ((1,), None), ("x", None),
])
def test_near_point_is_kept_only_inside_argentina(near, expected):
    assert dashboard._near(near) == expected


# ---------------------------------------------------------------------------------------------------------------
# Payload, CSP y página
# ---------------------------------------------------------------------------------------------------------------

def test_payload_has_one_record_per_id_and_only_the_attributes_that_appear():
    with_balcon = _item(attributes={"balcon": {"value": "si", "source": "texto", "evidence": "balcón"}})
    twin = _item(title="Repetido")
    other = _item(id="1002")
    nameless = _item(id=None)
    payload = dashboard._payload([with_balcon, twin, nameless, other], "Mi búsqueda", None)
    assert [r["id"] for r in payload["items"]] == ["1001", "1002"] and payload["items"][0]["t"] == "Depto luminoso"
    assert payload["attributes"] == [["balcon", "Balcón"]]
    assert (payload["title"], payload["tiles"], payload["gmapsKey"], payload["hasGeo"]) == (
        "Mi búsqueda", dashboard.TILE_URL, None, False)
    assert dashboard._payload([_item(geo={"inside": True})], "x", None)["hasGeo"] is True
    assert dashboard._payload([], "x", None, near=(-34.6, -58.4), entry=(2, 1))["near"] == {"lat": -34.6, "lon": -58.4}
    assert dashboard._payload([], "x", None, entry=(2, 1))["entry"] == {"dep": 2.0, "fee": 1.0}


def _csp_hash():
    return "sha256-" + base64.b64encode(hashlib.sha256(dashboard.SCRIPT.encode("utf-8")).digest()).decode("ascii")


def test_csp_default_only_trusts_our_script_hash_and_the_fixed_hosts(monkeypatch):
    monkeypatch.setenv("ZP_GOOGLE_MAPS_KEY", KEY)           # la CSP sólo suma Google si se le pasa la clave
    assert content_security_policy() == "; ".join([
        "default-src 'none'",
        f"script-src '{_csp_hash()}' https://unpkg.com/leaflet@1.9.4/dist/leaflet.js",
        "style-src 'unsafe-inline' https://unpkg.com/leaflet@1.9.4/dist/leaflet.css",
        "connect-src https://overpass-api.de/",
        "img-src https://server.arcgisonline.com/ https://imgar.zonapropcdn.com data:",
        "base-uri 'none'", "form-action 'none'"])


def test_csp_with_a_google_maps_key_adds_only_the_google_hosts():
    assert content_security_policy(KEY) == "; ".join([
        "default-src 'none'",
        f"script-src '{_csp_hash()}' https://unpkg.com/leaflet@1.9.4/dist/leaflet.js https://maps.googleapis.com",
        "style-src 'unsafe-inline' https://unpkg.com/leaflet@1.9.4/dist/leaflet.css https://fonts.googleapis.com",
        "connect-src https://overpass-api.de/ https://maps.googleapis.com https://*.googleapis.com https://*.gstatic.com",
        "img-src https://server.arcgisonline.com/ https://imgar.zonapropcdn.com https://*.googleapis.com "
        "https://*.gstatic.com data:",
        "font-src https://fonts.gstatic.com",
        "base-uri 'none'", "form-action 'none'"])


def test_render_dashboard_title_is_cleaned_bounded_and_has_a_default():
    page = render_dashboard([], "x" * 200)
    assert _data(page)["title"] == "x" * 120
    assert "<title>Radar de " in page and ("x" * 120) in page and ("x" * 121) not in page
    assert _data(render_dashboard([], None))["title"] == "Avisos de Zonaprop"
    assert _data(render_dashboard([], "  \n "))["title"] == "Avisos de Zonaprop"
    assert _data(render_dashboard([], "<b>negrita</b>"))["title"] == "negrita"


def test_render_dashboard_stamps_the_date_and_embeds_the_items():
    page = render_dashboard([_item()], "t")
    assert re.search(r"Relevado el \d{2}/\d{2}/\d{4} \d{2}:\d{2}", page)
    assert [r["id"] for r in _data(page)["items"]] == ["1001"]


def test_build_dashboard_writes_utf8_whatever_the_system_default_encoding_is(tmp_path, monkeypatch):
    real_open = open       # Windows abre en cp1252 si no se le dice la codificación
    monkeypatch.setattr(dashboard, "open", lambda f, mode="r", encoding=None: real_open(f, mode, encoding=encoding or "cp1252"),
                        raising=False)
    out = tmp_path / "d.html"
    build_dashboard([_item(title="Ñandú → 日本")], str(out), "Búsqueda ñ")
    assert _data(out.read_bytes().decode("utf-8"))["items"][0]["t"] == "Ñandú → 日本"


def test_build_dashboard_writes_the_page_with_the_area_key_near_point_and_entry_assumptions(tmp_path):
    out = tmp_path / "d.html"
    area = {"circle": {"lat": -34.56, "lon": -58.45, "radius_m": 900}, "label": "zona"}
    assert build_dashboard([_item(title="Ñandú")], str(out), "Búsqueda ñ", area, google_maps_key=KEY,
                           near=(-34.6, -58.4), entry=(2, 1)) == str(out)
    data = _data(out.read_text(encoding="utf-8"))
    assert data["gmapsKey"] == KEY and data["near"] == {"lat": -34.6, "lon": -58.4}
    assert data["area"]["circle"]["r"] == 900 and data["entry"] == {"dep": 2.0, "fee": 1.0}
    assert data["title"] == "Búsqueda ñ" and data["items"][0]["t"] == "Ñandú"
