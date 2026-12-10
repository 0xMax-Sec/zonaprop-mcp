"""Cada comando de la CLI, de punta a punta, contra un sitio simulado."""
import json

import pytest

import zonaprop.cli as cli
from zonaprop.client import BlockedError
from zonaprop.service import ZonapropService
from zonaprop.store import Store

from test_zonaprop import page, posting


class Scripted:
    """Cliente simulado con fetch_page e iter_pages (lo que usan probe y search)."""

    def __init__(self, data=None, error=None):
        self.data = data or page([posting("1", op="Alquiler", amount=800000, currency="$", cur_id="1")])
        self.error = error
        self.calls = []

    def fetch_page(self, filters, page_n=1, referer_path="/"):
        self.calls.append(dict(filters))
        if self.error:
            raise self.error
        return self.data

    def iter_pages(self, filters, max_pages=1, **kw):
        yield 1, self.fetch_page(filters)


@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    store = Store(str(tmp_path / "cli.db"))

    def _run(argv, client=None):
        svc = ZonapropService(store, client or Scripted())
        monkeypatch.setattr(cli, "_svc", lambda: svc)
        rc = cli.main(argv)
        out = capsys.readouterr()
        return rc, out.out, out.err

    return _run


def test_probe_ok_and_blocked(run):
    rc, out, _ = run(["probe"])
    assert rc == 0 and json.loads(out)["ok"] is True
    rc, out, _ = run(["probe"], Scripted(error=BlockedError("HTTP 403")))
    assert rc == 1 and json.loads(out)["blocked"] is True


def test_search_table_and_json(run):
    rc, out, err = run(["search", "--location", "belgrano", "--operation", "rent", "--currency", "ars", "--price-lt", "900000"])
    assert rc == 0 and "1" in out and "total en sitio" in err
    rc, out, _ = run(["search", "--location", "belgrano", "--json"])
    assert rc == 0 and json.loads(out)[0]["id"] == "1"


def test_new_history_drops_stats_export(run, tmp_path):
    base = ["new", "--location", "belgrano", "--operation", "rent", "--json"]
    assert run(base)[0] == 0                                      # línea de base
    cheaper = Scripted(page([posting("1", op="Alquiler", amount=700000, currency="$", cur_id="1"),
                             posting("2", op="Alquiler", amount=650000, currency="$", cur_id="1")]))
    rc, out, _ = run(base, cheaper)
    assert rc == 0 and [i["id"] for i in json.loads(out)] == ["2"]
    assert [h["amount"] for h in json.loads(run(["history", "1"])[1])] == [800000, 700000]
    assert json.loads(run(["drops"])[1])[0]["id"] == "1"
    assert json.loads(run(["stats"])[1])["listings"] == 2
    for name in ("o.csv", "o.jsonl"):
        assert run(["export", str(tmp_path / name)])[0] == 0
    assert len((tmp_path / "o.jsonl").read_text().splitlines()) == 2


def test_learn_and_probe_location(run):
    rc, out, _ = run(["learn", "https://www.zonaprop.com.ar/inmuebles-alquiler-capital-federal.html"])
    assert rc == 0 and json.loads(out)["locationsLearned"] >= 2
    rc, out, _ = run(["probe-location", "villa-devoto"])
    assert rc == 0 and json.loads(out)["field"] == "city"
    assert run(["probe-location", "atlantida"])[0] == 2


def test_errors_exit_2_without_traceback(run):
    rc, _, err = run(["search", "--location", "palermo", "--type", "mansiones"])
    assert rc == 2 and err.startswith("error:") and "Traceback" not in err


