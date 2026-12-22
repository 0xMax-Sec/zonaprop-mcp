"""Reglas del servicio: qué avisos se descartan y por qué contador, cobertura, duplicados y orden."""
import pytest

from zonaprop.normalize import normalize
from zonaprop.service import ZonapropService, mark_duplicates, sort_items
from zonaprop.store import Store

from test_zonaprop import posting


def ad(pid, amount=800_000, currency="ARS", exp=100_000, m2=50, title="Depto 2 amb", desc=None):
    """Aviso de alquiler (o venta si la moneda es USD) con los datos que miran las reglas."""
    p = posting(pid, op="Alquiler" if currency == "ARS" else "Venta", amount=amount,
                currency="$" if currency == "ARS" else "USD", cur_id="1" if currency == "ARS" else "2", expenses=exp)
    p["title"] = title
    if desc:
        p["description"] = desc
    feats = p["mainFeatures"]
    if m2 is None:
        del feats["CFT100"], feats["CFT101"]
    else:
        feats["CFT101"]["value"] = str(m2)
    return p


class Site:
    """Cliente simulado: sirve las páginas dadas en cada consulta y registra con qué se lo llamó."""

    def __init__(self, *pages):
        self.pages, self.calls = pages, []

    def iter_pages(self, filters, max_pages=1, start_page=1, referer_path="/"):
        self.calls.append({"filters": dict(filters), "max_pages": max_pages, "start_page": start_page,
                           "referer": referer_path})
        yield from enumerate(self.pages[:max_pages], start=start_page)


def pg(postings, total=None, total_pages=1, last=True):
    return {"listPostings": postings, "paging": {"total": len(postings) if total is None else total,
                                                 "totalPages": total_pages, "lastPage": last}}


@pytest.fixture
def make(tmp_path):
    def _make(*pages):
        return ZonapropService(Store(str(tmp_path / "r.db")), Site(*pages))
    return _make


@pytest.fixture
def svc(make):
    return make()


# -- qué se descarta y con qué contador ------------------------------------------------------------
def test_each_discard_rule_has_its_own_counter(make):
    on_request = ad("j", amount=0, currency="USD")
    on_request["priceOperationTypes"][0]["prices"][0]["amount"] = None
    s = make(pg([
        ad("a"), ad("a"),                                         # el repetido no cuenta dos veces
        ad("b", currency="USD", amount=700),                      # otra moneda
        ad("c", amount=99_999),                                   # precio absurdo (< piso de alquiler)
        ad("d", title="Alquilo habitación"),                      # no es un depto
        ad("e", amount=950_000),                                  # 950k + 100k de expensas > 1M
        ad("f", m2=10),                                           # menos de 20 m²
        ad("g", amount=500_000, exp=0),                           # se queda, pero sin expensas: presupuesto sin verificar
        ad("h", title=""),                                        # incompleto: ni se cuenta
    ]))
    rs = s.resolve(operation="rent", property_type="depto", currency="ars", total_max=1_000_000, m2_min=20)
    res = s.run(rs)
    assert [i["id"] for i in res["items"]] == ["a", "g"]
    assert (res["skippedOtherCurrency"], res["skippedSuspiciousPrice"], res["skippedNotRequested"]) == (1, 1, 1)
    assert (res["skippedBudget"], res["skippedByM2"], res["unverifiedBudget"]) == (1, 1, 1)
    assert res["returned"] == 2 and res["possibleDuplicates"] == 0


def test_optional_counters_only_appear_when_their_filter_was_asked(make):
    res = make(pg([ad("a")])).run(make().resolve(operation="rent"))
    assert not {"skippedBudget", "unverifiedBudget", "skippedByM2", "skippedByAttributes", "want", "near", "area"} & set(res)
    s = make(pg([ad("a")]))
    res = s.run(s.resolve(operation="rent", m2_max=0, need=["amoblado"], near="-34.6,-58.4"))
    assert res["skippedByM2"] == 1 and res["skippedByAttributes"] == 0 and res["want"] == {"amoblado": "si"}
    assert res["near"] == {"lat": -34.6, "lon": -58.4}


