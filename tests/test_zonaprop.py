"""Tests offline. El fixture replica la estructura observada en /rplis-api/postings (2026-11-25)."""
import copy
import json
import pathlib
import re

import pytest

from zonaprop.client import build_body
from zonaprop.normalize import normalize, compact, is_complete, is_suspicious_price
from zonaprop.service import ZonapropService
from zonaprop.store import Store
from zonaprop.urlparse import parse_url

LOC_CABA = {"label": "CIUDAD", "name": "Capital Federal", "locationId": "V1-B-6",
            "parent": {"label": "PAIS", "name": "Argentina", "locationId": "V1-A-1", "parent": None}}


def posting(pid="60249611", amount=234312, currency="USD", cur_id="2", op="Venta", barrio="Villa Devoto",
            barrio_id="V1-C-1003658", expenses=0):
    return {
        "postingId": pid,
        "title": "Depto 3 amb. Villa Devoto",
        "url": f"/propiedades/clasificado/veclapin-depto-{pid}.html?utm=x",
        "realEstateType": {"name": "Departamentos", "realEstateTypeId": "2"},
        "postingType": "PROPERTY",
        "priceOperationTypes": [{"operationType": {"name": op, "operationTypeId": {"Venta": "1", "Alquiler": "2"}[op]},
                                 "prices": [{"amount": amount, "currency": currency, "currencyId": cur_id,
                                             "formattedAmount": f"{amount:,}".replace(",", ".") if amount else None}]}],
        "expenses": {"amount": expenses, "currency": "$", "currencyId": None, "formattedAmount": None},
        "mainFeatures": {
            "CFT1": {"label": "Ambientes", "value": "3"},
            "CFT2": {"label": "Dormitorios", "value": "2"},
            "CFT3": {"label": "Baños", "value": "2"},
            "CFT7": {"label": "Cocheras", "value": "1"},
            "CFT100": {"label": "Superficie total", "value": "99", "measure": "m²"},
            "CFT101": {"label": "Superficie cubierta", "value": "85", "measure": "m²"},
            "CFT5": {"label": "Antigüedad", "value": "A estrenar"},
            "1000029": {"label": "Orientación", "value": "N"},
        },
        "publisher": {"name": "Inmobiliaria Demo S.R.L. ", "publisherId": "17019687"},
        "postingLocation": {
            "address": {"name": "Campana al 4000", "visibility": "EXACT"},
            "location": {"label": "BARRIO", "name": barrio, "locationId": barrio_id, "parent": copy.deepcopy(LOC_CABA)},
            "postingGeolocation": {"geolocation": {"latitude": -34.6, "longitude": -58.5}},
        },
        "visiblePictures": {"pictures": [{"url360x266": "https://img/a-small.jpg", "url730x532": "https://img/a.jpg"}]},
        "whatsApp": "5491100000000",
        "modified_date": "2026-11-20",
        "duplicated": None,
        "avisoDuplicado": f"aviso_sinduplicado_{pid}",
        "status": "ONLINE",
    }


def page(postings, n=1, last=True, total=None):
    return {"listPostings": postings,
            "paging": {"currentPage": n, "lastPage": last, "total": total or len(postings), "totalPages": n}}


class FakeClient:
    def __init__(self, pages_by_call):
        self.pages_by_call = list(pages_by_call)
        self.calls = []

    def iter_pages(self, filters, max_pages=1, start_page=1, referer_path="/"):
        self.calls.append(dict(filters))
        yield from enumerate(self.pages_by_call.pop(0)[:max_pages], start=1)


# -- normalize -------------------------------------------------------------
def test_normalize_full():
    it = normalize(posting())
    assert it["id"] == "60249611"
    assert it["url"].endswith("-60249611.html")  # sin tracking
    assert it["operation"] == "sale" and it["propertyType"] == "apartment"
    assert it["price"] == {"amount": 234312, "currency": "USD", "raw": "USD 234.312", "onRequest": False}
    assert (it["rooms"], it["bedrooms"], it["bathrooms"], it["parkingSpaces"]) == (3, 2, 2, 1)
    assert (it["totalAreaM2"], it["coveredAreaM2"], it["ageYears"]) == (99, 85, 0)
    loc = it["location"]
    assert (loc["neighborhood"], loc["city"], loc["latitude"]) == ("Villa Devoto", "Capital Federal", -34.6)
    assert [h["id"] for h in loc["hierarchy"]] == ["V1-C-1003658", "V1-B-6", "V1-A-1"]
    assert it["contact"] == {"agencyName": "Inmobiliaria Demo S.R.L.", "publisherId": "17019687", "whatsapp": "5491100000000"}
    assert it["images"] == ["https://img/a.jpg"]
    assert it["expenses"] is None
    assert it["isDuplicate"] is False
    dup = posting(); dup["avisoDuplicado"] = "aviso_duplicado_123"
    assert normalize(dup)["isDuplicate"] is True


