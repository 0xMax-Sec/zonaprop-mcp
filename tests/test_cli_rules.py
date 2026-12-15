"""CLI: qué filtros arma cada flag, defaults, tope de páginas, salidas, códigos de salida y la barra de avance.

Los comandos corren en proceso con un servicio espía (`Spy`): lo que se afirma es lo que la CLI le pide al servicio
y lo que imprime, no el texto de ayuda de argparse.
"""
import argparse
import csv
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

import zonaprop.cli as cli
from zonaprop.service import ZonapropService
from zonaprop.store import Store

from test_cli import Scripted
from test_zonaprop import page, posting


def parse(*argv):
    return cli.build_parser().parse_args(list(argv))


def rejected(*argv):
    with pytest.raises(SystemExit) as exc:
        cli.build_parser().parse_args(list(argv))
    return exc.value.code


# -- parser: defaults, tipos, choices y flags exclusivos de cada subcomando ----------------------------------
@pytest.mark.parametrize("argv, expected", [
    (["search", "--location", "x"],
     dict(cmd="search", pages=1, start_page=1, deposit_months=1.0, fee_months=0.0, sort=None, currency=None, operation=None,
          usage=None, room_types=None, need=None, avoid_no=None, exclude=None, tracker=None, dashboard=None, open_files=False,
          json=False, near=None, save=None, url=None, area=None, no_progress=False, verbose=False)),
    (["new", "--location", "x"], dict(cmd="new", pages=3, json=False, url=None, currency=None)),
    (["watch"], dict(cmd="watch", pages=3, list=False, remove=None, notify=False, json=False)),
    (["learn", "https://u"], dict(cmd="learn", url="https://u", pages=5)),
    (["drops"], dict(cmd="drops", since=None, limit=30)),
    (["mcp"], dict(cmd="mcp", http=False, sse=False, host="127.0.0.1", port=8765, allow_host=[])),
    (["install"], dict(cmd="install", targets=None, uninstall=False, dry_run=False, no_links=False, no_skill=False,
                       home=None, json=False)),
    (["history", "123"], dict(cmd="history", listing_id="123")),
    (["export", "o.csv"], dict(cmd="export", out="o.csv")),
    (["probe-location", "palermo"], dict(cmd="probe-location", slug="palermo")),
    (["stats"], dict(cmd="stats")),
    (["probe"], dict(cmd="probe", no_progress=False)),
])
def test_parser_defaults_per_subcommand(argv, expected):
    ns = vars(parse(*argv))
    assert {k: ns[k] for k in expected} == expected


@pytest.mark.parametrize("flags, attr, value", [
    (["--pages", "7"], "pages", 7), (["--start-page", "3"], "start_page", 3), (["--type", "galpon"], "property_type", "galpon"),
    (["--operation", "sale"], "operation", "sale"), (["--operation", "rent"], "operation", "rent"),
    (["--operation", "temporary_rent"], "operation", "temporary_rent"),
    (["--usage", "habitacional"], "usage", "habitacional"), (["--usage", "profesional"], "usage", "profesional"),
    (["--usage", "comercial"], "usage", "comercial"),
    (["--rooms", "2"], "rooms", 2), (["--rooms-min", "2"], "rooms_min", 2), (["--rooms-max", "4"], "rooms_max", 4),
    (["--bedrooms-min", "2"], "bedrooms_min", 2), (["--bathrooms-min", "2"], "bathrooms_min", 2),
    (["--garages-min", "1"], "garages_min", 1), (["--m2-min", "40"], "m2_min", 40), (["--m2-max", "90"], "m2_max", 90),
    (["--price-min", "500"], "price_min", 500), (["--price-max", "900"], "price_max", 900),
    (["--price-lt", "900"], "price_lt", 900), (["--expenses-max", "80000"], "expenses_max", 80000),
    (["--total-max", "1300000"], "total_max", 1300000),
    (["--currency", "ars"], "currency", "ars"), (["--currency", "usd"], "currency", "usd"),
    (["--sort", "relevance"], "sort", "relevance"), (["--sort", "newest"], "sort", "newest"),
    (["--deposit-months", "2.5"], "deposit_months", 2.5), (["--fee-months", "1"], "fee_months", 1.0),
    (["--with", "balcon", "--with", "suite"], "room_types", ["balcon", "suite"]),
    (["--need", "balcon", "--need", "aire"], "need", ["balcon", "aire"]),
    (["--avoid-no", "mascotas"], "avoid_no", ["mascotas"]), (["--without", "amoblado"], "exclude", ["amoblado"]),
    (["--tracker", "t.xlsx"], "tracker", "t.xlsx"), (["--dashboard", "d.html"], "dashboard", "d.html"),
    (["--open"], "open_files", True), (["--json"], "json", True), (["--save", "mi"], "save", "mi"),
    (["--near=-34.5,-58.4"], "near", "-34.5,-58.4"), (["--area", "belgrano+300m"], "area", "belgrano+300m"),
    (["--no-progress"], "no_progress", True),
])
def test_search_flag_values_have_the_right_type_and_destination(flags, attr, value):
    got = vars(parse("search", "--location", "x", *flags))[attr]
    assert got == value and type(got) is type(value)


def test_negative_coordinates_are_joined_to_their_flag_before_argparse_sees_them(monkeypatch):
    """El uso documentado: en Python 3.11-3.13 argparse los tomaba por una opción («expected one argument»). Se mira lo
    que recibe argparse, porque en 3.14+ el caso anda solo y el test no notaría que falta el arreglo."""
    seen = []
    real = argparse.ArgumentParser.parse_known_args

    def spy(self, args=None, namespace=None):
        seen.append(list(args))
        return real(self, args, namespace)

    monkeypatch.setattr(argparse.ArgumentParser, "parse_known_args", spy)
    a = parse("search", "--location", "x", "--near", "-34.5627,-58.4563", "--are", "-34.56,-58.45,800m", "--pages", "2")
    assert (a.near, a.area, a.pages) == ("-34.5627,-58.4563", "-34.56,-58.45,800m", 2)
    assert seen[0][3:] == ["--near=-34.5627,-58.4563", "--are=-34.56,-58.45,800m", "--pages", "2"]
    assert parse("search", "--location", "x", "--near=-34.5627,-58.4563").near == "-34.5627,-58.4563"


