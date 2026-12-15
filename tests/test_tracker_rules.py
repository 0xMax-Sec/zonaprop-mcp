"""Reglas de zonaprop/tracker.py que cambian un dato que el usuario lee o que puede perder: definiciones compartidas
(medianas, Vs. Zona, flags), "Para entrar", condiciones, merge con el Excel previo, neutralización de fórmulas, links y
hoja Resumen. Los datos son sintéticos y las afirmaciones van sobre el libro generado, leído con openpyxl."""
from datetime import date, datetime

import pytest
from openpyxl import load_workbook
from openpyxl.comments import Comment

from zonaprop import tracker
from zonaprop.tracker import export_tracker

NAN = float("nan")


def _it(pid, price=1_000_000, m2=50, zone="Chico", cur="ARS", exp=None, **extra):
    item = {"id": str(pid), "title": f"Depto {pid}", "operation": "rent", "rooms": 2, "coveredAreaM2": m2,
            "price": {"amount": price, "currency": cur, "onRequest": False},
            "expenses": {"amount": exp, "currency": "ARS"} if exp is not None else None,
            "location": {"neighborhood": "Belgrano", "subNeighborhood": zone}}
    item.update(extra)
    return item


def _zone(n, zone="Chico", base=100_000, **extra):
    """n avisos de la misma zona con $/m² = base * 1..n (m² = 10)."""
    return [_it(1000 + k, price=base * k * 10, m2=10, zone=zone, **extra) for k in range(1, n + 1)]


def _read(path, sheet="Avisos"):
    ws = load_workbook(path)[sheet]
    heads = [c.value for c in ws[1]]
    rows = {}
    for r in range(2, ws.max_row + 1):
        rows[ws.cell(row=r, column=1).value] = {h: ws.cell(row=r, column=i).value for i, h in enumerate(heads, 1) if h}
    return ws, heads, rows


def _at(ws, heads, pid, header):
    """Celda de `header` en la fila del aviso `pid` (columna A = ID)."""
    r = next(r for r in range(2, ws.max_row + 1) if str(ws.cell(row=r, column=1).value) == str(pid))
    return ws.cell(row=r, column=heads.index(header) + 1)


def _edit(path, edits=None, renames=None):
    """Simula al usuario: edita celdas por (id, encabezado) y renombra encabezados."""
    wb = load_workbook(path)
    ws = wb["Avisos"]
    heads = [c.value for c in ws[1]]
    for (pid, header), value in (edits or {}).items():
        _at(ws, heads, pid, header).value = value
    for c in ws[1]:
        c.value = (renames or {}).get(c.value, c.value)
    wb.save(path)


# == definiciones compartidas con el dashboard ==================================================================
def test_zone_median_needs_five_valid_listings_in_the_same_currency_and_zone():
    base = _zone(4)
    assert tracker.zone_medians(base) == {}
    assert tracker.zone_medians([*base, _it(1, price=5_000_000, m2=10)]) == {"ARS:Chico": 300_000}   # 100k..500k
    assert tracker.zone_medians([*_zone(5), *_zone(6, zone="Otra")]) == {
        "ARS:Chico": 300_000, "ARS:Otra": 350_000}                                                    # par: promedio centrales
    usd = [_it(k, price=1000 * k, m2=10, cur="USD") for k in range(1, 6)]
    assert tracker.zone_medians([*usd, *_zone(5)]) == {"USD:Chico": 300, "ARS:Chico": 300_000}


ON_REQUEST = _it(7, price=300_000, m2=10)
ON_REQUEST["price"]["onRequest"] = True


@pytest.mark.parametrize("invalid", [
    _it(1, price=None), _it(2, m2=None), _it(3, price=0), _it(4, m2=0), _it(5, cur="EUR"), _it(6, price=1, m2=10),
    ON_REQUEST, _it(8, price=NAN),
], ids=["no-price", "no-m2", "zero-price", "zero-m2", "other-currency", "suspicious", "on-request", "nan"])
def test_zone_median_ignores_listings_without_a_credible_price_per_m2(invalid):
    assert tracker.zone_medians([*_zone(4), invalid]) == {}


def test_zone_median_prefers_covered_area_and_falls_back_to_total_and_to_the_neighborhood():
    five = [_it(k, price=1_000_000 * k, m2=None, totalAreaM2=10, zone=None) for k in range(1, 6)]
    for it in five:
        it["location"]["subNeighborhood"] = None
    assert tracker.zone_medians(five) == {"ARS:Belgrano": 300_000}
    both = [_it(k, price=1_000_000 * k, m2=10, totalAreaM2=1000) for k in range(1, 6)]
    assert tracker.zone_medians(both) == {"ARS:Chico": 300_000}
    nowhere = [_it(k, price=1_000_000 * k, m2=10) for k in range(1, 6)]
    for it in nowhere:
        it["location"] = {}
    assert tracker.zone_medians(nowhere) == {"ARS:Sin zona": 300_000}


@pytest.mark.parametrize("item, expected", [
    (_it(1, price=2_700_000, m2=10), -0.10), (_it(1, price=3_450_000, m2=10), 0.15), (_it(1, price=300_000, m2=1), 0.0),
    (_it(1, price=2_700_000, m2=10, zone="Otra"), None), (_it(1, price=2_700_000, m2=10, cur="USD"), None),
    (_it(1, price=2_700_000, m2=None), None), (_it(1, price=None, m2=10), None), (_it(1, price=1, m2=10), None),
])
def test_vs_zona_is_price_per_m2_over_the_zone_median_minus_one(item, expected):
    got = tracker.vs_zona(item, {"ARS:Chico": 300_000})
    assert got is None if expected is None else got == pytest.approx(expected)
    assert tracker.vs_zona(_it(1), {"ARS:Chico": 0}) is None


def test_flag_labels_and_verify_text_say_what_to_check_and_which_listing_it_copies():
    item = _it(1, flags=["posible_duplicado", "expensas_dudosas", "x", 3], posibleDuplicadoDe="456")
    assert tracker.flag_labels(item) == ["Posible duplicado", "Expensas mal cargadas"]
    assert tracker.verify_text(item) == "Expensas mal cargadas; duplicado de 456"
    assert tracker.verify_text({**item, "posibleDuplicadoDe": "12ab"}) == "Posible duplicado; Expensas mal cargadas"
    assert tracker.verify_text({**item, "posibleDuplicadoDe": "1" * 16}) == "Posible duplicado; Expensas mal cargadas"
    assert tracker.verify_text(_it(1, flags=["precio_a_consultar", "sin_expensas", "ubicacion_invalida"])) == (
        "Precio a consultar; No declara expensas; Ubicación sin datos confiables")
    assert tracker.verify_text(_it(1)) is None


# == dinero ====================================================================================================
@pytest.mark.parametrize("price, exp, expected", [
    ({"amount": 100, "currency": "ARS"}, {"amount": 10, "currency": "ARS"}, ("ARS", 100, 10, "ARS", 110)),
    ({"amount": 100, "currency": "ARS"}, None, ("ARS", 100, None, "ARS", 100)),
    ({"amount": 100, "currency": "ARS"}, {"amount": 0, "currency": "ARS"}, ("ARS", 100, 0, "ARS", 100)),
    ({"amount": 100, "currency": "ARS"}, {"amount": 5}, ("ARS", 100, 5, "ARS", 105)),            # expensas sin moneda = ARS
    ({"amount": 100, "currency": "USD"}, None, ("USD", 100, None, "ARS", None)),
    ({"amount": 100, "currency": "USD"}, {"amount": 10, "currency": "ARS"}, ("USD", 100, 10, "ARS", None)),
    ({"amount": 100, "currency": "USD"}, {"amount": 10, "currency": "USD"}, ("USD", 100, 10, "USD", 110)),
    ({"amount": 100, "currency": "USD"}, {"amount": None, "currency": "USD"}, ("USD", 100, None, "USD", None)),
    ({"amount": 100, "currency": "EUR"}, None, (None, 100, None, "ARS", None)),
    ({"amount": 100, "currency": "ARS", "onRequest": True}, None, ("ARS", None, None, "ARS", None)),
    ({"amount": 0, "currency": "ARS"}, None, ("ARS", None, None, "ARS", None)),
    ({"amount": -5, "currency": "ARS"}, None, ("ARS", None, None, "ARS", None)),
    ({"amount": True, "currency": "ARS"}, None, ("ARS", None, None, "ARS", None)),
    ({"amount": NAN, "currency": "ARS"}, None, ("ARS", None, None, "ARS", None)),
    ({"amount": 1e12, "currency": "ARS"}, None, ("ARS", None, None, "ARS", None)),
    ({"amount": 100.5, "currency": "ARS"}, {"amount": None, "currency": "ARS"}, ("ARS", 100.5, None, "ARS", 100.5)),
])
def test_money_adds_expenses_only_when_the_currencies_match(price, exp, expected):
    m = tracker.money({"price": price, "expenses": exp})
    assert (m["currency"], m["price"], m["expenses"], m["expenses_currency"], m["total"]) == expected


def test_money_of_an_empty_item_is_all_none():
    assert tracker.money({}) == {"currency": None, "price": None, "expenses": None, "expenses_currency": "ARS", "total": None}


@pytest.mark.parametrize("item, expected", [
    (_it(1, price=99_999), True), (_it(1, price=100_000), False), (_it(1, price=50_000_000), False),
    (_it(1, price=99, cur="USD"), True), (_it(1, price=100, cur="USD"), False), (_it(1, price=20_000, cur="USD"), False),
    (_it(1, price=20_001, cur="USD"), True), (_it(1, price=None), False), (_it(1, price=1, cur="EUR"), False),
])
def test_suspicious_price_uses_the_search_criterion(item, expected):
    assert tracker.suspicious_price(item) is expected


