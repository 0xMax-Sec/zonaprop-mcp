"""Contrato del instalador por harness: rutas, formas, variables de entorno que mueven la config y un servidor real.

Nunca tocan el home real: `_guard_real_home` redirige `Path.home()` y limpia las variables de entorno que mueven configs."""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from zonaprop import installer

MCP = "/opt/zp/bin/zonaprop-mcp"
ENV = {"ZP_MIN_DELAY": "2", "ZP_MAX_DELAY": "4"}
PLAIN = {"command": MCP, "args": [], "env": ENV}
OPENCODE_V1 = {"type": "local", "command": [MCP], "enabled": True, "environment": ENV}
OPENCODE_V2 = {"type": "local", "command": [MCP], "disabled": False, "environment": ENV}

# target -> (ruta relativa al home en Linux, clave de sección, entrada literal, carpeta que delata el harness)
CONTRACT: dict[str, tuple[str, str, dict[str, Any], str]] = {
    "claude-code": (".claude.json", "mcpServers", {"type": "stdio", **PLAIN}, ".claude"),
    "claude-desktop": (".config/Claude/claude_desktop_config.json", "mcpServers", PLAIN, ".config/Claude"),
    "antigravity": (".gemini/config/mcp_config.json", "mcpServers", PLAIN, ".gemini"),
    "gemini": (".gemini/settings.json", "mcpServers", PLAIN, ".gemini"),
    "codex": (".codex/config.toml", "mcp_servers", {"command": MCP, "args": [], "enabled": True, "env": ENV}, ".codex"),
    "opencode": (".config/opencode/opencode.json", "mcp", OPENCODE_V1, ".config/opencode"),
    "copilot": (".copilot/mcp-config.json", "mcpServers", {"type": "local", **PLAIN, "tools": ["*"]}, ".copilot"),
    "cursor": (".cursor/mcp.json", "mcpServers", PLAIN, ".cursor"),
    "kiro": (".kiro/settings/mcp.json", "mcpServers", PLAIN, ".kiro"),
    "windsurf": (".config/devin/mcp_config.json", "mcpServers", PLAIN, ".config/devin"),
    "qwen": (".qwen/settings.json", "mcpServers", PLAIN, ".qwen"),
    "droid": (".factory/mcp.json", "mcpServers", PLAIN, ".factory"),
    "junie": (".junie/mcp/mcp.json", "mcpServers", PLAIN, ".junie"),
    "warp": (".warp/.mcp.json", "mcpServers", PLAIN, ".warp"),
    "cline": (".cline/data/settings/cline_mcp_settings.json", "mcpServers", PLAIN, ".cline"),
}
TARGET_IDS = list(CONTRACT)
OVERRIDE_VARS = (
    "CLAUDE_CONFIG_DIR", "CODEX_HOME", "COPILOT_HOME", "GEMINI_CLI_HOME", "XDG_CONFIG_HOME", "CLINE_MCP_SETTINGS_PATH",
)


@pytest.fixture(autouse=True)
def _guard_real_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    fake_default_home = tmp_path / "_guarded_default_home"
    fake_default_home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_default_home))
    monkeypatch.delenv("APPDATA", raising=False)
    for var in OVERRIDE_VARS:
        monkeypatch.delenv(var, raising=False)
    return fake_default_home


def _home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    return home


def _run(home: Path | None, target: str, **kw: Any) -> dict[str, Any]:
    kw.setdefault("mcp_bin", MCP)
    return installer.install_all(home=home, targets=[target], link_cli=False, install_skill=False, **kw)


def _load(path: Path, target: str) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    return tomllib.loads(text) if target == "codex" else json.loads(text)


def _bak(path: Path) -> Path:
    return path.with_name(path.name + ".bak")


def _files(home: Path) -> set[str]:
    return {str(p.relative_to(home)) for p in home.rglob("*") if p.is_file()}


def _seed(target: str, path: Path) -> str:
    """Config previa del usuario: otro servidor MCP y claves ajenas."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if target == "codex":
        text = 'theme = "dark"\n\n[mcp_servers.otro]\ncommand = "otro-mcp"\nargs = []\n'
    else:
        doc = {"userKey": {"a": [1, 2]}, "theme": "Default", CONTRACT[target][1]: {"otro": {"command": "otro-mcp"}}}
        text = json.dumps(doc, indent=2) + "\n"
    path.write_text(text, encoding="utf-8")
    return text


def _seed_with_user_env(target: str, path: Path) -> None:
    """Instalación anterior de zonaprop con otro binario y una variable que agregó el usuario."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if target == "codex":
        path.write_text('[mcp_servers.zonaprop]\ncommand = "/old/zp"\nargs = []\nenabled = true\n\n'
                        '[mcp_servers.zonaprop.env]\nZP_COOKIES = "cf=1"\n', encoding="utf-8")
        return
    _, key, entry, _ = CONTRACT[target]
    env_key = "environment" if target == "opencode" else "env"
    old = {**entry, "command": ["/old/zp"] if target == "opencode" else "/old/zp", env_key: {"ZP_COOKIES": "cf=1"}}
    path.write_text(json.dumps({key: {"zonaprop": old}}), encoding="utf-8")


