"""Servicio: ubicación que sale al sitio, búsquedas guardadas, novedades y diagnóstico."""
import json

import pytest

from zonaprop.client import BlockedError, ZonapropError
from zonaprop.service import ZonapropService
from zonaprop.store import Store

from test_service_rules import Site, ad, pg


@pytest.fixture
def store(tmp_path):
    return Store(str(tmp_path / "m.db"))


@pytest.fixture
def svc(store):
    return ZonapropService(store, Site())


def learn_loc(store, name, location_id, parent=None):
    store.db.execute("INSERT INTO locations VALUES (?,?,?,?,?)",
                     (name.lower().replace(" ", "-"), name, location_id.split("-")[1], location_id, parent))
    store.db.commit()


# -- ubicación: un solo campo por request ----------------------------------------------------------
@pytest.mark.parametrize("location,fld,num", [
    ("capital-federal", "province", "6"), ("Belgrano", "city", "1003652"), ("las-canitas", "zone", "1199839"),
    ("V1-B-6", "province", "6"), ("v1-c-1003694", "city", "1003694"), ("V1-D-12", "zone", "12"),
])
def test_location_resolves_to_exactly_one_field(svc, location, fld, num):
    rs = svc.resolve(operation="rent", location=location)
    located = {k: v for k, v in rs.filters.items() if k in ("province", "city", "zone", "subZone", "valueZone")}
    assert located == {fld: num} and rs.post_filter_location is None and len(rs.scope_names) == 1


def test_explicit_id_is_labelled_in_upper_case_and_static_name_by_its_slug(svc):
    assert svc.resolve(location="v1-c-7").scope_names == ["V1-C-7"]
    assert svc.resolve(location="Belgrano").scope_names == ["belgrano"]


def test_a_second_location_replaces_the_first_instead_of_adding_to_it(svc):
    rs = svc.resolve("https://www.zonaprop.com.ar/departamentos-alquiler-capital-federal.html", location="belgrano")
    assert rs.filters["city"] == "1003652" and "province" not in rs.filters
    rs = svc.resolve("https://www.zonaprop.com.ar/departamentos-alquiler-belgrano.html", location="las-canitas")
    assert rs.filters["zone"] == "1199839" and "city" not in rs.filters


def test_an_unknown_level_in_an_explicit_id_is_looked_up_in_the_learned_locations(store):
    s = ZonapropService(store, Site())
    with pytest.raises(ZonapropError, match="no aprendida"):
        s.resolve(location="V1-E-5")
    call = s.client.calls[0]                  # un solo intento de aprender, leyendo CABA por recientes
    assert call["filters"] == {"province": "6", "sort": "more_recent"} and call["max_pages"] == 8
    with pytest.raises(ZonapropError):
        s.resolve(location="V1-E-5")
    assert len(s.client.calls) == 1


def test_learned_location_uses_the_calibrated_field_when_there_is_one(store, svc):
    learn_loc(store, "Torre X", "V1-E-9", "V1-B-6")
    store.set_config("field_E", "zone")
    rs = svc.resolve(location="torre x")
    assert rs.filters["zone"] == "9" and rs.scope_names == ["Torre X"] and rs.post_filter_location is None
    assert "province" not in rs.filters and rs.notes == []


def test_learned_location_of_a_known_level_does_not_need_calibration(store, svc):
    learn_loc(store, "Villa Rara", "V1-D-77", "V1-C-1")
    rs = svc.resolve(location="villa-rara")
    assert rs.filters["zone"] == "77" and rs.scope_names == ["Villa Rara"] and rs.notes == []


def test_uncalibrated_level_falls_back_to_the_province_and_says_so(store, svc):
    learn_loc(store, "Torre X", "V1-E-9", "V1-D-8")
    learn_loc(store, "Zona 8", "V1-D-8", "V1-C-7")
    learn_loc(store, "Barrio 7", "V1-C-7", "V1-B-25")
    learn_loc(store, "Provincia", "V1-B-25")
    rs = svc.resolve(location="torre-x")
    assert rs.filters["province"] == "25" and "zone" not in rs.filters and rs.post_filter_location == "V1-E-9"
    assert rs.scope_names == ["Torre X"]
    assert "probe-location torre-x" in rs.notes[0] and "Torre X" in rs.notes[0] and "Nivel de ubicación E" in rs.notes[0]