def test_area_m2_prefers_covered_and_rejects_non_positive():
    assert tracker.area_m2({"coveredAreaM2": 40, "totalAreaM2": 90}) == 40
    assert tracker.area_m2({"coveredAreaM2": 0, "totalAreaM2": 90}) == 90
    assert tracker.area_m2({"coveredAreaM2": -3, "totalAreaM2": None}) is None
    assert tracker.area_m2({}) is None


# == "Para entrar (estimado)" ===================================================================================
def _rent(**extra):
    return _it(1, price=1_000_000, exp=100_000, **extra)


@pytest.mark.parametrize("item, kwargs, expected", [
    (_rent(), {}, 2_100_000),                                                    # 1er mes + expensas + 1 de depósito
    (_rent(), {"deposit_months": 0}, 1_100_000), (_rent(), {"deposit_months": 2, "fee_months": 1}, 4_100_000),
    (_rent(), {"deposit_months": 6, "fee_months": 6}, 13_100_000),
    (_it(1, price=1_000_000), {"deposit_months": 0.5, "fee_months": 0.5}, 2_000_000),
    (_rent(operation="temporary_rent"), {}, 2_100_000), (_rent(operation="sale"), {}, None),
    (_rent(operation=None), {}, None), (_it(1, price=1, exp=100_000), {}, None),
    (_rent(flags=["expensas_dudosas"]), {}, 2_000_000), (_rent(flags=["sin_expensas"]), {}, 2_100_000),
    (_rent(flags="expensas_dudosas"), {}, 2_100_000),
    (_rent(conditions={"deposito_meses": 3}), {}, 4_100_000),                    # manda lo que dice el aviso
    (_rent(conditions={"deposito_meses": 0}), {"deposit_months": 2}, 1_100_000),
    (_rent(conditions={"deposito_meses": 0}), {"fee_months": 1}, 2_100_000),
    (_rent(conditions={"deposito_meses": 6}), {}, 7_100_000),
    *[(_rent(conditions={"deposito_meses": bad}), {}, 2_100_000) for bad in (7, True, "3", -1)],   # increíble: vale el supuesto
])
def test_entry_cost_is_first_month_plus_deposit_plus_fee(item, kwargs, expected):
    assert tracker.entry_cost(item, **kwargs) == expected


def test_entry_cost_of_a_usd_rent_adds_usd_expenses_but_not_peso_ones():
    usd = _it(1, price=900, cur="USD")
    usd["expenses"] = {"amount": 50, "currency": "USD"}
    assert tracker.entry_cost(usd) == 1850
    usd["expenses"]["currency"] = "ARS"
    assert tracker.entry_cost(usd) == 1800


@pytest.mark.parametrize("bad", [-0.1, 6.5, NAN, "1", True, None])
def test_entry_assumptions_outside_zero_to_six_months_are_rejected(bad):
    with pytest.raises(ValueError, match="entre 0 y 6"):
        tracker.entry_cost(_it(1), deposit_months=bad)
    with pytest.raises(ValueError, match="entre 0 y 6"):
        tracker.entry_cost(_it(1), fee_months=bad)


def test_entry_column_and_help_line_in_the_workbook(tmp_path):
    path = tmp_path / "e.xlsx"
    export_tracker([_it(1, price=1_000_000, exp=100_000), _it(2, price=2_000_000, operation="sale")], str(path), entry=(0, 2))
    _, _, rows = _read(path)
    assert (rows[1]["Para entrar (estimado)"], rows[2]["Para entrar (estimado)"]) == (3_100_000, None)
    lines = [r[0].value for r in load_workbook(path)["Cómo usar"].iter_rows(min_col=2, max_col=2) if r[0].value]
    entry = lines.index(next(t for t in lines if t.startswith("10. 'Para entrar")))
    assert "+ sin depósito + 2 meses de comisión." in lines[entry]
    assert lines[entry + 1].startswith("Seguridad:") and lines[entry - 1].startswith("9. 'A verificar'")
    export_tracker([_it(1)], str(path), entry=(1, 0))
    assert "+ 1 mes de depósito + sin comisión." in " ".join(
        r[0].value for r in load_workbook(path)["Cómo usar"].iter_rows(min_col=2, max_col=2) if r[0].value)


# == condiciones en palabras ===================================================================================
@pytest.mark.parametrize("cond, expected", [
    ({"ajuste_meses": 1}, {"ajuste": "cada 1 meses"}), ({"ajuste_meses": 12}, {"ajuste": "cada 12 meses"}),
    ({"ajuste_meses": 0}, {}), ({"ajuste_meses": 13}, {}), ({"ajuste_meses": True}, {}), ({"ajuste_meses": 3.0}, {}),
    ({"ajuste_indice": "ICL"}, {"ajuste": "ICL"}), ({"ajuste_indice": "IPC", "ajuste_meses": 6}, {"ajuste": "IPC cada 6 meses"}),
    ({"ajuste_indice": "CASA_PROPIA"}, {"ajuste": "Casa Propia"}), ({"ajuste_indice": "otro"}, {"ajuste": "otro índice"}),
    ({"ajuste_indice": "XYZ"}, {}), ({"ajuste_indice": ["ICL"]}, {}),
    ({"contrato_meses": 1}, {"contrato": "1 meses"}), ({"contrato_meses": 120}, {"contrato": "120 meses"}),
    ({"contrato_meses": 0}, {}), ({"contrato_meses": 121}, {}),
    ({"deposito_meses": 1}, {"deposito": "1 mes"}), ({"deposito_meses": 0.5}, {"deposito": "0,5 meses"}),
    ({"deposito_meses": 2}, {"deposito": "2 meses"}), ({"deposito_meses": 0}, {"deposito": "sin depósito"}),
    ({"deposito_meses": 6}, {"deposito": "6 meses"}), ({"deposito_meses": 6.5}, {}),
    ({"garantia": ["otra"]}, {"requisitos": "otra garantía"}), ({"garantia": "caucion"}, {}), ({"garantia": []}, {}),
    ({"garantia": ["recibos", "propietaria"]}, {"requisitos": "recibos de sueldo, garantía propietaria"}),
    ({"disponible": "inmediata"}, {"disponible": "ya"}), ({"disponible": "2027-02"}, {"disponible": "desde 02/2027"}),
    ({"disponible": "2099-12"}, {"disponible": "desde 12/2099"}), ({"disponible": "2020-01"}, {"disponible": "desde 01/2020"}),
    ({"disponible": "2027-00"}, {}), ({"disponible": "2027-13"}, {}), ({"disponible": "1999-05"}, {}),
    ({"disponible": "2027-02-01"}, {}), ({"disponible": 202702}, {}),
    ({"piso": 0}, {"piso": "planta baja"}), ({"piso": 1}, {"piso": "1° piso"}), ({"piso": 60}, {"piso": "60° piso"}),
    ({"piso": 61}, {}), ({"piso": -1}, {}), ({"piso": False}, {}),
    ({"orientacion": "frente"}, {"piso": "al frente"}), ({"orientacion": "interno"}, {"piso": "interno"}),
    ({"ascensor": ["si"], "orientacion": {"x": 1}, "piso": 3}, {"piso": "3° piso"}),
    ({"ascensor": "si"}, {"piso": "con ascensor"}), ({"ascensor": "no"}, {"piso": "sin ascensor"}),
    ({"piso": 2, "orientacion": "contrafrente", "ascensor": "si"}, {"piso": "2° piso · contrafrente · con ascensor"}),
])
def test_condition_texts_only_say_what_the_ad_says(cond, expected):
    assert tracker.condition_texts({"conditions": cond}) == expected
    assert tracker.detected_deposit({"conditions": cond}) == (
        float(cond["deposito_meses"]) if "deposito" in expected else None)


# == una fila del Excel ========================================================================================
def _station():
    """Primera estación del Subte del paquete: (línea, nombre, lat, lon)."""
    return tracker.subte_network()[1][0]


def test_row_cells_come_from_the_listing_and_expenses_show_only_when_they_can_be_read(tmp_path):
    line, name, slat, slon = _station()
    item = _it(123456, price=1_500_000, m2=45, exp=200_000, title="  Lindo \n depto ", rooms=3,
               modifiedAt="2026-11-25T11:48:25-0300", nearM=850.4,
               contact={"agencyName": "Inmo SA", "whatsapp": "+54 9 11 5555-1234"})
    item["location"].update(address="Av. Cabildo 100", latitude=slat, longitude=slon)
    usd = _it(7, price=900, cur="USD", exp=50, rooms=None, contact={"whatsapp": "123"}, attributes={
        "dueno_directo": {"value": "si", "source": "texto", "evidence": "dueño directo"}})
    usd["expenses"]["currency"] = "USD"
    usd["location"].update(latitude=0.0, longitude=0.0)
    mixed = _it(8, exp=50)  # precio en pesos, expensas en dólares: no se muestran en una columna de pesos
    mixed["expenses"]["currency"] = "USD"
    path = tmp_path / "r.xlsx"
    export_tracker([item, usd, mixed], str(path))
    ws, heads, rows = _read(path)
    r = rows[123456]
    assert (r["Aviso (abrir)"], r["Barrio (según el aviso)"], r["Sub-barrio"], r["Dirección"]) == (
        "Lindo depto", "Belgrano", "Chico", "Av. Cabildo 100")
    assert (r["Moneda"], r["Precio"], r["Expensas ($)"], r["m²"], r["Ambientes"]) == ("ARS", 1_500_000, 200_000, 45, 3)
    assert (r["Anunciante"], r["Tipo de anunciante"], r["WhatsApp publicado"]) == ("Inmo SA", "No dice", "5491155551234")
    assert r["Publicado / modificado"] == datetime(2026, 11, 25) and r["A tu punto (m)"] == 850.4
    assert r["Subte más cercano"] == f"Línea {line} · {name} (0 m)"
    assert _at(ws, heads, 123456, "WhatsApp publicado").hyperlink.target == "https://wa.me/5491155551234"
    u = rows[7]
    assert (u["Expensas ($)"], u["Ambientes"], u["Tipo de anunciante"], u["WhatsApp publicado"]) == (
        50, None, "Dueño directo", None)
    assert rows[8]["Expensas ($)"] is None and rows[8]["Total con expensas"] is None
    assert u["Mapa / Street View"] is None and u["Subte más cercano"] is None and u["Aviso (abrir)"] == "Depto 7"
    assert _at(ws, heads, 7, "Anunciante").value is None and _at(ws, heads, 7, "WhatsApp publicado").hyperlink is None