@pytest.mark.parametrize("flags", [
    ["--pages", "0"], ["--pages", "201"], ["--pages", "x"], ["--start-page", "0"], ["--start-page", "201"],
    ["--operation", "SALE"], ["--operation", "buy"], ["--usage", "oficina"], ["--currency", "USD"], ["--currency", "eur"],
    ["--sort", "oldest"], ["--rooms", "dos"], ["--price-lt", "1.5"], ["--deposit-months", "mucho"],
])
def test_search_rejects_invalid_values_with_exit_2(flags):
    assert rejected("search", "--location", "x", *flags) == 2


@pytest.mark.parametrize("flags", [["--tracker", "t.xlsx"], ["--dashboard", "d.html"], ["--open"], ["--sort", "newest"],
                                   ["--near", "1,2"], ["--save", "x"], ["--deposit-months", "1"], ["--start-page", "2"]])
def test_new_does_not_accept_the_output_flags_of_search(flags):
    assert rejected("new", "--location", "x", *flags) == 2


@pytest.mark.parametrize("pages", [1, 200])
@pytest.mark.parametrize("cmd", [["search", "--location", "x"], ["new", "--location", "x"], ["watch"], ["learn", "u"]])
def test_pages_accepts_the_edges_of_its_range(cmd, pages):
    assert parse(*cmd, "--pages", str(pages)).pages == pages


def test_start_page_accepts_the_edges_of_its_range():
    assert [parse("search", "--location", "x", "--start-page", str(n)).start_page for n in (1, 200)] == [1, 200]
    assert rejected("new", "--location", "x", "--pages", "201") == 2
    assert rejected("watch", "--pages", "0") == 2 and rejected("learn", "u", "--pages", "201") == 2


@pytest.mark.parametrize("argv", [["probe"], ["watch"], ["learn", "u"], ["probe-location", "p"],
                                  ["search", "--location", "x"], ["new", "--location", "x"]])
def test_no_progress_is_accepted_before_and_after_the_subcommand(argv):
    assert parse(*argv, "--no-progress").no_progress is True
    assert parse("--no-progress", *argv).no_progress is True
    assert parse(*argv).no_progress is False


def test_top_level_options_and_required_subcommand():
    assert parse("-v", "probe").verbose is True and parse("--verbose", "probe").verbose is True
    assert parse("probe").verbose is False
    assert rejected() == 2 and rejected("nope") == 2


def test_mcp_and_install_flag_types():
    ns = parse("mcp", "--http", "--port", "9001", "--host", "10.1.2.3", "--allow-host", "a.io", "--allow-host", "b.io")
    assert (ns.http, ns.sse, ns.port, ns.host, ns.allow_host) == (True, False, 9001, "10.1.2.3", ["a.io", "b.io"])
    assert parse("mcp", "--sse").sse is True and parse("mcp", "--sse").http is False
    assert rejected("mcp", "--http", "--sse") == 2 and rejected("mcp", "--port", "x") == 2
    ns = parse("install", "--target", "codex,cursor", "--target", "gemini", "--uninstall", "--dry-run", "--no-links",
               "--no-skill", "--home", "/h", "--json")
    assert (ns.targets, ns.uninstall, ns.dry_run, ns.no_links, ns.no_skill, ns.home, ns.json) == (
        ["codex,cursor", "gemini"], True, True, True, True, "/h", True)
    assert parse("drops", "--since", "2026-01-01", "--limit", "5").limit == 5
    assert parse("watch", "--list", "--remove", "mi", "--notify", "--json").remove == "mi"


# -- servicio espía -------------------------------------------------------------------------------------------
RESULT = {"items": [], "notes": [], "totalOnSite": 12, "pagesRead": 2, "returned": 5,
          "skippedOtherCurrency": 1, "skippedSuspiciousPrice": 3}


class Spy:
    def __init__(self, result=None, zones=1, area=None, near=None):
        self.calls = []
        self.client = SimpleNamespace(on_status=None)
        self.result = dict(result or RESULT)
        self.rs = SimpleNamespace(key="abcdefghijklmnop", scope_fields=["f"] * zones, area=area, near=near)
        self.updates = {"searches": [], "priceDrops": []}
        self.removed = True
        self.store = SimpleNamespace(
            stats=lambda: {"listings": 3}, price_history=lambda i: [{"id": i}],
            price_changes=lambda since=None, limit=None: [{"since": since, "limit": limit}])

    def resolve(self, *args, **kw):
        self.calls.append(("resolve", args, kw))
        return self.rs

    def run(self, rs, max_pages=1, start_page=1):
        self.calls.append(("run", max_pages, start_page))
        return self.result

    def new_listings(self, rs, max_pages=3):
        self.calls.append(("new", max_pages))
        return self.result

    def watch_save(self, name, params):
        self.calls.append(("save", name, params))
        return "nombre-final"

    def watches(self):
        return {"a": {"location": "x"}}

    def watch_remove(self, name):
        self.calls.append(("remove", name))
        return self.removed

    def check_updates(self, pages):
        self.calls.append(("pages", pages(self.rs)))
        return self.updates

    def probe_location_field(self, slug):
        return {"slug": slug}

    def kinds(self):
        return [c[0] for c in self.calls]


@pytest.fixture
def spy_main(monkeypatch, capsys):
    def go(argv, spy=None):
        spy = spy or Spy()
        monkeypatch.setattr(cli, "_svc", lambda: spy)
        rc = cli.main(argv)
        out = capsys.readouterr()
        return rc, out.out, out.err, spy
    return go