def test_zero_bounds_are_still_bounds(make):
    s = make(pg([ad("a")]))
    res = s.run(s.resolve(operation="rent", total_max=0))   # tope 0: nada entra, y el contador aparece en 0 ó más
    assert res["items"] == [] and res["skippedBudget"] == 1


def test_attributes_filter_counts_and_site_filter_counts_as_confirmed(make):
    s = make(pg([ad("a", desc="Hermoso, amoblado."), ad("b")]))
    res = s.run(s.resolve(operation="rent", need=["amoblado"]))
    assert [i["id"] for i in res["items"]] == ["a"] and res["skippedByAttributes"] == 1
    assert res["items"][0]["attributes"]["amoblado"]["value"] == "si"
    # lo que el sitio ya filtró (balcón por room_types) no se le vuelve a exigir al texto
    s = make(pg([ad("a")]))
    res = s.run(s.resolve(operation="rent", need=["balcon"], room_types=["balcon"]))
    assert [i["id"] for i in res["items"]] == ["a"]
    res = s.run(s.resolve(operation="rent", need=["balcon"], room_types=["cocina"]))
    assert res["items"] == [] and res["skippedByAttributes"] == 1


def test_attributes_are_read_from_the_title_too(make):
    s = make(pg([ad("a", title="Depto amoblado en Belgrano"), ad("b")]))
    res = s.run(s.resolve(operation="rent", need=["amoblado"]))
    assert [i["id"] for i in res["items"]] == ["a"]


def test_site_filter_is_recognised_among_several_room_types(make):
    s = make(pg([ad("a")]))
    res = s.run(s.resolve(operation="rent", need=["balcon"], room_types=["cocina", "balcon"]))
    assert [i["id"] for i in res["items"]] == ["a"]


def test_kept_items_carry_attributes_and_conditions(make):
    s = make(pg([ad("a", desc="Contrato de 24 meses. Ajuste trimestral por IPC.")]))
    it = s.run(s.resolve(operation="rent"))["items"][0]
    assert "balcon" in it["attributes"] and it["conditions"]["contrato_meses"] == 24 and it["conditions"]["ajuste_meses"] == 3


def test_incomplete_and_repeated_ids_are_not_counted(make):
    s = make(pg([ad("a", currency="USD", amount=700), ad("a", currency="USD", amount=700), ad("b", title="")]))
    res = s.run(s.resolve(operation="rent", currency="ars", price_max=900_000))
    assert res["skippedOtherCurrency"] == 1 and res["returned"] == 0


def test_other_location_listings_are_neither_kept_nor_counted_as_discards(make):
    here = ad("1", currency="USD", amount=700)
    here["postingLocation"]["location"]["locationId"] = "V1-E-999"
    other = ad("2", currency="USD", amount=700)
    s = make(pg([here, other]))
    rs = s.resolve(operation="rent", currency="ars", price_max=900_000)
    rs.post_filter_location = "V1-E-999"
    res = s.run(rs)
    assert res["skippedOtherCurrency"] == 1 and res["returned"] == 0
    # el de otra ubicación no queda "visto": si vuelve desde otra consulta, se evalúa
    seen = {"seen": set(), "items": [], "skipped": {"currency": 0}}
    ZonapropService._accept(rs, normalize(other), seen)
    assert seen["seen"] == set()


def test_max_items_stops_reading(make):
    s = make(pg([ad("1"), ad("2"), ad("3")], last=False), pg([ad("4")]))
    res = s.run(s.resolve(operation="rent"), max_pages=2, max_items=2)
    assert [i["id"] for i in res["items"]] == ["1", "2"] and res["pagesRead"] == 1
    assert res["coverage"]["complete"] is False


def test_rejected_budget_item_is_dropped_but_item_on_request_is_kept(make):
    p = ad("1", currency="USD", amount=0)
    s = make(pg([p]))
    res = s.run(s.resolve(operation="sale", currency="usd", price_max=100_000, total_max=100_000))
    assert [i["id"] for i in res["items"]] == ["1"] and res["unverifiedBudget"] == 1


