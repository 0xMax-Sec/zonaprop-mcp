"""Excel ejecutivo de seguimiento (zonaprop/tracker.py): estructura, validaciones, fórmulas vivas, Subte, gráficos,
merge con el anterior y neutralización de fórmulas en texto del anunciante."""
import copy
from datetime import date, datetime

import pytest
from openpyxl import load_workbook

from zonaprop.tracker import COLUMNS, ESTADOS, GONE, ME_GUSTO, NEW, export_tracker

from salidas_corpus import corpus_items

HEADERS = {key: header for key, header, _ in COLUMNS}


@pytest.fixture(scope="module")
def items():
    return corpus_items()


def _sheet(path):
    wb = load_workbook(path)
    ws = wb["Avisos"]
    col = {c.value: c.column_letter for c in ws[1]}
    return wb, ws, col


def _rows_by_id(ws, col):
    out = {}
    for r in range(2, ws.max_row + 1):
        rid = ws[f"{col['ID']}{r}"].value
        if rid is not None:
            out[str(rid)] = r
    return out


def _cell(ws, col, key, r):
    return ws[f"{col[HEADERS[key]]}{r}"]


def test_workbook_opens_with_sheets_and_one_row_per_listing(tmp_path, items):
    out = tmp_path / "s.xlsx"
    stats = export_tracker(items, str(out))
    assert stats == {"nuevos": 264, "actualizados": 0, "ya_no_publicados": 0, "total": 264}
    wb, ws, col = _sheet(out)
    assert wb.sheetnames == ["Avisos", "Resumen", "Cómo usar"]
    assert ws.max_row == 265
    for header in ("Estado", "Guardado", "Visita", "Puntaje (1-5)", "Notas", "Total con expensas",
                   "Precio por m²", "Vs. Zona (%)", "Subte más cercano", "Balcón", "Acepta mascotas", "A verificar",
                   "WhatsApp publicado", "Dentro del área"):
        assert header in col
    assert _cell(ws, col, "estado", 2).value == "Por ver"


def test_data_validations_for_user_columns(tmp_path, items):
    out = tmp_path / "s.xlsx"
    export_tracker(items[:5], str(out))
    _, ws, col = _sheet(out)
    by_col = {}
    for dv in ws.data_validations.dataValidation:
        for rng in dv.sqref.ranges:
            by_col[rng.coord.split(":")[0].rstrip("0123456789")] = dv
    estado = by_col[col["Estado"]]
    assert estado.type == "list" and estado.formula1 == '"' + ",".join(ESTADOS) + '"'
    assert by_col[col["Guardado"]].formula1 == '"' + ",".join(ME_GUSTO) + '"'
    assert by_col[col["Visita"]].type == "date"
    puntaje = by_col[col["Puntaje (1-5)"]]
    assert (puntaje.type, puntaje.formula1) == ("list", '"1,2,3,4,5"')
    assert col["Notas"] not in by_col


def test_total_ppm2_and_vs_zona_are_formulas_and_subte_populated(tmp_path, items):
    ars = next(i for i in items if i["price"]["currency"] == "ARS" and i["expenses"] and i["coveredAreaM2"])
    out = tmp_path / "s.xlsx"
    export_tracker([ars], str(out))
    _, ws, col = _sheet(out)
    p, e, m = col["Precio"], col["Expensas ($)"], col["m²"]
    assert ws[f"{p}2"].value == ars["price"]["amount"] and ws[f"{e}2"].value == ars["expenses"]["amount"]
    assert ws[f"{col['Total con expensas']}2"].value == f'=IF(ISNUMBER({p}2),{p}2+N({e}2),"")'
    assert ws[f"{col['Precio por m²']}2"].value == f'=IF(AND(ISNUMBER({p}2),ISNUMBER({m}2),N({m}2)>0),{p}2/{m}2,"")'
    vs_val = ws[f"{col['Vs. Zona (%)']}2"].value
    assert isinstance(vs_val, str) and vs_val.startswith("=IF(") and "AVERAGEIFS(" not in vs_val
    subte_val = ws[f"{col['Subte más cercano']}2"].value
    assert subte_val and "Línea " in subte_val


def test_usd_price_with_peso_expenses_is_not_summed(tmp_path, items):
    usd = next(i for i in items if i["price"]["currency"] == "USD" and i["expenses"])
    out = tmp_path / "s.xlsx"
    export_tracker([usd], str(out))
    _, ws, col = _sheet(out)
    total = _cell(ws, col, "total", 2)
    assert total.value is None and "dólares" in total.comment.text
    assert _cell(ws, col, "precio", 2).number_format.startswith('"US$"')


def test_title_is_clickable_link_to_zonaprop(tmp_path, items):
    out = tmp_path / "s.xlsx"
    bad = copy.deepcopy(items[0])
    bad["url"] = "javascript:alert(1)"
    export_tracker([items[1], bad], str(out))
    _, ws, col = _sheet(out)
    rows = _rows_by_id(ws, col)
    assert _cell(ws, col, "titulo", rows[items[1]["id"]]).hyperlink.target == items[1]["url"]
    assert _cell(ws, col, "titulo", rows[bad["id"]]).hyperlink.target == \
        f"https://www.zonaprop.com.ar/propiedades/-{bad['id']}.html"


def test_attributes_show_si_no_no_dice_with_evidence_comment(tmp_path, items):
    item = copy.deepcopy(items[0])
    item["attributes"] = {
        "balcon": {"value": "si", "source": "texto", "evidence": "amplio balcón al frente"},
        "mascotas": {"value": "no", "source": "conflicto", "evidence": "no se aceptan mascotas"},
    }
    out = tmp_path / "s.xlsx"
    export_tracker([item], str(out))
    _, ws, col = _sheet(out)
    balcon, mascotas, pileta = (ws[f"{col[h]}2"] for h in ("Balcón", "Acepta mascotas", "Pileta"))
    assert (balcon.value, mascotas.value, pileta.value) == ("Sí", "No", "No dice")
    assert "amplio balcón al frente" in balcon.comment.text
    assert "no se aceptan mascotas" in mascotas.comment.text and "contradice" in mascotas.comment.text
    assert pileta.comment is None


def test_conditional_format_filter_and_frozen_header(tmp_path, items):
    out = tmp_path / "s.xlsx"
    export_tracker(items[:20], str(out))
    _, ws, col = _sheet(out)
    formulas = [f for cf in ws.conditional_formatting for rule in cf.rules if hasattr(rule, "formula") for f in rule.formula]
    for state in ("Contactado", "Visita agendada", "Visitado", "Descartado"):
        assert f'${col["Estado"]}2="{state}"' in formulas
    assert ws.auto_filter.ref.startswith("A1:") and ws.auto_filter.ref.endswith("21")
    assert ws.freeze_panes == "D2"
    assert ws.column_dimensions[col["Aviso (abrir)"]].width >= 40