RESOLVE_DEFAULTS = dict(
    url=None, operation=None, property_type=None, location="palermo", price_min=None, price_max=None, currency=None,
    rooms_min=None, rooms_max=None, sort=None, room_types=None, area=None, need=[], avoid_no=[], exclude=[], usage=None,
    m2_min=None, m2_max=None, bedrooms_min=None, bathrooms_min=None, garages_min=None, expenses_max=None,
    total_max=None, near=None)


def test_search_minimal_command_line_builds_the_default_filters(spy_main):
    rc, _, _, spy = spy_main(["search", "--location", "palermo"])
    assert rc == 0 and spy.calls[0] == ("resolve", (), RESOLVE_DEFAULTS)


def test_search_every_flag_reaches_resolve_under_the_right_name(spy_main):
    argv = ["search", "https://www.zonaprop.com.ar/x.html", "--operation", "rent", "--type", "depto", "--location", "belgrano",
            "--area", "belgrano+300m", "--price-min", "100", "--price-max", "900", "--currency", "ars", "--rooms-min", "2",
            "--rooms-max", "3", "--sort", "newest", "--with", "balcon", "--with", "suite", "--need", "aire",
            "--avoid-no", "mascotas", "--without", "amoblado", "--usage", "profesional", "--m2-min", "30", "--m2-max", "80",
            "--bedrooms-min", "1", "--bathrooms-min", "2", "--garages-min", "1", "--expenses-max", "50000",
            "--total-max", "1300000", "--near=-34.5,-58.4"]
    _, _, _, spy = spy_main(argv)
    assert spy.calls[0][2] == dict(
        url="https://www.zonaprop.com.ar/x.html", operation="rent", property_type="depto", location="belgrano",
        price_min=100, price_max=900, currency="ars", rooms_min=2, rooms_max=3, sort="newest", room_types=["balcon", "suite"],
        area="belgrano+300m", need=["aire"], avoid_no=["mascotas"], exclude=["amoblado"], usage="profesional",
        m2_min=30, m2_max=80, bedrooms_min=1, bathrooms_min=2, garages_min=1, expenses_max=50000, total_max=1300000,
        near="-34.5,-58.4")


@pytest.mark.parametrize("flags, price_max", [
    (["--price-lt", "900000"], 899999),                          # "menos de" es estricto
    (["--price-max", "900000"], 900000),                         # --price-max es inclusivo
    (["--price-lt", "900000", "--price-max", "500000"], 899999),  # si vienen los dos, manda el estricto
    ([], None),
])
def test_price_lt_is_strict_and_price_max_inclusive(spy_main, flags, price_max):
    _, _, _, spy = spy_main(["search", "--location", "x", *flags])
    assert spy.calls[0][2]["price_max"] == price_max


@pytest.mark.parametrize("flags, rooms", [
    (["--rooms", "2"], (2, 2)),
    (["--rooms", "2", "--rooms-min", "1", "--rooms-max", "5"], (2, 2)),    # --rooms exacto pisa el rango
    (["--rooms-min", "2", "--rooms-max", "4"], (2, 4)),
    (["--rooms-min", "3"], (3, None)),
    (["--rooms-max", "3"], (None, 3)),
])
def test_rooms_shortcut_and_range(spy_main, flags, rooms):
    _, _, _, spy = spy_main(["search", "--location", "x", *flags])
    assert (spy.calls[0][2]["rooms_min"], spy.calls[0][2]["rooms_max"]) == rooms


def test_text_filters_accept_commas_repeats_and_blank_entries(spy_main):
    _, _, _, spy = spy_main(["search", "--location", "x", "--need", "balcon, aire", "--need", "mascotas",
                             "--avoid-no", " mascotas ", "--without", "amoblado,,cochera, "])
    kw = spy.calls[0][2]
    assert (kw["need"], kw["avoid_no"], kw["exclude"]) == (["balcon", "aire", "mascotas"], ["mascotas"], ["amoblado", "cochera"])
    assert cli._split(None) == [] and cli._split([""]) == [] and cli._split([" a , b "]) == ["a", "b"]


def test_new_resolves_without_sort_or_near(spy_main):
    _, _, _, spy = spy_main(["new", "--location", "palermo"])
    assert spy.calls[0][2] == RESOLVE_DEFAULTS


@pytest.mark.parametrize("flags", [[], ["--near=-34.5,-58.4"], ["--currency", "usd"], ["--sort", "newest"]])
def test_search_without_location_url_or_area_is_a_usage_error(spy_main, flags):
    rc, out, err, spy = spy_main(["search", *flags])
    assert rc == 2 and err.startswith("error:") and "--location" in err and "Traceback" not in err
    assert spy.calls == [] and out == ""


@pytest.mark.parametrize("extra", [["https://www.zonaprop.com.ar/x.html"], ["--area", "belgrano"], ["--location", "x"]])
def test_search_needs_any_one_of_url_location_or_area(spy_main, extra):
    assert spy_main(["search", *extra])[0] == 0


# -- páginas: qué pide cada comando y el tope de requests --------------------------------------------------------
def test_pages_and_start_page_reach_the_service(spy_main):
    assert spy_main(["search", "--location", "x"])[3].calls[1] == ("run", 1, 1)
    assert spy_main(["search", "--location", "x", "--pages", "4", "--start-page", "2"])[3].calls[1] == ("run", 4, 2)
    assert spy_main(["new", "--location", "x"])[3].calls[1] == ("new", 3)
    assert spy_main(["new", "--location", "x", "--pages", "5"])[3].calls[1] == ("new", 5)
    spy = spy_main(["learn", "https://www.zonaprop.com.ar/x.html"])[3]
    assert spy.calls[0][1] == ("https://www.zonaprop.com.ar/x.html",) and spy.calls[1] == ("run", 5, 1)


@pytest.mark.parametrize("cmd", ["search", "new"])
@pytest.mark.parametrize("zones, pages, ok", [(4, 50, True), (4, 51, False), (1, 200, True), (0, 200, True), (200, 1, True),
                                              (201, 1, False)])
