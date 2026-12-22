"""Dashboard HTML proptech (zonaprop/dashboard.py): JSON embebido, Subte offline, POIs, comparador, favoritos,
modo oscuro, Google Maps, CSP/SRI y render real en Chromium headless (con y sin red)."""
import base64
import copy
import csv
import hashlib
import io
import json
import pathlib
import re

import pytest

from zonaprop import dashboard
from zonaprop.dashboard import (
    LEAFLET_CSS_SRI,
    LEAFLET_JS_SRI,
    build_dashboard,
    content_security_policy,
    embed_json,
    render_dashboard,
)

from salidas_corpus import corpus_items

LEAFLET_DIR = pathlib.Path(__file__).parent / "fixtures" / "leaflet-1.9.4"
BARRIOS = pathlib.Path(dashboard.__file__).parent / "data" / "barrios_caba.geojson"
SUBTE = pathlib.Path(dashboard.__file__).parent / "data" / "subte_caba.json"
DATA_RE = re.compile(r'<script type="application/json" id="zp-data">(.*?)</script>', re.S)
VALID_GMAPS_KEY = "AIzaSyA1234567890abcdefghijklmnopqrstuv"  # pragma: allowlist secret


@pytest.fixture(scope="module")
def items():
    return corpus_items()


def _data(page: str) -> dict:
    return json.loads(DATA_RE.search(page).group(1))


def _inline_script(page: str) -> str:
    return re.search(r"<script>(.*?)</script>", page, re.S).group(1)


def test_build_writes_single_file_and_returns_path(tmp_path, items):
    out = tmp_path / "d.html"
    assert build_dashboard(items, str(out), "Belgrano 2 amb") == str(out)
    page = out.read_text(encoding="utf-8")
    assert page.startswith("<!DOCTYPE html>") and '<html lang="es">' in page
    assert "<title>Radar de alquileres · datos de Zonaprop · Belgrano 2 amb</title>" in page
    assert 'name="viewport"' in page


def test_embedded_json_is_valid_and_complete(items):
    data = _data(render_dashboard(items, "x"))
    assert len(data["items"]) == 264
    rec = next(r for r in data["items"] if r["id"] == items[0]["id"])
    assert rec["t"] == items[0]["title"] and rec["u"] == items[0]["url"]
    assert rec["c"] == "USD" and rec["p"] == 990 and rec["tot"] is None
    assert rec["at"]["balcon"] == "si" and "balcon" in rec["ev"]
    assert {k for k, _ in data["attributes"]} <= set(dashboard.ATTRIBUTE_LABELS)
    assert data["hasGeo"] is True and data["area"] is None and data["gmapsKey"] is None
    assert len(data["subte"]) == 6


def test_subte_caba_network_and_nearest_station_in_belgrano(items):
    raw = json.loads(SUBTE.read_text(encoding="utf-8"))
    lines = {ln["line"]: ln for ln in raw["lines"]}
    assert set(lines) == {"A", "B", "C", "D", "E", "H"}
    total_stations = sum(len(ln["stations"]) for ln in lines.values())
    assert total_stations == 90
    for ln in lines.values():
        assert re.fullmatch(r"#[0-9A-Fa-f]{6}", ln["color"])
        for st in ln["stations"]:
            assert -34.70 < st["lat"] < -34.53 and -58.53 < st["lon"] < -58.35

    data = _data(render_dashboard(items[:25], "Belgrano Subte"))
    with_subte = [r for r in data["items"] if r["lat"] is not None]
    assert with_subte and all(r["subte"] is not None for r in with_subte)
    belgrano_d = [r["subte"] for r in with_subte if r["subte"]["l"] == "D"]
    assert len(belgrano_d) >= 15
    stations_seen = {s["s"] for s in belgrano_d}
    assert stations_seen & {"Juramento", "Congreso de Tucumán", "José Hernández", "Olleros"}
    assert any(100 <= s["d"] <= 600 for s in belgrano_d)


def test_embed_json_cannot_close_the_script_tag():
    nasty = {"t": "</script><script>alert(1)</script>", "c": "<!-- comentario", "x": "a & b > c \u2028"}
    text = embed_json(nasty)
    assert "<" not in text and ">" not in text and "&" not in text and "\u2028" not in text
    assert json.loads(text) == nasty


def test_script_injection_in_title_is_inert(items):
    item = copy.deepcopy(items[0])
    item["title"] = "</script><script>alert(1)</script> lindo <!-- depto"
    item["location"]["address"] = "Av. </SCRIPT ><img src=x onerror=alert(1)>"
    page = render_dashboard([item], "</title><script>alert(2)</script>")
    assert "alert(1)" not in page.split('id="zp-data">')[0]
    assert "<script>alert" not in page and "</script><script>alert" not in page
    assert "<title>Radar de alquileres · datos de Zonaprop · alert(2)</title>" in page
    assert "<title>Radar de alquileres · datos de Zonaprop · Tom &amp; Jerry &lt;3</title>" in render_dashboard(
        [], "Tom & Jerry <3")
    assert page.count("</script>") == 3
    rec = _data(page)["items"][0]
    assert "<!--" in rec["t"] and "alert" not in rec["a"]


def test_no_innerhtml_or_eval_with_data_and_no_emoji_ui():
    script = dashboard.SCRIPT
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function",
                   "setAttribute('on", "javascript:"):
        assert banned not in script, banned
    assert re.findall(r"bindPopup\((\w+)", script) == ["function"]
    assert "bindTooltip" not in script and "setContent" not in script
    assert "textContent" in script and "createElement" in script
    for emoji in ("🚇", "🚌", "🍺", "🏫", "🅿️", "🌳", "📍"):
        assert emoji not in dashboard.TEMPLATE and emoji not in script


def test_links_only_to_zonaprop_and_images_only_from_its_cdn(items):
    bad = copy.deepcopy(items[:4])
    bad[0]["url"] = "javascript:alert(1)"
    bad[1]["url"] = "https://evil.example/aviso.html"
    bad[2]["url"], bad[2]["id"] = "https://www.zonaprop.com.ar.evil.example/x", "no-numerico"
    bad[3]["images"] = ["https://evil.example/foto.jpg", "https://imgar.zonapropcdn.com/avisos/1/a.jpg"]
    bad[0]["images"] = ["javascript:alert(1)"]
    page = render_dashboard(bad, "x")
    assert "evil.example" not in page and "javascript:" not in page
    recs = {r["id"]: r for r in _data(page)["items"]}
    assert recs[bad[0]["id"]]["u"] == f"https://www.zonaprop.com.ar/propiedades/-{bad[0]['id']}.html"
    assert recs["no-numerico"]["u"] is None
    assert recs[bad[3]["id"]]["img"] == "https://imgar.zonapropcdn.com/avisos/1/a.jpg"
    assert recs[bad[0]["id"]]["img"] is None


def test_only_expected_external_hosts_and_no_referer_blocked_tiles(items):
    raw = render_dashboard(items, "x")
    # Ni tile.openstreetmap.org (403 sin Referer) ni basemaps.cartocdn.com (pide API key sin Referer en file://).
    assert "tile.openstreetmap.org" not in raw and "basemaps.cartocdn.com" not in raw
    page = DATA_RE.sub("", raw)
    allowed = (
        "https://unpkg.com/leaflet@1.9.4/dist/",
        "https://server.arcgisonline.com/",
        "https://servicios.usig.buenosaires.gob.ar/",
        "https://a.tile.openstreetmap.fr/",
        "https://overpass-api.de/",
        "https://www.zonaprop.com.ar/",
        "https://www.google.com/maps/",
        "https://maps.googleapis.com/maps/api/js",
        "https://imgar.zonapropcdn.com",
        "http://www.w3.org/2000/svg",
        "https://unpkg.com",
    )
    for url in re.findall(r"https?://[^\s\"'<>)\\]+", page):
        assert url.startswith(allowed), url


def test_leaflet_pinned_with_sri_and_crossorigin():
    page = render_dashboard([], "x")
    base = "https://unpkg.com/leaflet@1.9.4/dist/leaflet"
    assert f'href="{base}.css" integrity="{LEAFLET_CSS_SRI}" crossorigin="anonymous"' in page
    assert f'src="{base}.js" integrity="{LEAFLET_JS_SRI}" crossorigin="anonymous"' in page


@pytest.mark.skipif(not LEAFLET_DIR.exists(), reason="sin copia local de Leaflet 1.9.4")
def test_sri_hashes_match_leaflet_194_files():
    for name, sri in (("leaflet.css", LEAFLET_CSS_SRI), ("leaflet.js", LEAFLET_JS_SRI)):
        digest = base64.b64encode(hashlib.sha256((LEAFLET_DIR / name).read_bytes()).digest()).decode()
        assert sri == f"sha256-{digest}", name


