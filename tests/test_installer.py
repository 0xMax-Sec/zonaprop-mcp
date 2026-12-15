"""Tests aislados del instalador universal y de la auto-apertura de salidas (nunca tocan Path.home() real)."""
from __future__ import annotations

import json
import os
import subprocess  # nosec B404
import sys
import time
import tomllib
from pathlib import Path

import pytest

from salidas_corpus import corpus_items
from zonaprop import installer, outputs


@pytest.fixture(autouse=True)
def _guard_real_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    fake_default_home = tmp_path / "_guarded_default_home"
    fake_default_home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_default_home))
    monkeypatch.delenv("APPDATA", raising=False)
    return fake_default_home


def _make_fake_venv_bins(base: Path) -> tuple[Path, Path]:
    bin_dir = base / "venv" / "bin"
    bin_dir.mkdir(parents=True)
    mcp = bin_dir / "zonaprop-mcp"
    cli = bin_dir / "zonaprop"
    mcp.write_text("#!/bin/sh\n", encoding="utf-8")
    cli.write_text("#!/bin/sh\n", encoding="utf-8")
    return mcp, cli


def test_resolve_binaries_prefers_venv_even_when_python_is_symlink_and_path_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_py_dir = tmp_path / "sys_python"
    real_py_dir.mkdir()
    real_py = real_py_dir / "python3"
    real_py.write_text("", encoding="utf-8")

    mcp, cli = _make_fake_venv_bins(tmp_path)
    venv_py = mcp.parent / "python"
    venv_py.symlink_to(real_py)

    monkeypatch.setattr(sys, "executable", str(venv_py))
    monkeypatch.setenv("PATH", "")
    assert installer.resolve_binaries() == (str(mcp.resolve()), str(cli.resolve()))

    mcp.unlink()
    cli.unlink()
    fallback_dir = tmp_path / "on_path"
    fallback_dir.mkdir()
    fb_mcp = fallback_dir / "zonaprop-mcp"
    fb_mcp.write_text("#!/bin/sh\n", encoding="utf-8")
    fb_mcp.chmod(0o755)
    monkeypatch.setenv("PATH", str(fallback_dir))
    assert installer.resolve_binaries() == (str(fb_mcp.resolve()), "zonaprop")