def test_request_budget_is_zones_times_pages_up_to_200(spy_main, cmd, zones, pages, ok):
    rc, _, err, spy = spy_main([cmd, "--location", "x", "--pages", str(pages)], Spy(zones=zones))
    assert (rc == 0) is ok and ("run" in spy.kinds() or "new" in spy.kinds()) is ok
    if not ok:
        assert err.startswith("error:") and f"{zones} zonas x {pages} páginas = {zones * pages} requests" in err
        assert "tope es 200" in err


def test_watch_pages_are_checked_against_the_budget_per_saved_search(spy_main):
    rc, _, _, spy = spy_main(["watch", "--pages", "50"], Spy(zones=4))
    assert rc == 0 and spy.calls == [("pages", 50)]
    rc, _, err, _ = spy_main(["watch", "--pages", "51"], Spy(zones=4))
    assert rc == 2 and "204 requests" in err


# -- salida de búsqueda: JSON vs tabla, resumen, guardado -------------------------------------------------------
def real_service(tmp_path, monkeypatch, client):
    svc = ZonapropService(Store(str(tmp_path / "t.db")), client)
    monkeypatch.setattr(cli, "_svc", lambda: svc)
    return svc


def test_table_line_shows_id_price_m2_rooms_barrio_and_cut_title(tmp_path, monkeypatch, capsys):
    p = posting("1", op="Alquiler", amount=800000, currency="$", cur_id="1", barrio="Barrio Con Un Nombre Larguísimo Total")
    p["title"] = "T" * 70
    real_service(tmp_path, monkeypatch, Scripted(page([p])))
    assert cli.main(["search", "--location", "belgrano", "--no-progress"]) == 0
    line = capsys.readouterr().out.rstrip("\n")
    assert line == f"{'1':>10}  {'ARS 800.000':>16}  {'85':>5}m²  {'3':>2}amb  {'Barrio Con Un Nombre L':<22}  {'T' * 60}"


def test_table_line_leaves_missing_numbers_blank(tmp_path, monkeypatch, capsys):
    p = posting("7", op="Alquiler", amount=800000, currency="$", cur_id="1")
    for k in ("CFT1", "CFT100", "CFT101"):
        del p["mainFeatures"][k]
    real_service(tmp_path, monkeypatch, Scripted(page([p])))
    assert cli.main(["search", "--location", "belgrano", "--no-progress"]) == 0
    expected = f"{'7':>10}  {'ARS 800.000':>16}  {'':>5}m²  {'':>2}amb  {'Villa Devoto':<22}  Depto"
    assert capsys.readouterr().out.startswith(expected)


@pytest.mark.parametrize("cmd", ["search", "new"])
def test_json_flag_switches_the_output_from_table_to_json(spy_main, cmd):
    item = {"id": "9", "price": "$ 1", "m2": None, "rooms": None, "barrio": None, "city": "X", "title": "Hola"}
    spy = Spy(result={**RESULT, "items": [item]})
    out = spy_main([cmd, "--location", "x", "--json"], spy)[1]
    assert json.loads(out) == [item]
    spy = Spy(result={**RESULT, "items": []})
    assert spy_main([cmd, "--location", "x", "--json"], spy)[1].strip() == "[]"


def test_new_without_json_prints_the_table(spy_main, monkeypatch):
    tables = []
    monkeypatch.setattr(cli, "_table", tables.append)
    spy_main(["new", "--location", "x"], Spy(result={**RESULT, "items": [{"id": "1"}]}))
    assert tables == [[{"id": "1"}]]


def test_table_falls_back_from_barrio_to_city_and_blank(monkeypatch, capsys):
    monkeypatch.setattr(cli, "compact", lambda i: i)
    base = {"id": "1", "price": "ARS 1", "m2": 10, "rooms": 1, "title": "Casa"}
    cli._table([{**base, "barrio": None, "city": "Rosario"}, {**base, "barrio": "Núñez", "city": "CABA"},
                {**base, "barrio": None, "city": None, "title": None}])
    barrios = [ln[46:68] for ln in capsys.readouterr().out.splitlines()]
    assert [b.strip() for b in barrios] == ["Rosario", "Núñez", ""]


def test_new_reports_how_many_are_new_on_stderr(spy_main):
    spy = Spy(result={**RESULT, "items": [{"id": "1"}, {"id": "2"}]})
    err = spy_main(["new", "--location", "x", "--json"], spy)[2]
    assert err.splitlines()[-1] == "nuevos: 2"


def test_report_line_has_the_counters_and_optional_sections(spy_main):
    base = "total en sitio: 12 | leídas: 2 pág | guardados: 5 | otra moneda: 1 | precio sospechoso: 3\n"
    assert spy_main(["search", "--location", "x", "--json"])[2] == base
    extra = {"notes": ["cobertura parcial"], "skippedNotRequested": 4, "possibleDuplicates": 2, "skippedBudget": 6,
             "unverifiedBudget": 7, "skippedByM2": 8, "area": "belgrano", "skippedOutsideArea": 9, "unverifiedLocation": 10,
             "want": ["balcon"], "skippedByAttributes": 11}
    err = spy_main(["search", "--location", "x", "--json"], Spy(result={**RESULT, **extra}))[2]
    assert err == ("nota: cobertura parcial\n" + base.rstrip("\n") + " | no era lo pedido: 4 | posibles duplicados: 2"
                   " | fuera de presupuesto total: 6 | total sin confirmar: 7 | fuera de m²: 8"
                   " | fuera del área: 9 | ubicación sin verificar: 10 | descartados por atributos: 11\n")
    zeros = {"skippedNotRequested": 0, "possibleDuplicates": 0, "skippedBudget": 0, "unverifiedBudget": 0, "skippedByM2": 0}
    err = spy_main(["search", "--location", "x", "--json"], Spy(result={**RESULT, **zeros}))[2]
    assert err == base.rstrip("\n") + " | fuera de presupuesto total: 0 | total sin confirmar: 0 | fuera de m²: 0\n"