def test_csp_allows_only_our_script_hash_by_default_and_validates_google_maps_key(items, monkeypatch):
    monkeypatch.delenv("ZP_GOOGLE_MAPS_KEY", raising=False)
    page = render_dashboard(items[:3], "x")
    csp = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', page).group(1)
    digest = base64.b64encode(hashlib.sha256(_inline_script(page).encode()).digest()).decode()
    assert f"script-src 'sha256-{digest}' https://unpkg.com/leaflet@1.9.4/dist/leaflet.js;" in csp
    assert "maps.googleapis.com" not in csp
    assert "default-src 'none'" in csp and "unsafe-eval" not in csp
    assert "'unsafe-inline'" not in csp.split("script-src")[1].split(";")[0]

    page_g = render_dashboard(items[:2], "con gmaps", google_maps_key=VALID_GMAPS_KEY)
    csp_g = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', page_g).group(1)
    assert "https://maps.googleapis.com" in csp_g.split("script-src")[1].split(";")[0]
    assert _data(page_g)["gmapsKey"] == VALID_GMAPS_KEY

    monkeypatch.setenv("ZP_GOOGLE_MAPS_KEY", VALID_GMAPS_KEY)
    page_env = render_dashboard(items[:1], "env gmaps")
    assert "https://maps.googleapis.com" in page_env and _data(page_env)["gmapsKey"] == VALID_GMAPS_KEY

    for bad_key in ('bad" onload=alert(1)', "AIza_corta", "https://evil.example/js", "AIza" + "x" * 90):
        with pytest.raises(ValueError, match="Google Maps"):
            render_dashboard([], "x", google_maps_key=bad_key)
        with pytest.raises(ValueError, match="Google Maps"):
            content_security_policy(bad_key)
    monkeypatch.setenv("ZP_GOOGLE_MAPS_KEY", 'bad" onload=alert(1)')
    with pytest.raises(ValueError, match="Google Maps"):
        render_dashboard([], "x")


def test_area_circle_polygon_and_garbage():
    belgrano = next(f for f in json.loads(BARRIOS.read_text(encoding="utf-8"))["features"]
                    if f["properties"]["nombre"].lower() == "belgrano")
    area = _data(render_dashboard([], "x", {"label": "belgrano+300m", "geometry": belgrano, "margin_m": 300,
                                            "margin_geometry": belgrano}))["area"]
    assert area["label"] == "belgrano+300m" and area["margin"] == 300
    ring = area["polys"][0][0]
    assert len(ring) > 10 and all(-35 < lat < -34 and -59 < lon < -58 for lat, lon in ring)
    assert area["marginPolys"]

    spec = {"circle": {"lat": -34.56, "lon": -58.45, "radius_m": 1200}, "margin_m": 200}
    circle = _data(render_dashboard([], "x", spec))["area"]
    assert circle["circle"] == {"lat": -34.56, "lon": -58.45, "r": 1200} and circle["margin"] == 200

    assert _data(render_dashboard([], "x", belgrano["geometry"]))["area"]["polys"]
    garbage = {"label": "<b>x</b>", "geometry": {"type": "Polygon", "coordinates": [[["a", "b"], [999, 1], None]]},
               "circle": {"lat": "nan", "lon": 1, "radius_m": "1e9"}, "margin_m": "mucho"}
    assert _data(render_dashboard([], "x", garbage))["area"] is None
    assert _data(render_dashboard([], "x", "belgrano"))["area"] is None


def test_items_without_attributes_or_geo(items):
    bare = corpus_items(with_extras=False)[:5]
    bare[0]["price"] = {"amount": None, "currency": None, "raw": None, "onRequest": True}
    bare[1]["location"]["latitude"] = float("nan")
    data = _data(render_dashboard(bare, "x"))
    assert data["attributes"] == [] and data["hasGeo"] is False
    assert data["items"][0]["p"] is None and data["items"][1]["lat"] is None and data["items"][1]["subte"] is None
    assert all(r["at"] == {} and r["g"] is None for r in data["items"])


def test_suspicious_price_is_flagged_and_left_out_of_rankings(items):
    item = copy.deepcopy(items[2])
    item["price"]["amount"] = 1
    rec = _data(render_dashboard([item], "x"))["items"][0]
    assert rec["bad"] is True and rec["p"] is None and rec["ppm2"] is None


# -- navegador ---------------------------------------------------------------------------------------------------------
NETWORK_NOISE = ("Failed to load resource", "net::ERR", "integrity", "leaflet", "unpkg", "tile.openstreetmap",
                 "basemaps.cartocdn", "arcgisonline", "overpass-api")


@pytest.fixture(scope="module")
def browser():
    sync_api = pytest.importorskip("playwright.sync_api", reason="Playwright no está instalado")
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as exc:
            pytest.skip(f"Chromium de Playwright no disponible: {exc}")
        yield b
        b.close()


def _expect():
    return pytest.importorskip("playwright.sync_api").expect


def _open(browser, path, serve_leaflet=False, overpass_elements=None, viewport=None, init_script=None):
    page = browser.new_page(viewport=viewport or {"width": 1360, "height": 900})
    if init_script:
        page.add_init_script(init_script)
    errors, dialogs = [], []
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))

    def route(r):
        url = r.request.url
        if url.startswith("file://"):
            return r.continue_()
        if serve_leaflet and url.startswith("https://unpkg.com/leaflet@1.9.4/dist/"):
            name = url.rsplit("/", 1)[1]
            kind = "text/css" if name.endswith(".css") else "application/javascript"
            return r.fulfill(body=(LEAFLET_DIR / name).read_bytes(),
                             headers={"content-type": kind, "access-control-allow-origin": "*"})
        if overpass_elements is not None and url.startswith("https://overpass-api.de/api/interpreter"):
            return r.fulfill(body=json.dumps({"elements": overpass_elements}).encode("utf-8"),
                             headers={"content-type": "application/json", "access-control-allow-origin": "*"})
        return r.abort()

    page.route("**/*", route)
    page.goto(path.as_uri())
    _expect()(page.locator("#zp-visible")).not_to_have_text("0")
    return page, errors, dialogs


def _real_errors(errors):
    return [e for e in errors if not any(n.lower() in e.lower() for n in NETWORK_NOISE)]


def test_browser_offline_cards_comparator_darkmode_and_filters(tmp_path, browser, items):
    nasty = copy.deepcopy(items[0])
    nasty["id"] = "99999999"
    nasty["title"] = "</script><script>alert(1)</script> depto <!-- trampa"
    out = tmp_path / "d.html"
    build_dashboard([*items, nasty], str(out), "Prueba offline")
    page, errors, dialogs = _open(browser, out)
    assert "No se pudo cargar el mapa" in page.inner_text("#map")
    before = int(page.inner_text("#zp-visible"))
    assert before == int(page.inner_text("#zp-total")) == 190
    page.fill("#f-price", "800000")
    _expect()(page.locator("#zp-visible")).not_to_have_text(str(before))
    after = int(page.inner_text("#zp-visible"))
    assert 0 < after < before
    page.locator("#zp-filters > summary").click()
    page.select_option("#f-attr-balcon", "si")
    _expect()(page.locator("#zp-visible")).not_to_have_text(str(after))
    assert page.locator("#active-chips .f-chip").count() >= 2
    assert page.locator("#ranking li.prop-card").count() == min(15, int(page.inner_text("#zp-visible")))
    assert page.locator("#chart-zone svg rect").count() >= 1 and page.locator("#chart-scatter svg circle").count() >= 2

    # Reset + filtro de Subte + Comparador + Favoritos + Modo oscuro
    page.click("#f-reset")
    _expect()(page.locator("#zp-visible")).to_have_text(str(before))
    page.fill("#f-subte", "350")
    _expect()(page.locator("#zp-visible")).not_to_have_text(str(before))
    near_subte = int(page.inner_text("#zp-visible"))
    assert 0 < near_subte < before
    assert "Subte D " in page.inner_text("#ranking")

    # Comparador lado a lado y tema oscuro
    page.locator("#ranking li.prop-card button:has-text('Comparar')").first.click()
    _expect()(page.locator("#compare-sec")).to_be_visible()
    assert page.locator(".cmp-table tr").count() >= 5
    page.click("#btn-theme")
    _expect()(page.locator("html")).to_have_attribute("data-theme", "dark")

    page.select_option("#f-cur", "USD")
    _expect()(page.locator("#zp-total")).to_have_text("75")
    assert page.is_hidden("#row-total")
    # En dólares no hay total con expensas: la ficha muestra m² y su rótulo tiene que decirlo.
    _expect()(page.locator("#kpi-med-tot-label")).to_have_text("Tamaño típico")
    assert page.inner_text("#kpi-med-tot").endswith("m²")
    assert not dialogs and page.evaluate("typeof window.alert") == "function"
    assert _real_errors(errors) == []
    # los anclajes internos (skip link al mapa) no salen del documento
    hrefs = page.eval_on_selector_all("a[href]:not([href^='#'])", "els => els.map(e => e.href)")
    allowed_hrefs = ("https://www.zonaprop.com.ar/", "https://www.google.com/maps/")
    assert hrefs and all(h.startswith(allowed_hrefs) for h in hrefs)
    gmaps_hrefs = [h for h in hrefs if h.startswith("https://www.google.com/maps/")]
    assert any("map_action=pano&viewpoint=-34." in h for h in gmaps_hrefs)
    assert any("search/?api=1&query=-34." in h for h in gmaps_hrefs)
    page.close()