def test_price_on_request_and_ars_expenses():
    p = posting(amount=None, currency="$", cur_id="1", op="Alquiler", expenses=150000)
    it = normalize(p)
    assert it["operation"] == "rent"
    assert it["price"]["onRequest"] is True and it["price"]["amount"] is None
    assert it["expenses"] == {"amount": 150000, "currency": "ARS"}
    assert is_complete(it)
    assert compact(it)["price"] is None


# -- urlparse --------------------------------------------------------------
@pytest.mark.parametrize("url,filters,loc,page_n", [
    ("https://www.zonaprop.com.ar/inmuebles-venta.html?utm_source=google",
     {"tipoDePropiedad": "", "tipoDeOperacion": "1"}, None, 1),
    ("https://www.zonaprop.com.ar/inmuebles-alquiler-capital-federal.html",
     {"tipoDePropiedad": "", "tipoDeOperacion": "2"}, "capital-federal", 1),
    ("/departamentos-venta-palermo-pagina-3.html", {"tipoDePropiedad": "2", "tipoDeOperacion": "1"}, "palermo", 3),
    ("/departamentos-alquiler-palermo-2-ambientes-menos-900000-pesos.html",
     {"tipoDePropiedad": "2", "tipoDeOperacion": "2", "ambientesminimo": 2, "ambientesmaximo": 2,
      "preciomax": 900000, "moneda": "1"}, "palermo", 1),
    ("/locales-comerciales-alquiler-temporal-villa-crespo.html",
     {"tipoDePropiedad": "5", "tipoDeOperacion": "4"}, "villa-crespo", 1),
])
def test_parse_url(url, filters, loc, page_n):
    p = parse_url(url)
    assert p.filters == filters and p.location_slug == loc and p.page == page_n


def test_build_body_rejects_unknown():
    with pytest.raises(ValueError):
        build_body({"provincia": "6"})
    assert build_body({"province": "6"}, 4)["pagina"] == 4


# -- service + store -------------------------------------------------------
@pytest.fixture
def store(tmp_path):
    return Store(str(tmp_path / "t.db"))


def test_new_listings_and_price_history(store):
    a, b = posting("1"), posting("2")
    b2 = posting("2", amount=200000)  # bajó
    c = posting("3")
    client = FakeClient([[page([a, b])], [page([c, b2, a])]])
    s = ZonapropService(store, client)
    url = "https://www.zonaprop.com.ar/departamentos-venta-capital-federal.html"

    r1 = s.new_listings(s.resolve(url))
    assert r1["firstRun"] and r1["items"] == []
    assert client.calls[0]["province"] == "6" and client.calls[0]["sort"] == "more_recent"

    r2 = s.new_listings(s.resolve(url))
    assert [i["id"] for i in r2["items"]] == ["3"]

    hist = store.price_history("2")
    assert [h["amount"] for h in hist] == [234312, 200000]
    drops = store.price_changes()
    assert drops[0]["id"] == "2" and drops[0]["pct"] < 0


def test_unknown_location_auto_learns_from_caba(store):
    saavedra = posting("20", barrio="Saavedra", barrio_id="V1-C-1003700")
    client = FakeClient([[page([posting("21")], last=False), page([saavedra])]])
    s = ZonapropService(store, client)
    rs = s.resolve("/departamentos-alquiler-saavedra.html")
    assert client.calls[0] == {"province": "6", "sort": "more_recent"}
    assert rs.filters["city"] == "1003700" and any("aprendí" in n for n in rs.notes)


def test_unknown_location_still_missing_errors(store):
    s = ZonapropService(store, FakeClient([[page([posting("22")])]]))
    with pytest.raises(Exception, match="no aprendida"):
        s.resolve("/departamentos-venta-cordoba.html")