# -- bordes de cada regla --------------------------------------------------------------------------
def _item(amount=800_000, currency="ARS", exp=100_000, m2=50, total=None, title="Depto"):
    it = normalize(ad("x", amount=amount, currency=currency, exp=exp, m2=m2, title=title))
    if total is not None:
        it["areaTotal"] = total
    return it


def _rs(svc, **kw):
    return svc.resolve(operation="rent", **kw)


@pytest.mark.parametrize("amount,exp,over", [
    (900_000, 100_000, False),     # justo en el tope: "hasta" incluye el tope
    (900_001, 100_000, True),
    (800_000, 200_001, True),
    (1_000_000, 0, False),
])
def test_total_budget_is_price_plus_expenses_inclusive(svc, amount, exp, over):
    assert ZonapropService._over_budget(_rs(svc, total_max=1_000_000), _item(amount=amount, exp=exp)) is over


@pytest.mark.parametrize("exp,over", [(50_000, False), (50_001, True), (0, False)])
def test_expenses_cap_is_inclusive_and_independent_of_the_price(svc, exp, over):
    assert ZonapropService._over_budget(_rs(svc, expenses_max=50_000), _item(amount=9_000_000, exp=exp)) is over


def test_expenses_in_another_currency_are_not_added_nor_capped(svc):
    sale = _item(amount=100_000, currency="USD", exp=500_000)           # venta USD con expensas en pesos: no se suman
    assert ZonapropService._over_budget(svc.resolve(operation="sale", total_max=100_000, currency="usd"), sale) is False
    usd_exp = _item(exp=5_000)
    usd_exp["expenses"] = {"amount": 5_000, "currency": "USD"}
    assert ZonapropService._over_budget(_rs(svc, expenses_max=1_000), usd_exp) is False
    assert ZonapropService._over_budget(_rs(svc, total_max=804_000), usd_exp) is False
    plain = _item()
    plain["expenses"] = 100_000                                          # sin forma de dict: se toma como pesos
    assert ZonapropService._over_budget(_rs(svc, expenses_max=99_999), plain) is True
    plain["expenses"] = None
    assert ZonapropService._over_budget(_rs(svc, total_max=1), plain) is True   # sin expensas: sólo cuenta el precio


def test_price_on_request_or_missing_never_breaks_the_budget(svc):
    it = _item()
    it["price"] = {"amount": None, "currency": None, "onRequest": True}
    assert ZonapropService._over_budget(_rs(svc, total_max=1), it) is False
    it["price"] = {"amount": 9, "currency": None, "onRequest": True}
    assert ZonapropService._over_budget(_rs(svc, total_max=1), it) is False
    it["price"] = {"amount": 2, "currency": None, "onRequest": False}
    assert ZonapropService._over_budget(_rs(svc, total_max=101_000), it) is False   # moneda desconocida: suma expensas
    assert ZonapropService._over_budget(_rs(svc, total_max=102_000), it) is False
    assert ZonapropService._over_budget(_rs(svc, total_max=100_001), it) is True


@pytest.mark.parametrize("m2,low,high,out", [
    (20, 20, None, False), (19, 20, None, True), (21, None, 20, True), (20, None, 20, False),
    (30, 20, 40, False), (None, 20, 40, False), (0, 1, None, True),
])
def test_m2_bounds_are_inclusive_and_unknown_area_is_kept(svc, m2, low, high, out):
    it = _item(m2=m2)
    assert ZonapropService._out_of_m2(_rs(svc, m2_min=low, m2_max=high), it) is out


def test_covered_area_wins_over_total_and_total_is_the_fallback(svc):
    it = _item(m2=50)
    it["totalAreaM2"] = 500
    assert ZonapropService._out_of_m2(_rs(svc, m2_max=60), it) is False      # cubierta 50, no total 500
    it["coveredAreaM2"] = None
    assert ZonapropService._out_of_m2(_rs(svc, m2_max=60), it) is True       # sin cubierta: vale la total
    it["coveredAreaM2"] = 0
    assert ZonapropService._out_of_m2(_rs(svc, m2_min=1), it) is True        # 0 m² no es "sin dato"