@pytest.mark.skipif(not LEAFLET_DIR.exists(), reason="sin copia local de Leaflet 1.9.4")
def test_browser_with_leaflet_draws_markers_area_subte_pois_and_safe_popup(tmp_path, browser, items):
    item = copy.deepcopy(items[2])
    item["title"] = "Depto <3 lindo & 'luminoso'"
    data = [item, *items[3:40]]
    out = tmp_path / "d.html"
    build_dashboard(data, str(out), "Con mapa", {"circle": {"lat": -34.562, "lon": -58.456, "radius_m": 1500},
                                                 "margin_m": 300})
    fake_bus = [{"type": "node", "id": 10, "lat": -34.5623, "lon": -58.4565,
                 "tags": {"highway": "bus_stop", "name": "Cabildo y Juramento", "route_ref": "59;60;152"}}]
    page, errors, dialogs = _open(browser, out, serve_leaflet=True, overpass_elements=fake_bus)
    expected = sum(1 for i in data if i["price"]["currency"] == "ARS" and i["location"]["latitude"] is not None)
    pins = page.locator(".rank-pin").count()  # el top 15 va numerado; el resto, puntos atenuados
    assert 0 < pins <= 15
    assert page.locator("path.leaflet-interactive").count() == expected - pins
    assert page.locator(".leaflet-overlay-pane path").count() == expected - pins + 2
    page.fill("#f-q", "<3 lindo")
    _expect()(page.locator("#zp-visible")).to_have_text("1")
    page.locator(".rank-pin").click()
    popup = page.locator(".leaflet-popup-content")
    popup.wait_for()
    assert "Depto <3 lindo & 'luminoso'" in popup.inner_text()
    assert "Subte D " in popup.inner_text()
    popup_hrefs = popup.locator("a").evaluate_all("els => els.map(e => e.getAttribute('href'))")
    assert popup_hrefs[0] == item["url"]
    assert any(h.startswith("https://www.google.com/maps/search/?api=1&query=-34.") for h in popup_hrefs)
    assert any(h.startswith("https://www.google.com/maps/@?api=1&map_action=pano&viewpoint=-34.") for h in popup_hrefs)
    page.fill("#f-q", "")
    _expect()(page.locator("#zp-visible")).not_to_have_text("1")
    assert page.locator(".rank-pin").count() == pins

    page.click("#layer-subte")
    _expect()(page.locator("#layer-subte")).to_have_attribute("aria-pressed", "true")
    assert page.locator("path.leaflet-interactive").count() == expected - pins + 90
    assert page.locator(".leaflet-overlay-pane path").count() == expected - pins + 2 + 96
    page.click("#layer-subte")
    assert page.locator("path.leaflet-interactive").count() == expected - pins

    page.click('[data-poi="bus"]')
    _expect()(page.locator("#poi-status")).to_contain_text("Colectivos: 1 puntos cargados.")
    assert page.locator("path.leaflet-interactive").count() == expected - pins + 1
    before = page.inner_text("#zp-visible")  # incluye avisos sin coordenadas: no es `expected`
    page.fill("#f-poi-dist", "350")
    _expect()(page.locator("#zp-visible")).not_to_have_text(before)  # espera el redibujado (debounce)
    near_bus = int(page.inner_text("#zp-visible"))
    assert 0 < near_bus < expected

    assert not dialogs and _real_errors(errors) == []
    page.close()


# -- v0.5: números, marca, mapa, móvil, estados ------------------------------------------------------------------------
def _clone(base, n, price=1_000_000, m2=10, zone="Zona A", expenses=None, currency="ARS", **extra):
    """Aviso sintético a partir de uno del corpus: mismo texto y ubicación, número y zona a gusto."""
    it = copy.deepcopy(base)
    it["id"] = str(900_000 + n)
    it["url"] = f"https://www.zonaprop.com.ar/propiedades/-{it['id']}.html"
    it["title"] = f"Depto de prueba {n}"
    it["price"] = {"amount": price, "currency": currency, "raw": f"{currency} {price}", "onRequest": False}
    it["expenses"] = {"amount": expenses, "currency": "ARS"} if expenses else None
    it["coveredAreaM2"], it["totalAreaM2"] = m2, None
    it["location"]["neighborhood"], it["location"]["subNeighborhood"] = zone, None
    it.update(extra)
    return it


def _zone_set(base, big=17, small=3):
    """Zona A con `big` avisos (uno 20 % más barato) y zona B con `small` (< MIN_ZONE_N)."""
    rows = [_clone(base, i) for i in range(big - 1)] + [_clone(base, big - 1, price=800_000)]
    return rows + [_clone(base, 100 + i, price=300_000, zone="Zona B") for i in range(small)]


def _build(tmp_path, items, name="d.html", title="x"):
    out = tmp_path / name
    build_dashboard(items, str(out), title)
    return out


def _ids(page):
    return page.eval_on_selector_all("#ranking li", "els => els.map(e => e.getAttribute('data-id'))")


def test_payload_carries_python_zone_medians(items):
    from zonaprop import tracker
    data = _data(render_dashboard(items, "x"))
    assert data["zoneMed"] == tracker.zone_medians(items) and data["zoneMed"]
    assert data["minZoneN"] == tracker.MIN_ZONE_N == 5
    assert (data["dealMax"], data["priceyMin"]) == (tracker.DEAL_MAX, tracker.PRICEY_MIN)
    meds = tracker.zone_medians(items)
    by_id = {r["id"]: r for r in data["items"]}
    for it in items:
        assert by_id[it["id"]]["vz"] == tracker.vs_zona(it, meds)  # exacto: mismas oportunidades que el Excel
    assert any(r["vz"] is None for r in data["items"]) and any(r["vz"] is not None for r in data["items"])


def test_payload_flags_duplicates_and_unconfirmed_total(items):
    flagged = _clone(items[0], 1, expenses=50_000, flags=["sin_expensas", "posible_duplicado", "inventado"],
                     posibleDuplicadoDe="12345")
    hostile = _clone(items[0], 2, posibleDuplicadoDe="<img src=x>")
    by_id = {r["id"]: r for r in _data(render_dashboard([flagged, hostile], "x"))["items"]}
    rec = by_id[flagged["id"]]
    assert rec["fl"] == ["No declara expensas", "Posible duplicado"]  # el flag desconocido no se muestra
    assert rec["dup"] == "12345" and rec["ux"] is True and rec["tot"] is None
    assert by_id[hostile["id"]]["dup"] is None and by_id[hostile["id"]]["fl"] == []


def test_no_brand_impersonation(items):
    page = render_dashboard(items[:5], "Mi búsqueda")
    for banned in ("desde 1999", "Desde 1999", "Clasificados", "Inspirado en"):
        assert banned not in page, banned
    assert re.search(r"<title>Radar de alquileres · datos de Zonaprop", page)
    assert "<h1>Radar de alquileres · datos de Zonaprop</h1>" in page
    ventas = [_clone(items[0], i, price=90_000, currency="USD", operation="sale") for i in range(3)]
    assert "<title>Radar de ventas · datos de Zonaprop" in render_dashboard(ventas, "x")


def test_basemaps_reduced_no_html_icons_and_accessible_header(items):
    page = render_dashboard(items[:5], "x")
    base = re.search(r'<select id="m-base".*?</select>', page, re.S).group(0)
    assert base.count("<option") == 3 and {"topo", "dark", "sat"} == set(re.findall(r'value="(\w+)"', base))
    assert "html:" not in DATA_RE.sub("", page)  # el número del top 15 no pasa por Leaflet divIcon html
    assert re.search(r'id="zp-count"[^>]*role="status"', page)
    assert "span class=\"btn\"" not in page and not re.search(r'<span[^>]*class="btn', page)
    assert re.search(r'id="btn-theme"[^>]*aria-pressed="false"', page)
    assert "usig.buenosaires" not in page and "openstreetmap.fr" not in page  # mapas base quitados


def test_rank_uses_total_with_expenses(tmp_path, browser, items):
    cheap = _clone(items[0], 1, expenses=120_000)
    dear = _clone(items[0], 2, expenses=235_000)
    page, errors, _ = _open(browser, _build(tmp_path, [dear, cheap]))
    assert _ids(page) == [cheap["id"], dear["id"]]  # mismo precio y m²: gana el de menos expensas
    texts = page.eval_on_selector_all("#ranking .score-pill", "e => e.map(x => x.textContent)")
    pts = [int(re.search(r"\d+", t).group()) for t in texts]
    assert pts[0] > pts[1] and _real_errors(errors) == []
    page.close()


def test_undeclared_expenses_are_penalised(tmp_path, browser, items):
    declared = _clone(items[0], 1, expenses=5_000)
    silent = _clone(items[0], 2)  # no declara: se asume 15 % para el puntaje
    page, _, _ = _open(browser, _build(tmp_path, [silent, declared]))
    assert _ids(page) == [declared["id"], silent["id"]]
    page.close()


