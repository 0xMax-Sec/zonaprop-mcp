"""Filtros propios por atributo (--need / --avoid-no): se clasifica el texto y se filtra en casa."""
import pytest

from zonaprop.service import ZonapropService
from zonaprop.store import Store

from test_zonaprop import FakeClient, page, posting


def ad(pid, desc):
    p = posting(pid=pid, op="Alquiler", currency="ARS", cur_id="1", amount=900000)
    p["title"] = "Depto 2 ambientes"
    p["descriptionNormalized"] = desc
    return p


ADS = [ad("1", "Luminoso con balcón al frente. Se aceptan mascotas."),
       ad("2", "Contrafrente. No se aceptan mascotas."),
       ad("3", "Interno, a estrenar."),
       ad("4", "Balcón corrido. No se aceptan mascotas.")]


def run(**kw):
    s = ZonapropService(store=Store(":memory:"), client=FakeClient([[page(ADS)]]))
    res = s.run(s.resolve(operation="rent", location="V1-B-6", **kw))
    return s, res


def test_need_keeps_only_confirmed():
    _, res = run(need=["balcon"])
    assert [i["id"] for i in res["items"]] == ["1", "4"]
    assert res["skippedByAttributes"] == 2 and res["want"] == {"balcon": "si"}
    assert res["items"][0]["attributes"]["balcon"]["evidence"]


def test_avoid_no_drops_only_explicit_no():
    _, res = run(avoid_no=["mascotas"])
    assert [i["id"] for i in res["items"]] == ["1", "3"]


def test_need_and_avoid_no_combined_and_need_wins():
    _, res = run(need=["balcon"], avoid_no=["mascotas"])
    assert [i["id"] for i in res["items"]] == ["1"]
    _, res = run(need=["mascotas"], avoid_no=["mascotas"])
    assert res["want"] == {"mascotas": "si"}


def test_unknown_attribute_fails_before_network():
    s = ZonapropService(store=Store(":memory:"), client=FakeClient([]))
    with pytest.raises(ValueError, match="atributo inválido"):
        s.resolve(need=["jacuzzi"])
    assert s.client.calls == []


def test_need_does_not_send_site_filters_and_changes_key():
    s, _res = run(need=["balcon"])
    assert "roomType" not in s.client.calls[0]
    s2 = ZonapropService(store=Store(":memory:"), client=FakeClient([]))
    assert s2.resolve(operation="rent", need=["balcon"]).key != s2.resolve(operation="rent").key


def test_attributes_always_classified_and_in_compact():
    from zonaprop.normalize import compact
    _, res = run()
    assert "want" not in res and len(res["items"]) == 4
    assert compact(res["items"][1])["attrs"]["mascotas"] == "no"


def test_cli_need_comma_separated(tmp_path, monkeypatch, capsys):
    import json
    import zonaprop.cli as cli
    s = ZonapropService(store=Store(str(tmp_path / "n.db")), client=FakeClient([[page(ADS)]]))
    monkeypatch.setattr(cli, "_svc", lambda: s)
    assert cli.main(["search", "--location", "V1-B-6", "--need", "balcon", "--avoid-no", "mascotas", "--json"]) == 0
    out = capsys.readouterr()
    assert [i["id"] for i in json.loads(out.out)] == ["1"] and "descartados por atributos: 3" in out.err