def test_province_ancestor_is_itself_for_a_province_and_none_without_chain(store, svc):
    learn_loc(store, "Solo", "V1-E-1")
    assert svc._province_ancestor("V1-B-6") == "V1-B-6"
    assert svc._province_ancestor("V1-E-1") is None
    assert svc._province_ancestor("V1-E-404") is None          # ni siquiera está aprendida


def test_ambiguous_slug_lists_each_candidate_with_its_parent_and_id(store, svc):
    learn_loc(store, "Centro", "V1-C-1", "V1-B-6")
    learn_loc(store, "Centro", "V1-C-2", "V1-B-25")
    learn_loc(store, "Capital", "V1-B-6")
    with pytest.raises(ZonapropError) as e:
        svc.resolve(location="centro")
    msg = str(e.value)
    assert "'centro' es ambiguo" in msg and "Centro en Capital = V1-C-1; Centro en ? = V1-C-2" in msg


def test_ambiguous_slug_lists_at_most_eight_candidates(store, svc):
    for n in range(10):
        learn_loc(store, "Centro", f"V1-C-{n}")
    with pytest.raises(ZonapropError) as e:
        svc.resolve(location="centro")
    assert str(e.value).count(" = V1-C-") == 8


def test_auto_learn_stops_reading_once_the_location_is_found(store):
    saavedra = ad("1")
    saavedra["postingLocation"]["location"].update(name="Saavedra", locationId="V1-C-1003700")
    s = ZonapropService(store, Site(pg([saavedra], last=False), pg([ad("2")])))
    rs = s.resolve(location="saavedra")
    assert rs.filters["city"] == "1003700" and store.get("1") is not None and store.get("2") is None
    assert len(rs.notes) == 1 and "'saavedra' no estaba en la base" in rs.notes[0]


def test_learn_stops_when_the_location_shows_up_and_keeps_only_complete_listings(store):
    page1 = pg([ad("1"), ad("2", title="")], last=False)
    other = ad("3")
    other["postingLocation"]["location"].update(name="Saavedra", locationId="V1-C-1003700")
    s = ZonapropService(store, Site(page1, pg([other]), pg([ad("4")])))
    assert s.learn({"province": "6"}, 3, stop_when="saavedra") == 2
    assert store.get("1") is not None and store.get("2") is None and store.get("3") is not None and store.get("4") is None
    assert store.find_location("saavedra")[0]["location_id"] == "V1-C-1003700"


def learn_progress(store, pages, stop_when=None):
    seen = []
    s = ZonapropService(store, Site(*pages), on_progress=lambda *a: seen.append(a))
    s.learn({"province": "6"}, 3, stop_when=stop_when)
    return seen


def test_learn_progress_shrinks_the_budget_when_it_finds_what_it_was_after(store):
    other = ad("3")
    other["postingLocation"]["location"].update(name="Saavedra", locationId="V1-C-1003700")
    seen = learn_progress(store, [pg([ad("1")], last=False), pg([other]), pg([ad("4")])], stop_when="saavedra")
    assert [a[1:] for a in seen] == [("aprendiendo 'saavedra' · pág 1/3", 0, 3), ("aprendiendo 'saavedra' · pág 2/3", 1, 3),
                                     ("aprendiendo 'saavedra' · pág 2/2", 2, 2), ("", 0, 0)]
    assert seen[0][0] == "aprendiendo 'saavedra' (hasta 3 pág.)…" and seen[-1][0] is None
    assert seen[1][0] == "[aprendiendo 'saavedra'] pág 1/3 · 1 avisos"


def test_learn_progress_ends_early_on_an_empty_page_and_names_the_task(store):
    seen = learn_progress(store, [pg([ad("1")], last=False), pg([], last=False), pg([ad("4")])])
    assert [a[1:] for a in seen] == [("aprendiendo ubicaciones · pág 1/3", 0, 3), ("aprendiendo ubicaciones · pág 2/3", 1, 3),
                                     ("aprendiendo ubicaciones · pág 2/2", 2, 2), ("aprendiendo ubicaciones · pág 3/3", 3, 3),
                                     ("", 0, 0)]
    assert seen[0][0] == "aprendiendo ubicaciones (hasta 3 pág.)…"