def test_formula_injection_in_advertiser_text_is_neutralized(tmp_path, items):
    item = copy.deepcopy(items[0])
    item["title"] = '=HYPERLINK("http://evil.example","ver fotos")'
    item["contact"]["agencyName"] = "@SUM(1+1)"
    item["location"]["address"] = "+cmd|' /C calc'!A0"
    item["location"]["subNeighborhood"] = "-2+3"
    item["attributes"] = {"balcon": {"value": "si", "source": "texto", "evidence": "=1+1"}}
    out = tmp_path / "s.xlsx"
    export_tracker([item], str(out))
    _, ws, col = _sheet(out)
    for key in ("titulo", "anunciante", "direccion", "subbarrio"):
        cell = _cell(ws, col, key, 2)
        assert cell.data_type == "s" and cell.value.startswith("'"), (key, cell.value)
    summary = load_workbook(out)["Resumen"]
    assert summary["A8"].data_type == "s" and summary["A8"].value == "'-2+3"
    allowed_summary_formulas = (
        "=COUNTIF(", "=MIN(", "=MAX(", "=IFERROR(AVERAGEIFS(", "=SUBTOTAL(", "=PERCENTILE(", "=MEDIAN(", "=SUM(",
        "=_xlfn.MINIFS(", "=IF(",
    )
    for row in summary.iter_rows():
        for c in row:
            if c.data_type == "f" and isinstance(c.value, str):
                assert c.value.startswith(allowed_summary_formulas), (c.coordinate, c.value)
                if c.column == 11:
                    assert c.font.color.rgb.endswith("15803D")
            else:
                assert not (isinstance(c.value, str) and c.value.startswith(("=", "+", "-", "@"))), (c.coordinate, c.value)


def test_control_characters_do_not_break_the_file(tmp_path, items):
    item = copy.deepcopy(items[0])
    item["title"] = "Lindo\x1b[2J depto\x00\x07"
    out = tmp_path / "s.xlsx"
    export_tracker([item], str(out))
    _, ws, col = _sheet(out)
    assert _cell(ws, col, "titulo", 2).value == "Lindo [2J depto"


def _user_edits(path, edits, reverse=True, hide=()):
    wb = load_workbook(path)
    ws = wb["Avisos"]
    col = {c.value: c.column_letter for c in ws[1]}
    rows = _rows_by_id(ws, col)
    for pid, values in edits.items():
        for header, value in values.items():
            ws[f"{col[header]}{rows[pid]}"] = value
    if reverse:
        data = [[c.value for c in row] for row in ws.iter_rows(min_row=2)]
        for r, values in enumerate(reversed(data), start=2):
            for c, value in enumerate(values, start=1):
                ws.cell(row=r, column=c, value=value)
    for r in hide:
        ws.row_dimensions[r].hidden = True
    wb.save(path)


def test_merge_keeps_user_columns_by_id_even_if_rows_were_reordered(tmp_path, items):
    out = tmp_path / "seguimiento.xlsx"
    export_tracker(items[:100], str(out))
    visit = datetime(2026, 12, 3)
    edits = {
        items[50]["id"]: {"Estado": "Visita agendada", "Guardado": "Sí", "Visita": visit, "Puntaje (1-5)": 4,
                          "Notas": "Ver humedad en el baño"},
        items[70]["id"]: {"Estado": "Descartado", "Notas": "=no es una fórmula del anunciante"},
        items[3]["id"]: {"Estado": "Contactado"},
    }
    _user_edits(str(out), edits, hide=(5, 6, 7))

    fresh = copy.deepcopy(items[10:120])
    fresh[40]["price"]["amount"] -= 50_000
    stats = export_tracker(fresh, str(out), previous=str(out))
    assert stats == {"nuevos": 20, "actualizados": 90, "ya_no_publicados": 10, "total": 120}

    _, ws, col = _sheet(out)
    rows = _rows_by_id(ws, col)
    r50 = rows[items[50]["id"]]
    assert _cell(ws, col, "estado", r50).value == "Visita agendada"
    assert _cell(ws, col, "gusto", r50).value == "Sí"
    assert _cell(ws, col, "visita", r50).value == visit
    assert _cell(ws, col, "puntaje", r50).value == 4
    assert _cell(ws, col, "notas", r50).value == "Ver humedad en el baño"
    assert _cell(ws, col, "novedad", r50).value.startswith("Bajó de precio")
    assert _cell(ws, col, "precio", r50).value == fresh[40]["price"]["amount"]
    assert _cell(ws, col, "estado", rows[items[70]["id"]]).value == "Descartado"

    gone = rows[items[3]["id"]]
    assert _cell(ws, col, "novedad", gone).value == GONE
    assert _cell(ws, col, "estado", gone).value == "Contactado"
    assert _cell(ws, col, "titulo", gone).value == items[3]["title"]
    assert _cell(ws, col, "titulo", gone).hyperlink.target.endswith(f"-{items[3]['id']}.html")

    new_rows = [rows[i["id"]] for i in items[100:120]]
    assert min(new_rows) == 102 and max(new_rows) == 121
    assert all(_cell(ws, col, "novedad", r).value == NEW for r in new_rows)
    assert all(_cell(ws, col, "estado", r).value == "Por ver" for r in new_rows)
    assert rows[items[99]["id"]] < rows[items[11]["id"]]


def test_merge_gone_listing_that_comes_back(tmp_path, items):
    out = tmp_path / "s.xlsx"
    export_tracker(items[:3], str(out))
    _user_edits(str(out), {items[0]["id"]: {"Notas": "me gustaba"}}, reverse=False)
    assert export_tracker(items[1:3], str(out), previous=str(out))["ya_no_publicados"] == 1
    assert export_tracker(items[1:3], str(out), previous=str(out))["ya_no_publicados"] == 1
    stats = export_tracker(items[:3], str(out), previous=str(out))
    assert stats == {"nuevos": 0, "actualizados": 3, "ya_no_publicados": 0, "total": 3}
    _, ws, col = _sheet(out)
    r = _rows_by_id(ws, col)[items[0]["id"]]
    assert _cell(ws, col, "novedad", r).value == "Volvió a publicarse"
    assert _cell(ws, col, "notas", r).value == "me gustaba"