# ---------------------------------------------------------------------------------------- contrato por harness

def test_there_are_fifteen_targets_and_all_installs_each_of_them(tmp_path: Path) -> None:
    assert len(installer.TARGETS) == 15
    assert list(installer.TARGETS)[:8] == [
        "claude-code", "claude-desktop", "antigravity", "gemini", "codex", "opencode", "copilot", "cursor",
    ]
    assert list(installer.TARGETS) == TARGET_IDS
    res = installer.install_all(home=_home(tmp_path), targets=["all"], mcp_bin=MCP)
    assert set(res["targets"]) == set(installer.TARGETS)


@pytest.mark.parametrize("target", TARGET_IDS)
def test_install_creates_exactly_one_config_with_the_literal_entry(tmp_path: Path, target: str) -> None:
    home = _home(tmp_path)
    rel, key, entry, _ = CONTRACT[target]

    res = _run(home, target)

    assert res["targets"][target]["status"] == "installed"
    assert res["targets"][target]["path"] == str(home / rel)
    assert _files(home) == {rel}
    assert _load(home / rel, target) == {key: {"zonaprop": entry}}


@pytest.mark.parametrize("target", TARGET_IDS)
def test_install_keeps_other_servers_and_foreign_keys_and_leaves_a_backup(tmp_path: Path, target: str) -> None:
    home = _home(tmp_path)
    rel, key, entry, _ = CONTRACT[target]
    before = _seed(target, home / rel)

    _run(home, target)

    doc = _load(home / rel, target)
    assert doc[key].pop("zonaprop") == entry
    assert doc == tomllib.loads(before) if target == "codex" else doc == json.loads(before)
    assert _bak(home / rel).read_text(encoding="utf-8") == before


@pytest.mark.parametrize("target", TARGET_IDS)
def test_second_install_is_unchanged_byte_for_byte_without_a_new_backup(tmp_path: Path, target: str) -> None:
    home = _home(tmp_path)
    rel = CONTRACT[target][0]
    before = _seed(target, home / rel)
    _run(home, target)
    after_first = (home / rel).read_bytes()

    res = _run(home, target)

    assert res["targets"][target]["status"] == "unchanged"
    assert (home / rel).read_bytes() == after_first
    assert _bak(home / rel).read_text(encoding="utf-8") == before


@pytest.mark.parametrize("target", TARGET_IDS)
def test_reinstall_keeps_a_user_env_var_and_updates_the_command(tmp_path: Path, target: str) -> None:
    home = _home(tmp_path)
    rel, key, entry, _ = CONTRACT[target]
    _seed_with_user_env(target, home / rel)

    _run(home, target)

    env_key = "environment" if target == "opencode" else "env"
    assert _load(home / rel, target)[key]["zonaprop"] == {**entry, env_key: {**ENV, "ZP_COOKIES": "cf=1"}}


@pytest.mark.parametrize("target", TARGET_IDS)
def test_uninstall_removes_only_zonaprop_and_creates_nothing_on_an_empty_home(tmp_path: Path, target: str) -> None:
    home = _home(tmp_path)
    rel = CONTRACT[target][0]
    assert _run(home, target, uninstall=True)["targets"][target]["status"] == "unchanged"
    assert list(home.rglob("*")) == []

    before = _seed(target, home / rel)
    _run(home, target)
    assert _run(home, target, uninstall=True)["targets"][target]["status"] == "removed"
    expected = tomllib.loads(before) if target == "codex" else json.loads(before)
    assert _load(home / rel, target) == expected


@pytest.mark.parametrize("target", TARGET_IDS)
def test_dry_run_writes_nothing_and_reports_installed(tmp_path: Path, target: str) -> None:
    home = _home(tmp_path)

    res = _run(home, target, dry_run=True)

    assert res["targets"][target]["status"] == "installed"
    assert list(home.rglob("*")) == []


@pytest.mark.parametrize("target", TARGET_IDS)
def test_a_symlinked_config_is_rejected_and_its_destination_stays_intact(tmp_path: Path, target: str) -> None:
    home = _home(tmp_path)
    victim = tmp_path / "victim.txt"
    victim.write_text("INTACTO", encoding="utf-8")
    cfg = home / CONTRACT[target][0]
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.symlink_to(victim)

    with pytest.raises(ValueError, match="symlink"):
        _run(home, target)
    assert victim.read_text(encoding="utf-8") == "INTACTO"


@pytest.mark.parametrize(("target", "marker"), [(t, row[3]) for t, row in CONTRACT.items()], ids=TARGET_IDS)
def test_detect_finds_a_harness_by_its_own_folder_alone(tmp_path: Path, target: str, marker: str) -> None:
    home = _home(tmp_path)
    assert installer.detect_targets(home) == []

    (home / marker).mkdir(parents=True)

    assert target in installer.detect_targets(home)