@pytest.mark.parametrize("stop_when", [None, "no-existe"])
def test_learn_reads_every_page_when_it_has_nothing_to_wait_for(store, stop_when):
    s = ZonapropService(store, Site(pg([ad("1")], last=False), pg([ad("2")], last=False), pg([ad("3")])))
    assert s.learn({"province": "6"}, 2, stop_when=stop_when) == 2
    assert store.get("2") is not None and store.get("3") is None


# -- filtros que salen al sitio ---------------------------------------------------------------------
def test_search_filters_map_to_the_body_the_site_expects(svc):
    rs = svc.resolve(operation="Alquiler", property_type="Departamento", location="belgrano", price_min=1, price_max=2,
                     currency="ars", rooms_min=3, rooms_max=4, m2_min=5, m2_max=6, bedrooms_min=7, bedrooms_max=8,
                     bathrooms_min=9, garages_min=10, expenses_max=11, room_types=["balcon", "cocina"])
    assert rs.filters == {
        "tipoDeOperacion": "2", "tipoDePropiedad": "2", "city": "1003652", "preciomin": 1, "preciomax": 2, "moneda": "1",
        "ambientesminimo": 3, "ambientesmaximo": 4, "metroscuadradomin": 5, "metroscuadradomax": 6,
        "habitacionesminimo": 7, "habitacionesmaximo": 8, "banos": 9, "garages": 10, "expensasmaximo": 11,
        "roomType": "1000100,1000133", "sort": "more_recent"}
    assert (rs.m2_min, rs.m2_max, rs.expenses_max, rs.strict_currency) == (5, 6, 11, "ARS")


@pytest.mark.parametrize("value,code", [("Venta", "1"), ("rent", "2"), ("ALQUILER", "2"), ("alquiler temporal", "4"),
                                       ("temporary_rent", "4"), ("temporary rent", "4"), ("any", "")])
def test_operation_aliases(svc, value, code):
    assert svc.resolve(operation=value).filters["tipoDeOperacion"] == code


@pytest.mark.parametrize("value,local", [("price_asc", "price_asc"), ("Price Asc", "price_asc"), ("price-desc", "price_desc"),
                                        ("newest", "more_recent"), ("more recent", "more_recent"), ("relevance", "relevance")])
def test_sort_aliases_only_choose_the_local_order(svc, value, local):
    rs = svc.resolve(operation="rent", sort=value)
    assert rs.local_sort == local and rs.filters["sort"] == "more_recent"


@pytest.mark.parametrize("value,code", [("Casa", "1"), ("depto", "2"), ("Local Comercial", "5"), ("galpón", "8"),
                                       ("terreno", "26"), ("todos", "")])
def test_property_type_aliases(svc, value, code):
    assert svc.resolve(property_type=value).filters["tipoDePropiedad"] == code


@pytest.mark.parametrize("kw,word", [({"operation": "trueque"}, "operation"), ({"property_type": "castillo"}, "property_type"),
                                    ({"currency": "euros"}, "currency"), ({"sort": "random"}, "sort"),
                                    ({"room_types": ["jacuzzi"]}, "room_type"), ({"usage": "mixto"}, "usage")])
def test_unknown_values_are_rejected_with_the_value_and_the_valid_ones(svc, kw, word):
    value = next(iter(kw.values()))
    with pytest.raises(ValueError, match=f"^{word} inválido") as e:
        svc.resolve(**kw)
    assert (value if isinstance(value, str) else value[0]) in str(e.value) and "Válidos: " in str(e.value)


def test_long_invalid_values_are_cut_in_the_error_and_the_valid_ones_are_listed(svc):
    with pytest.raises(ValueError) as e:
        svc.resolve(operation="x" * 100)
    assert "x" * 40 in str(e.value) and "x" * 41 not in str(e.value) and "alquiler, alquiler-temporal, any, rent" in str(e.value)
    with pytest.raises(ValueError) as e:
        svc.resolve(need=["y" * 100])
    assert "y" * 40 in str(e.value) and "y" * 41 not in str(e.value)