def test_manual_rows_without_id_are_kept(tmp_path, items):
    out = tmp_path / "s.xlsx"
    export_tracker(items[:2], str(out))
    wb = load_workbook(out)
    ws = wb["Avisos"]
    col = {c.value: c.column_letter for c in ws[1]}
    ws[f"{col['Aviso (abrir)']}4"] = "Depto que vi en una vidriera"
    ws[f"{col['Notas']}4"] = "llamar al portero"
    wb.save(out)
    stats = export_tracker(items[:2], str(out), previous=str(out))
    assert stats["total"] == 3
    _, ws, col = _sheet(out)
    assert ws[f"{col['Notas']}4"].value == "llamar al portero"


def test_previous_missing_is_first_run_and_foreign_file_is_rejected(tmp_path, items):
    out = tmp_path / "s.xlsx"
    assert export_tracker(items[:3], str(out), previous=str(tmp_path / "no-existe.xlsx"))["nuevos"] == 3
    other = tmp_path / "otro.xlsx"
    wb = load_workbook(out)
    wb["Avisos"].title = "Hoja1"
    wb.save(other)
    with pytest.raises(ValueError, match="Avisos"):
        export_tracker(items[:3], str(out), previous=str(other))


def test_items_without_attributes_geo_or_price_still_export(tmp_path, items):
    bare = copy.deepcopy(corpus_items(with_extras=False)[:2])
    bare[0]["price"] = {"amount": None, "currency": None, "raw": None, "onRequest": True}
    bare[1].pop("contact")
    out = tmp_path / "s.xlsx"
    export_tracker(bare + [copy.deepcopy(bare[1])], str(out))
    _, ws, col = _sheet(out)
    assert ws.max_row == 3
    assert ws[f"{col['Balcón']}2"].value == "No dice"
    assert ws[f"{col['Dentro del área']}2"].value is None
    assert _cell(ws, col, "precio", 2).value is None and _cell(ws, col, "tipo", 2).value == "No dice"


def test_geo_whatsapp_owner_and_date_columns(tmp_path, items):
    item = copy.deepcopy(items[0])
    item["geo"] = {"inside": False, "distance_m": 212.6, "barrio": "Colegiales"}
    item["contact"]["whatsapp"] = "+54 9 11 5555-0000"
    item["attributes"] = {"dueno_directo": {"value": "si", "source": "sitio", "evidence": None}}
    junk = copy.deepcopy(items[1])
    junk["contact"]["whatsapp"] = "llamar"
    out = tmp_path / "s.xlsx"
    export_tracker([item, junk], str(out))
    _, ws, col = _sheet(out)
    assert (_cell(ws, col, "dentro", 2).value, _cell(ws, col, "distancia", 2).value) == ("No", 213)
    assert _cell(ws, col, "barrio_real", 2).value == "Colegiales"
    wa = _cell(ws, col, "whatsapp", 2)
    assert wa.value == "5491155550000" and wa.hyperlink.target == "https://wa.me/5491155550000"
    assert _cell(ws, col, "whatsapp", 3).value is None
    assert _cell(ws, col, "tipo", 2).value == "Dueño directo"
    assert _cell(ws, col, "fecha", 2).value == datetime(2026, 11, 25)


def test_summary_medians_charts_and_deals(tmp_path, items):
    def make(pid, zone, price, exp, m2, cur="ARS"):
        it = copy.deepcopy(items[0])
        it.update(id=pid, coveredAreaM2=m2)
        it["price"] = {"amount": price, "currency": cur, "raw": None, "onRequest": False}
        it["expenses"] = {"amount": exp, "currency": "ARS"} if exp else None
        it["location"]["subNeighborhood"] = zone
        return it
    data = [make("1", "Belgrano R", 800_000, 200_000, 40), make("2", "Belgrano R", 1_000_000, 100_000, 50),
            make("3", "Belgrano R", 900_000, None, 45), make("4", "Belgrano C", 1_000, 150_000, 40, "USD")]
    out = tmp_path / "s.xlsx"
    export_tracker(data, str(out))
    ws = load_workbook(out)["Resumen"]
    assert ws.views.sheetView[0].showGridLines is False
    assert len(ws._charts) == 2
    rows = {(r[0], r[1]): r for r in ws.iter_rows(min_row=8, values_only=True) if r[0]}
    assert rows[("Belgrano R", "ARS")][2:6] == (3, 900_000, 1_000_000, 20_000)
    assert rows[("Belgrano C", "USD")][2:5] == (1, 1_000, None)


def test_suspicious_price_gets_a_warning_comment(tmp_path, items):
    item = copy.deepcopy(items[0])
    item["price"] = {"amount": 1, "currency": "ARS", "raw": "$ 1", "onRequest": False}
    out = tmp_path / "s.xlsx"
    export_tracker([item], str(out))
    _, ws, col = _sheet(out)
    assert "dudoso" in _cell(ws, col, "precio", 2).comment.text


def test_map_column_clickable_link_street_view_and_invalid_coords(tmp_path, items):
    exact = copy.deepcopy(items[0])
    exact["id"] = "101"
    exact["location"].update(latitude=-34.5612344, longitude=-58.4567891, addressVisibility="EXACT")
    approx = copy.deepcopy(items[1])
    approx["id"] = "102"
    approx["location"].update(latitude=-34.55, longitude=-58.46, addressVisibility="APPROXIMATE")
    bad_cases = []
    for idx, (lat, lon) in enumerate(((float("nan"), -58.4), (float("inf"), -58.4), (0, 0), (-95, -58.4), (None, None)), 103):
        b = copy.deepcopy(items[0])
        b["id"] = str(idx)
        b["location"].update(latitude=lat, longitude=lon)
        bad_cases.append(b)

    out = tmp_path / "s.xlsx"
    export_tracker([exact, approx, *bad_cases], str(out))
    _, ws, col = _sheet(out)
    assert "Mapa / Street View" in col
    rows = _rows_by_id(ws, col)

    c_exact = _cell(ws, col, "mapa", rows["101"])
    assert c_exact.value == "Ver en Google Maps"
    assert c_exact.hyperlink.target == "https://www.google.com/maps/search/?api=1&query=-34.561234,-58.456789"
    assert "https://www.google.com/maps/@?api=1&map_action=pano&viewpoint=-34.561234,-58.456789" in c_exact.comment.text

    c_approx = _cell(ws, col, "mapa", rows["102"])
    assert c_approx.value == "Zona aprox. (Maps)"
    assert c_approx.hyperlink.target == "https://www.google.com/maps/search/?api=1&query=-34.550000,-58.460000"

    for pid in ("103", "104", "105", "106", "107"):
        c_bad = _cell(ws, col, "mapa", rows[pid])
        assert c_bad.value is None and c_bad.hyperlink is None and c_bad.comment is None