def test_currency_is_only_enforced_when_the_search_has_price_bounds(svc):
    ars, usd = _item(), _item(amount=7_000, currency="USD")
    free = _rs(svc, currency="usd")                                          # moneda sin tope de precio
    assert free.strict_currency is None
    assert ZonapropService._reject(free, ars) is None
    strict = _rs(svc, currency="usd", price_max=900)
    assert strict.strict_currency == "USD"
    assert ZonapropService._reject(strict, ars) == "currency" and ZonapropService._reject(strict, usd) is None
    ars["price"]["onRequest"] = True
    assert ZonapropService._reject(strict, ars) is None                       # "a consultar" no tiene moneda que comparar


def test_discard_reasons_come_in_priority_order(svc):
    it = _item(amount=99_999, exp=900_000, m2=1, title="Alquilo habitación")
    rs = svc.resolve(operation="rent", property_type="depto", currency="usd", price_max=1, total_max=10, m2_min=10)
    assert ZonapropService._reject(rs, it) == "currency"
    rs.strict_currency = None
    assert ZonapropService._reject(rs, it) == "suspicious"
    it["price"]["amount"] = 200_000
    assert ZonapropService._reject(rs, it) == "not_requested"
    rs.filters["tipoDePropiedad"] = "5"                                       # un local sí puede llamarse así
    assert ZonapropService._reject(rs, it) == "budget"
    rs.total_max = None
    assert ZonapropService._reject(rs, it) == "m2"
    rs.m2_min = None
    assert ZonapropService._reject(rs, it) is None


@pytest.mark.parametrize("type_id,rejected", [("2", True), ("1", True), ("2001", True), ("5", False), (None, False)])
def test_other_kind_titles_are_only_rejected_for_residential_searches(svc, type_id, rejected):
    rs = _rs(svc)
    if type_id:
        rs.filters["tipoDePropiedad"] = type_id
    assert (ZonapropService._reject(rs, _item(title="Alquilo habitación")) == "not_requested") is rejected


# -- duplicados y orden ----------------------------------------------------------------------------
def dup(pid, amount=800_000, exp=100_000, m2=50, lat=-34.6, lon=-58.5, address="Campana 4000", currency="ARS"):
    p = ad(pid, amount=amount, exp=exp, m2=m2, currency=currency)
    p["postingLocation"]["address"]["name"] = address
    p["postingLocation"]["postingGeolocation"]["geolocation"] = {"latitude": lat, "longitude": lon}
    return normalize(p)


def test_same_price_expenses_area_and_place_is_a_duplicate_of_the_first():
    items = [dup("1"), dup("2"), dup("3")]
    assert mark_duplicates(items) == 2
    assert [i.get("posibleDuplicadoDe") for i in items] == [None, "1", "1"]
    assert "posible_duplicado" in items[1]["flags"] and "posible_duplicado" not in items[0]["flags"]
    assert mark_duplicates(items) == 2 and items[1]["flags"].count("posible_duplicado") == 1


@pytest.mark.parametrize("other", [
    {"amount": 800_001}, {"exp": 100_001}, {"m2": 51}, {"lat": -34.7}, {"lon": -58.6}, {"currency": "USD"},
    {"exp": 0},
])
def test_any_difference_in_the_key_means_not_a_duplicate(other):
    assert mark_duplicates([dup("1"), dup("2", **other)]) == 0