def _marker_colors(page):
    return page.evaluate("""() => {
      const hex = c => '#' + c.match(/\\d+/g).slice(0, 3).map(n => (+n).toString(16).padStart(2, '0')).join('');
      const pins = [...document.querySelectorAll('.rank-pin')].map(e => hex(getComputedStyle(e).backgroundColor));
      const dots = [...document.querySelectorAll('path.leaflet-interactive')]
        .map(e => (e.getAttribute('fill') || '').toLowerCase());
      return [...new Set([...pins, ...dots])];
    }""")


@pytest.mark.skipif(not LEAFLET_DIR.exists(), reason="sin copia local de Leaflet 1.9.4")
def test_map_color_follows_vs_zona(tmp_path, browser, items):
    page, errors, _ = _open(browser, _build(tmp_path, _zone_set(items[0])), serve_leaflet=True)
    colors = set(_marker_colors(page))
    assert "#1757ac" in colors  # −20 % contra la mediana de su zona
    assert "#a8a29e" in colors  # zona con 3 avisos (< 5): gris, sin comparar
    assert colors <= {"#1757ac", "#6aabf1", "#a8a29e", "#f4a77a", "#c2410c"}
    assert "#dc2626" not in dashboard.SCRIPT.lower() and "#22c55e" not in dashboard.SCRIPT.lower()
    assert _real_errors(errors) == []
    page.close()


@pytest.mark.skipif(not LEAFLET_DIR.exists(), reason="sin copia local de Leaflet 1.9.4")
def test_top15_numbered_markers_rest_dimmed(tmp_path, browser, items):
    located = [i for i in items if i["location"]["latitude"] is not None]  # sin coordenadas no hay marcador
    page, errors, _ = _open(browser, _build(tmp_path, located), serve_leaflet=True)
    with_coords = page.evaluate("() => document.querySelectorAll('.rank-pin, path.dim').length")
    assert page.locator(".rank-pin").count() == 15
    numbers = page.eval_on_selector_all(".rank-pin", "e => e.map(x => Number(x.textContent))")
    assert sorted(numbers) == list(range(1, 16))
    assert page.locator("path.dim").count() == with_coords - 15 > 0
    assert page.locator("img.rank-pin, .rank-pin img").count() == 0 and _real_errors(errors) == []
    page.close()


def test_ppm2_chart_is_dot_range_without_zero_baseline(tmp_path, browser, items):
    from zonaprop import tracker
    zones = [k for k in tracker.zone_medians(items) if k.startswith("ARS:")]
    assert zones
    page, errors, _ = _open(browser, _build(tmp_path, items))
    svg = page.locator("#chart-ppm2 svg")
    assert svg.locator("circle").count() == svg.locator("line.range").count() == min(len(zones), 12)
    assert float(svg.get_attribute("data-axis-min")) > 0
    assert _real_errors(errors) == []
    page.close()


def test_zone_titles_ignore_small_zones(tmp_path, browser, items):
    page, _, _ = _open(browser, _build(tmp_path, _zone_set(items[0], big=8)))
    assert "Zona B" not in page.inner_text("#title-zone") and "Zona B" not in page.inner_text("#title-ppm2")
    assert "Zona B" in page.inner_text("#chart-zone")  # igual aparece en el panorama, como "pocos avisos"
    assert "pocos avisos" in page.inner_text("#chart-zone")
    page.close()


def test_scatter_has_10m2_ticks_and_surface_border(tmp_path, browser, items):
    page, _, _ = _open(browser, _build(tmp_path, items))
    assert page.locator("#chart-scatter svg line.tick").count() >= 3
    assert page.locator("#chart-scatter svg circle.dot").count() >= 2
    page.close()


MOBILE = {"width": 390, "height": 844}


def test_mobile_first_card_above_fold_no_sticky_no_hscroll(tmp_path, browser, items):
    page, errors, _ = _open(browser, _build(tmp_path, items), viewport=MOBILE)
    assert page.locator("#ranking li").first.bounding_box()["y"] < MOBILE["height"]
    assert page.evaluate("getComputedStyle(document.querySelector('.topbar')).position") != "sticky"
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    assert _real_errors(errors) == []
    page.close()


@pytest.mark.skipif(not LEAFLET_DIR.exists(), reason="sin copia local de Leaflet 1.9.4")
def test_mobile_controls_are_44px_except_map_attribution(tmp_path, browser, items):
    page, _, _ = _open(browser, _build(tmp_path, items), viewport=MOBILE, serve_leaflet=True)
    small = page.evaluate("""() => [...document.querySelectorAll('button, a[href], input, select, [role=button]')]
      .filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && r.height < 44
        && !e.closest('.leaflet-control-attribution'); })
      .map(e => e.tagName + '.' + e.className + '#' + e.id).slice(0, 8)""")
    assert small == []
    page.close()


def test_mobile_tablet_keeps_working_after_resize(tmp_path, browser, items):
    page, _, _ = _open(browser, _build(tmp_path, items), viewport=MOBILE)
    page.set_viewport_size({"width": 1360, "height": 900})
    _expect()(page.locator("#f-price")).to_be_visible()  # los filtros básicos vuelven al agrandar
    page.close()


def test_focus_restored_after_save(tmp_path, browser, items):
    page, _, _ = _open(browser, _build(tmp_path, items))
    first = page.locator("#ranking li").first
    first.locator(".prop-title a").focus()
    for _ in range(6):
        page.keyboard.press("Tab")
        if page.evaluate("document.activeElement.getAttribute('data-act')") == "save":
            break
    assert page.evaluate("document.activeElement.getAttribute('data-act')") == "save"
    card_id = page.evaluate("document.activeElement.closest('li').getAttribute('data-id')")
    page.keyboard.press("Enter")
    _expect()(page.locator(f'li[data-id="{card_id}"] [data-act=save]')).to_have_text("Guardado")
    assert page.evaluate("document.activeElement.getAttribute('data-act')") == "save"
    assert page.evaluate("document.activeElement.closest('li').getAttribute('data-id')") == card_id
    page.close()


def test_count_is_live_region_accent_aa_and_no_fake_buttons(tmp_path, browser, items):
    page, _, _ = _open(browser, _build(tmp_path, items))
    assert page.get_attribute("#zp-count", "role") == "status"
    assert page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--accent').trim()") == "#C2410C"
    assert page.locator("span.btn").count() == 0
    assert page.get_attribute("#btn-theme", "aria-pressed") == "false"
    page.click("#btn-theme")
    assert page.get_attribute("#btn-theme", "aria-pressed") == "true"
    assert page.locator("a.skip-link[href='#map']").count() == 1
    page.close()


@pytest.mark.skipif(not LEAFLET_DIR.exists(), reason="sin copia local de Leaflet 1.9.4")
def test_pin_moves_on_map_click(tmp_path, browser, items):
    page, errors, _ = _open(browser, _build(tmp_path, items), serve_leaflet=True)
    page.click("#btn-pin")
    pin = page.locator(".my-pin")
    pin.wait_for()
    before = pin.bounding_box()
    box = page.locator("#map").bounding_box()
    page.locator("#map").click(position={"x": box["width"] - 20, "y": box["height"] - 60})  # rincón sin avisos
    page.wait_for_function("(b) => { const r = document.querySelector('.my-pin').getBoundingClientRect();"
                           " return Math.abs(r.x - b.x) > 20; }", arg=before)
    assert _real_errors(errors) == []
    page.close()


def _save(page, card_id):
    page.locator(f'li[data-id="{card_id}"] [data-act=save]').click()
    sel = page.locator(f'li[data-id="{card_id}"] .st-sel')
    sel.wait_for()
    return sel


def test_visit_state_persists_and_filters(tmp_path, browser, items):
    out = _build(tmp_path, items)
    page, errors, _ = _open(browser, out)
    a, b = _ids(page)[:2]
    _save(page, a).select_option("visitado")
    page.locator(f'li[data-id="{a}"] .st-note').fill("Llamar a Marta, tiene balcón")
    _save(page, b).select_option("descartado")
    page.reload()
    _expect()(page.locator("#zp-visible")).not_to_have_text("0")
    assert page.input_value(f'li[data-id="{a}"] .st-sel') == "visitado"
    assert page.input_value(f'li[data-id="{a}"] .st-note') == "Llamar a Marta, tiene balcón"
    page.select_option("#f-state", "descartado")
    _expect()(page.locator("#zp-visible")).to_have_text("1")
    assert _ids(page) == [b]
    page.select_option("#f-state", "visitado")
    # esperar a ESE aviso: con "1 aviso" a secas la lista anterior (el descartado) ya cumplía y en CI se leía vieja
    _expect()(page.locator(f'#ranking li[data-id="{a}"]')).to_have_count(1)
    assert _ids(page) == [a] and _real_errors(errors) == []
    page.close()