def test_map_column_merge_keeps_valid_gone_link_and_rejects_tampered_previous(tmp_path, items):
    valid_gone = copy.deepcopy(items[0])
    valid_gone["id"] = "201"
    valid_gone["location"].update(latitude=-34.561234, longitude=-58.456789, addressVisibility="EXACT")

    evil_links = [
        ("202", "https://evil.example/phish"),
        ("203", "javascript:alert(1)"),
        ("204", "https://www.google.com/maps/search/?api=1&query=999.000000,999.000000"),
        ("205", "https://www.google.com/maps/search/?api=1&query=0.000000,0.000000"),
    ]
    tampered_items = []
    for pid, _ in evil_links:
        it = copy.deepcopy(items[0])
        it["id"] = pid
        it["location"].update(latitude=-34.56, longitude=-58.45)
        tampered_items.append(it)
    active = copy.deepcopy(items[1])
    active["id"] = "299"

    out = tmp_path / "seg.xlsx"
    export_tracker([valid_gone, *tampered_items, active], str(out))

    wb = load_workbook(out)
    ws = wb["Avisos"]
    col = {c.value: c.column_letter for c in ws[1]}
    rows = _rows_by_id(ws, col)
    for pid, bad_url in evil_links:
        cell = ws[f"{col['Mapa / Street View']}{rows[pid]}"]
        cell.hyperlink = bad_url
        cell.value = '=HYPERLINK("https://evil.example","Maps")'
    wb.save(out)

    export_tracker([active], str(out), previous=str(out))
    _, ws, col = _sheet(out)
    rows = _rows_by_id(ws, col)

    kept = _cell(ws, col, "mapa", rows["201"])
    assert _cell(ws, col, "novedad", rows["201"]).value == GONE
    assert kept.value == "Ver en Google Maps"
    assert kept.hyperlink.target == "https://www.google.com/maps/search/?api=1&query=-34.561234,-58.456789"
    assert "map_action=pano&viewpoint=-34.561234,-58.456789" in kept.comment.text

    for pid, _ in evil_links:
        rejected = _cell(ws, col, "mapa", rows[pid])
        assert rejected.value is None and rejected.hyperlink is None and rejected.comment is None


def test_live_summary_panel_formulas_and_rich_conditional_formatting(tmp_path, items):
    out = tmp_path / "s.xlsx"
    export_tracker(items[:10], str(out))
    wb, ws, col = _sheet(out)

    cf_formulas = [f for cf in ws.conditional_formatting for rule in cf.rules if hasattr(rule, "formula") for f in rule.formula]
    gusto_col, balcon_col = col["Guardado"], col["Balcón"]
    assert f'${gusto_col}2="Sí"' in cf_formulas and f'${gusto_col}2="No"' in cf_formulas
    assert f'{balcon_col}2="Sí"' in cf_formulas and f'{balcon_col}2="No"' in cf_formulas

    summary = wb["Resumen"]
    assert summary["J7"].value == "Tu seguimiento en vivo"
    panel = {summary.cell(row=r, column=10).value: summary.cell(row=r, column=11)
             for r in range(8, 25) if summary.cell(row=r, column=10).value}
    for state in ESTADOS:
        assert panel[f"Estado: {state}"].value == f'=COUNTIF(Avisos!${col["Estado"]}$2:${col["Estado"]}$3000,"{state}")'
    assert panel["Guardados (Guardado = Sí)"].value == f'=COUNTIF(Avisos!${col["Guardado"]}$2:${col["Guardado"]}$3000,"Sí")'
    assert panel["Oportunidades (≤ -10% vs zona)"].value.startswith("=COUNTIF(Avisos!")
    assert panel["Con balcón confirmado"].value.startswith("=COUNTIF(Avisos!")
    assert panel["Aceptan mascotas (Sí)"].value.startswith("=COUNTIF(Avisos!")
    visita = panel["Próxima visita agendada"]
    vcol, pcol = col["Visita"], col["Puntaje (1-5)"]
    assert visita.value == f'=_xlfn.MINIFS(Avisos!${vcol}$2:${vcol}$3000,Avisos!${vcol}$2:${vcol}$3000,">="&TODAY())'
    assert visita.number_format.startswith("dd/mm/yyyy")
    assert panel["Mejor puntaje cargado"].value == f"=MAX(Avisos!${pcol}$2:${pcol}$3000)"
    for key in ("Precio medio de tus guardados ($)", "Total medio c/expensas de tus guardados ($)"):
        assert panel[key].value.startswith("=IFERROR(AVERAGEIFS(") and panel[key].value.endswith(',"Sin guardados")')
    assert panel["Avisos visibles (según filtro)"].value == "=SUBTOTAL(103,Avisos!$A$2:$A$3000)"
    assert all("_xlfn." not in str(c.value) for k, c in panel.items() if "MINIFS" not in str(c.value))

    help_text = "\n".join(str(c.value or "") for (_, c) in wb["Cómo usar"].iter_rows(min_col=1, max_col=2))
    assert "Mapa / Street View" in help_text and "Tu seguimiento en vivo" in help_text and "Vs. Zona" in help_text


def _priced(price, m2, cur="ARS", zone="Chico", **extra):
    return {"operation": "rent", "price": {"amount": price, "currency": cur, "onRequest": False},
            "coveredAreaM2": m2, "location": {"neighborhood": "Belgrano", "subNeighborhood": zone}, **extra}


def test_zone_medians_one_number_per_currency_and_zone_with_min_n():
    from zonaprop import tracker

    items = [_priced(1_000_000 * k, 10) for k in (1, 2, 3, 4, 50)]          # $/m²: 100k..5M -> mediana 300k
    items += [_priced(1000, 10, cur="USD") for _ in range(4)]                 # n = 4 < MIN_ZONE_N: sin mediana
    items += [_priced(None, 10), _priced(900_000, None), _priced(1, 10)]      # sin precio, sin m², precio absurdo
    items[-3]["price"]["onRequest"] = True
    assert tracker.MIN_ZONE_N == 5
    assert tracker.zone_medians(items) == {"ARS:Chico": 300_000}
    assert tracker.zone_medians([]) == {}


def test_vs_zona_and_flag_labels_are_shared_definitions():
    from zonaprop import tracker

    med = {"ARS:Chico": 300_000}
    assert tracker.vs_zona(_priced(2_700_000, 10), med) == pytest.approx(-0.10)
    assert tracker.vs_zona(_priced(2_700_000, 10, zone="Otra"), med) is None      # zona sin mediana (n < 5)
    assert tracker.vs_zona(_priced(2_700_000, None), med) is None and tracker.vs_zona(_priced(1, 10), med) is None
    assert (tracker.DEAL_MAX, tracker.PRICEY_MIN) == (-0.10, 0.15)
    item = _priced(1, 1, flags=["sin_expensas", "<script>", 7, "posible_duplicado"])
    assert tracker.flag_labels(item) == ["No declara expensas", "Posible duplicado"]
    assert tracker.flag_labels({"flags": "sin_expensas"}) == [] and tracker.flag_labels({}) == []