@pytest.mark.parametrize("kw,moneda,strict", [
    ({"operation": "sale", "price_max": 9}, "2", "USD"),          # venta en dólares
    ({"operation": "rent", "price_min": 9}, "1", "ARS"),          # alquiler en pesos
    ({"price_max": 9}, "1", "ARS"),                                # sin operación: pesos
    ({"operation": "sale", "total_max": 9}, "2", "USD"),
    ({"operation": "sale", "price_max": 9, "currency": "ars"}, "1", "ARS"),
    ({"operation": "rent", "price_max": 9, "currency": "dolares"}, "2", "USD"),
])
def test_currency_defaults_to_the_operations_usual_one_when_there_is_a_price_bound(svc, kw, moneda, strict):
    rs = svc.resolve(**kw)
    assert rs.filters["moneda"] == moneda and rs.strict_currency == strict


def test_no_price_bound_means_no_currency_guessing_and_no_strictness(svc):
    rs = svc.resolve(operation="sale", rooms_min=2)
    assert "moneda" not in rs.filters and rs.strict_currency is None and rs.notes == []
    assert svc.resolve(operation="sale", price_max=1).notes == ["Moneda no indicada: asumo USD para venta y ARS para alquiler."]
    assert svc.resolve(operation="sale", price_max=1, currency="usd").notes == []


def test_total_budget_is_sent_as_the_price_cap_unless_there_is_one(svc):
    assert svc.resolve(operation="rent", total_max=500).filters["preciomax"] == 500
    assert svc.resolve(operation="rent", total_max=500, price_max=300).filters["preciomax"] == 300
    assert svc.resolve(operation="rent", total_max=0).filters["preciomax"] == 0


@pytest.mark.parametrize("kw,filters_type,want,notes", [
    ({"usage": "habitacional"}, "2", {}, 1),                       # sin tipo: departamentos
    ({"usage": "vivienda", "property_type": "casa"}, "1", {}, 0),
    ({"usage": "profesional", "property_type": "depto"}, "2", {"apto_profesional": "si"}, 0),
    ({"usage": "apto-profesional", "property_type": "oficina"}, "4", {}, 0),
    ({"usage": "profesional"}, None, {"apto_profesional": "si"}, 0),
    ({"usage": "comercial"}, None, {}, 1),
    ({"usage": "comercial", "property_type": "local"}, "5", {}, 0),
])
def test_usage_adjusts_the_search(svc, kw, filters_type, want, notes):
    rs = svc.resolve(operation="rent", **kw)
    assert rs.filters.get("tipoDePropiedad") == filters_type and rs.want == want and len(rs.notes) == notes


def test_usage_notes_tell_the_user_what_was_assumed(svc):
    assert svc.resolve(usage="habitacional").notes == [
        "Uso habitacional sin tipo indicado: busco departamentos (podés pedir casa o ph)."]
    assert svc.resolve(usage="comercial").notes == [
        "Uso comercial sin tipo específico: incluí todos los inmuebles; "
        "podés acotar con property_type (local, oficina, galpon, deposito, consultorio)."]


def test_usage_sees_the_type_that_came_in_the_url(svc):
    rs = svc.resolve("https://www.zonaprop.com.ar/casas-alquiler-capital-federal.html", usage="habitacional")
    assert rs.filters["tipoDePropiedad"] == "1" and rs.notes == []


def test_attribute_modes_have_precedence_need_over_exclude_over_avoid_no(svc):
    rs = svc.resolve(avoid_no=["mascotas", "balcon", "amoblado"], exclude=["balcon", "amoblado"], need=["amoblado", "cochera"])
    assert rs.want == {"mascotas": "no_descartar", "balcon": "no_confirmado", "amoblado": "si", "cochera": "si"}
    assert svc.resolve(need=["Apto Profesional"]).want == {"apto_profesional": "si"}
    with pytest.raises(ValueError, match="atributo inválido") as e:
        svc.resolve(need=["piscina-con-olas"])
    assert "piscina-con-olas" in str(e.value) and "balcon" in str(e.value)


def test_search_key_depends_on_what_is_asked_not_on_how_it_was_written(svc):
    base = svc.resolve(operation="rent", location="belgrano", total_max=900)
    assert base.key == svc.resolve(operation="Alquiler", location="Belgrano", total_max=900).key
    for other in ({"total_max": 901}, {"need": ["balcon"]}, {"location": "palermo"}, {"operation": "sale"}):
        assert svc.resolve(**{"operation": "rent", "location": "belgrano", "total_max": 900, **other}).key != base.key