def test_auto_detection_on_empty_and_populated_home(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    mcp, cli = _make_fake_venv_bins(tmp_path)

    assert installer.detect_targets(home) == []
    empty_res = installer.install_all(home=home, mcp_bin=str(mcp), cli_bin=str(cli))
    assert empty_res["detected"] == []
    assert empty_res["targets"] == {}
    http = empty_res["chatgpt_http"]
    assert http["local_url"] == "http://127.0.0.1:8765/mcp"
    assert http["command"].startswith("ZP_MCP_TOKEN=") and f"{cli} mcp --http" in http["command"]

    (home / ".claude.json").write_text("{}", encoding="utf-8")
    (home / ".codex").mkdir()
    (home / ".gemini").mkdir()
    (home / ".config" / "opencode").mkdir(parents=True)
    (home / ".copilot").mkdir()
    (home / ".config" / "Claude").mkdir(parents=True)
    (home / ".cursor").mkdir()
    for folder in (".kiro", ".config/devin", ".qwen", ".factory", ".junie", ".warp", ".cline"):
        (home / folder).mkdir(parents=True)

    detected = installer.detect_targets(home)
    assert set(detected) == set(installer.TARGETS)


def test_install_all_eight_harnesses_preserves_existing_configs_is_idempotent_and_uninstalls(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    mcp, cli = _make_fake_venv_bins(tmp_path)
    mcp_str, cli_str = str(mcp), str(cli)

    # Pre-poblar configuraciones previas con otras tools, $schema, comentarios y sub-tablas
    (home / ".claude").mkdir()
    (home / ".claude.json").write_text(
        json.dumps({"numStartups": 7, "mcpServers": {"github": {"type": "stdio", "command": "gh-mcp"}}}),
        encoding="utf-8",
    )
    desktop_cfg = home / ".config" / "Claude" / "claude_desktop_config.json"
    desktop_cfg.parent.mkdir(parents=True)
    desktop_cfg.write_text(json.dumps({"mcpServers": {"filesystem": {"command": "fs-mcp"}}}), encoding="utf-8")

    ag_global = home / ".gemini" / "antigravity" / "mcp_config.json"
    ag_cli = home / ".gemini" / "config" / "mcp_config.json"
    ag_global.parent.mkdir(parents=True)
    ag_cli.parent.mkdir(parents=True)
    ag_global.write_text(json.dumps({"mcpServers": {"rea": {"command": "rea-mcp"}}}), encoding="utf-8")
    ag_cli.write_text(json.dumps({"mcpServers": {"artemis": {"command": "artemis-mcp"}}}), encoding="utf-8")

    gemini_cfg = home / ".gemini" / "settings.json"
    gemini_cfg.write_text(json.dumps({"theme": "Default", "mcpServers": {"fetch": {"command": "fetch-mcp"}}}), encoding="utf-8")

    codex_cfg = home / ".codex" / "config.toml"
    codex_cfg.parent.mkdir(parents=True)
    codex_cfg.write_text(
        '# Comentario superior intacto\nmodel = "gpt-5"\n\n'
        '[mcp_servers.zonaprop]\ncommand = "viejo"\nargs = ["--old"]\n\n'
        '[mcp_servers.zonaprop.env]\nZP_MIN_DELAY = "9"\n\n'
        '# Comentario de otra tool\n[mcp_servers.otra]\ncommand = "otra-mcp"\nargs = []\n',
        encoding="utf-8",
    )

    opencode_cfg = home / ".config" / "opencode" / "opencode.json"
    opencode_cfg.parent.mkdir(parents=True)
    opencode_cfg.write_text(
        json.dumps({
            "$schema": "https://opencode.ai/config.json",
            "theme": "tokyonight",
            "mcp": {"context7": {"type": "local", "command": ["ctx7"], "enabled": True}},
        }),
        encoding="utf-8",
    )

    copilot_cfg = home / ".copilot" / "mcp-config.json"
    copilot_cfg.parent.mkdir(parents=True)
    copilot_cfg.write_text(
        json.dumps({"mcpServers": {"playwright": {"type": "local", "command": "pw", "tools": ["*"]}}}),
        encoding="utf-8",
    )

    cursor_cfg = home / ".cursor" / "mcp.json"
    cursor_cfg.parent.mkdir(parents=True)
    cursor_cfg.write_text(json.dumps({"mcpServers": {"sentry": {"command": "sentry-mcp"}}}), encoding="utf-8")

    # 1) Instalar en los 8 harnesses
    res = installer.install_all(home=home, targets=["all"], mcp_bin=mcp_str, cli_bin=cli_str)
    assert set(res["targets"]) == set(installer.TARGETS)
    assert all(info["status"] == "installed" for info in res["targets"].values())
    assert (home / ".claude.json.bak").is_file() and (home / ".codex" / "config.toml.bak").is_file()

    # Verificar estructura exacta y preservación de datos previos en cada harness
    claude_data = json.loads((home / ".claude.json").read_text(encoding="utf-8"))
    assert claude_data["numStartups"] == 7 and claude_data["mcpServers"]["github"]["command"] == "gh-mcp"
    assert claude_data["mcpServers"]["zonaprop"] == {
        "type": "stdio", "command": mcp_str, "args": [], "env": installer.DEFAULT_ENV,
    }

    desktop_data = json.loads(desktop_cfg.read_text(encoding="utf-8"))
    assert desktop_data["mcpServers"]["filesystem"]["command"] == "fs-mcp"
    assert desktop_data["mcpServers"]["zonaprop"] == {"command": mcp_str, "args": [], "env": installer.DEFAULT_ENV}

    # Antigravity actualizó AMBOS archivos
    assert len(res["targets"]["antigravity"]["paths"]) == 2
    assert json.loads(ag_global.read_text(encoding="utf-8"))["mcpServers"]["rea"]["command"] == "rea-mcp"
    assert json.loads(ag_global.read_text(encoding="utf-8"))["mcpServers"]["zonaprop"]["command"] == mcp_str
    assert json.loads(ag_cli.read_text(encoding="utf-8"))["mcpServers"]["artemis"]["command"] == "artemis-mcp"
    assert json.loads(ag_cli.read_text(encoding="utf-8"))["mcpServers"]["zonaprop"]["command"] == mcp_str

    gemini_data = json.loads(gemini_cfg.read_text(encoding="utf-8"))
    assert gemini_data["theme"] == "Default" and gemini_data["mcpServers"]["fetch"]["command"] == "fetch-mcp"
    assert gemini_data["mcpServers"]["zonaprop"]["command"] == mcp_str

    codex_raw = codex_cfg.read_text(encoding="utf-8")
    codex_data = tomllib.loads(codex_raw)
    assert "# Comentario superior intacto" in codex_raw and "# Comentario de otra tool" in codex_raw
    assert codex_data["model"] == "gpt-5"
    assert codex_data["mcp_servers"]["otra"]["command"] == "otra-mcp"
    assert codex_data["mcp_servers"]["zonaprop"] == {
        "command": mcp_str, "args": [], "enabled": True, "env": {"ZP_MIN_DELAY": "2", "ZP_MAX_DELAY": "4"},
    }

    opencode_data = json.loads(opencode_cfg.read_text(encoding="utf-8"))
    assert opencode_data["$schema"] == "https://opencode.ai/config.json"
    assert opencode_data["mcp"]["context7"]["command"] == ["ctx7"]
    assert opencode_data["mcp"]["zonaprop"] == {
        "type": "local", "command": [mcp_str], "enabled": True, "environment": installer.DEFAULT_ENV,
    }

    copilot_data = json.loads(copilot_cfg.read_text(encoding="utf-8"))
    assert copilot_data["mcpServers"]["playwright"]["command"] == "pw"
    assert copilot_data["mcpServers"]["zonaprop"] == {
        "type": "local", "command": mcp_str, "args": [], "tools": ["*"], "env": installer.DEFAULT_ENV,
    }

    cursor_data = json.loads(cursor_cfg.read_text(encoding="utf-8"))
    assert cursor_data["mcpServers"]["sentry"]["command"] == "sentry-mcp"
    assert cursor_data["mcpServers"]["zonaprop"] == {"command": mcp_str, "args": [], "env": installer.DEFAULT_ENV}

    # Symlinks en ~/.local/bin y SKILL.md en ~/.agents y ~/.claude
    assert (home / ".local" / "bin" / "zonaprop").resolve() == cli.resolve()
    assert (home / ".local" / "bin" / "zonaprop-mcp").resolve() == mcp.resolve()
    skill_agents = home / ".agents" / "skills" / "zonaprop-asesor" / "SKILL.md"
    skill_claude = home / ".claude" / "skills" / "zonaprop-asesor" / "SKILL.md"
    assert skill_agents.is_file() and skill_claude.is_file()
    skill_txt = skill_agents.read_text(encoding="utf-8")
    assert "search_listings" in skill_txt and "open_files=True" in skill_txt and "mascotas" in skill_txt
    assert "HTTP remoto" in installer.format_summary(res)

    # 2) Idempotencia en la segunda corrida
    res2 = installer.install_all(home=home, targets=["all"], mcp_bin=mcp_str, cli_bin=cli_str)
    assert all(info["status"] == "unchanged" for info in res2["targets"].values())
    assert all(info["status"] == "unchanged" for info in res2["cli_links"].values())
    assert all(info["status"] == "unchanged" for info in res2["skills"])
    assert codex_cfg.read_text(encoding="utf-8") == codex_raw

    # 3) Uninstall conserva el resto intacto
    res_un = installer.install_all(home=home, targets=["all"], mcp_bin=mcp_str, cli_bin=cli_str, uninstall=True)
    assert all(info["status"] == "removed" for info in res_un["targets"].values())
    assert "zonaprop" not in json.loads((home / ".claude.json").read_text(encoding="utf-8"))["mcpServers"]
    assert json.loads((home / ".claude.json").read_text(encoding="utf-8"))["mcpServers"]["github"]["command"] == "gh-mcp"
    assert "zonaprop" not in json.loads(opencode_cfg.read_text(encoding="utf-8"))["mcp"]
    assert json.loads(opencode_cfg.read_text(encoding="utf-8"))["$schema"] == "https://opencode.ai/config.json"
    codex_after = tomllib.loads(codex_cfg.read_text(encoding="utf-8"))
    assert "zonaprop" not in codex_after.get("mcp_servers", {})
    assert codex_after["mcp_servers"]["otra"]["command"] == "otra-mcp"
    assert "# Comentario de otra tool" in codex_cfg.read_text(encoding="utf-8")
    assert not (home / ".local" / "bin" / "zonaprop").exists()
    assert not skill_agents.exists() and not skill_claude.exists()

    # 4) Segundo uninstall es no-op limpio
    res_un2 = installer.install_all(home=home, targets=["all"], mcp_bin=mcp_str, cli_bin=cli_str, uninstall=True)
    assert all(info["status"] == "unchanged" for info in res_un2["targets"].values())


def test_platform_paths_antigravity_creation_windows_toml_escape_and_dry_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, cli = _make_fake_venv_bins(tmp_path)

    # macOS Claude Desktop + creación global de Antigravity cuando no existe ninguno
    mac_home = tmp_path / "mac"
    mac_home.mkdir()
    monkeypatch.setattr(sys, "platform", "darwin")
    dry = installer.install_all(
        home=mac_home, targets=["claude-desktop", "antigravity"], mcp_bin=str(mcp), cli_bin=str(cli), dry_run=True
    )
    assert dry["dry_run"] is True
    mac_desktop = mac_home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    ag_config = mac_home / ".gemini" / "config" / "mcp_config.json"
    assert not mac_desktop.exists() and not ag_config.exists()

    installer.install_all(home=mac_home, targets=["claude-desktop", "antigravity"], mcp_bin=str(mcp), cli_bin=str(cli))
    assert mac_desktop.is_file()
    assert ag_config.is_file()
    assert not (mac_home / ".gemini" / "antigravity").exists()  # el legado no se crea
    assert not (mac_home / ".claude" / "skills" / "zonaprop-asesor" / "SKILL.md").exists()

    # Windows Claude Desktop + escapado de barras invertidas en TOML de Codex
    win_home = tmp_path / "win"
    win_appdata = tmp_path / "appdata"
    win_home.mkdir()
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(win_appdata))
    win_mcp = r"C:\Users\max\.venv\Scripts\zonaprop-mcp.exe"
    res_win = installer.install_all(home=win_home, targets=["claude-desktop", "codex"], mcp_bin=win_mcp, cli_bin="zonaprop")
    assert res_win["cli_links"] == {}
    # Con home explícito se ignora APPDATA: un test (o un --home) nunca escribe en la config real del usuario.
    assert (win_home / "AppData" / "Roaming" / "Claude" / "claude_desktop_config.json").is_file()
    assert not (win_appdata / "Claude").exists()
    parsed = tomllib.loads((win_home / ".codex" / "config.toml").read_text(encoding="utf-8"))
    assert parsed["mcp_servers"]["zonaprop"]["command"] == win_mcp


def test_cli_links_respect_real_binaries_and_update_old_symlinks(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    mcp, cli = _make_fake_venv_bins(tmp_path)
    old_mcp = tmp_path / "old-zonaprop-mcp"
    old_mcp.write_text("#!/bin/sh\n", encoding="utf-8")

    # Binario real en zonaprop (no symlink) + symlink viejo en zonaprop-mcp
    real_cli = home / ".local" / "bin" / "zonaprop"
    real_cli.write_text("REAL_BINARY", encoding="utf-8")
    (home / ".local" / "bin" / "zonaprop-mcp").symlink_to(old_mcp)

    res = installer.install_all(home=home, targets=[], mcp_bin=str(mcp), cli_bin=str(cli), install_skill=False)
    assert res["cli_links"]["zonaprop"]["status"] == "skipped_real_file"
    assert real_cli.read_text(encoding="utf-8") == "REAL_BINARY" and not real_cli.is_symlink()
    assert res["cli_links"]["zonaprop-mcp"]["status"] == "updated"
    assert (home / ".local" / "bin" / "zonaprop-mcp").resolve() == mcp.resolve()


def test_installer_rejects_symlinks_unknown_targets_and_corrupt_configs(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    victim = tmp_path / "victim.txt"
    victim.write_text("INTACTO", encoding="utf-8")

    # Archivo destino es symlink
    (home / ".claude.json").symlink_to(victim)
    with pytest.raises(ValueError, match="symlink"):
        installer.install_all(home=home, targets=["claude-code"], link_cli=False, install_skill=False)
    assert victim.read_text(encoding="utf-8") == "INTACTO"
    (home / ".claude.json").unlink()

    # Carpeta padre es symlink
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    (home / ".codex").symlink_to(outside_dir)
    with pytest.raises(ValueError, match="symlink"):
        installer.install_all(home=home, targets=["codex"], link_cli=False, install_skill=False)
    assert list(outside_dir.iterdir()) == []
    (home / ".codex").unlink()

    # Target inválido
    with pytest.raises(ValueError, match="target inválido"):
        installer.install_all(home=home, targets=["inexistente"])

    # JSON corrupto previo no se pisa
    (home / ".claude.json").write_text("{roto", encoding="utf-8")
    with pytest.raises(ValueError, match="JSON inválido"):
        installer.install_all(home=home, targets=["claude-code"], link_cli=False, install_skill=False)
    assert (home / ".claude.json").read_text(encoding="utf-8") == "{roto"


def test_open_file_and_save_outputs_auto_open(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    class DummyProc:
        def __init__(self, cmd: list[str], **kwargs: object) -> None:
            calls.append(cmd)
            assert kwargs.get("stdout") is subprocess.DEVNULL
            assert kwargs.get("stderr") is subprocess.DEVNULL
            assert kwargs.get("start_new_session") is True

    xlsx = tmp_path / "seg.xlsx"
    html = tmp_path / "mapa.html"
    txt = tmp_path / "malo.sh"
    xlsx.write_bytes(b"PK")
    html.write_text("<html></html>", encoding="utf-8")
    txt.write_text("echo pwn", encoding="utf-8")
    symlink_html = tmp_path / "link.html"
    symlink_html.symlink_to(html)

    monkeypatch.setattr(subprocess, "Popen", DummyProc)

    # Rechaza symlinks, inexistentes y extensiones ajenas
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr("zonaprop.outputs.shutil.which", lambda name: f"/usr/bin/{name}")
    assert outputs.open_file(symlink_html) is False
    assert outputs.open_file(txt) is False
    assert outputs.open_file(tmp_path / "no_existe.xlsx") is False
    assert calls == []

    # Linux sin DISPLAY ni WAYLAND_DISPLAY -> False sin lanzar Popen
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    assert outputs.open_file(html) is False
    assert calls == []

    # Linux con WAYLAND_DISPLAY -> xdg-open
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    assert outputs.open_file(html) is True
    assert calls[-1] == ["/usr/bin/xdg-open", str(html.resolve())]

    # macOS -> open
    monkeypatch.setattr(sys, "platform", "darwin")
    assert outputs.open_file(xlsx) is True
    assert calls[-1] == ["/usr/bin/open", str(xlsx.resolve())]

    # Windows -> os.startfile + captura de OSError
    started: list[str] = []
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(os, "startfile", started.append, raising=False)
    assert outputs.open_file(xlsx) is True and started == [str(xlsx)]

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(OSError("boom")))
    assert outputs.open_file(html) is False

    # save_outputs: open_files=False mantiene claves originales; open_files=True agrega "opened"
    monkeypatch.setattr(subprocess, "Popen", DummyProc)
    items = corpus_items()[:2]
    out_closed = outputs.save_outputs(items, title="t", tracker=tmp_path / "a.xlsx", dashboard=tmp_path / "a.html")
    assert "opened" not in out_closed["tracker"] and "opened" not in out_closed["dashboard"]

    calls.clear()
    out_opened = outputs.save_outputs(
        items, title="t", tracker=tmp_path / "b.xlsx", dashboard=tmp_path / "b.html", open_files=True
    )
    assert out_opened["tracker"]["opened"] is True and out_opened["dashboard"]["opened"] is True
    assert len(calls) == 2


def test_reinstall_keeps_user_env_foreign_links_and_edited_skill(tmp_path: Path) -> None:
    """Regresión del review: reinstalar/desinstalar no borra credenciales, links ajenos ni skills editadas."""
    home, mcp, cli = tmp_path / "home", tmp_path / "venv" / "bin" / "zonaprop-mcp", tmp_path / "venv" / "bin" / "zonaprop"
    (home / ".codex").mkdir(parents=True)
    (home / ".claude.json").write_text(
        json.dumps({"mcpServers": {"zonaprop": {"command": "viejo", "env": {"ZP_COOKIES": "cf=1"}, "timeout": 9}}}),
        encoding="utf-8")
    (home / ".codex" / "config.toml").write_text(
        '[mcp_servers.zonaprop]\ncommand = "viejo"\nenv = { ZP_PROXY = "http://u:p@h" }\n', encoding="utf-8")
    kw = {"targets": ["claude-code", "codex"], "mcp_bin": str(mcp), "cli_bin": str(cli)}

    installer.install_all(home=home, **kw)
    entry = json.loads((home / ".claude.json").read_text(encoding="utf-8"))["mcpServers"]["zonaprop"]
    assert entry["command"] == str(mcp) and entry["env"]["ZP_COOKIES"] == "cf=1" and entry["timeout"] == 9
    codex = tomllib.loads((home / ".codex" / "config.toml").read_text(encoding="utf-8"))["mcp_servers"]["zonaprop"]
    assert codex["command"] == str(mcp) and codex["env"]["ZP_PROXY"] == "http://u:p@h"

    link = home / ".local" / "bin" / "zonaprop"
    link.unlink()
    link.symlink_to(tmp_path / "pipx" / "zonaprop")  # instalación ajena
    skill = home / ".agents" / "skills" / "zonaprop-asesor" / "SKILL.md"
    skill.write_text("MIS NOTAS", encoding="utf-8")

    res = installer.install_all(home=home, uninstall=True, **kw)
    assert res["cli_links"]["zonaprop"]["status"] == "skipped_foreign" and link.is_symlink()
    assert skill.read_text(encoding="utf-8") == "MIS NOTAS"


def _snapshot(home: Path) -> dict[str, str]:
    """Foto de todo lo que hay bajo `home`: contenido de archivos y destino de symlinks (para probar 'no se tocó nada')."""
    snap: dict[str, str] = {}
    for p in sorted(home.rglob("*")):
        rel = str(p.relative_to(home))
        snap[rel] = f"-> {os.readlink(p)}" if p.is_symlink() else (p.read_text(encoding="utf-8") if p.is_file() else "<dir>")
    return snap


def test_json_blank_config_gets_entry_and_uninstall_leaves_it_untouched(tmp_path: Path) -> None:
    home = tmp_path / "home"
    cfg = home / ".cursor" / "mcp.json"
    cfg.parent.mkdir(parents=True)
    kw = {"home": home, "targets": ["cursor"], "mcp_bin": "/bin/zp-mcp", "link_cli": False, "install_skill": False}

    cfg.write_text("  \n", encoding="utf-8")  # archivo en blanco: se trata como {} y no es un error
    assert installer.install_all(**kw)["targets"]["cursor"]["status"] == "installed"
    assert json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"]["zonaprop"]["command"] == "/bin/zp-mcp"

    cfg.write_text("\n\n", encoding="utf-8")
    assert installer.install_all(**kw, uninstall=True)["targets"]["cursor"]["status"] == "unchanged"
    assert cfg.read_text(encoding="utf-8") == "\n\n"


@pytest.mark.parametrize("raw", ["[]", '"hola"', "42", "null"])
def test_json_config_with_non_object_root_is_rejected_untouched(tmp_path: Path, raw: str) -> None:
    home = tmp_path / "home"
    (home / ".claude.json").parent.mkdir(parents=True)
    (home / ".claude.json").write_text(raw, encoding="utf-8")
    for uninstall in (False, True):
        with pytest.raises(ValueError, match="objeto JSON en la raíz"):
            installer.install_all(home=home, targets=["claude-code"], link_cli=False, install_skill=False, uninstall=uninstall)
        assert (home / ".claude.json").read_text(encoding="utf-8") == raw


def test_json_mcp_section_not_an_object_is_rejected_untouched_and_uninstall_skips_it(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    raw = json.dumps({"numStartups": 3, "mcpServers": ["no", "soy", "objeto"]})
    (home / ".claude.json").write_text(raw, encoding="utf-8")
    kw = {"home": home, "targets": ["claude-code"], "mcp_bin": "/bin/zp-mcp", "link_cli": False, "install_skill": False}

    with pytest.raises(ValueError, match="debe ser un objeto JSON"):
        installer.install_all(**kw)
    assert (home / ".claude.json").read_text(encoding="utf-8") == raw
    assert not (home / ".claude.json.bak").exists()

    assert installer.install_all(**kw, uninstall=True)["targets"]["claude-code"]["status"] == "unchanged"
    assert (home / ".claude.json").read_text(encoding="utf-8") == raw


def test_claude_desktop_on_windows_without_explicit_home_uses_appdata_or_falls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _guard_real_home: Path
) -> None:
    """Sin `home` explícito en Windows manda %APPDATA%; si falta, cae en ~/AppData/Roaming (nunca en otro lado)."""
    monkeypatch.setattr(sys, "platform", "win32")
    kw = {"targets": ["claude-desktop"], "mcp_bin": r"C:\zp\zonaprop-mcp.exe", "cli_bin": "zonaprop", "install_skill": False}

    appdata = tmp_path / "appdata"
    monkeypatch.setenv("APPDATA", str(appdata))
    res = installer.install_all(**kw)
    assert res["targets"]["claude-desktop"]["path"] == str(appdata / "Claude" / "claude_desktop_config.json")
    assert (appdata / "Claude" / "claude_desktop_config.json").is_file()

    monkeypatch.delenv("APPDATA")
    installer.install_all(**kw)
    assert (_guard_real_home / "AppData" / "Roaming" / "Claude" / "claude_desktop_config.json").is_file()


def test_codex_invalid_toml_is_rejected_untouched_even_on_uninstall(tmp_path: Path) -> None:
    home = tmp_path / "home"
    cfg = home / ".codex" / "config.toml"
    cfg.parent.mkdir(parents=True)
    raw = 'model = "gpt-5"\n[mcp_servers.otra\ncommand = "otra-mcp"\n'  # corchete sin cerrar
    cfg.write_text(raw, encoding="utf-8")

    for uninstall in (False, True):
        with pytest.raises(ValueError, match="TOML inválido"):
            installer.install_all(home=home, targets=["codex"], link_cli=False, install_skill=False, uninstall=uninstall)
        assert cfg.read_text(encoding="utf-8") == raw
    assert not cfg.with_name("config.toml.bak").exists()


def test_codex_mcp_servers_that_is_not_a_table_fails_cleanly_and_file_stays_intact(tmp_path: Path) -> None:
    """`mcp_servers = 5` es TOML válido: instalar lo rechaza diciendo qué está mal y desinstalar no tiene nada que sacar."""
    home = tmp_path / "home"
    cfg = home / ".codex" / "config.toml"
    cfg.parent.mkdir(parents=True)
    raw = 'model = "gpt-5"\nmcp_servers = 5\n'
    cfg.write_text(raw, encoding="utf-8")

    with pytest.raises(ValueError, match="mcp_servers debe ser una tabla"):
        installer.install_all(home=home, targets=["codex"], link_cli=False, install_skill=False)
    res = installer.install_all(home=home, targets=["codex"], link_cli=False, install_skill=False, uninstall=True)
    assert res["targets"]["codex"]["status"] == "unchanged"
    assert cfg.read_text(encoding="utf-8") == raw
    assert not cfg.with_name("config.toml.bak").exists()


@pytest.mark.parametrize("uninstall", [False, True], ids=["install", "uninstall"])
@pytest.mark.parametrize(
    "raw",
    [
        '[mcp_servers]\notra = { command = "otra-mcp" }\nzonaprop = { command = "viejo", args = [] }\n',
        '[mcp_servers]\notra = { command = "otra-mcp" }\nzonaprop.command = "viejo"\n',
        'mcp_servers.zonaprop.command = "viejo"\n',
        '[mcp_servers]\nzonaprop.command = "viejo"\n\n[mcp_servers.zonaprop.env]\nFOO = "1"\n',
        '[[mcp_servers.zonaprop]]\ncommand = "viejo"\n',
        '[ mcp_servers . zonaprop ]\ncommand = "viejo"\n',
    ],
    ids=["inline", "dotted-under-table", "dotted-at-root", "dotted-plus-subtable", "array-of-tables", "spaced-header"],
)
def test_codex_zonaprop_declared_without_own_header_is_rejected_with_clear_message(
    tmp_path: Path, raw: str, uninstall: bool
) -> None:
    """Formas válidas en TOML que el instalador no escribe: no las edita, avisa qué hacer y no toca nada."""
    home = tmp_path / "home"
    cfg = home / ".codex" / "config.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_bytes(raw.encode("utf-8"))

    with pytest.raises(ValueError, match="el instalador no edita") as exc:
        installer.install_all(
            home=home, targets=["codex"], mcp_bin="/bin/zp-mcp", link_cli=False, install_skill=False, uninstall=uninstall
        )
    assert str(cfg) in str(exc.value) and "[mcp_servers.zonaprop]" in str(exc.value)
    assert "viejo" not in str(exc.value)
    assert cfg.read_bytes() == raw.encode("utf-8")
    assert not cfg.with_name("config.toml.bak").exists()


def test_codex_zonaprop_header_glued_to_previous_line_gets_a_blank_separator(tmp_path: Path) -> None:
    home = tmp_path / "home"
    cfg = home / ".codex" / "config.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        'model = "gpt-5"\n[mcp_servers.zonaprop]\ncommand = "viejo"\n\n[mcp_servers.otra]\ncommand = "otra-mcp"\n',
        encoding="utf-8",
    )

    installer.install_all(home=home, targets=["codex"], mcp_bin="/bin/zp-mcp", link_cli=False, install_skill=False)
    text = cfg.read_text(encoding="utf-8")
    assert 'model = "gpt-5"\n\n[mcp_servers.zonaprop]\ncommand = "/bin/zp-mcp"' in text
    parsed = tomllib.loads(text)
    assert parsed["model"] == "gpt-5" and parsed["mcp_servers"]["otra"]["command"] == "otra-mcp"


def test_codex_uninstall_without_config_or_with_blank_one_changes_nothing(tmp_path: Path) -> None:
    home = tmp_path / "home"
    cfg = home / ".codex" / "config.toml"
    cfg.parent.mkdir(parents=True)
    kw = {"home": home, "targets": ["codex"], "link_cli": False, "install_skill": False, "uninstall": True}

    assert installer.install_all(**kw)["targets"]["codex"]["status"] == "unchanged"
    assert not cfg.exists()

    cfg.write_text("\n  \n", encoding="utf-8")
    assert installer.install_all(**kw)["targets"]["codex"]["status"] == "unchanged"
    assert cfg.read_text(encoding="utf-8") == "\n  \n"
    assert not cfg.with_name("config.toml.bak").exists()


def test_cli_links_skip_unresolved_binaries_and_create_nothing(tmp_path: Path) -> None:
    """Si no se encontró el binario (sólo el nombre pelado), no se crea un symlink roto a una ruta relativa."""
    home = tmp_path / "home"
    home.mkdir()

    res = installer.install_all(home=home, targets=[], mcp_bin="zonaprop-mcp", cli_bin="zonaprop", install_skill=False)
    assert {k: v["status"] for k, v in res["cli_links"].items()} == {
        "zonaprop": "skipped_unresolved", "zonaprop-mcp": "skipped_unresolved",
    }
    assert not (home / ".local" / "bin" / "zonaprop").is_symlink()
    assert not (home / ".local" / "bin" / "zonaprop-mcp").is_symlink()


def test_dry_run_does_not_repoint_a_stale_link_nor_remove_anything_on_uninstall(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".codex").mkdir()
    mcp, cli = _make_fake_venv_bins(tmp_path)
    kw = {"home": home, "targets": ["claude-code", "codex"], "mcp_bin": str(mcp), "cli_bin": str(cli)}

    installer.install_all(**kw)
    # Un link que apunta a otro lado: en dry-run se informa 'updated' pero no se reapunta.
    stale = home / ".local" / "bin" / "zonaprop"
    other = tmp_path / "otro-zonaprop"
    other.write_text("#!/bin/sh\n", encoding="utf-8")
    stale.unlink()
    stale.symlink_to(other)
    before = _snapshot(home)

    res = installer.install_all(**kw, dry_run=True)
    assert res["cli_links"]["zonaprop"]["status"] == "updated"
    assert _snapshot(home) == before and os.readlink(stale) == str(other)

    # Desinstalación en dry-run: todo se reporta como 'removed' pero queda en su lugar.
    stale.unlink()
    stale.symlink_to(cli)
    before = _snapshot(home)
    res = installer.install_all(**kw, uninstall=True, dry_run=True)
    assert res["dry_run"] is True and all(i["status"] == "removed" for i in res["targets"].values())
    assert res["cli_links"]["zonaprop"]["status"] == "removed" and all(s["status"] == "removed" for s in res["skills"])
    assert _snapshot(home) == before
    assert "HTTP remoto" not in installer.format_summary(res)


def test_symlinked_home_is_rejected_and_nothing_is_written_through_it(tmp_path: Path) -> None:
    real = tmp_path / "real_home"
    real.mkdir()
    link = tmp_path / "home_link"
    link.symlink_to(real)

    with pytest.raises(ValueError, match="symlink"):
        installer.install_all(home=link, targets=["cursor"], mcp_bin="/bin/zp-mcp")
    assert list(real.iterdir()) == []
    # Defensa en profundidad: también la rechaza el chequeo de directorios, aunque install_all ya lo frene antes.
    with pytest.raises(ValueError, match="symlink"):
        installer._reject_dir_symlinks(link / ".cursor", link)


def test_codex_keeps_user_comments_after_the_zonaprop_block(tmp_path: Path) -> None:
    """Lo que el usuario dejó comentado al final del archivo no se pierde al instalar, reinstalar ni desinstalar."""
    home = tmp_path / "home"
    cfg = home / ".codex" / "config.toml"
    cfg.parent.mkdir(parents=True)
    notes = '# --- servidor apagado por ahora, NO borrar ---\n# [mcp_servers.github]\n# command = "gh-mcp"\n'
    cfg.write_text(f'[model]\nname = "x"\n\n[mcp_servers.zonaprop]\ncommand = "/old/bin"\n\n{notes}', encoding="utf-8")
    kw = {"home": home, "targets": ["codex"], "mcp_bin": "/bin/zp-mcp", "link_cli": False, "install_skill": False}

    assert installer.install_all(**kw)["targets"]["codex"]["status"] == "installed"
    assert cfg.read_text(encoding="utf-8").endswith(notes) and '"/bin/zp-mcp"' in cfg.read_text(encoding="utf-8")
    assert installer.install_all(**kw)["targets"]["codex"]["status"] == "unchanged"
    assert installer.install_all(**kw, uninstall=True)["targets"]["codex"]["status"] == "removed"
    assert cfg.read_text(encoding="utf-8") == f'[model]\nname = "x"\n\n{notes}'


def test_uninstall_finishes_the_other_harnesses_when_codex_cannot_be_edited(tmp_path: Path) -> None:
    """Un target que falla se informa, pero no deja zonaprop registrado en los que vienen después."""
    home = tmp_path / "home"
    mcp, cli = _make_fake_venv_bins(tmp_path)
    kw = {"home": home, "targets": ["claude-code", "codex", "cursor"], "mcp_bin": str(mcp), "cli_bin": str(cli)}
    installer.install_all(**kw)
    codex = home / ".codex" / "config.toml"
    inline = 'mcp_servers = { zonaprop = { command = "/opt/zp/bin/zonaprop-mcp" } }\n'
    codex.write_text(inline, encoding="utf-8")

    with pytest.raises(ValueError, match="el instalador no edita"):
        installer.install_all(**kw, uninstall=True)
    assert codex.read_text(encoding="utf-8") == inline
    assert "zonaprop" not in (home / ".cursor" / "mcp.json").read_text(encoding="utf-8")
    assert "zonaprop" not in (home / ".claude.json").read_text(encoding="utf-8")
    assert not (home / ".local" / "bin" / "zonaprop-mcp").is_symlink()


def test_codex_header_regex_stays_linear_on_a_hostile_line() -> None:
    """Una línea de 128.000 espacios tras `[mcp_servers.zonaprop.` tardaba 6 s (regex cuadrático)."""
    line = "[mcp_servers.zonaprop." + " " * 128_000
    started = time.perf_counter()
    assert installer._ZP_HEADER_RE.match(line) is None
    assert time.perf_counter() - started < 1