def test_location_levels_map_to_single_field(store):
    # aprender ubicaciones con una corrida de CABA (barrio C y sub-barrio D)
    palermo = posting("11", barrio="Palermo", barrio_id="V1-C-1003694")
    hollywood = posting("12")
    hollywood["postingLocation"]["location"] = {
        "label": "BARRIO", "name": "Palermo Hollywood", "locationId": "V1-D-1003680",
        "parent": {"label": "BARRIO", "name": "Palermo", "locationId": "V1-C-1003694", "parent": copy.deepcopy(LOC_CABA)}}
    s = ZonapropService(store, FakeClient([[page([palermo, hollywood])]]))
    s.run(s.resolve("/inmuebles-venta-capital-federal.html"))

    rs = s.resolve("/departamentos-alquiler-palermo.html")
    assert rs.filters["city"] == "1003694" and "province" not in rs.filters and not rs.post_filter_location
    rs2 = s.resolve("/departamentos-alquiler-palermo-hollywood.html")
    assert rs2.filters["zone"] == "1003680" and "city" not in rs2.filters
    # un filtro suelto pisa la ubicación de la URL en vez de sumarse
    rs3 = s.resolve("/inmuebles-alquiler-capital-federal.html", location="palermo")
    assert rs3.filters.get("city") == "1003694" and "province" not in rs3.filters


def test_unmapped_level_falls_back_to_client_filter(store):
    sub = posting("13")
    sub["postingLocation"]["location"] = {
        "label": "SUBZONA", "name": "Torre X", "locationId": "V1-E-999",
        "parent": copy.deepcopy(LOC_CABA)}
    other = posting("14")
    s = ZonapropService(store, FakeClient([[page([sub])], [page([sub, other])]]))
    s.run(s.resolve("/inmuebles-venta-capital-federal.html"))
    rs = s.resolve("/inmuebles-venta-torre-x.html")
    assert rs.filters["province"] == "6" and rs.post_filter_location == "V1-E-999" and rs.notes
    assert [i["id"] for i in s.run(rs)["items"]] == ["13"]


# -- regresiones del e2e del 2026-11-25 ---------------------------------------
def test_e2e_regressions(store):
    canitas = posting("30", op="Alquiler", amount=950000, currency="$", cur_id="1")
    canitas["title"] = "Depto 54 m&sup2; con balc&oacute;n"
    canitas["postingLocation"]["location"] = {
        "label": "ZONA", "name": "Las Cañitas", "locationId": "V1-D-1199839",
        "parent": {"label": "BARRIO", "name": "Palermo", "locationId": "V1-C-1003694", "parent": copy.deepcopy(LOC_CABA)}}
    usd = posting("31", op="Alquiler", amount=800, currency="USD", cur_id="2")
    junk = posting("32", op="Alquiler", amount=1500, currency="$", cur_id="1")
    it = normalize(canitas)
    assert it["title"] == "Depto 54 m² con balcón"
    assert (it["location"]["neighborhood"], it["location"]["subNeighborhood"]) == ("Palermo", "Las Cañitas")

    s = ZonapropService(store, FakeClient([[page([canitas, usd, junk])]]))
    rs = s.resolve("/departamentos-alquiler-las-canitas.html", rooms_min=2, rooms_max=2,
                   price_max=1300000, currency="ars", room_types=["balcon"])
    assert rs.filters["zone"] == "1199839" and rs.filters["roomType"] == "1000100"
    res = s.run(rs)
    assert [i["id"] for i in res["items"]] == ["30"]
    assert res["skippedOtherCurrency"] == 1 and res["skippedSuspiciousPrice"] == 1


def test_cli_flags_build_expected_body(tmp_path, monkeypatch):
    import zonaprop.cli as cli
    from zonaprop.service import ZonapropService
    captured = {}
    class Cap:
        def iter_pages(self, filters, max_pages=1, start_page=1, referer_path="/"):
            captured.update(filters)
            yield 1, {"listPostings": [], "paging": {"total": 0, "lastPage": True}}
    monkeypatch.setattr(cli, "_svc", lambda: ZonapropService(Store(str(tmp_path / "c.db")), Cap()))
    rc = cli.main(["search", "https://www.zonaprop.com.ar/departamentos-alquiler-nunez.html",
                   "--rooms", "2", "--price-lt", "1300000", "--currency", "ars", "--with", "balcon", "--json"])
    assert rc == 0
    assert captured == {"tipoDePropiedad": "2", "tipoDeOperacion": "2", "city": "1003697", "moneda": "1",
                        "preciomax": 1299999, "ambientesminimo": 2, "ambientesmaximo": 2, "roomType": "1000100",
                        "sort": "more_recent"}