def test_the_sort_in_a_url_orders_locally_and_an_explicit_sort_wins(svc):
    url = "https://www.zonaprop.com.ar/departamentos-alquiler-capital-federal-orden-precio-ascendente.html"
    rs = svc.resolve(url)
    assert rs.local_sort == "price_asc" and rs.filters["sort"] == "more_recent"
    assert svc.resolve(url, sort="price_desc").local_sort == "price_desc"
    assert svc.resolve("https://www.zonaprop.com.ar/departamentos-alquiler-capital-federal.html").local_sort is None


def test_area_and_location_exclude_each_other_in_either_order(svc):
    with pytest.raises(ValueError, match="no las dos"):
        svc.resolve("https://www.zonaprop.com.ar/departamentos-alquiler-belgrano.html", area="belgrano")
    with pytest.raises(ValueError, match="no las dos"):
        svc.resolve(location="capital-federal", area="belgrano")


def test_area_resolves_to_zones_and_names_and_notes_what_it_does(svc):
    rs = svc.resolve(operation="rent", area="belgrano")
    assert rs.area is not None and rs.scope_fields and len(rs.scope_fields) == len(rs.scope_names)
    assert ("city", "1003652") in rs.scope_fields and "Belgrano" in " ".join(rs.scope_names)
    assert any("polígono oficial" in n and f"{len(rs.scope_fields)} zona(s)" in n for n in rs.notes)
    assert len(rs.notes) == len(set(rs.notes))


def test_area_adds_its_notes_to_the_ones_already_there(svc):
    rs = svc.resolve(operation="rent", price_max=1, area="belgrano")
    assert rs.notes[0].startswith("Moneda no indicada") and any("polígono oficial" in n for n in rs.notes[1:])


@pytest.mark.parametrize("page_n", [2, 4])
def test_a_url_page_past_the_first_is_noted(svc, page_n):
    rs = svc.resolve(f"https://www.zonaprop.com.ar/departamentos-alquiler-capital-federal-pagina-{page_n}.html")
    assert rs.notes == [f"La URL apunta a la página {page_n}; arranco desde la 1."]
    assert svc.resolve("https://www.zonaprop.com.ar/departamentos-alquiler-capital-federal-pagina-1.html").notes == []


# -- búsquedas guardadas ---------------------------------------------------------------------------
def test_saved_name_is_slugged_cut_to_forty_and_must_have_content(svc):
    assert svc.watch_save("Mi Búsqueda Ñandú!", {"operation": "rent"}) == "mi-busqueda-nandu"
    assert svc.watch_save("a" * 50, {"operation": "rent"}) == "a" * 40
    for bad in ("", "!!!", None):
        with pytest.raises(ValueError, match="nombre inválido"):
            svc.watch_save(bad, {"operation": "rent"})


def test_saved_params_drop_only_empty_values_and_keep_zero(svc, store):
    svc.watch_save("x", {"operation": "rent", "price_min": 0, "need": [], "url": "", "location": None, "area": ()})
    assert json.loads(store.get_config("watch:x")) == {"operation": "rent", "price_min": 0}


def test_saved_params_keep_accents_readable(svc, store):
    svc.watch_save("g", {"property_type": "galpón"})
    assert store.get_config("watch:g") == '{"property_type": "galpón"}'


def test_invalid_filters_are_rejected_when_saving_not_when_checking(svc, store):
    with pytest.raises(ValueError, match="operation"):
        svc.watch_save("mala", {"operation": "trueque"})
    with pytest.raises(TypeError):
        svc.watch_save("mala", {"nope": 1})
    assert store.config_prefix("watch:") == {}


def test_saved_searches_are_capped_at_ten_but_an_existing_one_can_be_replaced(svc):
    for n in range(10):
        svc.watch_save(f"s{n}", {"operation": "rent"})
    with pytest.raises(ValueError, match="tope de 10"):
        svc.watch_save("s10", {"operation": "rent"})
    assert svc.watch_save("s3", {"operation": "sale"}) == "s3" and svc.watches()["s3"] == {"operation": "sale"}
    assert len(svc.watches()) == 10