def test_progress_tty_pipe_and_no_progress(tmp_path, monkeypatch):
    import io
    import zonaprop.client as client_mod
    from zonaprop.cli import Progress

    class FakeTTY(io.StringIO):
        def isatty(self):
            return True

    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setattr(client_mod.time, "sleep", lambda s: None)
    tty = FakeTTY()
    with Progress(stream=tty) as prog:
        c = client_mod.ZonapropClient(on_status=prog.status)
        c._wait(0.4)
        c._retry(client_mod.ZonapropError("red"), 1, 0.2)
        prog.step("buscando en 2 zonas (Belgrano, Núñez) · hasta 2 pág/zona", "Belgrano (1/2) · pág 1/2", 0, 4)
        prog.step("[Belgrano (1/2)] pág 1/1 · +12 avisos (12 guardados · 18 en sitio)", "Núñez (2/2) · pág 1/2", 1, 3)
    rendered = tty.getvalue()
    assert "\r\033[K" in rendered and "% (1/3)" in rendered and "esperando ritmo" in rendered and "reintento 1/4" in rendered
    assert "[Belgrano (1/2)] pág 1/1 · +12 avisos (12 guardados · 18 en sitio)" in rendered
    assert rendered.endswith("\r\033[K")

    store = Store(str(tmp_path / "p.db"))
    monkeypatch.setattr(cli, "_svc", lambda: ZonapropService(store, Scripted()))
    buf_pipe, buf_off = io.StringIO(), io.StringIO()
    monkeypatch.setattr(cli.sys, "stderr", buf_pipe)
    monkeypatch.setattr(cli.sys, "stdout", io.StringIO())
    assert cli.main(["search", "--location", "belgrano", "--json"]) == 0
    assert "· [belgrano] pág 1/1" in buf_pipe.getvalue() and "\033[K" not in buf_pipe.getvalue()

    monkeypatch.setattr(cli.sys, "stderr", buf_off)
    assert cli.main(["search", "--location", "belgrano", "--no-progress", "--json"]) == 0
    assert "· [belgrano]" not in buf_off.getvalue() and "total en sitio:" in buf_off.getvalue()


def test_cli_keyboard_interrupt_exits_130_cleanly(tmp_path, monkeypatch, capsys):
    class Interrupted(Scripted):
        def iter_pages(self, filters, max_pages=1, **kw):
            raise KeyboardInterrupt
            yield  # pragma: no cover

    monkeypatch.setattr(cli, "_svc", lambda: ZonapropService(Store(str(tmp_path / "k.db")), Interrupted()))
    assert cli.main(["search", "--location", "belgrano"]) == 130
    err = capsys.readouterr().err
    assert "interrumpido" in err and "Traceback" not in err


def test_cli_install_and_search_open_defaults(tmp_path, monkeypatch, capsys):
    import zonaprop.outputs as outputs

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    (fake_home / ".claude.json").write_text("{}", encoding="utf-8")
    assert cli.main(["install", "--home", str(fake_home), "--no-links", "--json"]) == 0
    installed = json.loads(capsys.readouterr().out)
    assert installed["targets"]["claude-code"]["status"] == "installed"

    monkeypatch.setattr(outputs, "OUTPUT_DIR", tmp_path / "salidas")
    opened = []
    monkeypatch.setattr(outputs, "open_file", lambda p: (opened.append(str(p)), True)[1])
    monkeypatch.setattr(cli, "_svc", lambda: ZonapropService(Store(str(tmp_path / "o.db")), Scripted()))
    rc = cli.main(["search", "--location", "belgrano", "--type", "galpon", "--without", "amoblado",
                   "--total-max", "950000", "--open", "--no-progress"])
    assert rc == 0 and len(opened) == 2
    assert any(p.endswith(".xlsx") for p in opened) and any(p.endswith(".html") for p in opened)



def test_search_save_and_watch_list_run_remove(run):
    rc, out, err = run(["search", "--location", "belgrano", "--operation", "rent", "--save", "Mi búsqueda"])
    assert rc == 0 and "guardada como mi-busqueda" in err
    rc, out, _ = run(["watch", "--list"])
    assert rc == 0 and json.loads(out) == {"mi-busqueda": {"operation": "rent", "location": "belgrano"}}
    rc, out, err = run(["watch", "--json"])
    assert rc == 0 and json.loads(out)["searches"][0]["name"] == "mi-busqueda"
    rc, out, err = run(["watch"])
    assert rc == 0 and "mi-busqueda: 0 nuevos" in out and "bajas de precio: 0" in out
    rc, _, err = run(["watch", "--remove", "mi-busqueda"])
    assert rc == 0 and run(["watch", "--list"])[1].strip() == "{}"
    assert run(["watch", "--remove", "nope"])[0] == 2


def test_pages_out_of_range_is_rejected_by_argparse_exit_2(capsys):
    for bad in ("0", str(cli.MAX_PAGES + 1)):
        with pytest.raises(SystemExit) as exc:
            cli.build_parser().parse_args(["search", "--location", "belgrano", "--pages", bad])
        assert exc.value.code == 2
        err = capsys.readouterr().err
        assert f"entre 1 y {cli.MAX_PAGES}" in err and "Traceback" not in err