# -- regresiones del code review del 2026-11-25 --------------------------------
def test_listing_with_two_operations_uses_the_searched_one(store):
    p = posting("40")
    p["priceOperationTypes"] = [
        {"operationType": {"name": "Venta", "operationTypeId": "1"},
         "prices": [{"amount": 150000, "currency": "USD", "currencyId": "2", "formattedAmount": "150.000"}]},
        {"operationType": {"name": "Alquiler", "operationTypeId": "2"},
         "prices": [{"amount": 900000, "currency": "$", "currencyId": "1", "formattedAmount": "900.000"}]}]
    assert normalize(p)["operation"] == "sale"                       # sin contexto: la primera
    it = normalize(p, operation_id="2")
    assert (it["operation"], it["price"]["amount"], it["price"]["currency"]) == ("rent", 900000, "ARS")
    s = ZonapropService(store, FakeClient([[page([p])]]))
    res = s.run(s.resolve("/departamentos-alquiler-belgrano.html", price_max=1_000_000, currency="ars"))
    assert [i["price"]["amount"] for i in res["items"]] == [900000] and res["skippedOtherCurrency"] == 0


def test_auto_learn_runs_once_per_location_not_once_per_process(store):
    saavedra = posting("50", barrio="Saavedra", barrio_id="V1-C-1003700")
    boedo = posting("51", barrio="Boedo", barrio_id="V1-C-1003701")
    client = FakeClient([[page([saavedra])], [page([boedo])], [page([posting("52")])]])
    s = ZonapropService(store, client)
    assert s.resolve("/departamentos-alquiler-saavedra.html").filters["city"] == "1003700"
    assert s.resolve("/departamentos-alquiler-boedo.html").filters["city"] == "1003701"
    with pytest.raises(Exception, match="no aprendida"):
        s.resolve("/departamentos-alquiler-atlantida.html")
    assert len(client.calls) == 3
    with pytest.raises(Exception, match="no aprendida"):          # no vuelve a leer por la misma
        s.resolve("/departamentos-alquiler-atlantida.html")
    assert len(client.calls) == 3


def test_ambiguous_location_is_an_error_and_ids_are_accepted(store):
    a = posting("60", barrio="Centro", barrio_id="V1-C-200")
    b = posting("61", barrio="Centro", barrio_id="V1-C-100")
    b["postingLocation"]["location"]["parent"] = {"label": "CIUDAD", "name": "Rosario",
                                                  "locationId": "V1-B-25", "parent": None}
    s = ZonapropService(store, FakeClient([[page([a, b])]]))
    s.run(s.resolve("/inmuebles-venta.html"))
    with pytest.raises(Exception, match=r"ambiguo.*Rosario = V1-C-100"):
        s.resolve("/inmuebles-venta.html", location="centro")
    assert s.resolve("/inmuebles-venta.html", location="V1-C-100").filters["city"] == "100"


def test_cli_reports_errors_without_traceback(tmp_path, monkeypatch, capsys):
    import zonaprop.cli as cli
    monkeypatch.setattr(cli, "_svc", lambda: ZonapropService(Store(str(tmp_path / "e.db")), FakeClient([])))
    assert cli.main(["search", "https://evil.example/a.html"]) == 2
    assert cli.main(["search"]) == 2
    assert "error:" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        cli.main(["search", "--location", "palermo", "--pages", "100000"])


def test_site_is_always_paginated_by_most_recent_and_sorted_locally(store):
    """Regresión 26/11: paginar por relevancia perdió 83 de 643 avisos (repetía otros entre páginas)."""
    cheap, mid, pricey = (posting(i, op="Alquiler", amount=a, currency="$", cur_id="1")
                          for i, a in (("1", 500000), ("2", 800000), ("3", 1200000)))
    client = FakeClient([[page([mid, pricey, cheap])], [page([mid, pricey, cheap])], [page([mid, pricey, cheap])]])
    s = ZonapropService(store, client)
    url = "/departamentos-alquiler-belgrano.html"
    assert [i["id"] for i in s.run(s.resolve(url, sort="price_asc"))["items"]] == ["1", "2", "3"]
    assert [i["id"] for i in s.run(s.resolve(url, sort="price_desc"))["items"]] == ["3", "2", "1"]
    assert [i["id"] for i in s.run(s.resolve(url, sort="relevance"))["items"]] == ["2", "3", "1"]
    assert {c["sort"] for c in client.calls} == {"more_recent"}


# -- calidad de datos: casos reales del 9/12/2026, anonimizados en fixtures/trampas.jsonl --------------
TRAMPAS = [json.loads(line) for line in
           (pathlib.Path(__file__).parent / "fixtures" / "trampas.jsonl").read_text(encoding="utf-8").splitlines()]