def test_watches_lists_only_well_formed_names_up_to_the_cap_and_keeps_unreadable_text(svc, store):
    for n in range(12):
        store.set_config(f"watch:w{n:02d}", json.dumps({"operation": "rent"}))
    store.set_config("watch:Mala Clave", "{}")
    store.set_config("watch:" + "z" * 41, "{}")
    assert list(svc.watches()) == [f"w{n:02d}" for n in range(10)]
    for name in [f"w{n:02d}" for n in range(12)]:
        store.del_config(f"watch:{name}")
    store.set_config("watch:roto", "no es json{")
    store.set_config("watch:hondo", "[" * 100_000)
    store.set_config("watch:" + "y" * 40, "{}")
    assert svc.watches() == {"hondo": "[" * 100_000, "roto": "no es json{", "y" * 40: {}}


def test_watch_remove_uses_the_same_name_normalisation_as_save(svc):
    svc.watch_save("Mi Búsqueda", {"operation": "rent"})
    assert svc.watch_remove("Mi Búsqueda") is True and svc.watch_remove("mi-busqueda") is False
    assert svc.watch_remove(None) is False
    svc.watch_save("xxxx", {"operation": "rent"})
    assert svc.watch_remove(None) is False and svc.watch_remove("") is False and "xxxx" in svc.watches()
    svc.watch_save("b" * 40, {"operation": "rent"})
    assert svc.watch_remove("b" * 60) is True


# -- novedades y bajas de precio -------------------------------------------------------------------
@pytest.fixture
def clock(monkeypatch):
    t = ["2026-12-01T10:00:00+00:00"]
    for target in ("zonaprop.store.now", "zonaprop.service.now"):
        monkeypatch.setattr(target, lambda: t[0])
    return t


def test_price_drops_are_only_the_ones_detected_in_this_check(store, clock):
    s = ZonapropService(store, Site(pg([ad("1", amount=900_000)])))
    s.watch_save("a", {"operation": "rent"})
    assert s.check_updates()["priceDrops"] == []
    clock[0] = "2026-12-02T10:00:00+00:00"
    s.client.pages = (pg([ad("1", amount=800_000)]),)
    drops = s.check_updates()["priceDrops"]
    assert [(d["id"], d["before"], d["after"]) for d in drops] == [("1", 900_000, 800_000)]
    clock[0] = "2026-12-03T10:00:00+00:00"
    assert s.check_updates()["priceDrops"] == []             # la baja de ayer ya se avisó


class Flaky(Site):
    """Falla la 1ª consulta con el error dado y después sirve lo normal."""

    def __init__(self, error, *pages):
        super().__init__(*pages)
        self.error = error

    def iter_pages(self, filters, **kw):
        if not self.calls:
            self.calls.append(dict(filters))
            raise self.error
        yield from super().iter_pages(filters, **kw)


@pytest.mark.parametrize("error,message", [
    (ZonapropError("HTTP 500 raro"), "HTTP 500 raro"), (ZonapropError(), "ZonapropError"), (KeyError(), "KeyError"),
])
def test_a_failing_search_is_reported_by_name_and_does_not_stop_the_others(store, error, message):
    s = ZonapropService(store, Flaky(error, pg([ad("1")])))
    s.watch_save("a-rota", {"operation": "rent"})
    s.watch_save("b-sana", {"operation": "sale"})
    res = s.check_updates()["searches"]
    assert res == [{"name": "a-rota", "error": message}, {"name": "b-sana", "firstRun": True, "new": []}]


def test_unreadable_or_stale_saved_entries_are_errors_not_crashes(store):
    s = ZonapropService(store, Site(pg([ad("1")])))
    store.set_config("watch:aa-texto", "no es json{")
    store.set_config("watch:bb-lista", "[1]")
    store.set_config("watch:cc-vieja", json.dumps({"operation": "trueque"}))
    store.set_config("watch:dd-rara", json.dumps({"campo_que_no_existe": 1}))
    store.set_config("watch:ee-ok", json.dumps({"operation": "rent"}))
    res = {r["name"]: r for r in s.check_updates()["searches"]}
    assert res["aa-texto"]["error"] == "la búsqueda guardada no se puede leer"
    assert res["bb-lista"]["error"] == "la búsqueda guardada no se puede leer"
    assert "operation" in res["cc-vieja"]["error"] and "campo_que_no_existe" in res["dd-rara"]["error"]
    assert res["ee-ok"] == {"name": "ee-ok", "firstRun": True, "new": []}