@pytest.mark.parametrize("visibility, lat, lon, label", [
    (None, -34.5612345, -58.4567891, "Ver en Google Maps"), ("EXACT", -34.5612345, -58.4567891, "Ver en Google Maps"),
    ("APPROXIMATE", -34.5612345, -58.4567891, "Zona aprox. (Maps)"),
    ("EXACT", 0, 0, None), ("EXACT", 91, -58.4, None), ("EXACT", -34.5, 181, None), ("EXACT", None, -58.4, None),
    ("EXACT", -34.5, "x", None), ("EXACT", 90, 180, "Ver en Google Maps"), ("EXACT", -90, -180, "Ver en Google Maps"),
    ("EXACT", -90.5, 0.5, None), ("EXACT", 45, -180.5, None), ("EXACT", 45, 180.5, None),
    ("EXACT", 0, -58.4, "Ver en Google Maps"), ("EXACT", -34.5, 0, "Ver en Google Maps"),
])
def test_map_cell_links_to_google_maps_only_with_valid_coordinates(tmp_path, visibility, lat, lon, label):
    item = _it(1)
    item["location"].update(latitude=lat, longitude=lon, addressVisibility=visibility)
    path = tmp_path / "m.xlsx"
    export_tracker([item, _it(2)], str(path))
    ws, heads, _ = _read(path)
    cell = _at(ws, heads, 1, "Mapa / Street View")
    assert cell.value == label
    if label:
        assert cell.hyperlink.target == f"https://www.google.com/maps/search/?api=1&query={lat:.6f},{lon:.6f}"
        assert cell.comment.text.startswith(f"Coordenadas: {lat:.6f},{lon:.6f}\nStreet View 360°: https://www.google.com/maps/@")
    else:
        assert cell.hyperlink is None and cell.comment is None


@pytest.mark.parametrize("pid, url, link", [
    ("123", "https://www.zonaprop.com.ar/propiedades/-123.html", "https://www.zonaprop.com.ar/propiedades/-123.html"),
    ("123", "https://evil.example/x", "https://www.zonaprop.com.ar/propiedades/-123.html"),
    ("123", "http://www.zonaprop.com.ar/x", "https://www.zonaprop.com.ar/propiedades/-123.html"),
    ("123", "https://www.zonaprop.com.ar.evil.example/x", "https://www.zonaprop.com.ar/propiedades/-123.html"),
    ("123", "https://www.zonaprop.com.ar/a b", "https://www.zonaprop.com.ar/propiedades/-123.html"),
    ("123", None, "https://www.zonaprop.com.ar/propiedades/-123.html"),
    ("1" * 15, None, f"https://www.zonaprop.com.ar/propiedades/-{'1' * 15}.html"),
    ("1" * 16, None, None), ("AB1", None, None),
    ("AB1", "https://www.zonaprop.com.ar/propiedades/-9.html", "https://www.zonaprop.com.ar/propiedades/-9.html"),
])
def test_listing_link_is_zonaprop_or_the_short_link_built_from_the_id(pid, url, link):
    assert tracker.listing_url({"id": pid, "url": url}) == link


def test_ids_are_numbers_when_numeric_and_neutralized_text_otherwise(tmp_path):
    items = [_it("42"), _it("=1+1", title=None), _it("AB-7"), _it("42"),
             _it(""), {**_it(1), "id": None}, _it("-5"), _it("1" * 16)]
    path = tmp_path / "i.xlsx"
    stats = export_tracker(items, str(path))
    ws, heads, rows = _read(path)
    assert stats == {"nuevos": 5, "actualizados": 0, "ya_no_publicados": 0, "total": 5}
    assert list(rows) == [42, "'=1+1", "AB-7", "'-5", "1" * 16]
    assert isinstance(next(iter(rows)), int) and rows["'=1+1"]["Aviso (abrir)"] == "Aviso =1+1"
    assert _at(ws, heads, "AB-7", "Aviso (abrir)").hyperlink is None


@pytest.mark.parametrize("value", ["=HYPERLINK(\"http://x\")", "+1+1", "-2+3", "@SUM(1)"])
def test_advertiser_text_is_stored_as_neutralized_text(tmp_path, value):
    item = _it(1, title=value, contact={"agencyName": value})
    item["location"].update(address=value, neighborhood=value)
    path = tmp_path / "x.xlsx"
    export_tracker([item], str(path))
    ws, heads, _ = _read(path)
    for header in ("Aviso (abrir)", "Anunciante", "Dirección", "Barrio (según el aviso)"):
        cell = _at(ws, heads, 1, header)
        assert (cell.data_type, cell.value) == ("s", "'" + value), header


def test_advertiser_text_is_capped(tmp_path):
    item = _it(1, title="t" * 300, contact={"agencyName": "a" * 300})
    item["location"].update(address="d" * 300, neighborhood="b" * 300, subNeighborhood="s" * 300)
    item["geo"] = {"inside": True, "distance_m": 12.6, "barrio": "g" * 300}
    path = tmp_path / "c.xlsx"
    export_tracker([item], str(path))
    r = _read(path)[2][1]
    assert [len(r[h]) for h in ("Aviso (abrir)", "Anunciante", "Dirección", "Barrio (según el aviso)", "Sub-barrio",
                                 "Barrio (según el mapa)")] == [200, 120, 120, 60, 60, 60]
    assert (r["Dentro del área"], r["Distancia al área (m)"]) == ("Sí", 13)


@pytest.mark.parametrize("geo, inside, distance", [
    ({"inside": True, "distance_m": 0}, "Sí", 0), ({"inside": False, "distance_m": 150.4}, "No", 150),
    ({"inside": None, "distance_m": None}, "Sin ubicación exacta", None), ({"inside": "x"}, "Sin ubicación exacta", None),
    ("nada", None, None), (None, None, None),
])
def test_area_columns_say_inside_outside_or_unknown(tmp_path, geo, inside, distance):
    item = _it(1, geo=geo)
    path = tmp_path / "g.xlsx"
    export_tracker([item, _it(2, geo={"inside": False, "distance_m": 9})], str(path))
    r = _read(path)[2][1]
    assert (r["Dentro del área"], r["Distancia al área (m)"]) == (inside, distance)


def test_attribute_cells_show_value_and_comment_with_evidence_and_source(tmp_path):
    attrs = {"balcon": {"value": "si", "source": "ambos", "evidence": "con balcón"},
             "mascotas": {"value": "no", "source": "texto", "evidence": None},
             "cochera": {"value": "?", "source": "sitio", "evidence": "<b>cochera</b>"},
             "aire": {"value": "quizás", "source": "otra", "evidence": "x" * 400},
             "pileta": {"value": "si", "source": "conflicto", "evidence": None}}
    path = tmp_path / "a.xlsx"
    export_tracker([_it(1, attributes=attrs), _it(2)], str(path))
    ws, heads, rows = _read(path)
    got = {h: (rows[1][h], getattr(_at(ws, heads, 1, h).comment, "text", None))
           for h in ("Balcón", "Acepta mascotas", "Cochera", "Aire acondicionado", "Pileta", "Luminoso")}
    assert got["Balcón"] == ("Sí", "«con balcón»\n(lo dicen el texto y el sitio)")
    assert got["Acepta mascotas"] == ("No", "(lo dice el texto del aviso)")
    assert got["Cochera"] == ("No dice", "«cochera»\n(lo marcó la inmobiliaria en el sitio)")
    assert got["Aire acondicionado"] == ("No dice", "«" + "x" * 300 + "»")
    assert got["Pileta"] == ("Sí", "(el texto contradice lo que marcó el sitio (manda el texto))")
    assert got["Luminoso"] == ("No dice", None)


# == merge con el Excel previo =================================================================================
def _stage(tmp_path, items):
    path = tmp_path / "seguimiento.xlsx"
    export_tracker(items, str(path))
    return path


def test_first_run_has_no_novelty_and_later_runs_mark_new_and_changed_prices(tmp_path):
    a, b, c = _it(1, price=1_200_000), _it(2, price=900, cur="USD"), _it(3, price=2_000_000)
    path = _stage(tmp_path, [a, b, c])
    assert [r["Novedad"] for r in _read(path)[2].values()] == [None, None, None]
    fresh = [_it(1, price=1_000_000), _it(2, price=1_800, cur="USD"), _it(3, price=2_000_000),
             _it(4), _it(5, price=2_000_000, cur="USD")]
    stats = export_tracker(fresh, str(path), previous=str(path))
    assert stats == {"nuevos": 2, "actualizados": 3, "ya_no_publicados": 0, "total": 5}
    rows = _read(path)[2]
    assert list(rows) == [1, 2, 3, 4, 5]
    assert [r["Novedad"] for r in rows.values()] == [
        "Bajó de precio (antes $ 1.200.000)", "Subió de precio (antes US$ 900)", None, "Nuevo", "Nuevo"]
    assert (path.parent / "seguimiento.xlsx.bak").is_file()