def test_coordinates_match_to_four_decimals_and_address_is_the_fallback_place():
    assert mark_duplicates([dup("1", lat=-34.60001), dup("2", lat=-34.60004)]) == 1
    assert mark_duplicates([dup("1", lat=-34.6001), dup("2", lat=-34.6002)]) == 0
    assert mark_duplicates([dup("1", lon=-58.50001), dup("2", lon=-58.50004)]) == 1
    assert mark_duplicates([dup("1", lon=-58.5001), dup("2", lon=-58.5002)]) == 0
    assert mark_duplicates([dup("1", lat=0.0, lon=0.0), dup("2", lat=0.0, lon=0.0)]) == 1  # fuera de Argentina: vale la dirección
    assert mark_duplicates([dup("1", lat=0.0, address="A 1"), dup("2", lat=0.0, address="B 2")]) == 0
    sin = [dup("1", lat=None, lon=None, address="Campana al 4000"), dup("2", lat=None, lon=None, address="CAMPANA al 4000")]
    assert mark_duplicates(sin) == 1
    assert mark_duplicates([dup("1", lat=None, lon=None, address="A 1"), dup("2", lat=None, lon=None, address="B 2")]) == 0
    assert mark_duplicates([dup("1", lat=None, lon=None, address=""), dup("2", lat=None, lon=None, address="")]) == 0


def test_listings_without_area_price_or_place_are_never_duplicates():
    a, b = dup("1"), dup("2")
    for it in (a, b):
        it["coveredAreaM2"], it["totalAreaM2"] = None, None
    assert mark_duplicates([a, b]) == 0
    a, b = dup("1"), dup("2")
    for it in (a, b):
        it["price"] = {"amount": None, "currency": None, "onRequest": True}
    assert mark_duplicates([a, b]) == 0
    a, b = dup("1"), dup("2")
    a["coveredAreaM2"], a["totalAreaM2"] = None, 50
    b["coveredAreaM2"], b["totalAreaM2"] = 50, 99
    assert mark_duplicates([a, b]) == 1     # la superficie es la cubierta y, si no hay, la total


def test_a_duplicate_found_in_a_run_is_flagged_and_counted(make):
    s = make(pg([ad("1"), ad("2")]))
    res = s.run(s.resolve(operation="rent"))
    assert res["possibleDuplicates"] == 1 and [i["id"] for i in res["items"]] == ["1", "2"]
    assert res["items"][1]["posibleDuplicadoDe"] == "1"


@pytest.mark.parametrize("how,ids", [
    ("price_asc", ["c", "a", "b", "n"]), ("price_desc", ["b", "a", "c", "n"]),
    ("relevance", ["a", "n", "b", "c"]), ("more_recent", ["a", "n", "b", "c"]), (None, ["a", "n", "b", "c"]),
])
def test_local_sort_orders_priced_listings_and_keeps_unpriced_last(how, ids):
    def it(i, amount):
        return {"id": i, "price": {"amount": amount}}
    items = [it("a", 20), it("n", None), it("b", 30), it("c", 10)]
    assert [i["id"] for i in sort_items(items, how)] == ids


def test_run_sorts_locally_but_reads_the_site_by_most_recent(make):
    s = make(pg([ad("1", amount=900_000), ad("2", amount=800_000, exp=50_000, m2=40)]))
    res = s.run(s.resolve(operation="rent", sort="price_asc"))
    assert [i["id"] for i in res["items"]] == ["2", "1"] and res["siteOrder"] == "more_recent"
    assert s.client.calls[0]["filters"]["sort"] == "more_recent"
    res = s.run(s.resolve(operation="rent", sort="Newest"))
    assert [i["id"] for i in res["items"]] == ["1", "2"]


# -- cobertura y paginado --------------------------------------------------------------------------
@pytest.mark.parametrize("pages_in,last,total_pages,expected", [
    ([pg([ad("1")], total_pages=4, last=False)], False, 4, {"pagesRead": 1, "pagesTotal": 4, "complete": False}),
    ([pg([ad("1")], total_pages=1, last=True)], True, 1, {"pagesRead": 1, "pagesTotal": 1, "complete": True}),
    ([pg([ad("1")], total_pages=1, last=False)], False, 1, {"pagesRead": 1, "pagesTotal": 1, "complete": False}),
    ([pg([], total_pages=1, last=False)], False, 1, {"pagesRead": 1, "pagesTotal": 1, "complete": True}),  # vacía = se acabó
])
def test_coverage_is_complete_only_when_the_site_said_it_ended(make, pages_in, last, total_pages, expected):
    s = make(*pages_in)
    res = s.run(s.resolve(operation="rent"))
    assert res["coverage"] == expected