def test_search_save_stores_the_same_filters_under_the_name(spy_main):
    _, _, err, spy = spy_main(["search", "--location", "palermo", "--price-lt", "100", "--save", "Mi búsqueda", "--json"])
    kind, name, params = spy.calls[-1]
    assert (kind, name) == ("save", "Mi búsqueda") and params == {**RESOLVE_DEFAULTS, "price_max": 99}
    assert "búsqueda guardada como nombre-final:" in err
    assert "save" not in spy_main(["search", "--location", "x", "--json"])[3].kinds()


# -- Excel y dashboard desde la CLI ------------------------------------------------------------------------------------
@pytest.fixture
def saved(monkeypatch):
    calls = []

    def fake_save(items, **kw):
        calls.append((items, kw))
        return {"tracker": {"path": "t.xlsx"}, "dashboard": {"path": "d.html", "opened": True}}

    names = []
    monkeypatch.setattr(cli, "save_outputs", fake_save)
    monkeypatch.setattr(cli, "output_paths", lambda n: (names.append(n), (Path("auto.xlsx"), Path("auto.html")))[1])
    return calls, names


def test_open_without_paths_uses_the_default_files_named_after_the_search_key(spy_main, saved):
    calls, names = saved
    spy = Spy(result={**RESULT, "items": [{"id": "1"}]})
    _, _, err, _ = spy_main(["search", "--location", "palermo", "--open", "--json"], spy)
    (items, kw), = calls
    assert names == ["busqueda-abcdefghij"] and items == [{"id": "1"}]
    assert (kw["tracker"], kw["dashboard"], kw["open_files"]) == ("auto.xlsx", "auto.html", True)
    assert kw["title"] == "Zonaprop · palermo" and kw["entry"] == (1.0, 0.0) and kw["need"] == [] and kw["near"] is None
    assert err.splitlines()[-2:] == ["tracker: t.xlsx", "dashboard: d.html {'opened': True}"]


@pytest.mark.parametrize("flags, tracker, dashboard, open_files", [
    (["--tracker", "t.xlsx"], "t.xlsx", None, False),
    (["--dashboard", "d.html"], None, "d.html", False),
    (["--open", "--tracker", "t.xlsx"], "t.xlsx", None, True),
    (["--open", "--dashboard", "d.html"], None, "d.html", True),
])
def test_explicit_output_paths_win_over_the_defaults(spy_main, saved, flags, tracker, dashboard, open_files):
    calls, names = saved
    spy_main(["search", "--location", "x", *flags, "--json"])
    (_, kw), = calls
    assert names == [] and (kw["tracker"], kw["dashboard"], kw["open_files"]) == (tracker, dashboard, open_files)


def test_no_output_flags_means_no_files(spy_main, saved):
    spy_main(["search", "--location", "x", "--json"])
    assert saved[0] == [] and saved[1] == []


def test_output_title_area_near_need_and_entry_costs(spy_main, saved):
    calls, _ = saved
    area = SimpleNamespace(spec="belgrano+300m")
    spy = Spy(area=area, near="NEAR")
    spy_main(["search", "--area", "belgrano+300m", "--tracker", "t.xlsx", "--need", "aire,balcon", "--deposit-months", "2",
              "--fee-months", "1.5", "--json"], spy)
    (_, kw), = calls
    assert kw["title"] == "Zonaprop · belgrano+300m" and kw["area"] is area and kw["near"] == "NEAR"
    assert kw["need"] == ["aire", "balcon"] and kw["entry"] == (2.0, 1.5)
    calls.clear()
    spy_main(["search", "https://www.zonaprop.com.ar/x.html", "--location", "belgrano", "--tracker", "t", "--json"])
    spy_main(["search", "https://www.zonaprop.com.ar/x.html", "--tracker", "t", "--json"])
    spy_main(["search", "--area", "belgrano", "--tracker", "t", "--json"])         # el espía no resuelve el área
    assert [kw["title"] for _, kw in calls] == ["Zonaprop · belgrano", "Zonaprop · https://www.zonaprop.com.ar/x.html",
                                                "Zonaprop · búsqueda"]


# -- watch ----------------------------------------------------------------------------------------------------
def test_watch_list_and_remove(spy_main, capsys):
    rc, out, _, spy = spy_main(["watch", "--list"])
    assert rc == 0 and json.loads(out) == {"a": {"location": "x"}} and spy.calls == []
    rc, out, _, spy = spy_main(["watch", "--remove", "mi"])
    assert rc == 0 and out == "" and spy.calls == [("remove", "mi")]
    spy = Spy()
    spy.removed = False
    rc, out, err, _ = spy_main(["watch", "--remove", "nada"], spy)
    assert rc == 2 and "nada" in err and out == ""


def test_watch_prints_new_listings_errors_baselines_and_price_drops(spy_main, monkeypatch):
    notes, tables = [], []
    monkeypatch.setattr(cli, "_notify", notes.append)
    monkeypatch.setattr(cli, "_table", tables.append)
    item = {"id": "5"}
    spy = Spy()
    spy.updates = {
        "searches": [{"name": "tres", "error": "bloqueado"}, {"name": "uno", "new": [item, item], "firstRun": True},
                     {"name": "dos", "new": [], "firstRun": False}],
        "priceDrops": [{"id": "5", "currency": "ARS", "before": 1200000, "after": 999999.6, "pct": -16.7, "url": "https://z/5"}]}
    rc, out, _, _ = spy_main(["watch", "--notify"], spy)
    lines = out.splitlines()
    assert rc == 0 and tables == [[item, item]]                   # sólo la búsqueda con novedades imprime tabla
    assert lines == ["tres: error: bloqueado", "uno: 2 nuevos (primera corrida: línea de base)", "dos: 0 nuevos",
                     "bajas de precio: 1", "  5  ARS 1,200,000 -> 1,000,000 (-16.7 %)  https://z/5"]
    assert notes == ["2 avisos nuevos, 1 bajas de precio"]