def test_price_note_is_silent_when_the_comparison_means_nothing(tmp_path):
    path = _stage(tmp_path, [_it(1, price=1_200_000), _it(2, price=1_200_000), _it(3, price=1_200_000)])
    _edit(path, {(3, "Precio"): "consultar"})
    gone_price = _it(2)
    gone_price["price"]["onRequest"] = True
    fresh = [_it(1, price=1_200_000, cur="USD"), gone_price, _it(3, price=800_000)]
    export_tracker(fresh, str(path), previous=str(path))
    rows = _read(path)[2]
    assert [rows[i]["Novedad"] for i in (1, 2, 3)] == [None, None, None]


def test_user_columns_survive_and_blank_ones_do_not_overwrite(tmp_path):
    path = _stage(tmp_path, [_it(1), _it(2), _it(3)])
    visit = datetime(2026, 12, 3)
    _edit(path, {(1, "Estado"): "Contactado", (1, "Guardado"): "Sí", (1, "Visita"): visit, (1, "Puntaje (1-5)"): 4,
                 (1, "Notas"): "ver humedad", (2, "Estado"): None, (2, "Notas"): "", (3, "Puntaje (1-5)"): 0,
                 (3, "Estado"): "Descartado"})
    export_tracker([_it(1), _it(2), _it(3), _it(4)], str(path), previous=str(path))
    rows = _read(path)[2]
    user = ("Estado", "Guardado", "Visita", "Puntaje (1-5)", "Notas")
    assert [rows[1][h] for h in user] == ["Contactado", "Sí", visit, 4, "ver humedad"]
    assert [rows[2][h] for h in user] == ["Por ver", None, None, None, None]
    assert [rows[3][h] for h in user] == ["Descartado", None, None, 0, None]
    assert [rows[4][h] for h in user] == ["Por ver", None, None, None, None]


def test_listing_that_disappears_is_kept_with_its_data_and_comes_back(tmp_path):
    path = _stage(tmp_path, [_it(1, exp=50_000, flags=["sin_expensas"]), _it(2)])
    _edit(path, {(1, "Notas"): "me gustaba"})
    stats = export_tracker([_it(2)], str(path), previous=str(path))
    assert stats == {"nuevos": 0, "actualizados": 1, "ya_no_publicados": 1, "total": 2}
    ws, heads, rows = _read(path)
    gone = rows[1]
    assert (gone["Novedad"], gone["Notas"], gone["Precio"], gone["Aviso (abrir)"]) == ("Ya no publicado", "me gustaba", 1_000_000,
                                                                                         "Depto 1")
    assert (gone["A verificar"], gone["Mediana $/m² de la zona"]) == (None, None)    # se regeneran: de lo previo no se lee nada
    assert gone["Total con expensas"].startswith("=IF(ISNUMBER(") and gone["Estado"] == "Por ver"
    assert _at(ws, heads, 1, "Aviso (abrir)").hyperlink.target == "https://www.zonaprop.com.ar/propiedades/-1.html"
    assert export_tracker([_it(2)], str(path), previous=str(path))["ya_no_publicados"] == 1      # sigue dado de baja
    assert _read(path)[2][1]["Novedad"] == "Ya no publicado"
    stats = export_tracker([_it(1), _it(2)], str(path), previous=str(path))
    assert stats == {"nuevos": 0, "actualizados": 2, "ya_no_publicados": 0, "total": 2}
    assert [_read(path)[2][i]["Novedad"] for i in (1, 2)] == ["Volvió a publicarse", None]


def test_previous_headers_of_older_versions_and_loose_spelling_are_still_read(tmp_path):
    item = _it(1, geo={"inside": True, "distance_m": 0, "barrio": "Núñez"})
    path = _stage(tmp_path, [item, _it(2)])
    _edit(path, {(1, "Guardado"): "Tal vez", (1, "Visita"): datetime(2026, 12, 4), (1, "Estado"): "Visitado"},
          renames={"Guardado": "Me gustó", "Visita": "FECHA DE VISITA ", "Estado": " estado",
                   "Barrio (según el aviso)": "Barrio (según aviso)", "Barrio (según el mapa)": "Barrio real (mapa)"})
    export_tracker([_it(2)], str(path), previous=str(path))
    gone = _read(path)[2][1]
    assert (gone["Estado"], gone["Guardado"], gone["Visita"]) == ("Visitado", "Tal vez", datetime(2026, 12, 4))
    assert (gone["Barrio (según el aviso)"], gone["Barrio (según el mapa)"]) == ("Belgrano", "Núñez")


def test_user_added_columns_keep_text_numbers_dates_and_never_formulas(tmp_path):
    path = _stage(tmp_path, [_it(1), _it(2), _it(3), _it(4)])
    wb = load_workbook(path)
    ws = wb["Avisos"]
    first = ws.max_column + 1
    for i, name in enumerate(["Mi dato", "Precio", "=EVIL()", "Mi dato", "Vacía"]):
        ws.cell(row=1, column=first + i, value=name)
    ws.cell(row=2, column=first, value="texto")
    ws.cell(row=3, column=first, value=7)
    ws.cell(row=4, column=first, value="=1+1")
    ws.cell(row=5, column=first, value=date(2026, 12, 1))
    ws.cell(row=2, column=first + 1, value="no es propia")
    ws.cell(row=2, column=first + 2, value="@x")
    ws.cell(row=5, column=first + 2, value=True)
    ws.cell(row=2, column=first + 3, value="repetida")
    wb.save(path)
    export_tracker([_it(1), _it(2), _it(3), _it(4)], str(path), previous=str(path))
    ws, heads, rows = _read(path)
    assert heads[-3:] == ["Mi dato", "'=EVIL()", "Vacía"] and heads.count("Precio") == 1
    assert [rows[i]["Mi dato"] for i in (1, 2, 3, 4)] == ["texto", 7, "'=1+1", datetime(2026, 12, 1)]
    assert (rows[1]["'=EVIL()"], rows[4]["'=EVIL()"]) == ("'@x", True)
    assert rows[1]["Precio"] == 1_000_000 and all(c.data_type != "f" for row in ws.iter_rows(min_col=len(heads) - 1) for c in row)


def test_manual_rows_survive_even_with_a_long_gap_but_not_forever(tmp_path):
    path = _stage(tmp_path, [_it(1)])
    _edit(path, {(1, "Notas"): "ok"})
    wb = load_workbook(path)
    ws = wb["Avisos"]
    ws["B203"] = "a 200 filas vacías"       # filas 3..202 vacías
    ws["B500"] = "demasiado lejos"
    wb.save(path)
    stats = export_tracker([_it(1)], str(path), previous=str(path))
    assert stats == {"nuevos": 0, "actualizados": 1, "ya_no_publicados": 0, "total": 2}
    ws = _read(path)[0]
    assert [ws.cell(row=r, column=2).value for r in (2, 3)] == ["Depto 1", "a 200 filas vacías"]
    assert ws.max_row == 3


def test_manual_row_with_only_a_user_column_is_a_row_without_id(tmp_path):
    path = _stage(tmp_path, [_it(1)])
    wb = load_workbook(path)
    ws = wb["Avisos"]
    col = ws.max_column + 1
    ws.cell(row=1, column=col, value="Mi columna")
    ws.cell(row=3, column=col, value="sólo esto")
    wb.save(path)
    stats = export_tracker([_it(1)], str(path), previous=str(path))
    assert stats == {"nuevos": 0, "actualizados": 1, "ya_no_publicados": 0, "total": 2}
    rows = _read(path)[2]
    assert rows[None]["Mi columna"] == "sólo esto" and rows[None]["Estado"] is None


def test_tampered_previous_excel_cannot_bring_formulas_back(tmp_path):
    path = _stage(tmp_path, [_it(1, exp=10_000), _it(2)])
    evil = '=HYPERLINK("http://evil.example","x")'
    _edit(path, {(1, "Notas"): evil, (1, "Estado"): "=1+1", (1, "Precio"): "+cmd", (1, "Moneda"): "@x",
                 (1, "Total con expensas"): evil, (1, "Precio por m²"): evil, (1, "Vs. Zona (%)"): evil,
                 (1, "Aviso (abrir)"): evil, (1, "Mapa / Street View"): evil, (1, "Subte más cercano"): evil,
                 (1, "WhatsApp publicado"): evil})
    export_tracker([_it(2)], str(path), previous=str(path))
    ws, heads, rows = _read(path)
    formulas = {"Total con expensas", "Precio por m²", "Vs. Zona (%)"}
    for h in heads:
        cell = _at(ws, heads, 1, h)
        assert (cell.data_type == "f") == (h in formulas), (h, cell.value)
    letter = {h: ws.cell(row=1, column=i).column_letter for i, h in enumerate(heads, 1)}
    p, e, m, q, z = (letter[h] for h in ("Precio", "Expensas ($)", "m²", "Precio por m²", "Mediana $/m² de la zona"))
    assert rows[1]["Total con expensas"] == f'=IF(ISNUMBER({p}2),{p}2+N({e}2),"")'
    assert rows[1]["Precio por m²"] == f'=IF(AND(ISNUMBER({p}2),ISNUMBER({m}2),N({m}2)>0),{p}2/{m}2,"")'
    assert rows[1]["Vs. Zona (%)"] == f'=IF(OR({z}2="",{q}2=""),"",{q}2/{z}2-1)'
    assert (rows[1]["Notas"], rows[1]["Estado"], rows[1]["Moneda"]) == (evil, "=1+1", "@x")
    assert rows[1]["Mapa / Street View"] is None and _at(ws, heads, 1, "Mapa / Street View").hyperlink is None
    assert rows[1]["Subte más cercano"] == "'" + evil and _at(ws, heads, 1, "WhatsApp publicado").hyperlink is None
    assert _at(ws, heads, 1, "Aviso (abrir)").hyperlink.target == "https://www.zonaprop.com.ar/propiedades/-1.html"