class PagedClient:
    """Sirve siempre los mismos avisos y dice que el sitio tiene `total_pages` páginas."""

    def __init__(self, postings, total_pages=1):
        self.postings, self.total_pages, self.starts = postings, total_pages, []

    def iter_pages(self, filters, max_pages=1, start_page=1, referer_path="/"):
        self.starts.append(start_page)
        for n in range(start_page, min(start_page + max_pages, self.total_pages + 1)):
            yield n, {"listPostings": self.postings if n == start_page else [],
                      "paging": {"total": len(self.postings), "totalPages": self.total_pages,
                                 "lastPage": n >= self.total_pages}}


def _trampas(store, **client_kw):
    svc = ZonapropService(store, PagedClient([t["posting"] for t in TRAMPAS], **client_kw))
    rs = svc.resolve(operation="rent", property_type="depto", location="capital-federal", currency="ars",
                     rooms_min=1, rooms_max=1, total_max=700_000, need=["amoblado"])
    return svc, rs


@pytest.mark.parametrize("trampa", [t for t in TRAMPAS if t["espera"]], ids=lambda t: t["caso"])
def test_real_dubious_listing_is_flagged_or_dropped(store, trampa):
    svc, rs = _trampas(store)
    res = svc.run(rs)
    item = {i["id"]: i for i in res["items"]}.get(trampa["posting"]["postingId"])
    kind, what = trampa["espera"].split(":")
    if kind == "flag":
        assert item is not None and what in item["flags"]
    else:
        assert item is None and res["skippedNotRequested"] == 1


def test_sound_listings_stay_unflagged_and_counts_are_reported(store):
    svc, rs = _trampas(store)
    res = svc.run(rs)
    by_id = {i["id"]: i for i in res["items"]}
    assert by_id["9000001"]["flags"] == [] and by_id["9000007"]["flags"] == []  # control y original del duplicado
    assert by_id["9000008"]["posibleDuplicadoDe"] == "9000007" and "posibleDuplicadoDe" not in by_id["9000007"]
    assert res["possibleDuplicates"] == 1
    assert res["unverifiedBudget"] == 4  # expensas $1 y $164, precio a consultar, sin expensas
    assert res["skippedBudget"] == 0     # lo dudoso se conserva marcado, no se descarta
    short = compact(by_id["9000008"])
    assert short["flags"] == ["posible_duplicado"] and short["dupOf"] == "9000007"
    assert "flags" not in compact(by_id["9000001"])


def test_coordinates_outside_argentina_are_dropped_not_trusted():
    raw = next(t["posting"] for t in TRAMPAS if t["caso"] == "coordenadas_en_mexico")
    loc = normalize(raw)["location"]
    assert loc["latitude"] is None and loc["longitude"] is None
    ok = normalize(posting())
    assert ok["location"]["latitude"] == -34.6 and "ubicacion_invalida" not in ok["flags"]


@pytest.mark.parametrize("title", [
    "Departamento de 2 habitaciones con balcón", "Monoambiente con cochera fija", "Depto amoblado, ideal estudiantes",
    "Monoambiente en edificio con cocheras", "Dos ambientes con habitación en suite",
])
def test_legit_titles_are_not_taken_for_rooms_or_garages(title):
    from zonaprop.service import is_other_kind

    assert not is_other_kind(title)


@pytest.mark.parametrize("title", [
    "Alquiler Habitaciones P/1 y 2 Pax - PH Mucha Luz", "Alquilo habitación en depto compartido",
    "Habitación individual para estudiante", "Residencia universitaria en Balvanera", "Cochera en alquiler Palermo",
])
def test_rooms_residences_and_garages_are_another_kind(title):
    from zonaprop.service import is_other_kind

    assert is_other_kind(title)


def test_rent_in_usd_above_ceiling_is_suspicious():
    def rent(amount):
        return {"operation": "rent", "price": {"onRequest": False, "amount": amount, "currency": "USD"}}

    assert is_suspicious_price(rent(245_000)) and not is_suspicious_price(rent(900))
    assert not is_suspicious_price({"operation": "sale",
                                    "price": {"onRequest": False, "amount": 245_000, "currency": "USD"}})


def test_coverage_site_order_and_start_page(store):
    svc, rs = _trampas(store, total_pages=4)
    res = svc.run(rs, max_pages=1)
    assert res["coverage"] == {"pagesRead": 1, "pagesTotal": 4, "complete": False}
    assert res["siteOrder"] == "more_recent"
    assert any("Cobertura parcial" in n and "start_page=2" in n for n in res["notes"])
    notes_before = list(rs.notes)
    last = svc.run(rs, max_pages=5, start_page=4)
    assert svc.client.starts[-1] == 4 and last["coverage"]["complete"] is True
    assert not any("Cobertura parcial" in n for n in last["notes"]) and rs.notes == notes_before