def test_nothing_read_means_no_totals_and_incomplete_coverage(make):
    s = make()
    res = s.run(s.resolve(operation="rent"))
    assert res["pagesRead"] is None and res["totalOnSite"] is None
    assert res["coverage"] == {"pagesRead": 0, "pagesTotal": None, "complete": False}
    assert any("leí 0 de ? páginas" in n and "start_page=2" in n for n in res["notes"])


def test_site_total_zero_is_a_total(make):
    s = make(pg([], total=0))
    res = s.run(s.resolve(operation="rent"))
    assert res["totalOnSite"] == 0 and res["pagesRead"] == 1 and res["coverage"]["complete"] is True


def test_partial_note_says_where_to_continue_and_is_not_stored_in_the_search(make):
    s = make(pg([ad("1")], total=90, total_pages=3, last=False), pg([ad("2")], total=90, total_pages=3, last=False))
    rs = s.resolve(operation="rent")
    res = s.run(rs, max_pages=2, start_page=5)
    assert res["totalOnSite"] == 90 and res["coverage"] == {"pagesRead": 2, "pagesTotal": 3, "complete": False}
    assert res["notes"][-1] == ("Cobertura parcial: leí 2 de 3 páginas (del aviso más nuevo al más viejo). "
                                "Para seguir donde quedó: start_page=7.")
    assert rs.notes == []


@pytest.mark.parametrize("given,sent", [(1, 1), (0, 1), (-4, 1), (3, 3), ("2", 2)])
def test_start_page_is_at_least_one(make, given, sent):
    s = make(pg([ad("1")]))
    s.run(s.resolve(operation="rent"), start_page=given)
    assert s.client.calls[0]["start_page"] == sent


def test_run_asks_the_client_for_the_pages_filters_and_referer_of_the_search(make):
    s = make(pg([ad("1")]))
    s.run(s.resolve("https://www.zonaprop.com.ar/departamentos-alquiler-capital-federal.html"), max_pages=3)
    call = s.client.calls[0]
    assert call["max_pages"] == 3 and call["referer"] == "/departamentos-alquiler-capital-federal.html"
    assert call["filters"]["province"] == "6" and call["filters"]["sort"] == "more_recent"
    s.run(s.resolve(operation="rent"))
    assert s.client.calls[1]["referer"] == "/inmuebles.html" and s.client.calls[1]["max_pages"] == 1


def test_each_zone_adds_its_pages_and_totals(make):
    s = make(pg([ad("1")], total=30, total_pages=2, last=False))
    rs = s.resolve(operation="rent")
    rs.scope_fields, rs.scope_names = [("city", "1"), ("city", "2")], ["uno", "dos"]
    res = s.run(rs, max_pages=1)
    assert [c["filters"]["city"] for c in s.client.calls] == ["1", "2"]
    assert res["totalOnSite"] == 60 and res["pagesRead"] == 2
    assert res["coverage"] == {"pagesRead": 2, "pagesTotal": 4, "complete": False}
    assert res["returned"] == 1                                   # la misma ficha en las dos zonas cuenta una vez


def progress_of(tmp_path, pages, zones=None, **run_kw):
    seen = []
    s = ZonapropService(Store(str(tmp_path / "p.db")), Site(*pages), on_progress=lambda *a: seen.append(a))
    rs = s.resolve(operation="rent")
    if zones:
        rs.scope_fields, rs.scope_names = [("city", z) for z in zones], [f"zona {z}" for z in zones]
    s.run(rs, **run_kw)
    return seen


def test_progress_counts_pages_against_what_the_site_has(tmp_path):
    site = {"total": 90, "total_pages": 5, "last": False}
    seen = progress_of(tmp_path, [pg([ad("1")], **site), pg([ad("2"), ad("3")], **site), pg([ad("4")], **{**site, "last": True})],
                       max_pages=3)
    assert [a[1:] for a in seen] == [
        ("búsqueda · pág 1/3", 0, 3), ("búsqueda · pág 2/3", 1, 3), ("búsqueda · pág 3/3", 2, 3), ("búsqueda", 3, 3), ("", 0, 0)]
    assert seen[0][0] is None and seen[-1][0] is None
    assert "pág 1/3 · +1 avisos (1 guardados · 90 en sitio)" in seen[1][0]
    assert "pág 2/3 · +2 avisos (3 guardados · 90 en sitio)" in seen[2][0]


