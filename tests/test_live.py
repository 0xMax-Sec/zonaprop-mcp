"""Pruebas contra zonaprop.com.ar de verdad. NO corren por defecto (ni en el gate ni en CI).

    ZP_LIVE=1 python -m pytest -m live -v

Hacen ~10 requests a ritmo normal (2–4 s cada una): menos de un minuto.
Si la primera da 'blocked', las demás se saltean: ver docs/TECNICO.md § Cloudflare.
"""
import json
import os
import pathlib

import pytest
from jsonschema import Draft202012Validator

from zonaprop.service import ZonapropService
from zonaprop.store import Store

pytestmark = [pytest.mark.live,
              pytest.mark.skipif(os.getenv("ZP_LIVE") != "1", reason="pruebas en vivo: ZP_LIVE=1")]
SCHEMA = json.loads((pathlib.Path(__file__).resolve().parents[1] / "schemas/listing.schema.json").read_text())


@pytest.fixture(scope="module")
def svc(tmp_path_factory):
    s = ZonapropService(Store(str(tmp_path_factory.mktemp("live") / "live.db")))
    probe = s.probe()
    if not probe["ok"]:
        pytest.skip(f"el sitio no responde desde esta máquina: {probe['error']}")
    return s


def chain(item):
    return {h["id"] for h in item["location"]["hierarchy"]}


def test_probe_returns_real_listings(svc):
    res = svc.probe()
    assert res["ok"] and res["total"] > 1000 and res["sample"]["url"].startswith("https://www.zonaprop.com.ar/")


def test_items_match_the_schema(svc):
    res = svc.run(svc.resolve("https://www.zonaprop.com.ar/departamentos-alquiler-capital-federal.html"))
    validator = Draft202012Validator(SCHEMA)
    assert res["returned"] >= 20
    assert [e.message for i in res["items"] for e in validator.iter_errors(i)] == []


@pytest.mark.parametrize("slug,location_id", [("belgrano", "V1-C-1003652"), ("las-canitas", "V1-D-1199839"),
                                              ("vicente-lopez", "V1-C-1005064")])
def test_location_filter_is_respected(svc, slug, location_id):
    res = svc.run(svc.resolve(f"https://www.zonaprop.com.ar/departamentos-alquiler-{slug}.html"))
    assert res["items"] and all(location_id in chain(i) for i in res["items"])


def test_full_search_like_the_e2e(svc):
    rs = svc.resolve("https://www.zonaprop.com.ar/departamentos-alquiler-nunez.html", rooms_min=2, rooms_max=2,
                     price_max=1299999, currency="ars", room_types=["balcon"])
    res = svc.run(rs, max_pages=2)
    assert res["items"], "la búsqueda del 25/11 no devolvió nada: ¿cambió el endpoint?"
    for i in res["items"]:
        assert i["rooms"] == 2 and i["price"]["currency"] == "ARS" and i["price"]["amount"] < 1_300_000
        assert "V1-C-1003697" in chain(i)


def test_new_listings_baseline_then_empty(svc):
    # Una búsqueda que ninguna otra prueba hace: `svc` comparte la base y `run` también fija la línea de base.
    rs = lambda: svc.resolve("https://www.zonaprop.com.ar/departamentos-alquiler-palermo.html")
    assert svc.new_listings(rs(), max_pages=1)["firstRun"] is True
    second = svc.new_listings(rs(), max_pages=1)
    assert second["firstRun"] is False and len(second["items"]) <= 3  # minutos después: casi nada nuevo


# Otros tipos de búsqueda: una página de cada uno. Verificados el 9/12/2026.
@pytest.mark.parametrize(("operation", "ptype", "location", "kind"), [
    ("sale", "depto", "palermo", "apartment"),
    ("temporary_rent", "depto", "capital-federal", "apartment"),
    ("rent", "casa", "capital-federal", "house"),
    ("rent", "ph", "capital-federal", "ph"),
    ("rent", "local", "capital-federal", "retail"),
    ("rent", "oficina", "capital-federal", "office"),
    ("sale", "casa", "vicente-lopez", "house"),   # GBA
])
def test_other_search_types_return_what_was_asked(svc, operation, ptype, location, kind):
    res = svc.run(svc.resolve(operation=operation, property_type=ptype, location=location))
    items = res["items"]
    assert len(items) >= 10, "muy pocos avisos: ¿cambió el filtro de tipo u operación?"
    assert {i["operation"] for i in items} == {operation} and {i["propertyType"] for i in items} == {kind}
    assert all(i["price"]["onRequest"] or i["price"]["currency"] in ("ARS", "USD") for i in items)
    validator = Draft202012Validator(SCHEMA)
    assert [e.message for i in items for e in validator.iter_errors(i)] == []
    assert res["coverage"]["pagesRead"] == 1 and res["coverage"]["pagesTotal"] >= 1
    if operation == "sale":
        assert {i["price"]["currency"] for i in items if not i["price"]["onRequest"]} == {"USD"}
        assert all("sin_expensas" not in i["flags"] for i in items)
