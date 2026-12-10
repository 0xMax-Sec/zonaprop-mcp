"""Salidas desde la CLI y el MCP: rutas confinadas, merge del Excel, área dibujada."""
import subprocess  # nosec B404

import pytest

import zonaprop.mcp_server as ms
import zonaprop.outputs as outputs
from zonaprop.service import ZonapropService
from zonaprop.store import Store

from test_area import IN_BELGRANO, OUTSIDE, at
from test_zonaprop import FakeClient, page


@pytest.mark.parametrize("raw,expected", [
    ("../../etc/passwd", "etc-passwd"), ("Belgrano 2 amb!", "belgrano-2-amb"), ("", "busqueda"),
    (None, "busqueda"), ("a" * 200, "a" * 60), ("/abs/path.xlsx", "abs-path-xlsx"),
])
def test_safe_name_never_leaves_folder(raw, expected):
    assert outputs.safe_name(raw) == expected


def test_output_paths_stay_in_output_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(outputs, "OUTPUT_DIR", tmp_path / "salidas")
    xlsx, html = outputs.output_paths("../../x")
    assert xlsx.parent == html.parent == tmp_path / "salidas"
    assert (xlsx.name, html.name) == ("x.xlsx", "x.html")


def _zones():
    return [[page([at("1", IN_BELGRANO), at("2", OUTSIDE)])]] + [[page([])] for _ in range(6)]


def test_cli_search_writes_tracker_and_dashboard(tmp_path, monkeypatch, capsys):
    import zonaprop.cli as cli
    s = ZonapropService(store=Store(str(tmp_path / "c.db")), client=FakeClient(_zones() + _zones()))
    monkeypatch.setattr(cli, "_svc", lambda: s)
    xlsx, html = tmp_path / "seg.xlsx", tmp_path / "mapa.html"
    argv = ["search", "--operation", "rent", "--area", "belgrano+300m", "--tracker", str(xlsx), "--dashboard", str(html)]
    assert cli.main(argv) == 0
    assert xlsx.exists() and html.exists()
    assert "Belgrano" in html.read_text(encoding="utf-8")  # polígono del área embebido
    assert cli.main(argv) == 0  # segunda corrida: fusiona con el Excel anterior
    assert "tracker:" in capsys.readouterr().err


def test_new_has_no_output_flags():
    import zonaprop.cli as cli
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["new", "--location", "belgrano", "--tracker", "x.xlsx"])


def test_mcp_export_outputs_uses_last_run_and_confines_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(outputs, "OUTPUT_DIR", tmp_path / "salidas")
    s = ZonapropService(store=Store(str(tmp_path / "m.db")), client=FakeClient(_zones()))
    monkeypatch.setattr(ms, "svc", lambda: s)
    ms._runs.clear()
    res = ms.search_listings(operation="rent", area="belgrano+300m")
    assert res["returned"] == 1
    out = ms.export_outputs(res["searchKey"], name="../../fuera")
    assert out["items"] == 1
    assert out["tracker"]["path"] == str(tmp_path / "salidas" / "fuera.xlsx")
    assert out["dashboard"]["path"] == str(tmp_path / "salidas" / "fuera.html")
    ms._runs.clear()  # servidor reiniciado: cae a los avisos guardados de la búsqueda
    again = ms.export_outputs(res["searchKey"], dashboard=False)
    assert again["items"] == 1 and "note" in again and "dashboard" not in again
    assert "error" in ms.export_outputs("no-existe")


def test_mcp_runs_registry_is_bounded():
    ms._runs.clear()
    s = ZonapropService(store=Store(":memory:"), client=FakeClient([]))
    for n in range(ms.MAX_RUNS + 5):
        rs = s.resolve(operation="rent", price_max=n + 1)
        ms._remember(rs, {"searchKey": rs.key, "items": []}, "t")
    assert len(ms._runs) == ms.MAX_RUNS
    ms._runs.clear()


def test_open_file_without_xdg_open_returns_false_and_launches_nothing(tmp_path, monkeypatch):
    html = tmp_path / "mapa.html"
    html.write_text("<html></html>", encoding="utf-8")
    launched = []
    monkeypatch.setattr(outputs.sys, "platform", "linux")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")                  # hay pantalla, pero no hay con qué abrir
    monkeypatch.setattr(outputs.shutil, "which", lambda name: None)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: launched.append(a))
    assert outputs.open_file(html) is False
    assert launched == []