def test_check_updates_reads_three_pages_by_default_and_what_the_caller_decides(store):
    s = ZonapropService(store, Site(*[pg([ad(str(n))], last=False) for n in range(9)]))
    s.watch_save("a", {"operation": "rent"})
    s.check_updates()
    assert s.client.calls[-1]["max_pages"] == 3
    s.check_updates(pages=lambda rs: 7)
    assert s.client.calls[-1]["max_pages"] == 7
    seen = []
    s.check_updates(pages=lambda rs: seen.append(rs) or 2)
    assert seen[0].filters["tipoDeOperacion"] == "2" and s.client.calls[-1]["max_pages"] == 2


def test_check_updates_returns_each_search_with_its_new_listings_in_name_order(store):
    s = ZonapropService(store, Site(pg([ad("1")])))
    s.watch_save("zeta", {"operation": "rent"})
    s.watch_save("alfa", {"operation": "rent", "price_max": 2_000_000})
    first = s.check_updates()["searches"]
    assert [r["name"] for r in first] == ["alfa", "zeta"] and all(r["firstRun"] for r in first)
    s.client.pages = (pg([ad("2"), ad("1")]),)
    second = s.check_updates()["searches"]
    assert [(r["name"], r["firstRun"], [i["id"] for i in r["new"]]) for r in second] == [
        ("alfa", False, ["2"]), ("zeta", False, ["2"])]


# -- diagnóstico -----------------------------------------------------------------------------------
class Probe:
    def __init__(self, data=None, error=None):
        self.data, self.error, self.calls = data, error, []

    def fetch_page(self, filters, page_n=1, referer_path="/"):
        self.calls.append((dict(filters), page_n, referer_path))
        if self.error:
            raise self.error
        return self.data


def test_probe_reports_total_and_a_sample_of_the_first_listing(store):
    c = Probe(pg([ad("7", title="Depto de prueba"), ad("8")], total=1234))
    res = ZonapropService(store, c).probe()
    assert c.calls == [({"tipoDeOperacion": "2", "province": "6"}, 1, "/inmuebles-alquiler-capital-federal.html")]
    assert res["ok"] is True and res["total"] == 1234 and set(res) == {"ok", "total", "sample"}
    assert set(res["sample"]) == {"id", "title", "price", "url"}
    assert res["sample"]["id"] == "7" and res["sample"]["title"] == "Depto de prueba"
    assert res["sample"]["price"]["amount"] == 800_000 and res["sample"]["url"].endswith("-7.html")


def test_probe_without_listings_or_paging_still_answers(store):
    assert ZonapropService(store, Probe(pg([]))).probe() == {"ok": True, "total": 0, "sample": None}
    assert ZonapropService(store, Probe({"listPostings": [], "paging": None})).probe()["total"] is None


def test_probe_tells_a_block_apart_from_any_other_failure(store):
    assert ZonapropService(store, Probe(error=BlockedError("Cloudflare"))).probe() == {
        "ok": False, "blocked": True, "error": "Cloudflare"}
    assert ZonapropService(store, Probe(error=OSError("sin red"))).probe() == {
        "ok": False, "blocked": False, "error": "OSError: sin red"}


class ByField:
    """fetch_page de la calibración: la provincia entera tiene `base` avisos y cada campo responde lo que se le dijo."""

    def __init__(self, answers, base=1000):
        self.answers, self.base, self.calls = answers, base, []

    def fetch_page(self, filters, page_n=1, referer_path="/"):
        self.calls.append((dict(filters), page_n))
        fld = next((f for f in ("subZone", "valueZone", "zone", "city") if f in filters), None)
        if fld is None:
            return pg([ad("0")], total=self.base)
        answer = self.answers[fld]
        if isinstance(answer, Exception):
            raise answer
        return answer


def in_torre(pid):
    p = ad(pid)
    p["postingLocation"]["location"] = {"label": "SUBZONA", "name": "Torre X", "locationId": "V1-E-9",
                                        "parent": {"label": "CIUDAD", "name": "Capital", "locationId": "V1-B-6",
                                                   "parent": None}}
    return p


def calibrator(store, answers, base=1000):
    learn_loc(store, "Torre X", "V1-E-9", "V1-B-6")
    learn_loc(store, "Capital", "V1-B-6")
    return ZonapropService(store, ByField(answers, base))