def test_search_over_the_request_budget_exits_2_before_hitting_the_site(run):
    client = Scripted()
    rc, out, err = run(["search", "--operation", "rent", "--area", "belgrano+3000m", "--pages", str(cli.MAX_PAGES)], client)
    assert rc == 2 and err.startswith("error:") and "el tope es" in err and "Traceback" not in err
    assert out == "" and client.calls == []


def test_watch_reports_a_broken_saved_search_and_keeps_going(run, tmp_path):
    assert run(["search", "--location", "belgrano", "--operation", "rent", "--save", "buena"])[0] == 0
    Store(str(tmp_path / "cli.db")).set_config("watch:rota", json.dumps({"location": "lugar-inventado"}))
    rc, out, err = run(["watch"])
    assert rc == 0 and "buena: 0 nuevos" in out and "Traceback" not in out + err
    assert [ln for ln in out.splitlines() if ln.startswith("rota: error: ")]


def test_watch_prints_price_drops_and_notifies_with_counts_only(run, monkeypatch):
    assert run(["search", "--location", "belgrano", "--operation", "rent", "--save", "mi"])[0] == 0
    cheaper = Scripted(page([posting("1", op="Alquiler", amount=600000, currency="$", cur_id="1")]))
    notes = []
    monkeypatch.setattr(cli, "_notify", notes.append)
    rc, out, _ = run(["watch", "--notify"], cheaper)
    assert rc == 0 and "bajas de precio: 1" in out and "800,000 -> 600,000" in out
    assert notes == ["0 avisos nuevos, 1 bajas de precio"]       # sólo cuentas: nada del texto de los avisos


def test_notify_runs_a_fixed_command_without_shell_and_survives_a_dead_desktop(monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append((cmd, kw))
        raise cli.subprocess.TimeoutExpired(cmd, 10)

    monkeypatch.setattr(cli.shutil, "which", lambda name: "/usr/bin/notify-send")
    monkeypatch.setattr(cli.subprocess, "run", fake_run)
    cli._notify("2 avisos nuevos")                                # el timeout no se propaga
    (cmd, kw), = calls
    assert cmd == ["/usr/bin/notify-send", "Zonaprop", "2 avisos nuevos"]
    assert kw.get("shell") is not True and kw["timeout"] == 10

    calls.clear()
    monkeypatch.setattr(cli.shutil, "which", lambda name: None)   # sin notify-send: no hace nada
    cli._notify("x")
    assert calls == []


def test_install_without_json_prints_the_human_summary(tmp_path, capsys):
    home = tmp_path / "home"
    home.mkdir()
    (home / ".claude.json").write_text("{}", encoding="utf-8")
    assert cli.main(["install", "--home", str(home), "--no-links", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("[dry-run] Zonaprop (install)") and not out.lstrip().startswith("{")
    assert any(ln.split()[1:4] == ["claude-code", "installed", str(home / ".claude.json")] for ln in out.splitlines())


def test_mcp_http_without_token_exits_2_with_a_readable_error(monkeypatch, capsys):
    monkeypatch.delenv("ZP_MCP_TOKEN", raising=False)
    assert cli.main(["mcp", "--http"]) == 2
    captured = capsys.readouterr()
    assert captured.err.startswith("error:") and "ZP_MCP_TOKEN" in captured.err
    assert "Traceback" not in captured.err and captured.out == ""


def test_progress_line_is_cut_to_the_terminal_width(monkeypatch):
    import io
    import os

    class FakeTTY(io.StringIO):
        def isatty(self):
            return True

    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setattr(cli.shutil, "get_terminal_size", lambda fallback=(100, 20): os.terminal_size((30, 20)))
    tty = FakeTTY()
    with cli.Progress(stream=tty) as prog:
        prog.step("buscando en una zona con un nombre larguísimo " * 3, "Belgrano (1/1) · pág 1/9", 0, 9)
    bar = tty.getvalue().split("\r\033[K")[-2]           # la barra viva (el último trozo es el borrado final)
    assert "0% (0/9)" in bar and len(bar) <= 30 and bar.endswith("…")
