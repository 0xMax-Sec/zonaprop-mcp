"""Modo área del servicio (v0.4): una consulta por zona de Zonaprop y filtro por el polígono oficial."""
import pytest

from zonaprop.service import ZonapropService
from zonaprop.store import Store

from test_zonaprop import FakeClient, page, posting

IN_BELGRANO = (-34.5620, -58.4560)   # Cabildo y Juramento
IN_MARGIN = (-34.5689, -58.4482)     # Colegiales, a ~140 m del borde de Belgrano
OUTSIDE = (-34.5735, -58.4430)       # Colegiales, a ~840 m


def at(pid, lat_lon, barrio="Belgrano", barrio_id="V1-C-1003652", visibility="EXACT"):
    p = posting(pid=pid, op="Alquiler", currency="ARS", cur_id="1", amount=900000, barrio=barrio, barrio_id=barrio_id)
    loc = p["postingLocation"]
    loc["address"]["visibility"] = visibility
    lat, lon = lat_lon if lat_lon else (None, None)
    loc["postingGeolocation"]["geolocation"] = {"latitude": lat, "longitude": lon}
    return p


def svc(pages_by_call):
    return ZonapropService(store=Store(":memory:"), client=FakeClient(pages_by_call))


def test_area_queries_one_field_per_zone_and_filters_by_polygon():
    # 7 zonas para belgrano+300m; la 1ra trae un aviso adentro, uno en el margen y uno afuera;
    # la 2da repite el de adentro (no se duplica) y trae otro afuera.
    zones = [[page([at("1", IN_BELGRANO), at("2", IN_MARGIN, "Colegiales", "V1-C-1003678"), at("3", OUTSIDE)])],
             [page([at("1", IN_BELGRANO), at("4", OUTSIDE)])]] + [[page([])] for _ in range(5)]
    s = svc(zones)
    rs = s.resolve(operation="rent", property_type="departamentos", area="belgrano+300m")
    res = s.run(rs, max_pages=2)
    calls = s.client.calls
    assert len(calls) == 7
    for c in calls:  # un solo campo de ubicación por request
        assert sum(1 for f in ("province", "city", "zone") if c.get(f)) == 1
    assert calls[0]["city"] == "1003652"
    assert [i["id"] for i in res["items"]] == ["1", "2"]
    assert res["skippedOutsideArea"] == 2
    assert res["items"][1]["geo"]["barrio"] == "Colegiales" and res["items"][1]["geo"]["inside"] is True
    assert res["area"]["margin_m"] == 300
    assert any("polígono oficial" in n for n in res["notes"])


def test_area_keeps_unverifiable_locations_marked():
    zones = [[page([at("1", None), at("2", IN_BELGRANO, visibility="APPROXIMATE")])]] + [[page([])] for _ in range(6)]
    s = svc(zones)
    res = s.run(s.resolve(operation="rent", area="belgrano+300m"))
    assert [i["id"] for i in res["items"]] == ["1", "2"]
    assert all(i["geo"]["inside"] is None for i in res["items"])
    assert res["unverifiedLocation"] == 2 and res["skippedOutsideArea"] == 0
    assert res["items"][1]["geo"]["barrio"] == "Belgrano"  # se informa como referencia


def test_area_and_location_are_exclusive():
    s = svc([])
    with pytest.raises(ValueError, match="no las dos"):
        s.resolve(location="belgrano", area="belgrano")
    with pytest.raises(ValueError, match="no las dos"):
        s.resolve("https://www.zonaprop.com.ar/departamentos-alquiler-belgrano.html", area="belgrano")


def test_area_invalid_spec_fails_before_network():
    s = svc([])
    with pytest.raises(ValueError):
        s.resolve(area="belgrano+50km")
    assert s.client.calls == []


def test_area_changes_search_key():
    s = svc([])
    a = s.resolve(operation="rent", area="belgrano").key
    b = s.resolve(operation="rent", area="belgrano+300m").key
    c = s.resolve(operation="rent").key
    assert len({a, b, c}) == 3


def test_area_max_items_stops_early():
    zones = [[page([at("1", IN_BELGRANO), at("2", IN_BELGRANO)])]] + [[page([at("9", IN_BELGRANO)])] for _ in range(6)]
    s = svc(zones)
    res = s.run(s.resolve(operation="rent", area="belgrano+300m"), max_items=2)
    assert res["returned"] == 2 and len(s.client.calls) == 1


# -- CLI y MCP ---------------------------------------------------------------
def test_cli_area_reports_outside(tmp_path, monkeypatch, capsys):
    import zonaprop.cli as cli
    zones = [[page([at("1", IN_BELGRANO), at("3", OUTSIDE)])]] + [[page([])] for _ in range(6)]
    s = ZonapropService(store=Store(str(tmp_path / "a.db")), client=FakeClient(zones))
    monkeypatch.setattr(cli, "_svc", lambda: s)
    assert cli.main(["search", "--operation", "rent", "--area", "belgrano+300m", "--json"]) == 0
    out = capsys.readouterr()
    assert "fuera del área: 1" in out.err
    items = __import__("json").loads(out.out)
    assert [i["id"] for i in items] == ["1"] and items[0]["geo"]["inside"] is True


def test_mcp_pages_budget_is_split_between_zones():
    from zonaprop.mcp_server import _pages_per_zone
    s = svc([])
    rs = s.resolve(operation="rent", area="belgrano+300m")  # 7 zonas
    assert _pages_per_zone(rs, 50, 50) == 7
    assert _pages_per_zone(rs, 3, 50) == 3
    assert any("por zona" in n for n in rs.notes)
    assert _pages_per_zone(s.resolve(operation="rent"), 80, 50) == 50