def test_migrates_old_favorites_once(tmp_path, browser, items):
    out = _build(tmp_path, items)
    page, _, _ = _open(browser, out)
    fav = _ids(page)[3]
    page.evaluate("id => { localStorage.removeItem('zp_state_v1'); "
                  "localStorage.setItem('zp_favs_v1', JSON.stringify([id])); }", fav)
    page.reload()
    _expect()(page.locator("#zp-visible")).not_to_have_text("0")
    assert page.input_value(f'li[data-id="{fav}"] .st-sel') == "visitar"
    page.locator(f'li[data-id="{fav}"] [data-act=save]').click()  # lo saca de la lista corta
    _expect()(page.locator(f'li[data-id="{fav}"] [data-act=save]')).to_have_text("Guardar")
    page.reload()
    _expect()(page.locator("#zp-visible")).not_to_have_text("0")
    assert page.locator(f'li[data-id="{fav}"] .st-sel').count() == 0  # no revive: migra sólo si no hay estado nuevo
    page.close()


def test_theme_follows_system_until_user_chooses(tmp_path, browser, items):
    out = _build(tmp_path, items)
    page = browser.new_page(color_scheme="dark")
    page.route("**/*", lambda r: r.continue_() if r.request.url.startswith("file://") else r.abort())
    page.goto(out.as_uri())
    assert page.get_attribute("html", "data-theme") == "dark" and page.get_attribute("#btn-theme", "aria-pressed") == "true"
    page.click("#btn-theme")  # elige claro: queda guardado y gana al sistema
    page.reload()
    assert page.get_attribute("html", "data-theme") is None
    page.close()


def test_works_without_storage(tmp_path, browser, items):
    block = "Object.defineProperty(window, 'localStorage', {get() { throw new DOMException('x', 'SecurityError'); }});"
    page, errors, dialogs = _open(browser, _build(tmp_path, items), init_script=block)
    first = _ids(page)[0]
    _save(page, first).select_option("visitar")
    page.click("#btn-theme")
    assert page.input_value(f'li[data-id="{first}"] .st-sel') == "visitar"
    assert _real_errors(errors) == [] and not dialogs
    page.close()


def test_compare_hides_equal_rows_and_marks_best(tmp_path, browser, items):
    a, b = _clone(items[0], 1, price=1_000_000), _clone(items[0], 2, price=900_000)
    page, _, _ = _open(browser, _build(tmp_path, [a, b]))
    for i in (a, b):
        page.locator(f'li[data-id="{i["id"]}"] button:has-text("Comparar")').click()
    wrap = page.locator("#compare-wrap")
    _expect()(wrap.locator("th", has_text="Propiedad (2/4)")).to_be_visible()
    assert wrap.locator("th", has_text="Superficie").count() == 0  # igual en los dos: se oculta
    best = wrap.locator("tr", has_text="Precio base").locator("td.cmp-best")
    assert best.count() == 1 and "900.000" in best.inner_text()
    assert "filas iguales" in page.inner_text("#compare-sec")
    page.close()


def test_hostile_note_and_title_stay_text(tmp_path, browser, items):
    hostile = _clone(items[0], 1)
    hostile["title"] = "<img src=x onerror=alert(1)> depto"
    page, errors, dialogs = _open(browser, _build(tmp_path, [hostile, _clone(items[0], 2, price=990_000)]))
    imgs = page.locator("img").count()
    note = "<img src=x onerror=alert(2)>"
    _save(page, hostile["id"]).select_option("visitar")
    page.locator(f'li[data-id="{hostile["id"]}"] .st-note').fill(note)
    page.locator(f'li[data-id="{hostile["id"]}"] button:has-text("Comparar")').click()
    _expect()(page.locator("#compare-wrap")).to_contain_text(note)  # como texto en el comparador
    assert page.locator("img").count() == imgs and not dialogs and _real_errors(errors) == []
    page.close()


def test_csv_shortlist_only_marked_and_neutralises_formulas(tmp_path, browser, items):
    page, _, _ = _open(browser, _build(tmp_path, items))
    a, b = _ids(page)[:2]
    _save(page, a).select_option("visitar")
    page.locator(f'li[data-id="{a}"] .st-note').fill("=HYPERLINK(\"http://x\")")
    _save(page, b).select_option("descartado")
    page.select_option("#f-state", "visitar")
    _expect()(page.locator("#zp-visible")).to_have_text("1")
    with page.expect_download() as dl:
        page.click("#btn-csv")
    lines = pathlib.Path(dl.value.path()).read_text(encoding="utf-8-sig").splitlines()
    assert lines[0].split(",")[-2:] == ["Estado", "Nota"] and len(lines) == 2
    assert lines[1].startswith(a + ",") and "visitar" in lines[1] and "'=HYPERLINK" in lines[1]
    page.close()


def test_flags_render_as_verify_chips_and_duplicates_hide(tmp_path, browser, items):
    orig = _clone(items[0], 1, price=1_000_000, expenses=20_000)
    silent = _clone(items[0], 2, price=1_010_000, flags=["sin_expensas", "expensas_dudosas"])
    dup = _clone(items[0], 3, price=1_020_000, flags=["posible_duplicado"], posibleDuplicadoDe=orig["id"])
    page, errors, _ = _open(browser, _build(tmp_path, [orig, silent, dup]))
    assert page.inner_text("#zp-visible") == "2" and page.inner_text("#zp-total") == "2"  # el duplicado no cuenta dos veces
    card = page.locator(f'li[data-id="{silent["id"]}"]')
    chips = card.locator(".chip.warn").all_inner_texts()
    assert "No declara expensas" in chips and "Expensas mal cargadas" in chips
    assert "sin confirmar" in card.inner_text()
    assert page.locator(f'li[data-id="{dup["id"]}"]').count() == 0
    page.uncheck("#f-dups")
    _expect()(page.locator("#zp-visible")).to_have_text("3")
    assert f"Posible duplicado de #{orig['id']}" in page.locator(f'li[data-id="{dup["id"]}"]').inner_text()
    assert _real_errors(errors) == []
    page.close()


def test_professional_only_home_ranks_last_unless_asked_for(tmp_path, browser, items):
    pro = _clone(items[0], 1, price=500_000, flags=["solo_profesional"], attributes={
        "apto_profesional": {"value": "si", "source": "texto", "evidence": "uso profesional"}})
    home = _clone(items[0], 2, price=1_000_000, attributes={})
    page, errors, _ = _open(browser, _build(tmp_path, [pro, home]))
    ids = lambda: page.eval_on_selector_all("#ranking li", "els => els.map(e => e.getAttribute('data-id'))")
    assert ids() == [home["id"], pro["id"]]
    assert "Sólo uso profesional" in page.locator(f'li[data-id="{pro["id"]}"]').inner_text()
    assert _real_errors(errors) == []
    page.close()


def test_score_breakdown_bar(tmp_path, browser, items):
    page, _, _ = _open(browser, _build(tmp_path, items))
    bars = page.locator("#ranking li .score-bar")
    assert bars.count() == page.locator("#ranking li").count() > 0
    first = bars.first
    assert first.locator(".seg").count() == 4 and "Precio" in first.get_attribute("title")
    assert "m²" in first.get_attribute("title")
    page.close()


def test_updated_days_ago_and_sort_newest(tmp_path, browser, items):
    from datetime import date, timedelta
    old, new = (date.today() - timedelta(days=n) for n in (20, 3))
    a = _clone(items[0], 1, price=900_000, modifiedAt=f"{old.isoformat()}T10:00:00-0300")  # mejor puntaje, más viejo
    b = _clone(items[0], 2, price=1_100_000, modifiedAt=f"{new.isoformat()}T10:00:00-0300")
    page, _, _ = _open(browser, _build(tmp_path, [a, b]))
    assert _ids(page) == [a["id"], b["id"]]
    assert "actualizado hace 3 días" in page.locator(f'li[data-id="{b["id"]}"]').inner_text()
    assert "actualizado hace 20 días" in page.locator(f'li[data-id="{a["id"]}"]').inner_text()
    page.select_option("#f-show", "newest")
    _expect()(page.locator("#ranking li").first).to_have_attribute("data-id", b["id"])
    page.close()


def test_price_outlier_does_not_flatten_the_ranking(tmp_path, browser, items):
    """Un aviso carísimo no puede hacer que todos los demás saquen casi el mismo puntaje de precio."""
    normal = [_clone(items[0], n, price=500_000 + 50_000 * n, expenses=0) for n in range(20)]
    outlier = _clone(items[0], 99, price=30_000_000, expenses=0)
    page, errors, _ = _open(browser, _build(tmp_path, [*normal, outlier]))
    page.select_option("#f-show", "all")
    _expect()(page.locator("#ranking li.prop-card")).to_have_count(21)  # espera el redibujado
    ids = _ids(page)
    texts = page.eval_on_selector_all("#ranking .score-pill", "e => e.map(x => x.textContent)")
    pts = dict(zip(ids, (int(re.search(r"\d+", t).group()) for t in texts), strict=True))
    assert ids[0] == normal[0]["id"]
    assert pts[normal[0]["id"]] - pts[normal[19]["id"]] >= 20  # $ 500.000 contra $ 1.450.000, mismo depto
    assert _real_errors(errors) == []
    page.close()


# -- Fase 3: punto de referencia del usuario ---------------------------------------------------------------------------
NEAR = (-34.5627, -58.4563)