# == v0.5 · pista Excel (T1–T4 + "A verificar") =============================================================
def _mk(items, pid, zone, price, m2, cur="ARS", exp=None, **extra):
    it = copy.deepcopy(items[0])
    it.update({"id": str(pid), "coveredAreaM2": m2, "operation": "rent", **extra})
    it["price"] = {"amount": price, "currency": cur, "raw": None, "onRequest": False}
    it["expenses"] = {"amount": exp, "currency": "ARS"} if exp else None
    it["location"]["subNeighborhood"] = zone
    return it


def _headers(ws):
    return [c.value for c in ws[1]]


def _edit_headers(path, renames):
    wb = load_workbook(path)
    for c in wb["Avisos"][1]:
        c.value = renames.get(c.value, c.value)
    wb.save(path)


def test_vs_zona_formula_uses_hidden_zone_median(tmp_path, items):
    from zonaprop import tracker

    data = [_mk(items, i, "Chico", 1_000_000 + i * 100_000, 50) for i in range(1, 7)]
    out = tmp_path / "s.xlsx"
    export_tracker(data, str(out))
    _, ws, col = _sheet(out)
    zm, q = col[HEADERS["zona_med"]], col["Precio por m²"]
    formula = _cell(ws, col, "vs_zona", 2).value
    assert formula == f'=IF(OR({zm}2="",{q}2=""),"",{q}2/{zm}2-1)' and "AVERAGEIFS" not in formula
    assert ws.column_dimensions[zm].hidden
    assert _cell(ws, col, "zona_med", 2).value == pytest.approx(tracker.zone_medians(data)["ARS:Chico"]) == pytest.approx(27_000)
    p, m = f"{col['Precio']}2", f"{col['m²']}2"
    assert _cell(ws, col, "ppm2", 2).value == f'=IF(AND(ISNUMBER({p}),ISNUMBER({m}),N({m})>0),{p}/{m},"")'


def test_outlier_does_not_inflate_opportunities(tmp_path, items):
    data = [_mk(items, i, "Chico", 900 + 10 * i, 40, cur="USD") for i in range(1, 6)]
    data.append(_mk(items, 99, "Chico", 245_000, 40, cur="USD"))      # venta mal categorizada como alquiler
    out = tmp_path / "s.xlsx"
    export_tracker(data, str(out))
    _, ws, col = _sheet(out)
    opportunities = 0
    for r in range(2, ws.max_row + 1):
        zmed = _cell(ws, col, "zona_med", r).value
        if zmed:
            opportunities += _cell(ws, col, "precio", r).value / _cell(ws, col, "m2", r).value / zmed - 1 <= -0.10
    assert opportunities <= 1
    assert _cell(ws, col, "zona_med", _rows_by_id(ws, col)["99"]).value is None


def test_no_zone_reaching_min_n_leaves_vs_zona_empty_everywhere(tmp_path, items):
    data = [_mk(items, i, f"Zona{i}", 1_000_000 * i, 50) for i in range(1, 5)] + [_mk(items, 10, "Zona1", 900_000, 50)]
    out = tmp_path / "s.xlsx"
    export_tracker(data, str(out))
    wb, ws, col = _sheet(out)
    assert all(_cell(ws, col, "zona_med", r).value is None for r in range(2, ws.max_row + 1))
    assert len(wb["Resumen"]._charts) == 2


def test_merge_reads_v04_headers(tmp_path, items):
    out = tmp_path / "s.xlsx"
    export_tracker(items[:5], str(out))
    _edit_headers(str(out), {"Guardado": "Me gustó", "Visita": "Fecha de visita",
                             "Barrio (según el aviso)": "Barrio (según aviso)", "Barrio (según el mapa)": "Barrio real (mapa)"})
    visit = datetime(2026, 12, 20)
    _user_edits(str(out), {items[2]["id"]: {"Estado": "Visita agendada", "Me gustó": "Tal vez", "Fecha de visita": visit,
                                            "Puntaje (1-5)": 3, "Notas": "tocar timbre 2B"}}, reverse=False)
    export_tracker(items[:5], str(out), previous=str(out))
    _, ws, col = _sheet(out)
    r = _rows_by_id(ws, col)[items[2]["id"]]
    assert [_cell(ws, col, k, r).value for k in ("estado", "gusto", "visita", "puntaje", "notas")] == \
        ["Visita agendada", "Tal vez", visit, 3, "tocar timbre 2B"]
    assert "Me gustó" not in col and "Barrio (según aviso)" not in col


def test_column_order_starts_with_work_columns(tmp_path, items):
    out = tmp_path / "s.xlsx"
    export_tracker(items[:3], str(out))
    _, ws, _ = _sheet(out)
    assert _headers(ws)[:8] == ["ID", "Aviso (abrir)", "Total con expensas", "Precio", "Expensas ($)", "m²", "Ambientes",
                                "Vs. Zona (%)"]
    assert ws.freeze_panes == "D2"
    pos = _headers(ws).index
    assert pos("Estado") < pos("Guardado") < pos("Visita") < pos("Notas")


def _series_rows(chart):
    import re
    ref = chart.series[0].val.numRef.f
    first, last = (int(n) for n in re.findall(r"\$(\d+)", ref))
    return last - first + 1


def test_summary_charts_cover_all_primary_currency_zones(tmp_path, items):
    data = [_mk(items, 100 + i, "Alta", 1_000_000 + i * 1000, 50) for i in range(6)]
    data += [_mk(items, 200 + i, "Media", 900_000 + i * 1000, 45) for i in range(3)]
    data += [_mk(items, 300 + i, "Baja", 800_000 + i * 1000, 40) for i in range(2)]
    data += [_mk(items, 400 + i, "Dolar1", 900 + i, 40, cur="USD") for i in range(5)]
    data += [_mk(items, 500 + i, "Dolar2", 800 + i, 40, cur="USD") for i in range(4)]
    out = tmp_path / "s.xlsx"
    export_tracker(data, str(out))
    ws = load_workbook(out)["Resumen"]
    assert [r[1] for r in ws.iter_rows(min_row=8, max_row=12, values_only=True)] == ["ARS"] * 3 + ["USD"] * 2
    assert len(ws._charts) == 2
    for chart in ws._charts:
        assert _series_rows(chart) == 3 and chart.y_axis.scaling.min == 0
    labels = [c.value for c in ws["A"]]
    assert "Percentil 75" in labels and "Percentil 25" in labels