def test_progress_budget_follows_the_sites_real_page_count(tmp_path):
    seen = progress_of(tmp_path, [pg([ad("1")], total_pages=2, last=False), {"listPostings": [ad("2")], "paging": {}}],
                       max_pages=4)
    # la 1ª página dice que el sitio tiene 2; la 2ª no dice nada: vuelve el tope pedido (y el total no se pierde)
    assert [a[1:] for a in seen] == [("búsqueda · pág 1/4", 0, 4), ("búsqueda · pág 2/2", 1, 2),
                                     ("búsqueda · pág 3/4", 2, 4), ("", 0, 0)]
    assert "pág 1/2 · +1 avisos (1 guardados · 1 en sitio)" in seen[1][0]
    assert "pág 2/4 · +1 avisos (2 guardados · 1 en sitio)" in seen[2][0]


def test_progress_on_the_last_page_closes_the_budget_at_that_page(tmp_path):
    seen = progress_of(tmp_path, [pg([ad("1")], total_pages=2, last=False), pg([ad("2")], total_pages=2, last=True)],
                       max_pages=10)
    assert [a[1:] for a in seen] == [("búsqueda · pág 1/10", 0, 10), ("búsqueda · pág 2/2", 1, 2), ("búsqueda", 2, 2), ("", 0, 0)]


def test_progress_reopens_the_budget_when_the_site_has_no_more_pages_than_were_read_but_does_not_say_last(tmp_path):
    seen = progress_of(tmp_path, [pg([ad("1")], total_pages=2, last=False), pg([ad("2")], total_pages=2, last=False)],
                       max_pages=4)
    assert [a[1:] for a in seen] == [("búsqueda · pág 1/4", 0, 4), ("búsqueda · pág 2/2", 1, 2),
                                     ("búsqueda · pág 3/4", 2, 4), ("", 0, 0)]


def test_progress_line_omits_the_site_total_when_the_site_gave_none(tmp_path):
    seen = progress_of(tmp_path, [{"listPostings": [ad("1")], "paging": {}}])
    assert seen[1][0] == "[búsqueda] pág 1/1 · +1 avisos (1 guardados)"


def test_progress_stops_counting_when_max_items_is_reached(tmp_path):
    site = {"total": 90, "total_pages": 5, "last": False}
    seen = progress_of(tmp_path, [pg([ad("1"), ad("2")], **site), pg([ad("3")], **site)], max_pages=4, max_items=2)
    assert [a[1:] for a in seen] == [("búsqueda · pág 1/4", 0, 4), ("búsqueda", 1, 1), ("", 0, 0)]


def test_progress_across_zones_numbers_each_zone_and_shares_one_bar(tmp_path):
    site = {"total": 90, "total_pages": 5, "last": False}
    seen = progress_of(tmp_path, [pg([ad("1")], **site), pg([ad("2")], **site)], zones=["1", "2"], max_pages=2)
    assert seen[0][0].startswith("buscando en 2 zonas (zona 1, zona 2) · hasta 2 pág/zona") and seen[0][1:] == ("", 0, 4)
    assert [a[1:] for a in seen[1:]] == [
        ("zona 1 (1/2) · pág 1/2", 0, 4), ("zona 1 (1/2) · pág 2/2", 1, 4), ("zona 1 (1/2)", 2, 4),
        ("zona 2 (2/2) · pág 1/2", 2, 4), ("zona 2 (2/2) · pág 2/2", 3, 4), ("zona 2 (2/2)", 4, 4), ("", 0, 0)]
    assert "(2 guardados · 90 en sitio)" in seen[3][0] and "+1 avisos" in seen[2][0]