def test_windsurf_is_also_detected_by_its_legacy_folder(tmp_path: Path) -> None:
    home = _home(tmp_path)
    (home / ".codeium" / "windsurf").mkdir(parents=True)
    assert installer.detect_targets(home) == ["windsurf"]


def test_unknown_target_and_filesystem_root_are_handled_by_the_path_helpers() -> None:
    with pytest.raises(ValueError, match="target desconocido"):
        installer._target_paths("nope", Path("/x"))
    installer._reject_dir_symlinks(Path("/"), Path("/"))  # sin nada que subir: no falla ni da vueltas


# ------------------------------------------------------------------------------------------------ plataformas

@pytest.mark.parametrize(
    ("platform", "target", "rel"),
    [
        ("darwin", "claude-desktop", "Library/Application Support/Claude/claude_desktop_config.json"),
        ("win32", "claude-desktop", "AppData/Roaming/Claude/claude_desktop_config.json"),
        ("linux", "claude-desktop", ".config/Claude/claude_desktop_config.json"),
        ("darwin", "windsurf", ".config/devin/mcp_config.json"),
        ("win32", "windsurf", "AppData/Roaming/devin/mcp_config.json"),
        ("linux", "windsurf", ".config/devin/mcp_config.json"),
    ],
)
def test_platform_paths_with_an_explicit_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str, target: str, rel: str
) -> None:
    home = _home(tmp_path)
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))  # con home explícito no cuenta

    res = _run(home, target, dry_run=True)

    assert res["targets"][target]["path"] == str(home / rel)


def test_windsurf_on_windows_without_explicit_home_uses_appdata_or_falls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _guard_real_home: Path
) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    assert _run(None, "windsurf")["targets"]["windsurf"]["path"] == str(tmp_path / "appdata" / "devin" / "mcp_config.json")
    assert (tmp_path / "appdata" / "devin" / "mcp_config.json").is_file()

    monkeypatch.delenv("APPDATA")
    res = _run(None, "windsurf")
    assert res["targets"]["windsurf"]["path"] == str(_guard_real_home / "AppData" / "Roaming" / "devin" / "mcp_config.json")


# ------------------------------------------------------------------------------- variables de entorno de config

# target, variable, valor relativo a tmp_path, ruta esperada relativa a tmp_path
OVERRIDES = [
    ("claude-code", "CLAUDE_CONFIG_DIR", "cfg", "cfg/.claude.json"),
    ("codex", "CODEX_HOME", "cx", "cx/config.toml"),
    ("copilot", "COPILOT_HOME", "cp", "cp/mcp-config.json"),
    ("gemini", "GEMINI_CLI_HOME", "gm", "gm/.gemini/settings.json"),
    ("opencode", "XDG_CONFIG_HOME", "xdg", "xdg/opencode/opencode.json"),
    ("claude-desktop", "XDG_CONFIG_HOME", "xdg", "xdg/Claude/claude_desktop_config.json"),
    ("windsurf", "XDG_CONFIG_HOME", "xdg", "xdg/devin/mcp_config.json"),
    ("cline", "CLINE_MCP_SETTINGS_PATH", "cl/settings.json", "cl/settings.json"),
]
OVERRIDE_IDS = [f"{t}-{v}" for t, v, _, _ in OVERRIDES]


@pytest.mark.parametrize(("target", "var", "value", "expected"), OVERRIDES, ids=OVERRIDE_IDS)
def test_env_var_moves_the_config_when_home_is_not_explicit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _guard_real_home: Path, target: str, var: str, value: str, expected: str
) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv(var, str(tmp_path / value))

    res = _run(None, target)

    assert res["targets"][target]["path"] == str(tmp_path / expected)
    assert _load(tmp_path / expected, target)[CONTRACT[target][1]]["zonaprop"] == CONTRACT[target][2]
    assert not (_guard_real_home / CONTRACT[target][0]).exists()


@pytest.mark.parametrize(("target", "var", "value", "expected"), OVERRIDES, ids=OVERRIDE_IDS)
def test_env_var_is_ignored_with_an_explicit_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str, var: str, value: str, expected: str
) -> None:
    home = _home(tmp_path)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv(var, str(tmp_path / value))

    res = _run(home, target)

    assert res["targets"][target]["path"] == str(home / CONTRACT[target][0])
    assert not (tmp_path / expected).exists()


@pytest.mark.parametrize("bad", ["", "relative/dir"], ids=["empty", "relative"])
@pytest.mark.parametrize(("target", "var", "value", "expected"), OVERRIDES, ids=OVERRIDE_IDS)
def test_env_var_that_is_empty_or_relative_is_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _guard_real_home: Path, target: str, var: str, value: str,
    expected: str, bad: str,
) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv(var, bad)

    res = _run(None, target)

    assert res["targets"][target]["path"] == str(_guard_real_home / CONTRACT[target][0])