def test_previous_total_that_was_not_a_formula_stays_empty_and_comments_are_kept(tmp_path):
    attrs = {"balcon": {"value": "si", "source": "texto", "evidence": "balcón"}}
    usd = _it(1, price=900, cur="USD", exp=50_000, attributes=attrs)
    path = _stage(tmp_path, [usd, _it(2, exp=10_000)])
    export_tracker([_it(2, exp=10_000)], str(path), previous=str(path))
    ws, heads, rows = _read(path)
    assert rows[1]["Total con expensas"] is None and rows[1]["Precio por m²"].startswith("=IF(AND(")
    assert _at(ws, heads, 1, "Total con expensas").comment.text.startswith("El precio está en dólares y las expensas en pesos")
    assert _at(ws, heads, 1, "Balcón").comment.text == "«balcón»\n(lo dice el texto del aviso)"
    assert rows[2]["Total con expensas"].startswith("=IF(ISNUMBER(")


def test_a_listing_repeated_in_the_search_is_counted_once_and_does_not_make_a_median(tmp_path):
    items = [*_zone(4), _zone(4)[0]]
    path = tmp_path / "d.xlsx"
    stats = export_tracker(items, str(path))
    assert stats == {"nuevos": 4, "actualizados": 0, "ya_no_publicados": 0, "total": 4}
    assert {r["Mediana $/m² de la zona"] for r in _read(path)[2].values()} == {None}
    export_tracker([*_zone(5), _zone(5)[0]], str(path))
    assert {r["Mediana $/m² de la zona"] for r in _read(path)[2].values()} == {300_000}


# == hoja Resumen ==============================================================================================
def _market():
    """Chico ARS (5 avisos válidos + 1 precio absurdo), Otra ARS (2) y una zona en USD (1)."""
    chico = [_it(k, price=k * 1_000_000, m2=10, exp=100_000 if k != 3 else None, title=f"Chico {k}", rooms=k)
             for k in range(1, 6)]
    otra = [_it(10 + k, price=2_000_000 * k, m2=20, zone="Otra") for k in (1, 2)]
    return [*chico, *otra, _it(20, price=1000, m2=50, zone="Dolar", cur="USD"), _it(30, price=1, m2=10)]


def test_summary_zone_table_has_medians_totals_and_extremes_per_zone(tmp_path):
    path = tmp_path / "s.xlsx"
    export_tracker(_market(), str(path))
    ws = load_workbook(path)["Resumen"]
    table = [[ws.cell(row=r, column=c).value for c in range(1, 9)] for r in range(7, 12)]
    assert table == [
        ["Zona", "Moneda", "Avisos", "Mediana precio", "Mediana total con expensas", "Mediana precio por m²",
         "Precio mínimo", "Precio máximo"],
        ["Chico", "ARS", 5, 3_000_000, 3_000_000, 300_000, 1_000_000, 5_000_000],
        ["Otra", "ARS", 2, 3_000_000, 3_000_000, 150_000, 2_000_000, 4_000_000],
        ["Dolar", "USD", 1, 1000, None, 20, 1000, 1000],
        [None] * 8,
    ]
    assert [ws.cell(row=r, column=3).number_format for r in (8, 9, 10)] == [
        "#,##0", '#,##0" (pocos avisos)"', '#,##0" (pocos avisos)"']
    assert ws["D8"].number_format == '"$" #,##0;("$" #,##0);"-"' and ws["D10"].number_format.startswith('"US$"')
    assert [ws[c].value for c in ("A4", "C4", "E4", "G4")] == [
        "Avisos publicados", "Nuevos en esta corrida", "Dados de baja (conservados)", "Zonas activas"]
    assert [ws[c].value for c in ("A5", "C5", "E5", "G5")] == [9, 9, 0, 3]
    assert ws["A1"].value == "Radar de alquileres · datos de Zonaprop"
    assert "al menos 5 avisos" in ws["A2"].value


def test_summary_puts_the_currency_with_most_listings_first_and_ignores_gone_and_manual_rows(tmp_path):
    usd = [_it(k, price=100_000 * k, m2=10, zone="Dolar", cur="USD", operation="sale") for k in range(1, 4)]
    path = _stage(tmp_path, [*usd, _it(10, zone="Pesos"), _it(11, zone="Pesos"), _it(12, zone="Aparte")])
    wb = load_workbook(path)
    wb["Avisos"]["B8"] = "fila manual sin ID"
    wb.save(path)
    export_tracker([*usd, _it(10, zone="Pesos"), _it(11, zone="Pesos")], str(path), previous=str(path))
    ws = load_workbook(path)["Resumen"]
    assert [[ws.cell(row=r, column=c).value for c in (1, 2, 3)] for r in (8, 9, 10)] == [
        ["Dolar", "USD", 3], ["Pesos", "ARS", 2], [None, None, None]]
    assert ws["A1"].value == "Radar de ventas · datos de Zonaprop"
    assert [ws[c].value for c in ("C5", "E5", "G5")] == [0, 1, 2]


def test_summary_ranks_the_cheapest_per_m2_against_their_own_zone(tmp_path):
    items = _market()
    path = tmp_path / "s.xlsx"
    export_tracker(items, str(path))
    ws = load_workbook(path)["Resumen"]
    assert ws["A19"].value == "Top oportunidades detectadas (menor $/m² frente a su propia zona)"
    assert [ws.cell(row=20, column=c).value for c in (1, 2, 3, 4, 6, 7, 8)] == [
        "Rank · Zona", "Amb.", "m²", "Aviso (abrir)", "Total c/expensas", "Precio por m²", "Vs. mediana zona"]
    got = [[ws.cell(row=r, column=c).value for c in (1, 2, 3, 4, 6, 7)] for r in range(21, 27)]
    assert got == [
        ["#1 · Chico", "1 amb", "10 m²", "Chico 1", 1_100_000, 100_000],
        ["#2 · Chico", "2 amb", "10 m²", "Chico 2", 2_100_000, 200_000],
        ["#3 · Chico", "3 amb", "10 m²", "Chico 3", 3_000_000, 300_000],
        ["#4 · Chico", "4 amb", "10 m²", "Chico 4", 4_100_000, 400_000],
        ["#5 · Chico", "5 amb", "10 m²", "Chico 5", 5_100_000, 500_000], [None] * 6]
    assert [ws.cell(row=r, column=8).value for r in range(21, 26)] == pytest.approx([-2 / 3, -1 / 3, 0, 1 / 3, 2 / 3])
    assert [ws.cell(row=r, column=8).font.color.rgb[-6:] for r in (22, 23)] == ["166534", "1C1917"]
    assert ws["D21"].hyperlink.target == "https://www.zonaprop.com.ar/propiedades/-1.html"
    assert ws["F21"].number_format == '"$" #,##0' and ws["H21"].number_format == '+0.0%;-0.0%;"0.0%"'


def test_summary_top_deals_are_ten_and_skip_gone_bad_and_other_currency(tmp_path):
    path = _stage(tmp_path, [*_zone(12), _it(1, price=1, m2=10), _it(2, price=1000, m2=10, cur="USD")])
    export_tracker([*_zone(12)[1:], _it(1, price=1, m2=10), _it(2, price=1000, m2=10, cur="USD")], str(path), previous=str(path))
    ws = load_workbook(path)["Resumen"]
    names = [ws.cell(row=r, column=1).value for r in range(1, 60)]
    first = names.index("Rank · Zona") + 1
    ranks = [ws.cell(row=r, column=1).value for r in range(first + 1, first + 12)]
    assert ranks[0] == "#1 · Chico" and ranks[9] == "#10 · Chico" and ranks[10] is None
    assert [ws.cell(row=first + 1 + i, column=7).value for i in range(10)] == [200_000 + 100_000 * i for i in range(10)]


def test_summary_without_enough_zones_has_no_benchmark_block_and_usd_panel_follows_the_currency(tmp_path):
    path = tmp_path / "s.xlsx"
    export_tracker([_it(1, price=100_000, m2=10, cur="USD", operation="sale")], str(path))
    ws = load_workbook(path)["Resumen"]
    assert "Máximo zonal" not in [c.value for c in ws["A"]]
    panel = {ws.cell(row=r, column=10).value: ws.cell(row=r, column=11).value for r in range(8, 25)}
    assert panel["Precio medio de tus guardados (US$)"].endswith('"USD"),"Sin guardados")')
    assert panel["Total medio c/expensas de tus guardados ($)"].endswith('"ARS"),"Sin guardados")')
    assert ws["K17"].number_format == '"US$" #,##0' and ws["K12"].number_format == "#,##0"