def test_progress_summary_of_many_zones_lists_six_and_an_ellipsis(tmp_path):
    seen = progress_of(tmp_path, [pg([ad("1")])], zones=list("1234567"))
    assert seen[0][0].startswith("buscando en 7 zonas (zona 1, zona 2, zona 3, zona 4, zona 5, zona 6…) ")
    seen = progress_of(tmp_path, [pg([ad("1")])], zones=list("123456"))
    assert seen[0][0].startswith("buscando en 6 zonas (zona 1, zona 2, zona 3, zona 4, zona 5, zona 6) ")


def test_a_search_with_one_zone_does_not_announce_zones(tmp_path):
    seen = progress_of(tmp_path, [pg([ad("1")])], zones=["1"])
    assert seen[0][1:] == ("zona 1 · pág 1/1", 0, 1)


def test_a_later_page_without_totals_keeps_the_ones_already_read(make):
    s = make(pg([ad("1")], total=90, total_pages=3, last=False), {"listPostings": [ad("2")], "paging": {"lastPage": False}})
    res = s.run(s.resolve(operation="rent"), max_pages=2)
    assert res["totalOnSite"] == 90 and res["coverage"]["pagesTotal"] == 3


# -- qué se guarda y qué se informa al volver a correr -----------------------------------------------
def test_first_run_sets_the_baseline_and_second_reports_new_ids(make):
    s = make(pg([ad("1")]))
    first = s.run(s.resolve(operation="rent"))
    assert first["firstRun"] is True and first["newIds"] == []
    s.client.pages = (pg([ad("1"), ad("2")]),)
    again = s.run(s.resolve(operation="rent"))
    assert again["firstRun"] is False and again["newIds"] == ["2"]


def test_track_false_does_not_remember_the_search(make):
    s = make(pg([ad("1")]))
    rs = s.resolve(operation="rent")
    s.run(rs, track=False)
    assert s.run(rs, track=False)["firstRun"] is True and s.store.get_config(f"area:{rs.key}") is None
    assert s.store.get("1") is not None                                      # el aviso sí queda en la base


def test_new_listings_returns_only_unseen_and_hides_the_partial_coverage_note(make):
    s = make(pg([ad("1")], total_pages=5, last=False))
    rs = s.resolve(operation="rent")
    first = s.new_listings(rs)
    assert first["items"] == [] and first["firstRun"] is True
    assert first["notes"] == ["Primera corrida de esta búsqueda: quedó como línea de base; los nuevos aparecen desde la próxima."]
    s.client.pages = (pg([ad("2"), ad("1")], total_pages=5, last=False),)
    again = s.new_listings(s.resolve(operation="rent", sort="price_asc"))
    assert [i["id"] for i in again["items"]] == ["2"] and again["notes"] == []
    assert s.client.calls[-1]["filters"]["sort"] == "more_recent" and s.client.calls[-1]["max_pages"] == 3


def test_new_listings_keeps_the_other_notes(make):
    s = make(pg([ad("1")], total_pages=5, last=False))
    rs = s.resolve(operation="rent", price_max=900_000)                       # nota: moneda asumida
    res = s.new_listings(rs, max_pages=1)
    assert res["notes"][0].startswith("Moneda no indicada") and len(res["notes"]) == 2
    assert not any(n.startswith("Cobertura parcial") for n in res["notes"])


@pytest.mark.parametrize("want,flags", [({}, ["solo_profesional"]), ({"apto_profesional": "si"}, [])])
def test_professional_only_flag_is_dropped_when_that_is_what_was_asked(want, flags):
    from types import SimpleNamespace
    from salidas_corpus import corpus_items
    from zonaprop.normalize import quality_flags
    item = next(i for i in corpus_items(with_extras=False) if i["id"] == "58395424")
    item["flags"] = [f for f in quality_flags(item) if f == "solo_profesional"]
    rs = SimpleNamespace(strict_currency=None, filters={}, total_max=None, expenses_max=None, m2_min=None, m2_max=None,
                         room_types=[], area=None, want=want)
    ZonapropService._reject(rs, item)
    assert item["flags"] == flags