def _build_near(tmp_path, items, near=NEAR, name="n.html"):
    out = tmp_path / name
    build_dashboard(items, str(out), "x", near=near)
    return out


def _two_by_location(base):
    """Dos avisos iguales salvo la ubicación: `near` está a ~120 m del primero y a ~2 km del segundo."""
    a, b = _clone(base, 1), _clone(base, 2)
    a["location"]["latitude"], a["location"]["longitude"] = NEAR[0] + 0.001, NEAR[1]
    b["location"]["latitude"], b["location"]["longitude"] = NEAR[0] - 0.02, NEAR[1]
    return a, b


def test_near_payload_is_validated_and_numeric(items):
    assert _data(render_dashboard(items[:3], "x", near=NEAR))["near"] == {"lat": NEAR[0], "lon": NEAR[1]}
    assert _data(render_dashboard(items[:3], "x"))["near"] is None
    for bad in ((40.7, -74.0), (float("nan"), -58.0), ("<script>", "x"), (-34.5, None), (0.0, 0.0)):
        assert _data(render_dashboard(items[:3], "x", near=bad))["near"] is None, bad
    page = render_dashboard(items[:3], "x", near=("-34.56", "-58.45"))  # texto numérico: se vuelve float
    assert _data(page)["near"] == {"lat": -34.56, "lon": -58.45}


def test_near_shows_distance_and_weight_reorders(tmp_path, browser, items):
    a, b = _two_by_location(items[0])
    page, errors, _ = _open(browser, _build_near(tmp_path, [b, a]))
    page.locator("#zp-filters > summary").click()  # los pesos viven en "más opciones"
    _expect()(page.locator("#row-near")).to_be_visible()
    assert page.input_value("#w-near") == "2"
    card_a, card_b = (page.locator(f'li[data-id="{i["id"]}"]') for i in (a, b))
    assert re.search(r"a \d{2,3} m de tu punto", card_a.inner_text())  # menos de 2 km: en metros
    assert re.search(r"a 2,\d km de tu punto", card_b.inner_text())
    assert _ids(page) == [a["id"], b["id"]]  # igual en todo: gana el más cercano
    bar = card_a.locator(".score-bar")
    assert bar.locator(".seg").count() == 5 and "Cerca de tu punto" in bar.get_attribute("title")
    assert _real_errors(errors) == []
    page.close()


def _set_range(page, selector, value):
    page.eval_on_selector(selector, "(e, v) => { e.value = v; e.dispatchEvent(new Event('input', {bubbles: true})); }",
                          str(value))


def test_near_weight_trades_off_against_price(tmp_path, browser, items):
    near_dear, far_cheap = _two_by_location(items[0])
    far_cheap["price"]["amount"] = 600_000  # más barato (y lejos) contra más caro (y cerca)
    near_dear["price"]["amount"] = 1_400_000
    page, _, _ = _open(browser, _build_near(tmp_path, [near_dear, far_cheap]))
    _set_range(page, "#w-near", 0)
    _expect()(page.locator("#ranking li").first).to_have_attribute("data-id", far_cheap["id"])
    _set_range(page, "#w-near", 5)
    _set_range(page, "#w-price", 0)
    _set_range(page, "#w-ppm2", 0)
    _expect()(page.locator("#ranking li").first).to_have_attribute("data-id", near_dear["id"])
    page.close()


def test_near_does_not_filter_without_radius_toggle(tmp_path, browser, items):
    a, b = _two_by_location(items[0])
    page, _, _ = _open(browser, _build_near(tmp_path, [a, b]))
    assert page.inner_text("#zp-visible") == "2"  # tener un punto no descarta nada
    assert page.get_attribute("#btn-pin", "aria-pressed") == "false" and page.is_disabled("#f-pin-r")
    page.close()


def test_no_near_means_no_distance_no_weight_and_same_order(tmp_path, browser, items):
    a, b = _two_by_location(items[0])
    page, _, _ = _open(browser, _build(tmp_path, [b, a]))
    assert page.locator("#row-near").is_hidden() and page.input_value("#w-near") == "0"
    assert "de tu punto" not in page.inner_text("#ranking")
    assert page.locator("#ranking li .score-bar .seg").count() == 8  # 4 por ficha: el puntaje es el de antes
    before = _ids(page)
    page.close()
    page, _, _ = _open(browser, _build_near(tmp_path, [b, a], near=None, name="m.html"))
    assert _ids(page) == before
    page.close()


def test_near_outside_argentina_is_ignored(tmp_path, browser, items):
    a, b = _two_by_location(items[0])
    page, _, _ = _open(browser, _build_near(tmp_path, [a, b], near=(40.7, -74.0)))
    assert page.locator("#row-near").is_hidden() and "de tu punto" not in page.inner_text("#ranking")
    page.close()


def test_listing_without_coordinates_shows_no_distance(tmp_path, browser, items):
    a, b = _two_by_location(items[0])
    b["location"]["latitude"] = b["location"]["longitude"] = None
    page, _, _ = _open(browser, _build_near(tmp_path, [a, b]))
    assert "de tu punto" in page.locator(f'li[data-id="{a["id"]}"]').inner_text()
    assert "de tu punto" not in page.locator(f'li[data-id="{b["id"]}"]').inner_text()
    page.close()


@pytest.mark.skipif(not LEAFLET_DIR.exists(), reason="sin copia local de Leaflet 1.9.4")
def test_near_marker_visible_from_start_and_moving_it_is_saved(tmp_path, browser, items):
    a, b = _two_by_location(items[0])
    out = _build(tmp_path, [a, b])
    page, errors, _ = _open(browser, out, serve_leaflet=True)
    assert page.locator(".my-pin").count() == 0 and page.is_hidden("#row-near")
    page.click("#btn-pin")  # sin punto previo: nace en el centro del mapa
    page.locator(".my-pin").wait_for()
    page.locator("#zp-filters > summary").click()
    _expect()(page.locator("#row-near")).to_be_visible()
    assert page.input_value("#w-near") == "2"
    box = page.locator("#map").bounding_box()
    page.locator("#map").click(position={"x": box["width"] - 20, "y": box["height"] - 60})
    page.wait_for_function("() => localStorage.getItem('zp_pin_v1') !== null")
    saved = json.loads(page.evaluate("localStorage.getItem('zp_pin_v1')"))
    assert -56 < saved["lat"] < -21 and -74 < saved["lon"] < -53
    page.reload()  # sin `near`: se recupera el guardado, el marcador está desde el arranque y no filtra
    _expect()(page.locator("#zp-visible")).to_have_text("2")
    page.locator(".my-pin").wait_for()
    assert page.get_attribute("#btn-pin", "aria-pressed") == "false"
    assert "de tu punto" in page.locator(f'li[data-id="{a["id"]}"]').inner_text()
    assert _real_errors(errors) == []
    page.close()


def test_near_wins_over_saved_point_and_bad_saved_point_is_ignored(tmp_path, browser, items):
    a, b = _two_by_location(items[0])
    page, _, _ = _open(browser, _build(tmp_path, [a, b]), init_script=(
        "localStorage.setItem('zp_pin_v1', JSON.stringify({lat: 40.7, lon: -74}));"))
    assert page.is_hidden("#row-near")  # guardado fuera de Argentina: se ignora
    page.close()
    page, _, _ = _open(browser, _build_near(tmp_path, [a, b], name="w.html"), init_script=(
        "localStorage.setItem('zp_pin_v1', JSON.stringify({lat: -34.9, lon: -58.9}));"))
    assert re.search(r"a \d{2,3} m de tu punto", page.locator(f'li[data-id="{a["id"]}"]').inner_text())
    page.close()


def test_near_works_with_blocked_storage(tmp_path, browser, items):
    block = "Object.defineProperty(window, 'localStorage', {get() { throw new DOMException('x', 'SecurityError'); }});"
    a, b = _two_by_location(items[0])
    page, errors, _ = _open(browser, _build_near(tmp_path, [a, b]), init_script=block)
    assert "de tu punto" in page.locator(f'li[data-id="{a["id"]}"]').inner_text()
    assert _real_errors(errors) == []
    page.close()


def test_near_in_comparator_and_csv(tmp_path, browser, items):
    a, b = _two_by_location(items[0])
    page, _, _ = _open(browser, _build_near(tmp_path, [a, b]))
    for i in (a, b):
        page.locator(f'li[data-id="{i["id"]}"] button:has-text("Comparar")').click()
    wrap = page.locator("#compare-wrap")
    _expect()(wrap.locator("th", has_text="Propiedad (2/4)")).to_be_visible()
    row = wrap.locator("tr", has_text="A tu punto")
    assert row.locator("td.cmp-best").count() == 1 and "m" in row.locator("td.cmp-best").inner_text()
    with page.expect_download() as dl:
        page.click("#btn-csv")
    lines = pathlib.Path(dl.value.path()).read_text(encoding="utf-8-sig").splitlines()
    head = lines[0].split(",")
    assert "A tu punto (m)" in head and head[-2:] == ["Estado", "Nota"]
    col = head.index("A tu punto (m)")
    assert all(r.split(",")[col].isdigit() for r in lines[1:])
    page.close()
    page, _, _ = _open(browser, _build(tmp_path, [a, b], name="s.html"))
    with page.expect_download() as dl:
        page.click("#btn-csv")
    assert "A tu punto" not in pathlib.Path(dl.value.path()).read_text(encoding="utf-8-sig")
    page.close()