@pytest.mark.parametrize("flags, searches, drops, notified", [
    ([], [{"name": "a", "new": [{}], "firstRun": False}], [], False),               # sin --notify no avisa
    (["--notify"], [{"name": "a", "new": [], "firstRun": False}], [], False),       # nada nuevo, no molesta
    (["--notify"], [{"name": "a", "new": [], "firstRun": False}], [{"id": "1", "currency": "ARS", "before": 2, "after": 1,
                                                                   "pct": -50, "url": "u"}], True),
])
def test_watch_notifies_only_with_the_flag_and_something_to_say(spy_main, monkeypatch, flags, searches, drops, notified):
    sent = []
    monkeypatch.setattr(cli, "_notify", sent.append)
    monkeypatch.setattr(cli, "_table", lambda items: None)
    spy = Spy()
    spy.updates = {"searches": searches, "priceDrops": drops}
    assert spy_main(["watch", *flags], spy)[0] == 0
    assert bool(sent) is notified


def test_watch_json_prints_the_raw_result_and_never_notifies(spy_main, monkeypatch):
    sent = []
    monkeypatch.setattr(cli, "_notify", sent.append)
    spy = Spy()
    spy.updates = {"searches": [{"name": "a", "new": [{"id": "1"}], "firstRun": False}], "priceDrops": [{"id": "2"}]}
    rc, out, _, _ = spy_main(["watch", "--json", "--notify"], spy)
    assert rc == 0 and json.loads(out) == spy.updates and sent == []


def test_notify_looks_for_notify_send_and_ignores_os_errors(monkeypatch):
    seen, calls = [], []
    monkeypatch.setattr(cli.shutil, "which", lambda name: (seen.append(name), "/bin/ns")[1])

    def fake_run(cmd, **kw):
        calls.append(kw)
        raise OSError("sin escritorio")

    monkeypatch.setattr(cli.subprocess, "run", fake_run)
    cli._notify("x")
    assert seen == ["notify-send"] and calls[0]["check"] is False and calls[0]["timeout"] == 10


# -- comandos chicos ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("argv, answer", [
    (["stats"], {"listings": 3}), (["history", "42"], [{"id": "42"}]), (["drops"], [{"since": None, "limit": 30}]),
    (["drops", "--since", "2026-01-01", "--limit", "5"], [{"since": "2026-01-01", "limit": 5}]),
    (["probe-location", "palermo"], {"slug": "palermo"}), (["learn", "https://www.zonaprop.com.ar/x.html"], {"listings": 3}),
])
def test_small_commands_print_the_service_answer_as_json_and_exit_0(spy_main, argv, answer):
    rc, out, _, _ = spy_main(argv)
    assert rc == 0 and json.loads(out) == answer


def test_print_keeps_accents_indents_and_stringifies_unknown_types(capsys):
    cli._print({"a": "ñandú", "p": Path("x")})
    assert capsys.readouterr().out == '{\n  "a": "ñandú",\n  "p": "x"\n}\n'


def test_probe_exit_code_follows_ok(spy_main):
    spy = Spy()
    spy.probe = lambda: {"ok": False}
    assert spy_main(["probe"], spy)[0] == 1
    spy.probe = lambda: {"ok": True}
    assert spy_main(["probe"], spy)[0] == 0


# -- export ---------------------------------------------------------------------------------------------------
def export_service(tmp_path, monkeypatch, title):
    p = posting("1", op="Alquiler", amount=800000, currency="$", cur_id="1")
    p["title"] = title
    svc = real_service(tmp_path, monkeypatch, Scripted(page([p])))
    assert cli.main(["search", "--location", "belgrano", "--no-progress", "--json"]) == 0
    return svc


def test_export_csv_neutralizes_formulas_and_uses_the_compact_header(tmp_path, monkeypatch, capsys):
    export_service(tmp_path, monkeypatch, "=HYPERLINK(1)")
    capsys.readouterr()
    out = tmp_path / "o.csv"
    assert cli.main(["export", str(out)]) == 0
    assert capsys.readouterr().err == f"1 avisos -> {out}\n"
    (row,) = list(csv.DictReader(io.StringIO(out.read_text(encoding="utf-8"))))
    assert list(row)[:6] == ["id", "title", "op", "type", "price", "expenses"]
    assert row["title"] == "'=HYPERLINK(1)" and row["id"] == "1" and row["price"] == "ARS 800.000"