def test_expenses_above_the_rent_itself_are_dubious():
    def flags(amount, expenses):
        return normalize(posting("70", op="Alquiler", amount=amount, currency="$", cur_id="1", expenses=expenses))["flags"]

    assert "expensas_dudosas" in flags(850_000, 20_720_000)   # caso real del corpus
    assert "expensas_dudosas" not in flags(850_000, 320_000)


# -- búsquedas guardadas y novedades -----------------------------------------------------------------
def _rent(pid, amount=800_000):
    return posting(pid, op="Alquiler", amount=amount, currency="$", cur_id="1", barrio="Belgrano",
                   barrio_id="V1-C-1003681", expenses=100_000)


def test_saved_searches_report_new_listings_and_price_drops(store):
    client = FakeClient([[page([_rent("1"), _rent("2", 900_000)])],            # 1ª corrida: línea de base
                         [page([_rent("1"), _rent("2", 810_000), _rent("3")])]])  # 2ª: entra el 3 y baja el 2
    svc = ZonapropService(store, client)
    assert svc.watch_save("Belgrano 2 amb", {"operation": "rent", "property_type": "depto", "location": "belgrano",
                                             "currency": "ars", "need": [], "url": None}) == "belgrano-2-amb"
    assert svc.watches() == {"belgrano-2-amb": {"operation": "rent", "property_type": "depto", "location": "belgrano",
                                                "currency": "ars"}}
    first = svc.check_updates()
    assert first["searches"] == [{"name": "belgrano-2-amb", "firstRun": True, "new": []}] and first["priceDrops"] == []
    second = svc.check_updates()
    assert [i["id"] for i in second["searches"][0]["new"]] == ["3"] and second["searches"][0]["firstRun"] is False
    assert [(d["id"], d["before"], d["after"]) for d in second["priceDrops"]] == [("2", 900_000, 810_000)]
    assert svc.watch_remove("belgrano-2-amb") is True and svc.watches() == {} and svc.watch_remove("nope") is False


def test_saved_search_is_validated_capped_and_survives_a_broken_entry(store):
    svc = ZonapropService(store, FakeClient([[page([_rent("1")])] for _ in range(10)]))
    with pytest.raises(ValueError, match="nombre"):
        svc.watch_save("¡¡¡", {"operation": "rent", "location": "belgrano"})
    with pytest.raises(ValueError):
        svc.watch_save("mala", {"operation": "rent", "location": "belgrano", "currency": "btc"})
    assert svc.watches() == {}
    for n in range(svc.MAX_WATCHES):
        svc.watch_save(f"w{n}", {"operation": "rent", "location": "belgrano"})
    with pytest.raises(ValueError, match="tope"):
        svc.watch_save("una-mas", {"operation": "rent", "location": "belgrano"})
    svc.watch_save("w0", {"operation": "rent", "location": "belgrano", "currency": "ars"})  # reemplazar no cuenta
    store.set_config("watch:w1", '{"operation": "rent", "location": "belgrano", "inventado": 1}')
    store.set_config("watch:w2", "no es json")
    out = {s["name"]: s for s in svc.check_updates(pages=lambda rs: 1)["searches"]}
    assert "error" in out["w1"] and "error" in out["w2"] and "new" in out["w0"]  # una rota no frena a las demás


# -- tu punto de referencia (--near) -----------------------------------------------------------------
def test_near_point_is_parsed_strictly():
    from zonaprop import geo

    assert geo.parse_point(" -34.5627, -58.4563 ") == (-34.5627, -58.4563)
    for bad in ("", "obelisco", "-58.4563,-34.5627", "23.6,-102.5", "-34.56", "-34.56,-58.45 r=300m", "1e3,2"):
        with pytest.raises(ValueError, match="lat,lon"):
            geo.parse_point(bad)


def test_search_with_near_reports_straight_line_distance(store):
    far = _rent("2")
    far["postingLocation"]["postingGeolocation"]["geolocation"] = {"latitude": -34.61, "longitude": -58.5}
    nowhere = _rent("3")
    nowhere["postingLocation"]["postingGeolocation"] = None
    svc = ZonapropService(store, FakeClient([[page([_rent("1"), far, nowhere])], [page([_rent("1")])]]))
    rs = svc.resolve(operation="rent", location="belgrano", near="-34.6,-58.5")
    assert rs.key == svc.resolve(operation="rent", location="belgrano").key  # no es un filtro: misma búsqueda
    res = svc.run(rs)
    by_id = {i["id"]: i for i in res["items"]}
    assert res["near"] == {"lat": -34.6, "lon": -58.5}
    assert by_id["1"]["nearM"] == 0 and 1090 <= by_id["2"]["nearM"] <= 1130 and "nearM" not in by_id["3"]
    assert compact(by_id["2"])["nearM"] == by_id["2"]["nearM"] and "nearM" not in compact(by_id["3"])
    plain = svc.run(svc.resolve(operation="rent", location="belgrano"))
    assert "near" not in plain and "nearM" not in plain["items"][0]
    with pytest.raises(ValueError, match="lat,lon"):
        svc.resolve(operation="rent", location="belgrano", near="por ahí")