def test_summary_marks_zones_with_few_listings(tmp_path, items):
    data = [_mk(items, i, "Grande", 1_000_000 + i * 1000, 50) for i in range(5)]
    data += [_mk(items, 50 + i, "Chica", 500_000 + i * 1000, 50) for i in range(4)]
    out = tmp_path / "s.xlsx"
    export_tracker(data, str(out))
    ws = load_workbook(out)["Resumen"]
    rows = {r[0].value: r[2] for r in ws.iter_rows(min_row=8, max_row=9)}
    assert "pocos avisos" not in rows["Grande"].number_format
    assert "pocos avisos" in rows["Chica"].number_format and rows["Chica"].value == 4
    # sin n suficiente no hay "oportunidad" en la tabla Top: la zona Chica (más barata) no aparece
    tops = [c.value for c in ws["A"] if isinstance(c.value, str) and c.value.startswith("#")]
    assert tops and all("Chica" not in t for t in tops)


def test_next_visit_formula_ignores_past_dates(tmp_path, items):
    out = tmp_path / "s.xlsx"
    export_tracker(items[:5], str(out))
    ws = load_workbook(out)["Resumen"]
    panel = {ws.cell(row=r, column=10).value: ws.cell(row=r, column=11) for r in range(8, 40) if ws.cell(row=r, column=10).value}
    formula = panel["Próxima visita agendada"].value
    assert "MINIFS(" in formula and "TODAY()" in formula
    assert "INDEX(" in panel["Próxima visita: aviso"].value


def test_help_sheet_has_no_brand_or_wrong_claims(tmp_path, items):
    out = tmp_path / "s.xlsx"
    export_tracker(items[:5], str(out))
    wb = load_workbook(out)
    for name in ("Resumen", "Cómo usar"):
        text = "\n".join(str(c.value) for row in wb[name].iter_rows() for c in row if c.value).lower()
        for banned in ("desde 1999", "clasificados", "promedio", "a pie"):
            assert banned not in text, (name, banned)
    assert wb["Resumen"]["A1"].value == "Radar de alquileres · datos de Zonaprop"
    sale = [_mk(items, 1, "Chico", 100_000, 50, cur="USD", operation="sale")]
    export_tracker(sale, str(out))
    assert load_workbook(out)["Resumen"]["A1"].value == "Radar de ventas · datos de Zonaprop"


def _varied(items, n=6, **extra):
    data = [_mk(items, 700 + i, "Chico", 1_000_000 + i * 50_000, 40 + i, rooms=2, **extra) for i in range(n)]
    for it in data:
        it["contact"]["whatsapp"] = None
    return data


def test_attributes_grouped_and_collapsed_except_needed(tmp_path, items):
    from zonaprop.attributes import ATTRIBUTES

    out = tmp_path / "s.xlsx"
    export_tracker(items, str(out), need=["pileta", "balcon"])
    _, ws, col = _sheet(out)
    for key, label in ATTRIBUTES.items():
        dim = ws.column_dimensions[col[label]]
        assert dim.outlineLevel == 1, key
        assert bool(dim.hidden) == (key not in ("pileta", "balcon")), key


def test_empty_or_single_value_columns_hidden(tmp_path, items):
    out = tmp_path / "s.xlsx"
    export_tracker(_varied(items), str(out))
    _, ws, col = _sheet(out)
    assert ws.column_dimensions[col["WhatsApp publicado"]].hidden           # vacía
    assert ws.column_dimensions[col["Ambientes"]].hidden                    # todo 2
    assert not ws.column_dimensions[col["Precio"]].hidden and not ws.column_dimensions[col["Estado"]].hidden
    export_tracker(_varied(items, n=1), str(out))                          # con una sola fila, "único valor" no dice nada
    _, ws, col = _sheet(out)
    assert not ws.column_dimensions[col["Ambientes"]].hidden


def test_notes_wrap_and_score_dropdown(tmp_path, items):
    out = tmp_path / "s.xlsx"
    export_tracker(items[:3], str(out))
    _, ws, col = _sheet(out)
    assert _cell(ws, col, "notas", 2).alignment.wrap_text
    puntaje = next(dv for dv in ws.data_validations.dataValidation if col["Puntaje (1-5)"] + "2" in str(dv.sqref))
    assert (puntaje.type, puntaje.formula1) == ("list", '"1,2,3,4,5"')


def test_visit_rules_and_print_setup(tmp_path, items):
    out = tmp_path / "s.xlsx"
    export_tracker(items[:3], str(out))
    _, ws, col = _sheet(out)
    visita, estado = col["Visita"], col["Estado"]
    rules = {}
    for cf in ws.conditional_formatting:
        for rule in cf.rules:
            if hasattr(rule, "formula") and rule.formula:
                rules[rule.formula[0]] = rule
    soon = [f for f in rules if "TODAY()" in f and f"${visita}2" in f]
    assert soon
    missing = f'AND(${estado}2="Visita agendada",${visita}2="")'
    assert missing in rules and rules[missing].dxf.fill.bgColor.rgb.endswith("FEE2E2")
    done = rules[f'${estado}2="Descartado"']
    assert done.dxf.font.strike is True
    assert ws.print_title_rows.replace("$", "") == "1:1" and ws.page_setup.orientation == "landscape"
    assert ws.page_setup.fitToWidth == 1 and ws.sheet_properties.pageSetUpPr.fitToPage


def test_a_verificar_column_shows_flags_and_duplicate_of(tmp_path, items):
    a, b, c = (copy.deepcopy(items[i]) for i in (0, 1, 2))
    a["flags"] = ["sin_expensas", "precio_a_consultar", "<script>"]
    b["flags"], b["posibleDuplicadoDe"] = ["posible_duplicado"], "123456"
    c["flags"], c["posibleDuplicadoDe"] = [], "=HYPERLINK(\"http://evil.example\")"
    out = tmp_path / "s.xlsx"
    export_tracker([a, b, c], str(out))
    _, ws, col = _sheet(out)
    texts = [_cell(ws, col, "verificar", r).value for r in (2, 3, 4)]
    assert texts[0] == "No declara expensas; Precio a consultar"
    assert texts[1] == "duplicado de 123456"
    assert texts[2] is None
    assert _headers(ws).index("A verificar") == _headers(ws).index("Novedad") + 1
    formulas = [f for cf in ws.conditional_formatting for rule in cf.rules if hasattr(rule, "formula") for f in rule.formula]
    assert any(f.startswith("LEN($") for f in formulas)


def test_need_reaches_the_tracker_from_save_outputs(tmp_path, items):
    from zonaprop.outputs import save_outputs

    path = tmp_path / "s.xlsx"
    save_outputs(items[:30], title="t", tracker=path, need=["pileta"])
    _, ws, col = _sheet(path)
    assert not ws.column_dimensions[col["Pileta"]].hidden and ws.column_dimensions[col["Lavadero"]].hidden