def test_no_pin_or_poi_jargon_in_visible_text(tmp_path, browser, items):
    a, b = _two_by_location(items[0])
    page, _, _ = _open(browser, _build_near(tmp_path, [a, b]))
    text = page.inner_text("body")
    assert not re.search(r"\b(pin|POI)\b", text, re.I)
    page.close()


# -- Fase 3: "Para entrar (estimado)" ----------------------------------------------------------------------------------
def _entry_cases(base):
    usd_usd = _clone(base, 8, price=1000, currency="USD", expenses=50)
    usd_usd["expenses"]["currency"] = "USD"
    return {
        "ars_con_exp": _clone(base, 1, price=1_000_000, expenses=120_000),
        "ars_sin_exp": _clone(base, 2, price=1_001_001),
        "usd_exp_ars": _clone(base, 3, price=1000, currency="USD", expenses=50_000),
        "usd_exp_usd": usd_usd,
        "venta": _clone(base, 4, price=90_000, currency="USD", operation="sale"),
        "precio_malo": _clone(base, 5, price=1),
        "dep_aviso_2": _clone(base, 6, price=1_000_001, expenses=100_000, conditions={"deposito_meses": 2.0}),
        "dep_aviso_0": _clone(base, 7, price=1_234_567, conditions={"deposito_meses": 0}),
    }


def _entry_text(page, item):
    card = page.locator(f'li[data-id="{item["id"]}"]')
    line = card.locator(".entry-line")
    return line.inner_text() if line.count() else None


def _entry_number(text):
    return int(re.search(r"≈ (?:US)?\$ ([\d.]+)", text).group(1).replace(".", ""))


def _open_more(page):
    if not page.is_visible("#e-dep"):
        page.locator("#zp-filters > summary").click()


def test_entry_payload_and_validation(items):
    from zonaprop import tracker
    assert _data(render_dashboard(items[:2], "x"))["entry"] == {"dep": 1.0, "fee": 0.0}
    assert _data(render_dashboard(items[:2], "x", entry=(2, 1.5)))["entry"] == {"dep": 2.0, "fee": 1.5}
    rec = _data(render_dashboard([_clone(items[0], 1, operation="sale")], "x"))["items"][0]
    assert rec["op"] == "sale"
    assert tracker.ENTRY_DEFAULT == (1.0, 0.0)
    for bad in ((7, 0), (-1, 0), ("1", 0), (1, None), (True, 0)):
        with pytest.raises(ValueError, match="meses"):
            render_dashboard(items[:2], "x", entry=bad)


@pytest.mark.parametrize("dep, fee", [(1, 0), (2, 1.5)])
def test_entry_cost_matches_python_exactly(tmp_path, browser, items, dep, fee):
    from zonaprop import tracker
    cases = _entry_cases(items[0])
    out = tmp_path / "e.html"
    build_dashboard(list(cases.values()), str(out), "x", entry=(dep, fee))
    page, errors, _ = _open(browser, out)
    for name, it in cases.items():
        if name.startswith("usd_exp"):  # los avisos en dólares se ven con la otra moneda
            page.select_option("#f-cur", "USD")
            _expect()(page.locator(f'li[data-id="{it["id"]}"]')).to_have_count(1)
        elif name == "precio_malo":
            page.select_option("#f-cur", "ARS")
            _expect()(page.locator(f'li[data-id="{it["id"]}"]')).to_have_count(1)
        want = tracker.entry_cost(it, dep, fee)
        text = _entry_text(page, it)
        if want is None:
            assert page.locator(f'li[data-id="{it["id"]}"]').count() == 1, name  # la ficha está, sin la línea
            assert text is None, name
        else:
            assert _entry_number(text) == round(want), (name, text, want)
        if name == "usd_exp_usd":  # expensas en la moneda del precio: se suman y se muestran en dólares, como en el Excel
            assert "(sin contar expensas)" not in text
            assert "+ exp. US$ 50" in page.locator(f'li[data-id="{it["id"]}"]').inner_text()
    assert "según el aviso" in page.locator(f'li[data-id="{cases["dep_aviso_2"]["id"]}"] .entry-line').get_attribute("title")
    assert "2 meses de depósito según el aviso" in page.locator(
        f'li[data-id="{cases["dep_aviso_2"]["id"]}"] .entry-line').get_attribute("title")
    assert "sin depósito según el aviso" in page.locator(
        f'li[data-id="{cases["dep_aviso_0"]["id"]}"] .entry-line').get_attribute("title")
    assert "según el aviso" not in page.locator(
        f'li[data-id="{cases["ars_con_exp"]["id"]}"] .entry-line').get_attribute("title")
    assert "(sin contar expensas)" not in _entry_text(page, cases["ars_con_exp"])

    assert "(sin contar expensas)" in _entry_text(page, cases["ars_sin_exp"])
    page.select_option("#f-cur", "USD")
    _expect()(page.locator(f'li[data-id="{cases["usd_exp_ars"]["id"]}"]')).to_have_count(1)
    assert "(sin contar expensas)" in _entry_text(page, cases["usd_exp_ars"])  # expensas en otra moneda: no se suman
    assert _real_errors(errors) == []
    page.close()


def test_entry_title_explains_the_math(tmp_path, browser, items):
    cases = _entry_cases(items[0])
    page, _, _ = _open(browser, _build(tmp_path, [cases["ars_con_exp"]]))
    title = page.locator(".entry-line").get_attribute("title")
    assert "primer mes + 1 mes de depósito, sin comisión" in title and "estimado" in title
    page.close()


def test_changing_deposit_recalculates_and_persists(tmp_path, browser, items):
    from zonaprop import tracker
    it = _entry_cases(items[0])["ars_con_exp"]
    out = _build(tmp_path, [it])
    page, _, _ = _open(browser, out)
    assert _entry_number(_entry_text(page, it)) == round(tracker.entry_cost(it, 1, 0))
    _open_more(page)
    assert page.input_value("#e-dep") == "1" and page.input_value("#e-fee") == "0"
    page.fill("#e-dep", "2")
    page.fill("#e-fee", "0.5")
    _expect()(page.locator(".entry-line")).to_contain_text(f"{round(tracker.entry_cost(it, 2, 0.5)):,}".replace(",", "."))
    page.fill("#e-dep", "9")  # fuera de 0..6: se ignora, queda el último válido
    page.wait_for_timeout(200)
    assert _entry_number(_entry_text(page, it)) == round(tracker.entry_cost(it, 2, 0.5))
    assert json.loads(page.evaluate("localStorage.getItem('zp_entry_v1')")) == {"dep": 2, "fee": 0.5}
    page.reload()
    _expect()(page.locator("#zp-visible")).not_to_have_text("0")
    assert _entry_number(_entry_text(page, it)) == round(tracker.entry_cost(it, 2, 0.5))  # gana sobre DATA.entry
    _open_more(page)
    assert page.input_value("#e-dep") == "2"
    page.close()


def test_entry_bad_stored_values_are_ignored_and_blocked_storage_works(tmp_path, browser, items):
    from zonaprop import tracker
    it = _entry_cases(items[0])["ars_con_exp"]
    out = _build(tmp_path, [it])
    page, _, _ = _open(browser, out, init_script="localStorage.setItem('zp_entry_v1', JSON.stringify({dep: 99, fee: 'x'}));")
    assert _entry_number(_entry_text(page, it)) == round(tracker.entry_cost(it, 1, 0))
    page.close()
    block = "Object.defineProperty(window, 'localStorage', {get() { throw new DOMException('x', 'SecurityError'); }});"
    page, errors, _ = _open(browser, out, init_script=block)
    _open_more(page)
    page.fill("#e-dep", "3")
    _expect()(page.locator(".entry-line")).to_contain_text(f"{round(tracker.entry_cost(it, 3, 0)):,}".replace(",", "."))
    assert _real_errors(errors) == []
    page.close()


def test_entry_in_comparator_and_csv(tmp_path, browser, items):
    a, b = _clone(items[0], 1, price=1_000_000), _clone(items[0], 2, price=900_000)
    page, _, _ = _open(browser, _build(tmp_path, [a, b]))
    for i in (a, b):
        page.locator(f'li[data-id="{i["id"]}"] button:has-text("Comparar")').click()
    wrap = page.locator("#compare-wrap")
    _expect()(wrap.locator("th", has_text="Propiedad (2/4)")).to_be_visible()
    best = wrap.locator("tr", has_text="Para entrar (estimado)").locator("td.cmp-best")
    assert best.count() == 1 and "1.800.000" in best.inner_text()
    with page.expect_download() as dl:
        page.click("#btn-csv")
    lines = pathlib.Path(dl.value.path()).read_text(encoding="utf-8-sig").splitlines()
    head = lines[0].split(",")
    col = head.index("Para entrar (estimado)")
    assert head[-2:] == ["Estado", "Nota"] and {r.split(",")[col] for r in lines[1:]} == {"2000000", "1800000"}
    page.close()