# -- otros tipos de búsqueda (verificados en vivo el 9/12/2026) ---------------------------------------
def _typed(type_id, op="Alquiler", amount=900_000, currency="$", expenses=0, **kw):
    temporary = op == "Alquiler temporal"
    raw = posting("80", op="Alquiler" if temporary else op, amount=amount, currency=currency,
                  cur_id="1" if currency == "$" else "2", expenses=expenses, **kw)
    raw["realEstateType"] = {"name": "x", "realEstateTypeId": type_id}
    if temporary:
        raw["priceOperationTypes"][0]["operationType"] = {"name": op, "operationTypeId": "4"}
    return raw


def test_missing_expenses_only_matter_for_apartments_for_rent():
    assert "sin_expensas" in normalize(_typed("2"))["flags"]                       # depto en alquiler
    for type_id in ("1", "2001", "5", "4"):                                         # casa, PH, local, oficina
        assert "sin_expensas" not in normalize(_typed(type_id))["flags"]
    temp = normalize(_typed("2", op="Alquiler temporal"), operation_id="4")
    assert temp["operation"] == "temporary_rent" and "sin_expensas" not in temp["flags"]  # suelen estar incluidas
    assert normalize(_typed("2", op="Venta", amount=150_000, currency="USD"))["flags"] == []


def test_expenses_above_rent_are_only_dubious_for_homes():
    assert "expensas_dudosas" in normalize(_typed("2", expenses=2_690_000, amount=2_000_000))["flags"]
    assert "expensas_dudosas" not in normalize(_typed("4", expenses=2_690_000, amount=2_000_000))["flags"]  # oficina grande
    usd_as_ars = normalize(_typed("4", expenses=1_342, amount=5_535, currency="USD"))  # expensas en USD cargadas como ARS
    assert "expensas_dudosas" in usd_as_ars["flags"]


def test_absurd_prices_are_dropped_even_without_a_currency_filter(store):
    one_peso = _typed("5", amount=1)                       # local a $ 1 (caso real)
    one_peso["postingId"] = "81"
    svc = ZonapropService(store, FakeClient([[page([_typed("5"), one_peso])]]))
    res = svc.run(svc.resolve(operation="rent", property_type="local", location="belgrano"))
    assert [i["id"] for i in res["items"]] == ["80"] and res["skippedSuspiciousPrice"] == 1


def test_garages_have_their_own_price_floor():
    garage = normalize(_typed("32", amount=60_000))
    assert garage["propertyType"] == "garage" and not is_suspicious_price(garage)
    assert is_suspicious_price(normalize(_typed("32", amount=500)))
    assert is_suspicious_price(normalize(_typed("2", amount=60_000)))   # un depto a $ 60.000 sigue siendo un error


def test_tampered_saved_searches_cannot_multiply_requests_or_break_the_check(store):
    """La base local es un archivo del usuario: lo que haya en `watch:*` se lee como dato, no como configuración sana."""
    svc = ZonapropService(store, FakeClient([[page([_rent("1")])] for _ in range(40)]))
    svc.watch_save("buena", {"operation": "rent", "location": "belgrano"})
    assert svc.watch_save("x" * 60, {"operation": "rent", "location": "belgrano"}) == "x" * 40
    assert svc.watch_remove("x" * 60) is True              # el mismo nombre largo con que se guardó la quita
    for n in range(300):                                    # plantadas a mano, salteando el tope de watch_save
        store.set_config(f"watch:zz-planted-{n}", '{"operation": "rent", "location": "belgrano"}')
    store.set_config("watch:\x1b]0;titulo\x07", '{"operation": "rent", "location": "belgrano"}')  # secuencia de escape
    store.set_config("watch:aa-anidada", "[" * 100_000 + "]" * 100_000)
    names = list(svc.watches())
    assert len(names) <= svc.MAX_WATCHES and all(re.fullmatch(r"[a-z0-9-]{1,40}", n) for n in names)
    out = svc.check_updates(pages=lambda rs: 1)
    assert len(out["searches"]) <= svc.MAX_WATCHES and len(svc.client.calls) <= svc.MAX_WATCHES
    assert any(s["name"] == "buena" and "new" in s for s in out["searches"])