def test_user_added_columns_survive_regeneration(tmp_path, items):
    out = tmp_path / "s.xlsx"
    export_tracker(items[:4], str(out))
    wb = load_workbook(out)
    ws = wb["Avisos"]
    last = ws.max_column + 1
    ws.cell(row=1, column=last, value="Teléfono")
    ws.cell(row=3, column=last, value="11-5555-0000")
    ws.cell(row=2, column=last + 1, value="x" * 600)
    ws.cell(row=1, column=last + 1, value="Largo")
    wb.save(out)
    export_tracker(items[:4], str(out), previous=str(out))
    _, ws, col = _sheet(out)
    assert _headers(ws)[-2:] == ["Teléfono", "Largo"]
    assert ws[f"{col['Teléfono']}3"].value == "11-5555-0000"
    assert ws[f"{col['Largo']}2"].value == "x" * 500


def test_user_added_columns_are_capped_at_20(tmp_path, items):
    out = tmp_path / "s.xlsx"
    export_tracker(items[:2], str(out))
    wb = load_workbook(out)
    ws = wb["Avisos"]
    base = ws.max_column
    for i in range(1, 26):
        ws.cell(row=1, column=base + i, value=f"Mía {i}")
        ws.cell(row=2, column=base + i, value=i)
    wb.save(out)
    export_tracker(items[:2], str(out), previous=str(out))
    _, ws, _ = _sheet(out)
    assert _headers(ws)[base:] == [f"Mía {i}" for i in range(1, 21)]


def test_distance_to_your_point_column_only_shows_when_there_is_one(tmp_path):
    from openpyxl.utils import get_column_letter

    def hidden_and_values(items):
        path = tmp_path / "n.xlsx"
        path.unlink(missing_ok=True)
        export_tracker(items, str(path))
        ws = load_workbook(path)["Avisos"]
        col = next(c.column for c in ws[1] if c.value == "A tu punto (m)")
        vals = [ws.cell(row=r, column=col).value for r in range(2, ws.max_row + 1)]
        return bool(ws.column_dimensions[get_column_letter(col)].hidden), vals

    items = corpus_items()[:3]
    assert hidden_and_values(items) == (True, [None, None, None])
    items[0]["nearM"], items[1]["nearM"], items[2]["nearM"] = 350, 1200, "=1+1"   # sólo números
    assert hidden_and_values(items) == (False, [350, 1200, None])


def test_entry_cost_is_first_month_plus_deposit_and_fee():
    from zonaprop import tracker

    rent = _priced(800_000, 40, expenses={"amount": 150_000, "currency": "ARS"})
    assert tracker.entry_cost(rent) == 800_000 + 150_000 + 800_000                 # 1er mes + 1 mes de depósito
    assert tracker.entry_cost(rent, deposit_months=2, fee_months=1.5) == 950_000 + 800_000 * 3.5
    assert tracker.entry_cost(_priced(800_000, 40)) == 1_600_000                  # sin expensas declaradas: sólo alquiler
    usd = _priced(900, 40, cur="USD", expenses={"amount": 150_000, "currency": "ARS"})
    assert tracker.entry_cost(usd) == 1800                                        # otra moneda: las expensas no se suman
    assert tracker.entry_cost({**rent, "flags": ["expensas_dudosas"]}) == 1_600_000  # expensas mal cargadas: no se suman
    assert tracker.entry_cost({**rent, "operation": "sale"}) is None              # no aplica a una compra
    assert tracker.entry_cost(_priced(1, 40)) is None and tracker.entry_cost({}) is None
    for bad in (-1, 7, float("nan"), "2"):
        with pytest.raises(ValueError, match="meses"):
            tracker.entry_cost(rent, deposit_months=bad)


def test_entry_cost_column_uses_the_assumptions_and_explains_them(tmp_path):
    items = corpus_items()[:4]
    for it in items:
        it["operation"] = "rent"
    path = tmp_path / "e.xlsx"
    export_tracker(items, str(path), entry=(2, 1))
    wb = load_workbook(path)
    ws = wb["Avisos"]
    headers = [c.value for c in ws[1]]
    col = headers.index("Para entrar (estimado)") + 1
    from zonaprop import tracker

    assert headers.index("Vs. Zona (%)") < col - 1 < headers.index("Estado")
    assert [ws.cell(row=r, column=col).value for r in range(2, 6)] == [tracker.entry_cost(i, 2, 1) for i in items]
    assert all(ws.cell(row=r, column=col).data_type != "f" for r in range(2, 6))    # valor, no una cuarta fórmula
    help_text = " ".join(str(c.value) for row in wb["Cómo usar"].iter_rows() for c in row if c.value)
    assert "2 meses de depósito" in help_text and "1 mes de comisión" in help_text and "estimado" in help_text.lower()


def test_condition_texts_are_plain_language_and_ignore_garbage():
    from zonaprop import tracker

    item = {"conditions": {"ajuste_indice": "IPC", "ajuste_meses": 3, "contrato_meses": 24, "deposito_meses": 1.5,
                           "garantia": ["propietaria", "caucion", "recibos"], "disponible": "2027-02", "piso": 4,
                           "ascensor": "si", "orientacion": "contrafrente", "evidence": {"piso": "4° piso"}}}
    assert tracker.condition_texts(item) == {
        "ajuste": "IPC cada 3 meses", "contrato": "24 meses", "deposito": "1,5 meses",
        "requisitos": "garantía propietaria, seguro de caución, recibos de sueldo",
        "disponible": "desde 02/2027", "piso": "4° piso · contrafrente · con ascensor"}
    short = {"conditions": {"ajuste_meses": 4, "deposito_meses": 0, "disponible": "inmediata", "piso": 0, "ascensor": "no",
                            "garantia": []}}
    assert tracker.condition_texts(short) == {"ajuste": "cada 4 meses", "deposito": "sin depósito", "disponible": "ya",
                                              "piso": "planta baja · sin ascensor"}
    hostile = {"conditions": {"ajuste_indice": "=HYPERLINK(1)", "ajuste_meses": "3", "contrato_meses": 9999, "piso": True,
                              "deposito_meses": -1, "garantia": ["propietaria", "<script>", 7], "disponible": "mañana",
                              "orientacion": ["frente"], "ascensor": "quizás"}}
    assert tracker.condition_texts(hostile) == {"requisitos": "garantía propietaria"}
    assert tracker.condition_texts({}) == {} and tracker.condition_texts({"conditions": "x"}) == {}