def test_summary_panel_and_benchmark_block_formulas(tmp_path):
    path = tmp_path / "s.xlsx"
    export_tracker(_market(), str(path))
    wb = load_workbook(path)
    ws, avisos = wb["Resumen"], wb["Avisos"]
    letter = {c.value: c.column_letter for c in avisos[1]}

    def rng(header):
        return f"Avisos!${letter[header]}$2:${letter[header]}$3000"

    panel = {ws.cell(row=r, column=10).value: ws.cell(row=r, column=11).value for r in range(8, 25)}
    assert [panel[f"Estado: {s}"] for s in ("Por ver", "Descartado")] == [
        f'=COUNTIF({rng("Estado")},"Por ver")', f'=COUNTIF({rng("Estado")},"Descartado")']
    assert panel["Guardados (Guardado = Sí)"] == f'=COUNTIF({rng("Guardado")},"Sí")'
    assert panel["Próxima visita agendada"] == f'=_xlfn.MINIFS({rng("Visita")},{rng("Visita")},">="&TODAY())'
    assert panel["Próxima visita: aviso"] == (
        f'=IF(K14>0,IFERROR(INDEX({rng("ID")},MATCH(K14,{rng("Visita")},0)),""),"")')
    assert ws["J14"].value == "Próxima visita agendada"
    assert panel["Mejor puntaje cargado"] == f'=MAX({rng("Puntaje (1-5)")})'
    assert panel["Precio medio de tus guardados ($)"] == (
        f'=IFERROR(AVERAGEIFS({rng("Precio")},{rng("Guardado")},"Sí",{rng("Moneda")},"ARS"),"Sin guardados")')
    assert panel["Total medio c/expensas de tus guardados ($)"] == (
        f'=IFERROR(AVERAGEIFS({rng("Total con expensas")},{rng("Guardado")},"Sí",{rng("Moneda")},"ARS"),"Sin guardados")')
    assert panel["Oportunidades (≤ -10% vs zona)"] == f'=COUNTIF({rng("Vs. Zona (%)")},"<=-0.1")'
    assert panel["Con balcón confirmado"] == f'=COUNTIF({rng("Balcón")},"Sí")'
    assert panel["Aceptan mascotas (Sí)"] == f'=COUNTIF({rng("Acepta mascotas")},"Sí")'
    assert panel["Avisos visibles (según filtro)"] == f'=SUBTOTAL(103,{rng("ID")})'
    block = [[ws.cell(row=r, column=c).value for c in range(1, 9)] for r in range(12, 17)]
    assert block == [
        ["Máximo zonal", "ARS", "=SUM(C8:C9)", "=MAX(D8:D9)", "=MAX(E8:E9)", "=MAX(F8:F9)", "=MAX(G8:G9)", "=MAX(H8:H9)"],
        ["Percentil 75", "ARS", None, "=PERCENTILE(D8:D9,0.75)", "=PERCENTILE(E8:E9,0.75)", "=PERCENTILE(F8:F9,0.75)",
         "=PERCENTILE(G8:G9,0.75)", "=PERCENTILE(H8:H9,0.75)"],
        ["Mediana inter-barrial", "ARS", None, "=MEDIAN(D8:D9)", "=MEDIAN(E8:E9)", "=MEDIAN(F8:F9)", "=MEDIAN(G8:G9)",
         "=MEDIAN(H8:H9)"],
        ["Percentil 25", "ARS", None, "=PERCENTILE(D8:D9,0.25)", "=PERCENTILE(E8:E9,0.25)", "=PERCENTILE(F8:F9,0.25)",
         "=PERCENTILE(G8:G9,0.25)", "=PERCENTILE(H8:H9,0.25)"],
        ["Mínimo zonal", "ARS", None, "=MIN(D8:D9)", "=MIN(E8:E9)", "=MIN(F8:F9)", "=MIN(G8:G9)", "=MIN(H8:H9)"],
    ]


# == más reglas de una fila ====================================================================================
def test_row_details_that_change_what_the_user_reads(tmp_path):
    far = _it(1, rooms="3", attributes={"dueno_directo": {"value": "no", "source": "texto", "evidence": None}})
    far["location"].update(latitude=-34.50, longitude=-58.50)
    odd = _it("1" * 50)
    bad, unpriced = _it(3, price=1), _it(4, price=None)
    unpriced["price"]["onRequest"] = True
    mixed = _it(5, price=900, cur="USD", exp=50_000)
    path = tmp_path / "d.xlsx"
    export_tracker([far, odd, bad, unpriced, mixed], str(path))
    ws, heads, rows = _read(path)
    assert (rows[1]["Ambientes"], rows[1]["Tipo de anunciante"], rows[1]["Subte más cercano"]) == (None, "Inmobiliaria", None)
    assert tracker.nearest_subte((-34.50, -58.50))["d"] > tracker.EXCEL_SUBTE_M       # lejos para el Excel, cerca para el mapa
    assert [r["ID"] for r in rows.values()][1] == "1" * 40
    cell = lambda pid, h: _at(ws, heads, pid, h)
    for header in ("Total con expensas", "Precio por m²", "Vs. Zona (%)"):
        assert cell(3, header).value is None, header
    assert cell(3, "Precio").comment.text == (
        "Precio dudoso: parece un error de carga del anunciante. Confirmalo antes de comparar.")
    assert cell(4, "Total con expensas").comment is None and cell(4, "Precio").comment is None
    assert cell(5, "Total con expensas").comment.text == (
        "El precio está en dólares y las expensas en pesos (o no se informan): no se suman monedas distintas.")
    assert cell(5, "Total con expensas").value is None and cell(5, "Precio por m²").value.startswith("=IF(AND(")


def test_whatsapp_link_needs_between_8_and_15_digits_also_for_rows_that_left(tmp_path):
    numbers = {1: "1234567", 2: "12345678", 3: "123456789012345", 4: "1234567890123456", 5: "wa: +54 9 11 5555-1234"}
    items = [_it(k, contact={"whatsapp": v}) for k, v in numbers.items()]
    path = tmp_path / "w.xlsx"
    export_tracker(items, str(path))
    ws, heads, _ = _read(path)
    assert [_at(ws, heads, k, "WhatsApp publicado").value for k in numbers] == [
        None, "12345678", "123456789012345", None, "5491155551234"]
    export_tracker([_it(9)], str(path), previous=str(path))                 # los cinco quedan como "Ya no publicado"
    ws, heads, _ = _read(path)
    assert [getattr(_at(ws, heads, k, "WhatsApp publicado").hyperlink, "target", None) for k in numbers] == [
        None, "https://wa.me/12345678", "https://wa.me/123456789012345", None, "https://wa.me/5491155551234"]
    _edit(path, {(2, "WhatsApp publicado"): "1234567", (3, "WhatsApp publicado"): "1234567890123456",
                 (5, "WhatsApp publicado"): "+54 9 11 5555-1234"})
    export_tracker([_it(9)], str(path), previous=str(path))
    ws, heads, _ = _read(path)
    assert [_at(ws, heads, k, "WhatsApp publicado").hyperlink for k in (2, 3)] == [None, None]
    assert _at(ws, heads, 5, "WhatsApp publicado").hyperlink.target == "https://wa.me/5491155551234"


def test_zone_names_that_start_like_a_formula_still_get_their_median(tmp_path):
    path = tmp_path / "z.xlsx"
    export_tracker(_zone(5, zone="-Norte"), str(path))
    rows = _read(path)[2]
    assert {r["Mediana $/m² de la zona"] for r in rows.values()} == {300_000}
    assert load_workbook(path)["Resumen"]["A8"].value == "'-Norte"
    assert tracker.zone_medians([_it(1, zone="z" * 100)] * 5) == {"ARS:" + "z" * 60: 20_000}


def test_a_gone_listing_does_not_get_a_zone_median_but_its_zone_mates_do(tmp_path):
    path = _stage(tmp_path, _zone(6))
    export_tracker(_zone(6)[1:], str(path), previous=str(path))
    rows = _read(path)[2]
    assert rows[1001]["Novedad"] == "Ya no publicado" and rows[1001]["Mediana $/m² de la zona"] is None
    assert {rows[k]["Mediana $/m² de la zona"] for k in range(1002, 1007)} == {400_000}      # 200k..600k


def test_nearest_subte_returns_the_closest_station_within_the_limit():
    line, name, lat, lon = _station()
    assert tracker.nearest_subte(None) is None
    assert tracker.nearest_subte((lat, lon)) == {"s": name, "l": line, "d": 0}
    assert tracker.nearest_subte((lat, lon), max_m=0.0) == {"s": name, "l": line, "d": 0}      # el tope es inclusivo
    assert tracker.nearest_subte((-34.50, -58.50))["d"] == pytest.approx(7071, abs=2)
    assert tracker.nearest_subte((-34.50, -58.50), max_m=7000) is None
    assert tracker.nearest_subte((-31.4, -64.2)) is None


@pytest.mark.parametrize("items, expected", [
    ([{"operation": "sale"}, {"operation": "sale"}, {"operation": "rent"}], "ventas"),
    ([{"operation": "rent"}, {"operation": "sale"}, {"operation": "rent"}], "alquileres"),
    ([{"operation": "temporary_rent"}, {"operation": "temporary_rent"}, {"operation": "sale"}], "alquileres temporarios"),
    ([{"price": {"currency": "USD"}}, {"price": {"currency": "ARS"}}], "alquileres"),
    ([{"price": {"currency": "USD"}}, {"price": {"currency": "ARS"}}, {"price": {"currency": "ARS"}}], "alquileres"),
    ([{"price": {"currency": "USD"}}, {"price": {"currency": "USD"}}, {"price": {"currency": "ARS"}}], "ventas"),
    ([], "alquileres"),
])
def test_kind_of_names_the_search_by_the_majority_operation_or_currency(items, expected):
    assert tracker.kind_of(items) == expected


def test_row_id_of_a_whole_float_is_the_integer_text():
    assert tracker._row_id({"id": 123.0}) == "123" and tracker._row_id({"id": 123.5}) == "123.5"
    assert tracker._row_id({"id": 7}) == "7" and tracker._row_id({"id": ""}) is None and tracker._row_id({}) is None