def test_export_jsonl_keeps_accents_and_other_extensions_are_csv(tmp_path, monkeypatch):
    export_service(tmp_path, monkeypatch, "Depto con balcón")
    out = tmp_path / "o.jsonl"
    assert cli.main(["export", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    assert "balcón" in text and json.loads(text.splitlines()[0])["id"] == "1"
    other = tmp_path / "o.txt"
    assert cli.main(["export", str(other)]) == 0
    assert other.read_text(encoding="utf-8").splitlines()[0].startswith("id,title,op,")


def test_export_of_an_empty_base_writes_an_id_only_header(tmp_path, monkeypatch, capsys):
    real_service(tmp_path, monkeypatch, Scripted())
    out = tmp_path / "e.csv"
    assert cli.main(["export", str(out)]) == 0
    assert out.read_bytes() == b"id\r\n" and capsys.readouterr().err == f"0 avisos -> {out}\n"
    out = tmp_path / "e.jsonl"
    assert cli.main(["export", str(out)]) == 0 and out.read_text(encoding="utf-8") == ""


# -- install -----------------------------------------------------------------------------------------------------
@pytest.fixture
def installer(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "install_all", lambda **kw: (calls.append(kw), {"res": 1})[1])
    monkeypatch.setattr(cli, "format_summary", lambda res: f"RESUMEN {res['res']}")
    return calls


def test_install_flags_map_to_installer_arguments(installer, capsys):
    assert cli.main(["install"]) == 0
    assert installer.pop() == dict(home=None, targets=None, link_cli=True, install_skill=True, uninstall=False, dry_run=False)
    assert capsys.readouterr().out == "RESUMEN 1\n"
    assert cli.main(["install", "--target", "codex, cursor", "--target", "gemini", "--no-links", "--no-skill", "--uninstall",
                     "--dry-run", "--home", "/h", "--json"]) == 0
    assert installer.pop() == dict(home="/h", targets=["codex", "cursor", "gemini"], link_cli=False, install_skill=False,
                                   uninstall=True, dry_run=True)
    assert json.loads(capsys.readouterr().out) == {"res": 1}


def test_install_does_not_touch_the_service(installer, monkeypatch):
    monkeypatch.setattr(cli, "_svc", lambda: pytest.fail("install no usa la base ni la red"))
    assert cli.main(["install"]) == 0


# -- main: logging, cableado de la barra, mcp, códigos de salida -------------------------------------------------
@pytest.mark.parametrize("flag, level", [([], 20), (["-v"], 10)])
def test_verbose_sets_the_log_level(spy_main, monkeypatch, flag, level):
    seen = {}
    monkeypatch.setattr(cli.logging, "basicConfig", lambda **kw: seen.update(kw))
    assert spy_main([*flag, "stats"])[0] == 0
    assert seen["level"] == level and seen["stream"] is cli.sys.stderr
    assert seen["format"] == "%(levelname)s %(name)s: %(message)s"


@pytest.mark.parametrize("argv, enabled", [(["stats"], True), (["--no-progress", "stats"], False),
                                           (["probe", "--no-progress"], False), (["probe"], True)])
def test_progress_is_wired_into_the_service_and_the_client(spy_main, argv, enabled):
    spy = Spy()
    spy.probe = lambda: {"ok": True}
    spy_main(argv, spy)
    assert spy.on_progress.__name__ == "step" and spy.client.on_status.__name__ == "status"
    assert spy.on_progress.__self__.enabled is enabled


def test_service_without_client_status_hook_is_fine(monkeypatch, capsys):
    svc = SimpleNamespace(client=SimpleNamespace(), store=SimpleNamespace(stats=lambda: {}))
    monkeypatch.setattr(cli, "_svc", lambda: svc)
    assert cli.main(["stats"]) == 0 and not hasattr(svc.client, "on_status")


@pytest.mark.parametrize("flags, transport", [([], "stdio"), (["--http"], "streamable-http"), (["--sse"], "sse")])
def test_mcp_starts_the_right_transport(monkeypatch, flags, transport):
    import zonaprop.mcp_server as mcp_server

    calls = []
    monkeypatch.setattr(mcp_server, "run_server", lambda *a, **kw: calls.append((a, kw)))
    monkeypatch.setattr(cli, "_svc", lambda: pytest.fail("mcp no abre el servicio de la CLI"))
    assert cli.main(["mcp", *flags, "--host", "10.1.2.3", "--port", "9001", "--allow-host", "a.io"]) == 0
    assert calls == [((transport,), dict(host="10.1.2.3", port=9001, allow_hosts=["a.io"]))]


def test_mcp_value_error_is_exit_2_with_the_message(monkeypatch, capsys):
    import zonaprop.mcp_server as mcp_server

    def boom(*a, **kw):
        raise ValueError("falta ZP_MCP_TOKEN")

    monkeypatch.setattr(mcp_server, "run_server", boom)
    assert cli.main(["mcp"]) == 2
    assert capsys.readouterr().err == "error: falta ZP_MCP_TOKEN\n"


@pytest.mark.parametrize("exc, code, message", [
    (cli.ZonapropError("sitio caído"), 2, "error: sitio caído\n"),
    (ValueError("filtro raro"), 2, "error: filtro raro\n"),
    (KeyboardInterrupt(), 130, "interrumpido\n"),
])
def test_command_errors_become_exit_codes_without_traceback(spy_main, exc, code, message):
    spy = Spy()

    def boom(*a, **kw):
        raise exc

    spy.run = boom
    rc, out, err, _ = spy_main(["search", "--location", "x"], spy)
    assert (rc, out, err) == (code, "", message)


# -- barra de avance y limpieza de etiquetas ---------------------------------------------------------------------
class TTY(io.StringIO):
    def isatty(self):
        return True


@pytest.fixture
def clock(monkeypatch):
    now = [100.0]
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setattr(cli.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(cli.shutil, "get_terminal_size", lambda fallback=(100, 20): os.terminal_size((200, 20)))
    return now


def test_progress_draws_bar_context_detail_and_elapsed_time(clock):
    tty = TTY()
    prog = cli.Progress(stream=tty)
    prog.step("hola", "Belgrano", 1, 3)
    assert tty.getvalue() == "  · hola\n\r\033[K⠋ [████░░░░░░░░]  33% (1/3) · Belgrano · 00:00"
    clock[0] = 165.0
    tty.truncate(0), tty.seek(0)
    prog.status("leyendo")
    assert tty.getvalue() == "\r\033[K⠙ [████░░░░░░░░]  33% (1/3) · Belgrano · leyendo · 01:05"
    tty.truncate(0), tty.seek(0)
    prog.status("")                                   # sin detalle: borra la línea viva
    prog.clear()                                      # y borrar de nuevo no escribe nada más
    assert tty.getvalue() == "\r\033[K"


@pytest.mark.parametrize("done, total, bar", [
    (0, 4, "[░░░░░░░░░░░░]   0% (0/4)"), (2, 4, "[██████░░░░░░]  50% (2/4)"), (5, 3, "[████████████] 100% (5/3)"),
    (-2, 4, "[░░░░░░░░░░░░]   0% (-2/4)"), (3, 3, "[████████████] 100% (3/3)"),
])
def test_progress_bar_is_clamped_to_zero_and_full(clock, done, total, bar):
    tty = TTY()
    cli.Progress(stream=tty).step(None, "ctx", done, total)
    assert tty.getvalue() == f"\r\033[K⠋ {bar} · ctx · 00:00"


def test_progress_without_total_has_no_bar_and_pads_the_clock(clock):
    tty = TTY()
    clock[0] = 100.0 + 9 * 60 + 7
    prog = cli.Progress(stream=tty)
    clock[0] += 3605
    prog.step(None, "solo contexto")
    assert tty.getvalue() == "\r\033[K⠋ solo contexto · 60:05"


def test_progress_step_none_without_context_resets_and_clears(clock):
    tty = TTY()
    prog = cli.Progress(stream=tty)
    prog.step(None, "ctx")
    prog.status("det")
    tty.truncate(0), tty.seek(0)
    prog.step(None)
    assert tty.getvalue() == "\r\033[K"
    tty.truncate(0), tty.seek(0)
    prog.step("sólo línea")                           # sin contexto ni detalle ya no hay barra que dibujar
    assert tty.getvalue() == "  · sólo línea\n"


def test_progress_spinner_advances_per_status_and_wraps(clock):
    tty = TTY()
    prog = cli.Progress(stream=tty)
    frames = []
    for _ in range(11):
        tty.truncate(0), tty.seek(0)
        prog.status("x")
        frames.append(tty.getvalue()[len("\r\033[K")])
    assert "".join(frames) == "⠙⠹⠸⠼⠴⠦⠧⠇⠏⠋⠙"


def test_progress_modes_tty_pipe_dumb_terminal_and_disabled(clock, monkeypatch):
    pipe = io.StringIO()
    prog = cli.Progress(stream=pipe)
    prog.step("paso", "ctx", 1, 2)
    prog.status("det")
    assert pipe.getvalue() == "  · paso\n"                # sin TTY: sólo los pasos, nada de barra
    off = TTY()
    prog = cli.Progress(enabled=False, stream=off)
    prog.step("paso", "ctx", 1, 2)
    prog.status("det")
    prog.step(None)
    assert off.getvalue() == "" and prog.tty is False
    monkeypatch.setenv("TERM", "dumb")
    dumb = TTY()
    cli.Progress(stream=dumb).step("paso", "ctx", 1, 2)
    assert dumb.getvalue() == "  · paso\n"


def test_progress_defaults_to_stderr_and_cleans_on_exit(clock, capsys):
    prog = cli.Progress()
    assert prog.stream is cli.sys.stderr
    tty = TTY()
    with cli.Progress(stream=tty) as p:
        p.status("x")
    assert tty.getvalue().endswith("\r\033[K") and tty.getvalue().count("\r\033[K") == 2


def test_progress_cuts_each_field_to_its_own_width(clock):
    tty = TTY()
    prog = cli.Progress(stream=tty)
    prog.step("L" * 200, "C" * 100)
    prog.status("D" * 100)
    out = tty.getvalue()
    assert out.startswith("  · " + "L" * 110 + "\n") and "L" * 111 not in out
    assert ("C" * 48 + " · " + "D" * 48 + " · ") in out and "C" * 49 not in out and "D" * 49 not in out


@pytest.mark.parametrize("value, limit, expected", [
    ("a\x1b[31mrojo\x1b[0m b", None, "a rojo b"), ("\x1b]0;título\x07resto", None, "resto"), ("\x1b]0;t\x1b\\ok", None, "ok"),
    (None, None, ""), (0, None, ""), ("x" * 50, None, "x" * 36), ("x" * 50, 5, "xxxxx"), ("x" * 36, None, "x" * 36),
    ("  muchos \n espacios\t ", None, "muchos espacios"),
])
def test_clean_label_strips_terminal_sequences_and_cuts(value, limit, expected):
    assert (cli.clean_label(value) if limit is None else cli.clean_label(value, limit)) == expected


@pytest.mark.parametrize("cols, ctx_len, expected_len", [(50, 40, 49), (51, 40, 50), (30, 40, 29), (5, 40, 11)])
def test_progress_line_is_cut_when_it_reaches_the_terminal_width(clock, monkeypatch, cols, ctx_len, expected_len):
    monkeypatch.setattr(cli.shutil, "get_terminal_size", lambda fallback=(100, 20): os.terminal_size((cols, 20)))
    tty = TTY()
    cli.Progress(stream=tty).step(None, "c" * ctx_len)
    text = tty.getvalue()[len("\r\033[K"):]
    assert len(text) == expected_len and text.endswith("…") is (expected_len < ctx_len + 10)


def test_progress_falls_back_to_100_columns_when_the_terminal_size_is_unknown(clock, monkeypatch):
    sizes = []
    monkeypatch.setattr(cli.shutil, "get_terminal_size", lambda fallback: (sizes.append(fallback), os.terminal_size(fallback))[1])
    tty = TTY()
    prog = cli.Progress(stream=tty)
    prog.step(None, "c" * 48, 1, 4)
    tty.truncate(0), tty.seek(0)
    prog.status("d" * 48)
    assert sizes[-1] == (100, 20) and len(tty.getvalue()[len("\r\033[K"):]) == 99 and tty.getvalue().endswith("…")


def test_progress_bar_shows_with_a_single_step_and_done_defaults_to_zero(clock):
    tty = TTY()
    prog = cli.Progress(stream=tty)
    prog.step(None, "uno", 1, 1)
    prog.step(None, "dos", total=4)
    assert tty.getvalue().split("\r\033[K")[1:] == ["⠋ [████████████] 100% (1/1) · uno · 00:00",
                                                    "⠋ [░░░░░░░░░░░░]   0% (0/4) · dos · 00:00"]


def test_progress_on_a_stream_without_isatty_is_not_a_tty(clock):
    class Bare:
        def __init__(self):
            self.out = []

        def write(self, text):
            self.out.append(text)

        def flush(self):
            pass

    bare = Bare()
    prog = cli.Progress(stream=bare)
    prog.step("paso", "ctx", 1, 2)
    assert prog.tty is False and bare.out == ["  · paso\n"]