def test_one_malformed_listing_does_not_abort_a_search_or_the_other_saved_searches(store):
    broken = _rent("9")
    broken["mainFeatures"]["CFT100"] = None                 # caso del review: rompía normalize con AttributeError
    assert normalize(broken)["totalAreaM2"] is None
    svc = ZonapropService(store, FakeClient([[page([broken, _rent("1")])]]))
    assert len(svc.run(svc.resolve(operation="rent", location="belgrano"))["items"]) == 2


# -- bordes de entrada y de datos incompletos -----------------------------------------------------------------
def _learn_orphans(store, *rows):
    """Ubicaciones aprendidas con (location_id, parent_id) a mano: cadenas de padres rotas o circulares."""
    for lid, parent in rows:
        store.db.execute("INSERT INTO locations VALUES (?,?,?,?,?)", (lid.lower(), lid, lid.split("-")[1], lid, parent))
    store.db.commit()


@pytest.mark.parametrize("rows", [
    [("V1-E-777", None)],                                    # el aviso no trajo a su provincia
    [("V1-E-777", "V1-E-778"), ("V1-E-778", "V1-E-777")],    # cadena circular: no tiene que colgar
], ids=["huerfana", "circular"])
def test_unmapped_level_without_province_ancestor_is_an_error(store, rows):
    _learn_orphans(store, *rows)
    s = ZonapropService(store, FakeClient([]))
    assert s._province_ancestor("V1-E-777") is None
    with pytest.raises(Exception, match="No encuentro la provincia que contiene a 'v1-e-777'"):
        s.resolve(location="v1-e-777")


def test_url_pointing_past_page_one_still_starts_from_the_first(store):
    client = PagedClient([posting("1")], total_pages=5)
    s = ZonapropService(store, client)
    rs = s.resolve("/inmuebles-alquiler-capital-federal-pagina-3.html")
    assert rs.filters["province"] == "6" and any("página 3" in n and "desde la 1" in n for n in rs.notes)
    s.run(rs)
    assert client.starts == [1]


def test_area_outside_caba_is_rejected_before_going_to_the_network(store):
    client = FakeClient([])
    s = ZonapropService(store, client)
    with pytest.raises(ValueError, match=r"no cubre ningún barrio que Zonaprop conozca.*no toca ningún barrio de CABA"):
        s.resolve(operation="rent", area="-34.45,-58.30 r=300m")      # en el río: ni un barrio de CABA
    assert client.calls == []


def test_probe_location_field_keeps_trying_after_a_field_the_site_rejects(store):
    from zonaprop.client import ZonapropError
    torre = posting("1")
    torre["postingLocation"]["location"] = {"label": "SUBZONA", "name": "Torre X", "locationId": "V1-E-9",
                                            "parent": copy.deepcopy(LOC_CABA)}

    class Rejects:
        """Los dos primeros campos candidatos dan HTTP 500; `zone` filtra bien."""
        def __init__(self):
            self.calls = []

        def iter_pages(self, filters, max_pages=1, start_page=1, referer_path="/"):
            yield 1, page([torre, posting("2")], total=1000)

        def fetch_page(self, filters, page_n=1, referer_path="/"):
            self.calls.append(dict(filters))
            if "subZone" in filters or "valueZone" in filters:
                raise ZonapropError("HTTP 500: filtro inválido")
            return page([torre], total=5) if filters.get("zone") == "9" else page([torre, posting("2")], total=1000)

    s = ZonapropService(store, Rejects())
    s.run(s.resolve("/inmuebles-venta-capital-federal.html"))
    res = s.probe_location_field("torre-x")
    assert res["field"] == "zone" and store.get_config("field_E") == "zone"
    assert [t["field"] for t in res["tried"][:2]] == ["subZone", "valueZone"]
    assert all("HTTP 500" in t["error"] and "ok" not in t for t in res["tried"][:2])


def test_stored_locations_skip_hierarchy_nodes_without_id_or_name(store):
    it = normalize(posting("1"))
    it["location"]["hierarchy"] = [{"id": "V1-C-1", "name": "Barrio Uno", "level": "C"},
                                   {"id": None, "name": "Sin id"},
                                   {"id": "V1-B-6", "name": "", "level": "B"},         # sin nombre
                                   {"id": "V1-A-1", "name": "Argentina", "level": "A"}]
    store.upsert([it])
    learned = {r["location_id"] for r in store.db.execute("SELECT location_id FROM locations")}
    assert learned == {"V1-C-1", "V1-A-1"}