def test_array_formula_in_a_previous_user_cell_comes_back_as_text(tmp_path):
    from openpyxl.worksheet.formula import ArrayFormula

    path = _stage(tmp_path, [_it(1), _it(2)])
    wb = load_workbook(path)
    ws = wb["Avisos"]
    heads = [c.value for c in ws[1]]
    notas, extra = heads.index("Notas") + 1, len(heads) + 1
    ws.cell(row=1, column=extra, value="Mía")
    ws.cell(row=2, column=notas).value = ArrayFormula(ws.cell(row=2, column=notas).coordinate, "=SUM(1,2)")
    ws.cell(row=2, column=extra).value = ArrayFormula(ws.cell(row=2, column=extra).coordinate, "=SUM(3,4)")
    wb.save(path)
    export_tracker([_it(1), _it(2)], str(path), previous=str(path))
    ws, heads, _ = _read(path)
    assert [(c.data_type, c.value) for c in (_at(ws, heads, 1, "Notas"), _at(ws, heads, 1, "Mía"))] == [
        ("s", "=SUM(1,2)"), ("s", "'=SUM(3,4)")]


# == lectura del Excel anterior: topes y filas raras ===========================================================
def _with_url(lat, lon):
    return f"https://www.google.com/maps/search/?api=1&query={lat},{lon}"


@pytest.mark.parametrize("url, accepted", [
    (_with_url("-34.5", "-58." + "9" * (120 - len(_with_url("-34.5", "-58.")))), True),         # 120 caracteres
    (_with_url("-34.5", "-58." + "9" * (121 - len(_with_url("-34.5", "-58.")))), False),        # 121
    (_with_url("0.0", "-58.4"), True), (_with_url("-34.5", "0.0"), True), (_with_url("0.0", "0.0"), False),
    (_with_url("90.0", "180.0"), True), (_with_url("-90.0", "-180.0"), True),
    (_with_url("90.5", "0.5"), False), (_with_url("-90.5", "0.5"), False),
    (_with_url("45.5", "180.5"), False), (_with_url("45.5", "-180.5"), False),
    ("https://www.google.com/maps/search/?api=1&query=-34.5,-58.4&x=1", False),
    ("http://www.google.com/maps/search/?api=1&query=-34.5,-58.4", False),
    ("https://evil.example/maps/search/?api=1&query=-34.5,-58.4", False),
])
def test_previous_maps_link_is_kept_only_for_plain_google_maps_coordinates(url, accepted):
    from types import SimpleNamespace as NS

    got = tracker._safe_maps_hyperlink(NS(value="Ver en Google Maps", hyperlink=NS(target=url)))
    assert (got is not None) is accepted


def test_gone_listing_keeps_a_capped_subte_text_and_its_map_label_only_if_known(tmp_path):
    items = []
    for k in (1, 2):
        it = _it(k)
        it["location"].update(latitude=_station()[2], longitude=_station()[3], addressVisibility="APPROXIMATE")
        items.append(it)
    path = _stage(tmp_path, items)
    _edit(path, {(1, "Subte más cercano"): "x" * 200, (2, "Mapa / Street View"): "Mi propio texto"})
    export_tracker([_it(9)], str(path), previous=str(path))
    ws, heads, rows = _read(path)
    assert rows[1]["Subte más cercano"] == "x" * 80
    assert (rows[1]["Mapa / Street View"], rows[2]["Mapa / Street View"]) == ("Zona aprox. (Maps)", "Ver en Google Maps")
    assert _at(ws, heads, 2, "Mapa / Street View").hyperlink.target.startswith("https://www.google.com/maps/search/?api=1&query=-34.60")


def test_rows_without_id_or_repeated_in_the_middle_do_not_stop_the_merge(tmp_path):
    path = _stage(tmp_path, [_it(1), _it(2), _it(3)])
    wb = load_workbook(path)
    ws = wb["Avisos"]
    ws.insert_rows(3, amount=2)
    ws["B3"] = "fila manual"
    ws["A4"], ws["B4"] = 1, "repetida"
    wb.save(path)
    stats = export_tracker([_it(1), _it(2), _it(3)], str(path), previous=str(path))
    assert stats == {"nuevos": 0, "actualizados": 3, "ya_no_publicados": 0, "total": 4}
    assert [r["Aviso (abrir)"] for r in _read(path)[2].values()] == ["Depto 1", "fila manual", "Depto 2", "Depto 3"]


@pytest.mark.parametrize("empty_rows, kept", [(200, True), (201, False)])
def test_blank_first_rows_count_towards_the_empty_run_limit(tmp_path, empty_rows, kept):
    path = _stage(tmp_path, [_it(1)])
    wb = load_workbook(path)
    ws = wb["Avisos"]
    ws.delete_rows(2)
    ws.cell(row=2 + empty_rows, column=2, value="fila lejana")
    wb.save(path)
    stats = export_tracker([_it(1)], str(path), previous=str(path))
    assert stats["total"] == (2 if kept else 1)


def test_only_the_first_rows_of_a_huge_previous_are_read(tmp_path, monkeypatch):
    items = [_it(k) for k in range(1, 6)]
    path = _stage(tmp_path, items)
    monkeypatch.setattr(tracker, "MAX_PREVIOUS_ROWS", 3)
    stats = export_tracker(items, str(path), previous=str(path))
    assert stats == {"nuevos": 2, "actualizados": 3, "ya_no_publicados": 0, "total": 5}


def test_previous_that_cannot_be_opened_says_why_and_user_column_names_are_capped(tmp_path):
    junk = tmp_path / "roto.xlsx"
    junk.write_bytes(b"no soy un zip")
    with pytest.raises(ValueError, match=r"BadZipFile"):
        export_tracker([_it(1)], str(junk), previous=str(junk))
    path = _stage(tmp_path, [_it(1)])
    wb = load_workbook(path)
    ws = wb["Avisos"]
    ws.cell(row=1, column=ws.max_column + 1, value="n" * 100)
    wb.save(path)
    export_tracker([_it(1)], str(path), previous=str(path))
    assert _read(path)[1][-1] == "n" * 60


# == cómo queda escrita la hoja Avisos =========================================================================
def test_cell_formats_follow_the_currency_and_the_columns_they_belong_to(tmp_path):
    usd = _it(1, price=900, cur="USD", exp=50, modifiedAt="2026-11-25T11:48:25-0300", operation="rent")
    usd["expenses"]["currency"] = "USD"
    path = tmp_path / "f.xlsx"
    export_tracker([usd, _it(2, exp=10_000, link=None)], str(path))
    ws, heads, _ = _read(path)
    fmt = lambda pid, h: _at(ws, heads, pid, h).number_format
    us, ars = '"US$" #,##0;("US$" #,##0);"-"', '"$" #,##0;("$" #,##0);"-"'
    assert [fmt(1, h) for h in ("Precio", "Precio por m²", "Mediana $/m² de la zona", "Para entrar (estimado)")] == [us] * 4
    assert [fmt(2, h) for h in ("Precio", "Total con expensas", "Precio por m²", "Para entrar (estimado)")] == [ars] * 4
    assert (fmt(1, "Expensas ($)"), fmt(1, "Total con expensas"), fmt(2, "Expensas ($)")) == (us, us, ars)
    assert fmt(1, "Vs. Zona (%)") == '+0.0%;-0.0%;"0.0%"'
    assert fmt(1, "Publicado / modificado") == fmt(1, "Visita") == "dd/mm/yyyy"


def test_only_real_links_look_like_links_and_previous_comments_are_capped(tmp_path):
    path = _stage(tmp_path, [_it("AB1"), _it(2, attributes={"balcon": {"value": "si", "source": "texto", "evidence": "x"}})])
    wb = load_workbook(path)
    ws = wb["Avisos"]
    ws.cell(row=3, column=[c.value for c in ws[1]].index("Balcón") + 1).comment = Comment("c" * 900, "otro")
    wb.save(path)
    export_tracker([_it(9)], str(path), previous=str(path))
    ws, heads, _ = _read(path)
    assert (_at(ws, heads, "AB1", "Aviso (abrir)").font.underline, _at(ws, heads, 2, "Aviso (abrir)").font.underline) == (
        None, "single")
    assert _at(ws, heads, 2, "Balcón").comment.text == "c" * 600


def test_columns_with_nothing_to_compare_are_hidden(tmp_path):
    a, b = _it(1, rooms=2), _it(2, rooms=3)
    a["conditions"] = {"ajuste_indice": "ICL"}
    a["geo"] = b["geo"] = {"inside": True, "distance_m": 0, "barrio": "Belgrano"}
    path = _stage(tmp_path, [a, b])
    wb = load_workbook(path)
    ws = wb["Avisos"]
    ws.cell(row=1, column=ws.max_column + 1, value="Mía 1")
    ws.cell(row=1, column=ws.max_column + 1, value="Mía 2")
    ws.cell(row=2, column=ws.max_column, value="x")
    wb.save(path)
    export_tracker([a, b], str(path), previous=str(path), need=["balcon"])
    ws, heads, _ = _read(path)
    dim = lambda h: ws.column_dimensions[ws.cell(row=1, column=heads.index(h) + 1).column_letter]
    flat = ("Moneda", "Dueño directo", "Anunciante", "Tipo de anunciante", "Subte más cercano")
    assert [bool(dim(h).hidden) for h in flat] == [True] * 5
    assert [bool(dim(h).hidden) for h in ("Ambientes", "Ajuste", "Precio", "Estado", "Notas", "Balcón")] == [False] * 6
    assert bool(dim("Mediana $/m² de la zona").hidden) and bool(dim("Cochera").hidden)