def test_detect_targets_follows_the_env_vars_only_without_an_explicit_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "cx").mkdir()
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "cx"))

    assert installer.detect_targets() == ["codex"]
    assert installer.detect_targets(_home(tmp_path)) == []


def test_claude_skill_follows_claude_config_dir_but_not_with_an_explicit_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _guard_real_home: Path
) -> None:
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))

    installer.install_all(targets=[], mcp_bin=MCP, link_cli=False)
    assert (cfg / "skills" / "zonaprop-asesor" / "SKILL.md").is_file()
    assert not (_guard_real_home / ".claude").exists()

    home = _home(tmp_path)
    (home / ".claude").mkdir()
    (cfg / "skills" / "zonaprop-asesor" / "SKILL.md").unlink()
    installer.install_all(home=home, targets=[], mcp_bin=MCP, link_cli=False)
    assert (home / ".claude" / "skills" / "zonaprop-asesor" / "SKILL.md").is_file()
    assert not (cfg / "skills" / "zonaprop-asesor" / "SKILL.md").exists()


def test_symlink_check_stops_at_the_override_directory_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un ancestro que es symlink (en macOS /tmp y /var lo son) es legítimo; el directorio propio del override, no."""
    real = tmp_path / "real"
    (real / "cx").mkdir(parents=True)
    (tmp_path / "via_link").symlink_to(real)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "via_link" / "cx"))
    assert _run(None, "codex")["targets"]["codex"]["status"] == "installed"
    assert (real / "cx" / "config.toml").is_file()


def test_symlinked_override_directory_or_file_or_skills_folder_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    victim = tmp_path / "victim.txt"
    victim.write_text("INTACTO", encoding="utf-8")

    (tmp_path / "linkdir").symlink_to(outside)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "linkdir"))
    with pytest.raises(ValueError, match="symlink"):
        _run(None, "codex")
    assert list(outside.iterdir()) == []

    (tmp_path / "cx2").mkdir()
    (tmp_path / "cx2" / "config.toml").symlink_to(victim)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "cx2"))
    with pytest.raises(ValueError, match="symlink"):
        _run(None, "codex")
    assert victim.read_text(encoding="utf-8") == "INTACTO"

    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / "skills").symlink_to(outside)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    with pytest.raises(ValueError, match="symlink"):
        installer.install_all(targets=[], mcp_bin=MCP, link_cli=False)
    assert list(outside.iterdir()) == []


# ------------------------------------------------------------------------------------------------- Antigravity

def test_antigravity_uses_the_documented_config_and_never_creates_the_legacy_one(tmp_path: Path) -> None:
    home = _home(tmp_path)
    (home / ".gemini" / "antigravity").mkdir(parents=True)  # la carpeta de datos de la app no cuenta como config

    res = _run(home, "antigravity")

    config = home / ".gemini" / "config" / "mcp_config.json"
    assert res["targets"]["antigravity"]["paths"] == [str(config)]
    assert config.is_file() and not (home / ".gemini" / "antigravity" / "mcp_config.json").exists()


def test_antigravity_also_updates_and_cleans_the_legacy_file_when_it_exists(tmp_path: Path) -> None:
    home = _home(tmp_path)
    config = home / ".gemini" / "config" / "mcp_config.json"
    legacy = home / ".gemini" / "antigravity" / "mcp_config.json"
    _seed("antigravity", legacy)

    res = _run(home, "antigravity")
    assert res["targets"]["antigravity"]["path"] == str(config)
    assert res["targets"]["antigravity"]["paths"] == [str(config), str(legacy)]
    assert json.loads(config.read_text(encoding="utf-8"))["mcpServers"]["zonaprop"] == PLAIN
    assert json.loads(legacy.read_text(encoding="utf-8"))["mcpServers"]["zonaprop"] == PLAIN
    assert json.loads(legacy.read_text(encoding="utf-8"))["mcpServers"]["otro"] == {"command": "otro-mcp"}

    res = _run(home, "antigravity", uninstall=True)
    assert res["targets"]["antigravity"]["statuses"] == {str(config): "removed", str(legacy): "removed"}
    assert "zonaprop" not in json.loads(legacy.read_text(encoding="utf-8"))["mcpServers"]
    assert "zonaprop" not in json.loads(config.read_text(encoding="utf-8"))["mcpServers"]


def test_windsurf_also_updates_the_legacy_file_only_when_it_already_exists(tmp_path: Path) -> None:
    home = _home(tmp_path)
    main = home / ".config" / "devin" / "mcp_config.json"
    legacy = home / ".codeium" / "windsurf" / "mcp_config.json"
    (legacy.parent).mkdir(parents=True)

    _run(home, "windsurf")
    assert main.is_file() and not legacy.exists()

    legacy.write_text(json.dumps({"mcpServers": {"otro": {"command": "otro-mcp"}}}), encoding="utf-8")
    res = _run(home, "windsurf")
    assert res["targets"]["windsurf"]["paths"] == [str(main), str(legacy)]
    assert json.loads(legacy.read_text(encoding="utf-8"))["mcpServers"] == {"otro": {"command": "otro-mcp"}, "zonaprop": PLAIN}

    _run(home, "windsurf", uninstall=True)
    assert json.loads(legacy.read_text(encoding="utf-8"))["mcpServers"] == {"otro": {"command": "otro-mcp"}}
    assert json.loads(main.read_text(encoding="utf-8"))["mcpServers"] == {}


# ---------------------------------------------------------------------------------------------------- OpenCode

def _opencode_dir(tmp_path: Path) -> tuple[Path, Path]:
    home = _home(tmp_path)
    folder = home / ".config" / "opencode"
    folder.mkdir(parents=True)
    return home, folder


def test_opencode_v1_file_gets_the_v1_shape(tmp_path: Path) -> None:
    home, folder = _opencode_dir(tmp_path)
    (folder / "opencode.json").write_text(json.dumps({"mcp": {"ctx": {"type": "local", "command": ["c"]}}}), encoding="utf-8")

    _run(home, "opencode")

    assert json.loads((folder / "opencode.json").read_text(encoding="utf-8")) == {
        "mcp": {"ctx": {"type": "local", "command": ["c"]}, "zonaprop": OPENCODE_V1}
    }


def test_opencode_v2_file_gets_the_entry_under_servers_with_disabled_false(tmp_path: Path) -> None:
    home, folder = _opencode_dir(tmp_path)
    cfg = folder / "opencode.json"
    cfg.write_text(json.dumps({"theme": "x", "mcp": {"servers": {"ctx": {"type": "local", "command": ["c"]}}}}), encoding="utf-8")

    assert _run(home, "opencode")["targets"]["opencode"]["status"] == "installed"
    assert json.loads(cfg.read_text(encoding="utf-8")) == {
        "theme": "x", "mcp": {"servers": {"ctx": {"type": "local", "command": ["c"]}, "zonaprop": OPENCODE_V2}}
    }
    before = cfg.read_bytes()
    assert _run(home, "opencode")["targets"]["opencode"]["status"] == "unchanged"
    assert cfg.read_bytes() == before


def test_opencode_v2_migrates_an_old_top_level_entry_and_keeps_the_users_env(tmp_path: Path) -> None:
    home, folder = _opencode_dir(tmp_path)
    cfg = folder / "opencode.json"
    old = {"type": "local", "command": ["/old/zp"], "enabled": True, "environment": {"ZP_COOKIES": "cf=1"}}
    cfg.write_text(json.dumps({"mcp": {"servers": {}, "zonaprop": old}}), encoding="utf-8")

    assert _run(home, "opencode")["targets"]["opencode"]["status"] == "installed"

    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert data == {"mcp": {"servers": {"zonaprop": {**OPENCODE_V2, "environment": {**ENV, "ZP_COOKIES": "cf=1"}}}}}


def test_opencode_v2_removes_the_old_entry_even_when_the_new_one_is_already_there(tmp_path: Path) -> None:
    home, folder = _opencode_dir(tmp_path)
    cfg = folder / "opencode.json"
    cfg.write_text(json.dumps({"mcp": {"servers": {"zonaprop": OPENCODE_V2}, "zonaprop": OPENCODE_V1}}), encoding="utf-8")

    assert _run(home, "opencode")["targets"]["opencode"]["status"] == "installed"
    assert json.loads(cfg.read_text(encoding="utf-8")) == {"mcp": {"servers": {"zonaprop": OPENCODE_V2}}}


@pytest.mark.parametrize(
    "user_server",
    [{"type": "remote", "url": "https://x.example/mcp"}, {"command": ["x"]}, {"enabled": False}],
    ids=["only-type", "only-command", "only-enabled"],
)
def test_opencode_server_named_servers_is_the_users_and_not_a_v2_container(tmp_path: Path, user_server: dict[str, Any]) -> None:
    home, folder = _opencode_dir(tmp_path)
    cfg = folder / "opencode.json"
    cfg.write_text(json.dumps({"mcp": {"servers": user_server}}), encoding="utf-8")

    _run(home, "opencode")

    assert json.loads(cfg.read_text(encoding="utf-8")) == {"mcp": {"servers": user_server, "zonaprop": OPENCODE_V1}}


def test_opencode_uninstall_removes_both_forms(tmp_path: Path) -> None:
    home, folder = _opencode_dir(tmp_path)
    cfg = folder / "opencode.json"
    both = {"servers": {"zonaprop": OPENCODE_V2, "ctx": {"command": ["c"]}}, "zonaprop": OPENCODE_V1}
    cfg.write_text(json.dumps({"mcp": both}), encoding="utf-8")
    assert _run(home, "opencode", uninstall=True)["targets"]["opencode"]["status"] == "removed"
    assert json.loads(cfg.read_text(encoding="utf-8")) == {"mcp": {"servers": {"ctx": {"command": ["c"]}}}}

    cfg.write_text(json.dumps({"mcp": {"servers": {"zonaprop": OPENCODE_V2}}}), encoding="utf-8")
    assert _run(home, "opencode", uninstall=True)["targets"]["opencode"]["status"] == "removed"
    assert json.loads(cfg.read_text(encoding="utf-8")) == {"mcp": {"servers": {}}}

    cfg.write_text(json.dumps({"mcp": {"zonaprop": OPENCODE_V1}}), encoding="utf-8")
    assert _run(home, "opencode", uninstall=True)["targets"]["opencode"]["status"] == "removed"
    assert json.loads(cfg.read_text(encoding="utf-8")) == {"mcp": {}}


def test_opencode_edits_a_strict_json_jsonc_in_place_when_there_is_no_json(tmp_path: Path) -> None:
    home, folder = _opencode_dir(tmp_path)
    jsonc = folder / "opencode.jsonc"
    jsonc.write_text(json.dumps({"theme": "x"}), encoding="utf-8")

    res = _run(home, "opencode")

    assert res["targets"]["opencode"]["path"] == str(jsonc)
    assert json.loads(jsonc.read_text(encoding="utf-8")) == {"theme": "x", "mcp": {"zonaprop": OPENCODE_V1}}
    assert not (folder / "opencode.json").exists()


def test_opencode_prefers_the_json_over_the_jsonc_when_both_exist(tmp_path: Path) -> None:
    home, folder = _opencode_dir(tmp_path)
    (folder / "opencode.json").write_text("{}", encoding="utf-8")
    (folder / "opencode.jsonc").write_text("// mío\n{}\n", encoding="utf-8")

    res = _run(home, "opencode")

    assert res["targets"]["opencode"]["path"] == str(folder / "opencode.json")
    assert (folder / "opencode.jsonc").read_text(encoding="utf-8") == "// mío\n{}\n"


def test_opencode_jsonc_with_comments_is_left_alone_and_the_json_goes_next_to_it(tmp_path: Path) -> None:
    """OpenCode fusiona los dos archivos: reescribir el .jsonc borraría los comentarios del usuario."""
    home, folder = _opencode_dir(tmp_path)
    jsonc = folder / "opencode.jsonc"
    raw = '{\n  // mi config\n  "theme": "x"\n}\n'
    jsonc.write_text(raw, encoding="utf-8")

    assert _run(home, "opencode", uninstall=True)["targets"]["opencode"]["status"] == "unchanged"
    assert sorted(p.name for p in folder.iterdir()) == ["opencode.jsonc"]

    assert _run(home, "opencode")["targets"]["opencode"]["status"] == "installed"
    assert json.loads((folder / "opencode.json").read_text(encoding="utf-8")) == {"mcp": {"zonaprop": OPENCODE_V1}}
    assert _run(home, "opencode")["targets"]["opencode"]["status"] == "unchanged"
    assert _run(home, "opencode", uninstall=True)["targets"]["opencode"]["status"] == "removed"
    assert jsonc.read_text(encoding="utf-8") == raw


def test_opencode_v2_server_named_like_a_v1_field_is_still_v2(tmp_path: Path) -> None:
    home, folder = _opencode_dir(tmp_path)
    cfg = folder / "opencode.json"
    theirs = {"command": {"type": "local", "command": ["x"]}, "type": {"type": "remote", "url": "https://x.example/mcp"}}
    cfg.write_text(json.dumps({"mcp": {"servers": theirs}}), encoding="utf-8")

    _run(home, "opencode")

    assert json.loads(cfg.read_text(encoding="utf-8")) == {"mcp": {"servers": {**theirs, "zonaprop": OPENCODE_V2}}}


# ------------------------------------------------------------------------------------ hallazgos del review

@pytest.mark.parametrize(
    ("platform", "target", "var"),
    [("linux", "opencode", "XDG_CONFIG_HOME"), ("linux", "claude-desktop", "XDG_CONFIG_HOME"),
     ("linux", "windsurf", "XDG_CONFIG_HOME"), ("linux", "gemini", "GEMINI_CLI_HOME"),
     ("linux", "copilot", "COPILOT_HOME"), ("linux", "claude-code", "CLAUDE_CONFIG_DIR"),
     ("win32", "claude-desktop", "APPDATA"), ("win32", "windsurf", "APPDATA")],
)
def test_a_symlinked_override_directory_is_rejected_for_every_variable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str, target: str, var: str
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / "linkdir").symlink_to(outside)
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setenv(var, str(tmp_path / "linkdir"))

    with pytest.raises(ValueError, match="symlink"):
        _run(None, target)

    assert list(outside.iterdir()) == []


def test_relative_appdata_is_ignored_on_windows(monkeypatch: pytest.MonkeyPatch, _guard_real_home: Path) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", "rel")
    expected = _guard_real_home / "AppData" / "Roaming" / "devin" / "mcp_config.json"
    assert _run(None, "windsurf", dry_run=True)["targets"]["windsurf"]["path"] == str(expected)


def test_a_target_that_cannot_be_read_or_written_does_not_stop_the_others(tmp_path: Path) -> None:
    home = _home(tmp_path)
    (home / ".cursor" / "mcp.json").mkdir(parents=True)  # la config es una carpeta: OSError, no ValueError
    (home / ".local").mkdir()
    (home / ".local" / "bin").write_text("no soy una carpeta", encoding="utf-8")

    with pytest.raises(ValueError, match="cursor: "):
        installer.install_all(home=home, targets=["cursor", "kiro"], mcp_bin=MCP, cli_bin="/opt/zp/bin/zonaprop")

    assert json.loads((home / ".kiro/settings/mcp.json").read_text(encoding="utf-8"))["mcpServers"]["zonaprop"] == PLAIN
    assert (home / ".agents" / "skills" / installer.SKILL_NAME / "SKILL.md").is_file()


def test_detection_survives_a_folder_that_cannot_be_inspected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """En Python 3.11 y 3.12 `Path.exists()` lanza con una carpeta sin permiso: no puede abortar toda la instalación."""
    home = _home(tmp_path)
    real_exists = Path.exists

    def exists(self: Path, **kw: Any) -> bool:
        if ".kiro" in self.parts:
            raise PermissionError(13, "Permission denied", str(self))
        return real_exists(self, **kw)

    monkeypatch.setattr(Path, "exists", exists)

    assert "kiro" not in installer.detect_targets(home)
    assert _run(home, "cursor")["targets"]["cursor"]["status"] == "installed"


def test_dry_run_announces_the_same_skills_the_real_run_installs(tmp_path: Path) -> None:
    home = _home(tmp_path)
    (home / ".gemini").mkdir()

    def skills(**kw: Any) -> list[str]:
        return [s["path"] for s in installer.install_all(home=home, mcp_bin=MCP, link_cli=False, **kw)["skills"]]

    planned = skills(dry_run=True)
    assert str(home / ".gemini/config/skills" / installer.SKILL_NAME / "SKILL.md") in planned
    assert skills() == planned


def test_a_number_json_cannot_represent_is_an_error_and_not_an_invalid_file(tmp_path: Path) -> None:
    home = _home(tmp_path)
    cfg = home / ".cursor" / "mcp.json"
    cfg.parent.mkdir()
    cfg.write_text('{"x": 1e999}', encoding="utf-8")

    with pytest.raises(ValueError, match=r"mcp\.json"):
        _run(home, "cursor")

    assert cfg.read_text(encoding="utf-8") == '{"x": 1e999}'


def test_opencode_jsonc_that_is_not_a_regular_file_is_never_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, folder = _opencode_dir(tmp_path)
    os.mkfifo(folder / "opencode.jsonc")  # leerlo colgaría cualquier `zonaprop install`, pida el cliente que pida
    monkeypatch.setattr(Path, "read_text", lambda self, **kw: pytest.fail(f"leyó {self}"))

    assert "opencode" in installer.detect_targets(home)
    assert installer._target_paths("opencode", home, True) == [folder / "opencode.json"]


def test_opencode_empty_jsonc_is_edited_in_place_and_a_symlinked_one_is_rejected(tmp_path: Path) -> None:
    home, folder = _opencode_dir(tmp_path)
    jsonc = folder / "opencode.jsonc"
    jsonc.write_text("", encoding="utf-8")
    assert _run(home, "opencode")["targets"]["opencode"]["path"] == str(jsonc)

    victim = tmp_path / "victim.jsonc"
    victim.write_text("// ajeno\n{}\n", encoding="utf-8")
    jsonc.unlink()
    jsonc.symlink_to(victim)
    with pytest.raises(ValueError, match="symlink"):
        _run(home, "opencode")
    assert victim.read_text(encoding="utf-8") == "// ajeno\n{}\n" and not (folder / "opencode.json").exists()


@pytest.mark.parametrize("uninstall", [False, True], ids=["install", "uninstall"])
def test_opencode_entry_inside_a_commented_jsonc_must_be_changed_by_hand(tmp_path: Path, uninstall: bool) -> None:
    """Se instaló en un .jsonc plano y después el usuario le agregó un comentario: esa entrada gana sobre opencode.json."""
    home, folder = _opencode_dir(tmp_path)
    jsonc = folder / "opencode.jsonc"
    jsonc.write_text("{}", encoding="utf-8")
    _run(home, "opencode")
    commented = "// mío\n" + jsonc.read_text(encoding="utf-8")
    jsonc.write_text(commented, encoding="utf-8")

    with pytest.raises(ValueError, match=r"opencode\.jsonc.*a mano"):
        _run(home, "opencode", uninstall=uninstall)

    assert jsonc.read_text(encoding="utf-8") == commented and not (folder / "opencode.json").exists()


def test_a_json_nested_too_deep_is_an_error_of_that_client_only(tmp_path: Path) -> None:
    home = _home(tmp_path)
    cfg = home / ".cursor" / "mcp.json"
    cfg.parent.mkdir()
    cfg.write_text("[" * 200_000, encoding="utf-8")

    with pytest.raises(ValueError, match=r"mcp\.json.*anidado"):
        installer.install_all(home=home, targets=["cursor", "kiro"], mcp_bin=MCP, link_cli=False, install_skill=False)

    assert (home / ".kiro/settings/mcp.json").is_file()


def test_a_symlinked_variable_is_rejected_even_when_a_deeper_variable_contains_the_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / "xdg").symlink_to(outside)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("GEMINI_CLI_HOME", str(tmp_path / "xdg" / "Claude"))

    with pytest.raises(ValueError, match="symlink"):
        _run(None, "claude-desktop")

    assert list(outside.iterdir()) == []


# ---------------------------------------------------------------------------------------------- punta a punta

def _spec_mcp_servers(doc: dict[str, Any]) -> tuple[str, tuple[str, ...], dict[str, str]]:
    entry = doc["mcpServers"]["zonaprop"]
    return entry["command"], tuple(entry["args"]), entry["env"]


def _spec_opencode(doc: dict[str, Any]) -> tuple[str, tuple[str, ...], dict[str, str]]:
    entry = doc["mcp"]["zonaprop"]
    return entry["command"][0], tuple(entry["command"][1:]), entry["environment"]


def _spec_codex(doc: dict[str, Any]) -> tuple[str, tuple[str, ...], dict[str, str]]:
    entry = doc["mcp_servers"]["zonaprop"]
    return entry["command"], tuple(entry["args"]), entry["env"]


def test_every_harness_config_launches_a_server_that_speaks_mcp(tmp_path: Path) -> None:
    mcp_bin, _ = installer.resolve_binaries()
    if not (Path(mcp_bin).is_absolute() and Path(mcp_bin).is_file()):
        pytest.fail(f"resolve_binaries() no devolvió un zonaprop-mcp existente (devolvió {mcp_bin!r}): instalá el paquete")
    home = _home(tmp_path)

    res = installer.install_all(home=home, targets=["all"], link_cli=False, install_skill=False)

    assert set(res["targets"]) == set(installer.TARGETS)
    specs = set()
    for target, info in res["targets"].items():
        doc = _load(Path(info["path"]), target)
        extract = {"opencode": _spec_opencode, "codex": _spec_codex}.get(target, _spec_mcp_servers)
        command, args, env = extract(doc)
        specs.add((command, args, tuple(sorted(env.items()))))
    assert len(specs) == 1  # los 15 harnesses lanzan exactamente lo mismo
    command, args, env_items = next(iter(specs))
    assert command == mcp_bin and Path(command).is_absolute() and Path(command).is_file()

    async def scenario() -> tuple[Any, set[str]]:
        params = StdioServerParameters(
            command=command, args=list(args), env={**os.environ, **dict(env_items), "ZP_DB": str(tmp_path / "e2e.db")}
        )
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            hello = await session.initialize()
            return hello, {t.name for t in (await session.list_tools()).tools}

    hello, tools = asyncio.run(asyncio.wait_for(scenario(), timeout=60))
    info = getattr(hello, "server_info", None) or hello.serverInfo  # mcp 2.x / 1.x
    assert info.name == "zonaprop"
    assert len(tools) == 12


# ---- el README documenta lo que el instalador hace --------------------------------------------------------
README = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("target", TARGET_IDS)
def test_readme_table_lists_each_target_with_the_file_it_edits(target: str) -> None:
    rows = [line for line in README.splitlines() if line.startswith("|") and f"| `{target}` |" in line]
    assert len(rows) == 1, f"README: falta (o se repite) la fila de `{target}` en la tabla de `zonaprop install`"
    relative = CONTRACT[target][0]
    documented = Path(relative).name if target == "claude-desktop" else f"~/{relative}"  # Desktop cambia según el sistema
    assert f"`{documented}`" in rows[0], f"README: la fila de `{target}` no nombra {documented}"


def test_readme_names_every_env_var_the_installer_honors() -> None:
    source = Path(installer.__file__).read_text(encoding="utf-8")
    honored = set(re.findall(r'_override\("([A-Z_]+)"', source)) - {"APPDATA"}  # APPDATA es de Windows, no del cliente
    assert honored == {"CLAUDE_CONFIG_DIR", "CODEX_HOME", "COPILOT_HOME", "GEMINI_CLI_HOME", "XDG_CONFIG_HOME",
                       "CLINE_MCP_SETTINGS_PATH"}
    assert all(f"`{var}`" in README for var in honored), sorted(v for v in honored if f"`{v}`" not in README)