# -- Fase 3: condiciones del alquiler que dice el aviso ----------------------------------------------------------------
AD_TEXT = ("Ajuste trimestral por IPC. Contrato de 24 meses. Depósito: 2 meses. Garantía propietaria o seguro de caución. "
           "4° piso contrafrente con ascensor. Disponible inmediato.")


def _with_conditions(base, n, text=AD_TEXT, **kw):
    from zonaprop.conditions import extract
    return _clone(base, n, conditions=extract(text), **kw)


def test_conditions_payload_comes_from_tracker(items):
    from zonaprop import tracker
    it = _with_conditions(items[0], 1)
    rec = _data(render_dashboard([it, _clone(items[0], 2)], "x"))["items"]
    assert rec[0]["cd"] == tracker.condition_texts(it) and len(rec[0]["cd"]) == 6 and rec[0]["dm"] == 2.0
    assert rec[1]["cd"] == {} and rec[1]["dm"] is None


def test_condition_chips_on_card_and_no_row_without_them(tmp_path, browser, items):
    a, b = _with_conditions(items[0], 1), _clone(items[0], 2, price=1_100_000)
    page, errors, _ = _open(browser, _build(tmp_path, [a, b]))
    chips = page.locator(f'li[data-id="{a["id"]}"] .chip.cond').all_inner_texts()
    assert chips == ["Ajuste: IPC cada 3 meses", "Contrato: 24 meses", "Depósito: 2 meses",
                     "Requisitos: garantía propietaria, seguro de caución", "Disponible: ya",
                     "Piso: 4° piso · contrafrente · con ascensor"]
    assert page.locator(f'li[data-id="{b["id"]}"] .cond-row').count() == 0
    assert _real_errors(errors) == []
    page.close()


def test_long_conditions_wrap_on_mobile_without_horizontal_scroll(tmp_path, browser, items):
    long_ad = AD_TEXT + " Garantía: propietaria, seguro de caución, garante con recibo de sueldo, fianza, depósito en garantía."
    page, _, _ = _open(browser, _build(tmp_path, [_with_conditions(items[0], 1, long_ad)]), viewport=MOBILE)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    assert page.evaluate("[...document.querySelectorAll('.chip.cond')].every(c => c.getBoundingClientRect().right <= innerWidth)")
    page.close()


def test_conditions_in_comparator_hide_equal_rows(tmp_path, browser, items):
    a = _with_conditions(items[0], 1)
    b = _with_conditions(items[0], 2, AD_TEXT.replace("trimestral", "semestral").replace("Disponible inmediato.", ""))
    page, _, _ = _open(browser, _build(tmp_path, [a, b]))
    for i in (a, b):
        page.locator(f'li[data-id="{i["id"]}"] button:has-text("Comparar")').click()
    wrap = page.locator("#compare-wrap")
    _expect()(wrap.locator("th", has_text="Propiedad (2/4)")).to_be_visible()
    assert wrap.locator("th", has_text="Ajuste").count() == 1 and wrap.locator("th", has_text="Disponible").count() == 1
    assert wrap.locator("th", has_text="Contrato").count() == 0  # igual en los dos: se oculta
    assert "IPC cada 6 meses" in wrap.locator("tr", has_text="Ajuste").inner_text()
    assert wrap.locator("td.cmp-best").count() == 0 or "Ajuste" not in wrap.locator("tr", has_text="Ajuste").locator(
        "td.cmp-best").all_inner_texts()
    page.close()


def test_conditions_in_csv(tmp_path, browser, items):
    a = _with_conditions(items[0], 1)
    page, _, _ = _open(browser, _build(tmp_path, [a, _clone(items[0], 2)]))
    with page.expect_download() as dl:
        page.click("#btn-csv")
    import csv
    import io
    rows = list(csv.reader(io.StringIO(pathlib.Path(dl.value.path()).read_text(encoding="utf-8-sig"))))
    head = rows[0]
    cols = ["Ajuste", "Depósito", "Requisitos", "Disponible", "Piso", "Contrato"]
    assert all(c in head for c in cols) and head[-2:] == ["Estado", "Nota"]
    mine = next(r for r in rows[1:] if r[0] == a["id"])
    assert mine[head.index("Ajuste")] == "IPC cada 3 meses" and mine[head.index("Contrato")] == "24 meses"
    assert mine[head.index("Requisitos")] == "garantía propietaria, seguro de caución"
    other = next(r for r in rows[1:] if r[0] != a["id"])
    assert other[head.index("Ajuste")] == "" and other[head.index("Piso")] == ""
    page.close()


def test_availability_filter_and_chip(tmp_path, browser, items):
    now = _with_conditions(items[0], 1, "Disponible inmediato.")
    dated = _with_conditions(items[0], 2, "Disponible desde marzo 2027.")
    silent = _clone(items[0], 3)
    page, _, _ = _open(browser, _build(tmp_path, [now, dated, silent]))
    page.locator("#zp-filters > summary").click()
    for value, label, want in (("ya", "ya", now), ("fecha", "con fecha", dated), ("nodice", "no dice", silent)):
        page.select_option("#f-avail", value)
        _expect()(page.locator("#active-chips .f-chip")).to_contain_text(f"Disponible: {label}")  # espera el redibujado
        _expect()(page.locator("#zp-visible")).to_have_text("1")
        assert page.inner_text("#zp-visible") == "1" and _ids(page) == [want["id"]], value
        assert page.locator("#active-chips .f-chip", has_text="Disponible").count() == 1
    page.locator("#active-chips .f-chip", has_text="Disponible").click()  # el chip lo saca
    _expect()(page.locator("#zp-visible")).to_have_text("3")
    assert page.input_value("#f-avail") == ""
    page.close()


def test_hostile_conditions_never_reach_the_dom(tmp_path, browser, items):
    hostile = _clone(items[0], 1, conditions={
        "ajuste_indice": "<img src=x onerror=alert(1)>", "ajuste_meses": "<script>alert(2)</script>",
        "contrato_meses": [1, 2], "deposito_meses": "9999", "garantia": ["<b>x</b>", {"a": 1}, "propietaria"],
        "disponible": "<svg onload=alert(3)>", "piso": {"x": 1}, "ascensor": "<i>", "orientacion": 7})
    page_html = render_dashboard([hostile], "x")
    rec = _data(page_html)["items"][0]
    assert all("<" not in v for v in rec["cd"].values()) and rec["dm"] is None
    assert "onerror" not in page_html.split('id="zp-data">')[0]
    page, errors, dialogs = _open(browser, _build(tmp_path, [hostile]))
    assert page.locator("#ranking img, #ranking svg[onload]").count() == 0 and not dialogs
    assert "<" not in " ".join(page.locator(".chip.cond").all_inner_texts())
    assert _real_errors(errors) == []
    page.close()


def test_csv_export_resists_semicolon_locales_and_control_characters(tmp_path, browser, items):
    """En es-AR el separador de lista es ';': una dirección con ';=...' no puede abrir una celda con fórmula."""
    item = _clone(items[0], 1)
    item["location"]["address"] = "Cabildo 1000;=cmd|'/c calc'!A1;x"
    state = json.dumps({item["id"]: {"s": "visitar", "n": "ok\r=HYPERLINK(A1)\rz"}})
    page, _, _ = _open(browser, _build(tmp_path, [item]),
                       init_script=f"try {{ localStorage.setItem('zp_state_v1', {json.dumps(state)}); }} catch (e) {{}}")
    with page.expect_download() as dl:
        page.click("#btn-csv")
    raw = pathlib.Path(dl.value.path()).read_text(encoding="utf-8-sig")
    assert "\r" not in raw.replace("\r\n", "\n") and len(raw.strip().splitlines()) == 2
    for delimiter in (",", ";"):
        cells = [c for row in csv.reader(io.StringIO(raw), delimiter=delimiter) for c in row]
        assert not [c for c in cells if c.lstrip()[:1] in ("=", "+", "@")], delimiter
    page.close()


def test_saved_state_only_accepts_the_three_known_states(tmp_path, browser, items):
    a, b, c = (_clone(items[0], n, price=1_000_000 + n) for n in (1, 2, 3))
    state = json.dumps({a["id"]: {"s": "constructor", "n": ""}, b["id"]: {"s": ["visitar"], "n": ""},
                        c["id"]: {"s": "visitado", "n": "fui"}})
    page, errors, _ = _open(browser, _build(tmp_path, [a, b, c]),
                            init_script=f"try {{ localStorage.setItem('zp_state_v1', {json.dumps(state)}); }} catch (e) {{}}")
    page.select_option("#f-state", "visitado")
    _expect()(page.locator("#zp-visible")).to_have_text("1")   # sólo el estado válido cuenta
    assert _ids(page) == [c["id"]]
    for bogus in ("visitar", "descartado"):
        page.select_option("#f-state", bogus)
        _expect()(page.locator("#zp-visible")).to_have_text("0")
    assert "native code" not in page.inner_text("body") and _real_errors(errors) == []
    page.close()