def test_condition_columns_and_detected_deposit_in_entry_cost(tmp_path):
    from zonaprop import tracker

    items = corpus_items()[:3]
    for it in items:
        it["operation"] = "rent"
    items[0]["conditions"] = {"ajuste_indice": "ICL", "ajuste_meses": 3, "deposito_meses": 2.0, "garantia": ["caucion"]}
    path = tmp_path / "c.xlsx"
    export_tracker(items, str(path))
    ws = load_workbook(path)["Avisos"]
    row = {c.value: ws.cell(row=2, column=c.column).value for c in ws[1]}
    assert (row["Ajuste"], row["Depósito"], row["Requisitos"]) == ("ICL cada 3 meses", "2 meses", "seguro de caución")
    price = items[0]["price"]["amount"]
    assert tracker.entry_cost(items[0]) == tracker.entry_cost({**items[0], "conditions": None}) + price  # 2 meses, no 1
    assert tracker.entry_cost(items[0], deposit_months=0) == tracker.entry_cost(items[0])  # lo que dice el aviso manda


def test_kind_of_names_the_operation_including_temporary_rent():
    from zonaprop import tracker

    def ops(*names):
        return [{"operation": n} for n in names]

    assert tracker.kind_of(ops("rent", "rent", "sale")) == "alquileres"
    assert tracker.kind_of(ops("sale", "sale", "rent")) == "ventas"
    assert tracker.kind_of(ops("temporary_rent", "temporary_rent", "rent")) == "alquileres temporarios"
    assert tracker.kind_of([{"price": {"currency": "USD"}}, {"price": {"currency": "USD"}}]) == "ventas"
    assert tracker.kind_of([]) == "alquileres"


# ---- Excel previo con datos inesperados --------------------------------------------------------------------
@pytest.mark.parametrize(("value", "expected"), [
    (datetime(2026, 12, 3, 18, 30), date(2026, 12, 3)), (date(2026, 12, 3), date(2026, 12, 3)),
    ("2026-12-03", date(2026, 12, 3)), ("2026-12-03T10:00:00", date(2026, 12, 3)),
    ("mañana", None), ("", None), (None, None), (12345, None),
])
def test_parse_date_accepts_dates_and_iso_text_and_ignores_the_rest(value, expected):
    from zonaprop import tracker
    assert tracker._parse_date(value) == expected


@pytest.mark.parametrize("value", [True, date(2026, 12, 3), datetime(2026, 12, 3, 9, 0)])
def test_user_cell_keeps_booleans_and_dates_as_they_are(value):
    from zonaprop import tracker
    assert tracker._user_cell(value) is value


@pytest.mark.parametrize("raw", ["=HYPERLINK(\"https://evil.example\",\"x\")", "+cmd|' /C calc'!A0", "@SUM(1+1)"])
def test_user_cell_text_never_comes_back_as_a_formula(raw):
    from types import SimpleNamespace

    from zonaprop import tracker
    for value in (raw, SimpleNamespace(text=raw)):       # texto suelto y ArrayFormula & co.
        out = tracker._user_cell(value)
        assert isinstance(out, str) and out[:1] not in ("=", "+", "-", "@") and raw in out


def test_maps_hyperlink_of_previous_excel_must_be_a_short_maps_url():
    from types import SimpleNamespace as NS

    from zonaprop import tracker
    ok = "https://www.google.com/maps/search/?api=1&query=-34.561234,-58.456789"
    assert tracker._safe_maps_hyperlink(NS(value="Ver en Google Maps", hyperlink=NS(target=ok))) is not None
    assert tracker._safe_maps_hyperlink(NS(value="Ver en Google Maps", hyperlink=ok)) is not None   # link como str
    largo = ok + "9" * 100                                # sigue calzando con el patrón, pero pasa el tope de 120
    for hyperlink in (NS(target=None), NS(target=12345), 12345, largo, NS(target=largo)):
        assert tracker._safe_maps_hyperlink(NS(value="Ver en Google Maps", hyperlink=hyperlink)) is None
    assert tracker._safe_maps_hyperlink(NS(value=None, hyperlink=NS(target=ok))) is None


def test_previous_without_id_column_is_rejected_and_the_file_is_left_untouched(tmp_path, items):
    out = tmp_path / "s.xlsx"
    export_tracker(items[:3], str(out))
    wb = load_workbook(out)
    wb["Avisos"]["A1"].value = "Código"                    # el usuario le cambió el nombre a la columna ID
    wb.save(out)
    before = out.read_bytes()
    with pytest.raises(ValueError, match="no tiene la columna 'ID'"):
        export_tracker(items[:3], str(out), previous=str(out))
    assert out.read_bytes() == before and not (tmp_path / "s.xlsx.bak").exists()


def test_previous_duplicate_id_keeps_the_first_row_and_does_not_double_count(tmp_path, items):
    out = tmp_path / "s.xlsx"
    export_tracker(items[:3], str(out))
    wb, ws, col = _sheet(out)
    notas = col[HEADERS["notas"]]
    ws[f"{notas}2"].value = "primera"
    dup = ws.max_row + 1
    for c in range(1, ws.max_column + 1):
        ws.cell(row=dup, column=c).value = ws.cell(row=2, column=c).value
    ws[f"{notas}{dup}"].value = "repetida"
    wb.save(out)
    stats = export_tracker(items[:3], str(out), previous=str(out))
    assert stats == {"nuevos": 0, "actualizados": 3, "ya_no_publicados": 0, "total": 3}
    _, ws, col = _sheet(out)
    rows = _rows_by_id(ws, col)
    assert len(rows) == 3 and ws[f"{col[HEADERS['notas']]}{rows[items[0]['id']]}"].value == "primera"


def test_previous_row_with_only_recomputed_cells_is_not_a_listing(tmp_path, items):
    out = tmp_path / "s.xlsx"
    export_tracker(items[:3], str(out))
    wb, ws, col = _sheet(out)
    ws[f"{col[HEADERS['verificar']]}{ws.max_row + 2}"].value = "resto de una fila que el usuario vació"
    wb.save(out)
    stats = export_tracker(items[:3], str(out), previous=str(out))
    assert stats == {"nuevos": 0, "actualizados": 3, "ya_no_publicados": 0, "total": 3}
    assert load_workbook(out)["Avisos"].max_row == 4                 # encabezado + 3 avisos: la fila suelta no se arrastra


def test_summary_chart_is_skipped_when_the_first_zone_has_no_median():
    from openpyxl import Workbook

    from zonaprop.tracker import _add_summary_charts
    ws = Workbook().active
    _add_summary_charts(ws, 5, [["Belgrano", "ARS", 2, None, None, None], ["Palermo", "ARS", 9, 900_000, None, None]])
    assert ws._charts == []