def test_sheet_ranges_cover_the_filter_the_validations_and_the_user_columns(tmp_path):
    path = _stage(tmp_path, [_it(1), _it(2)])
    wb = load_workbook(path)
    wb["Avisos"].cell(row=1, column=len(tracker.COLUMNS) + 1, value="Mía")
    wb["Avisos"].cell(row=2, column=len(tracker.COLUMNS) + 1, value="dato")
    wb.save(path)
    export_tracker([_it(1), _it(2)], str(path), previous=str(path))
    wb = load_workbook(path)
    ws, heads, _ = _read(path)
    letter = {h: ws.cell(row=1, column=i).column_letter for i, h in enumerate(heads, 1)}
    assert heads[-1] == "Mía" and ws.auto_filter.ref == f"A1:{letter['Mía']}3"
    assert {str(dv.sqref) for dv in ws.data_validations.dataValidation} == {
        f"{letter[h]}2:{letter[h]}3000" for h in ("Estado", "Guardado", "Visita", "Puntaje (1-5)")}
    dv = {dv.type: dv for dv in ws.data_validations.dataValidation}
    assert (dv["date"].operator, dv["date"].formula1) == ("greaterThan", "DATE(2020,1,1)")
    ranges = {str(cf.sqref) for cf in ws.conditional_formatting}
    assert f"A2:{letter['Mía']}3000" in ranges and f"{letter['Estado']}2:{letter['Estado']}3000" not in ranges
    assert f"{letter['Vs. Zona (%)']}2:{letter['Vs. Zona (%)']}3000" in ranges
    assert wb.calculation.fullCalcOnLoad is True and wb.properties.creator == "zonaprop-mcp"
    assert wb.active.title == "Resumen"


def test_an_export_with_no_listings_is_a_valid_empty_workbook(tmp_path):
    path = tmp_path / "v.xlsx"
    assert export_tracker([], str(path)) == {"nuevos": 0, "actualizados": 0, "ya_no_publicados": 0, "total": 0}
    ws = load_workbook(path)["Avisos"]
    assert ws.max_row == 1 and ws.auto_filter.ref.endswith("2")
    assert load_workbook(path)["Resumen"]["A5"].value == 0


# == Resumen: monedas, bajas, gráficos =========================================================================
def _usd(n, zone="Dolar", base=100_000, id0=100, **extra):
    return [_it(id0 + k, price=base * k, m2=10, zone=zone, cur="USD", operation="sale", title=f"{zone} {k}", **extra)
            for k in range(1, n + 1)]


def test_summary_counts_gone_listings_apart_and_small_areas_still_count(tmp_path):
    path = _stage(tmp_path, [*_zone(5), _it(1, price=200_000, m2=1, zone="Uno")])
    export_tracker([*_zone(5)[1:], _it(1, price=200_000, m2=1, zone="Uno")], str(path), previous=str(path))
    ws = load_workbook(path)["Resumen"]
    assert [ws[c].value for c in ("A5", "C5", "E5", "G5")] == [5, 0, 1, 2]
    assert [[ws.cell(row=r, column=c).value for c in (1, 3, 6)] for r in (8, 9)] == [["Chico", 4, 350_000], ["Uno", 1, 200_000]]
    unit = _stage(tmp_path, [_it(k, price=100_000 * k, m2=1, zone="Uno") for k in range(1, 6)])
    ws = load_workbook(unit)["Resumen"]
    assert ws["F8"].value == 300_000 and ws["A13"].value == "#1 · Uno" and ws["C13"].value == "1 m²"


def test_summary_with_usd_as_main_currency_has_usd_block_formats_and_one_total_less_series(tmp_path):
    path = tmp_path / "u.xlsx"
    export_tracker([*_usd(5), *_usd(3, zone="Otra", base=50_000, id0=200, exp=1000), _it(1, price=1_000_000, m2=10)], str(path))
    ws = load_workbook(path)["Resumen"]
    assert [[ws.cell(row=r, column=c).value for c in (1, 2, 3)] for r in (8, 9, 10)] == [
        ["Dolar", "USD", 5], ["Otra", "USD", 3], ["Chico", "ARS", 1]]
    block = {ws.cell(row=r, column=1).value: [ws.cell(row=r, column=c).value for c in (2, 3, 4, 5, 6)] for r in range(12, 17)}
    assert block["Máximo zonal"] == ["USD", "=SUM(C8:C9)", "=MAX(D8:D9)", None, "=MAX(F8:F9)"]
    assert block["Mínimo zonal"] == ["USD", None, "=MIN(D8:D9)", None, "=MIN(F8:F9)"]
    assert ws["D13"].number_format == '"US$" #,##0;("US$" #,##0);"-"'
    top = [[ws.cell(row=r, column=c).value for c in (1, 6, 7)] for r in range(21, 24)]
    assert top == [["#1 · Dolar", 100_000, 10_000], ["#2 · Dolar", 200_000, 20_000], ["#3 · Dolar", 300_000, 30_000]]
    assert ws["F21"].number_format == '"US$" #,##0' and ws["G21"].number_format == '"US$" #,##0'
    assert [(c.anchor._from.col, c.anchor._from.row, len(c.series)) for c in ws._charts] == [(9, 23, 1), (9, 42, 1)]


def test_summary_deals_and_charts_follow_the_main_currency_and_peso_totals(tmp_path):
    path = tmp_path / "c.xlsx"
    export_tracker([*_zone(6), *_usd(5)], str(path))
    ws = load_workbook(path)["Resumen"]
    names = [ws.cell(row=r, column=1).value for r in range(1, 40)]
    first = names.index("Rank · Zona") + 1
    deals = [ws.cell(row=r, column=1).value for r in range(first + 1, first + 12)]
    assert deals[:6] == [f"#{k} · Chico" for k in range(1, 7)] and deals[6:] == [None] * 5
    assert [(c.anchor._from.col, c.anchor._from.row) for c in ws._charts] == [(9, 23), (9, 42)]
    assert [[s.val.numRef.f for s in c.series] for c in ws._charts] == [
        ["'Resumen'!$D$8", "'Resumen'!$E$8"], ["'Resumen'!$F$8"]]
    assert ws._charts[0].series[0].cat.numRef.f == "'Resumen'!$A$8"


def test_total_with_expenses_never_silently_drops_declared_expenses(tmp_path):
    """Precio y expensas en dólares se suman: las expensas tienen que estar en la celda que suma la fórmula."""
    item = _it(1, price=900, cur="USD", exp=50)
    item["expenses"]["currency"] = "USD"
    path = tmp_path / "t.xlsx"
    export_tracker([item], str(path))
    ws, heads, rows = _read(path)
    row = rows[1]
    cell = ws.cell(row=2, column=heads.index("Expensas ($)") + 1)
    assert row["Total con expensas"].startswith("=") and row["Expensas ($)"] == 50
    assert cell.number_format.startswith('"US$"')


def test_expenses_keep_their_currency_format_when_the_listing_is_gone_or_has_a_dubious_price(tmp_path):
    """El formato sigue la moneda de las expensas, no que la fila tenga fórmula de total (las de precio dudoso no la tienen)."""
    dubious = _it(1, price=50_000, cur="USD", exp=50, operation="rent")  # "alquiler" de US$ 50.000: precio dudoso
    dubious["expenses"]["currency"] = "USD"
    mixed = _it(2, price=900, cur="USD", exp=80_000)  # expensas en pesos
    path = tmp_path / "g.xlsx"
    export_tracker([dubious, mixed], str(path))
    export_tracker([_it(3)], str(path), previous=str(path))  # los dos pasan a "ya no publicado"
    ws, heads, rows = _read(path)
    assert rows[1]["Total con expensas"] is None and rows[1]["Expensas ($)"] == 50
    assert _at(ws, heads, 1, "Expensas ($)").number_format.startswith('"US$"')
    assert _at(ws, heads, 2, "Expensas ($)").number_format.startswith('"$"')


def test_conditional_formats_and_validations_follow_the_columns_and_the_rules_of_the_sheet(tmp_path):
    path = tmp_path / "cf.xlsx"
    export_tracker([_it(1)], str(path))
    ws, heads, _ = _read(path)
    c = {h: ws.cell(row=1, column=i).column_letter for i, h in enumerate(heads, 1)}
    last = ws.cell(row=1, column=len(heads)).column_letter
    got = {(str(cf.sqref), r.formula[0]) for cf in ws.conditional_formatting for r in cf.rules if r.formula}
    n, e, g, v, y = c["Novedad"], c["Estado"], c["Guardado"], c["Vs. Zona (%)"], c["Visita"]
    first_attr, last_attr = c["Balcón"], c["Acepta seguro de caución"]
    whole = f"A2:{last}3000"
    assert got == {
        (whole, f'${n}2="Ya no publicado"'), *[(whole, f'${e}2="{s}"') for s in ("Contactado", "Visita agendada", "Visitado",
                                                                                 "Descartado")],
        (f"{g}2:{g}3000", f'${g}2="Sí"'), (f"{g}2:{g}3000", f'${g}2="No"'),
        (f"{v}2:{v}3000", f"AND(ISNUMBER(${v}2),${v}2<=-0.1)"), (f"{v}2:{v}3000", f"AND(ISNUMBER(${v}2),${v}2>=0.15)"),
        (f"{y}2:{y}3000", f"AND(ISNUMBER(${y}2),${y}2>=TODAY(),${y}2<=TODAY()+7)"),
        (f"{y}2:{y}3000", f'AND(${e}2="Visita agendada",${y}2="")'),
        (f"{c['A verificar']}2:{c['A verificar']}3000", f"LEN(${c['A verificar']}2)>0"),
        (f"{n}2:{n}3000", f'LEFT(${n}2,5)="Nuevo"'),
        (f"{first_attr}2:{last_attr}3000", f'{first_attr}2="Sí"'), (f"{first_attr}2:{last_attr}3000", f'{first_attr}2="No"'),
    }
    dvs = ws.data_validations.dataValidation
    assert len(dvs) == 4 and all(dv.allow_blank and dv.showErrorMessage and dv.showInputMessage for dv in dvs)
    assert {dv.promptTitle for dv in dvs} == {"Estado", "Guardado", "Visita", "Puntaje (1-5)"}