def test_calibration_takes_the_first_field_whose_results_all_belong_to_the_location(store):
    s = calibrator(store, {
        "subZone": pg([in_torre("1")], total=1000),                     # no achica el total: el campo se ignora
        "valueZone": pg([in_torre("1"), ad("2")], total=5),              # achica, pero trae avisos de otro lado
        "zone": pg([in_torre("1"), in_torre("2")], total=5),
        "city": pg([in_torre("3")], total=5)})
    res = s.probe_location_field("torre-x")
    assert res == {"level": "E", "field": "zone", "provinceTotal": 1000, "tried": [
        {"field": "subZone", "total": 1000, "matching": "1/1", "ok": False},
        {"field": "valueZone", "total": 5, "matching": "1/2", "ok": False},
        {"field": "zone", "total": 5, "matching": "2/2", "ok": True}]}
    assert s.store.get_config("field_E") == "zone"
    calls = [c[0] for c in s.client.calls]
    assert calls == [{"tipoDeOperacion": "", "province": "6"}, {"tipoDeOperacion": "", "subZone": "9"},
                     {"tipoDeOperacion": "", "valueZone": "9"}, {"tipoDeOperacion": "", "zone": "9"}]
    assert all(page_n == 1 for _, page_n in s.client.calls)


def test_calibration_progress_counts_the_candidate_fields(store):
    seen = []
    s = calibrator(store, {"subZone": pg([in_torre("1")], total=1000), "valueZone": pg([in_torre("1")], total=5)})
    s.on_progress = lambda *a: seen.append(a)
    s.probe_location_field("torre-x")
    assert [a[1:] for a in seen] == [("calibrando 'torre-x'", 0, 4), ("calibrando 'torre-x'", 1, 4),
                                     ("calibrando 'torre-x'", 2, 4), ("", 0, 0)]
    assert seen[0][0] == "calibrando 'torre-x' (4 campos)…" and seen[2][0] == "probando campo valueZone (2/4)…"


def test_probe_progress_is_one_step(store):
    seen = []
    ZonapropService(store, Probe(pg([])), on_progress=lambda *a: seen.append(a)).probe()
    assert seen == [(None, "probe · verificando endpoint", 0, 1), (None, "", 0, 0)]


def test_calibration_that_finds_nothing_reports_every_attempt_and_stores_nothing(store):
    s = calibrator(store, {
        "subZone": pg([], total=0),                                      # vacío no prueba nada
        "valueZone": ZonapropError("HTTP 500"),
        "zone": pg([in_torre("1")], total=999),                          # justo debajo del total: sí achica...
        "city": pg([ad("2")], total=3)}, base=999)                      # ...y este no trae lo que corresponde
    res = s.probe_location_field("torre-x")
    assert res["field"] is None and res["level"] == "E" and res["provinceTotal"] == 999
    assert res["tried"] == [{"field": "subZone", "total": 0, "matching": "0/0", "ok": False},
                            {"field": "valueZone", "error": "HTTP 500"},
                            {"field": "zone", "total": 999, "matching": "1/1", "ok": False},
                            {"field": "city", "total": 3, "matching": "0/1", "ok": False}]
    assert "lado cliente" in res["note"] and s.store.get_config("field_E") is None


def test_calibration_accepts_a_total_one_below_the_provinces(store):
    s = calibrator(store, {"subZone": pg([in_torre("1")], total=999)}, base=1000)
    assert s.probe_location_field("torre-x")["field"] == "subZone"


def test_calibration_of_a_location_without_known_province_asks_the_whole_site(store):
    learn_loc(store, "Torre X", "V1-E-9")
    s = ZonapropService(store, ByField({"subZone": pg([in_torre("1")], total=5)}))
    s.probe_location_field("torre-x")
    assert s.client.calls[0][0] == {"tipoDeOperacion": "", "province": None}


def test_calibration_of_a_verified_level_is_a_lookup_and_unknown_slug_is_an_error(store):
    learn_loc(store, "Villa Rara", "V1-D-77", "V1-C-1")
    s = ZonapropService(store, ByField({}))
    res = s.probe_location_field("villa-rara")
    assert res["level"] == "D" and res["field"] == "zone" and "no hace falta calibrar" in res["note"]
    assert s.client.calls == []
    with pytest.raises(ZonapropError, match="inexistente"):
        s.probe_location_field("inexistente")
