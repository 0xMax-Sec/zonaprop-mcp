"""Lo que hace que el paquete instalado funcione, sin red ni construir el wheel (setuptools no está en el venv):
entry points, datos empaquetados, versión única, Python soportado, dependencias declaradas y comandos del README."""
import ast
import importlib
import importlib.metadata as md
import importlib.resources as res
import json
import os
import pathlib
import re
import subprocess  # nosec B404  # sólo lanza `python -m zonaprop --help`, sin shell
import sys
import tomllib


from zonaprop.cli import build_parser

KIT = pathlib.Path(__file__).resolve().parents[1]
PKG = KIT / "zonaprop"
INSTALL_YML = (KIT / ".github/workflows/install.yml").read_text(encoding="utf-8")
PYPROJECT = tomllib.loads((KIT / "pyproject.toml").read_text(encoding="utf-8"))
PROJECT = PYPROJECT["project"]
SETUPTOOLS = PYPROJECT["tool"]["setuptools"]
RUFF_TARGET = PYPROJECT["tool"]["ruff"]["target-version"]

SCRIPTS = {"zonaprop": "zonaprop.cli:main", "zonaprop-mcp": "zonaprop.mcp_server:main"}
SUBCOMMANDS = {"probe", "install", "search", "new", "watch", "learn", "probe-location", "history", "drops", "export",
               "stats", "mcp"}
DATA_FILES = {"barrios_caba.geojson", "subte_caba.json", "zonaprop_location_ids.json", "zonas_aproximadas.json"}
# nombre de import -> distribución, donde difieren (curl_cffi se importa igual que se instala)
IMPORT_TO_DIST = {"curl_cffi": "curl_cffi", "mcp": "mcp", "openpyxl": "openpyxl", "defusedxml": "defusedxml"}


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "_", name).lower()


def req_name(req: str) -> str:
    return norm(re.match(r"[A-Za-z0-9_.\-]+", req.strip()).group(0))


def py_sources():
    return sorted(PKG.glob("*.py"))


def read(name: str) -> str:
    return (KIT / name).read_text(encoding="utf-8")


def cli_subcommands() -> set[str]:
    usage = " ".join(build_parser().format_usage().split())
    return set(re.search(r"\{([^}]+)\}", usage).group(1).split(","))


# ---- entry points -----------------------------------------------------------------------------------------------

def test_console_scripts_are_exactly_the_two_commands():
    assert PROJECT["scripts"] == SCRIPTS


def test_console_script_targets_import_and_are_callable():
    for ref in SCRIPTS.values():
        module, _, attr = ref.partition(":")
        assert callable(getattr(importlib.import_module(module), attr)), ref


def test_installed_entry_points_match_pyproject():
    installed = {ep.name: ep.value for ep in md.entry_points(group="console_scripts") if ep.name.startswith("zonaprop")}
    assert installed == SCRIPTS, "reinstalá el paquete (pip install -e .): los entry points instalados están viejos"


def test_json_output_is_utf8_even_when_the_platform_would_redirect_it_in_cp1252(tmp_path):
    """Windows: `zonaprop ... --json > x.json` salía en cp1252 y dejaba de ser un JSON UTF-8 («Exigí», «túnel»)."""
    r = subprocess.run(  # noqa: S603  # nosec B603  # args fijos, home temporal
        [sys.executable, "-m", "zonaprop", "install", "--home", str(tmp_path), "--target", "cursor", "--json",
         "--no-links", "--no-skill"],
        capture_output=True, cwd=KIT, timeout=60, check=True, env={**os.environ, "PYTHONIOENCODING": "cp1252"})
    assert "Exigí" in json.loads(r.stdout.decode("utf-8"))["chatgpt_http"]["auth_note"]


def test_python_m_zonaprop_help_lists_subcommands():
    r = subprocess.run([sys.executable, "-m", "zonaprop", "--help"], capture_output=True, text=True, cwd=KIT,  # nosec B603  # args fijos
                       check=False, timeout=60)
    assert r.returncode == 0, r.stderr
    assert cli_subcommands() >= SUBCOMMANDS
    for cmd in sorted(SUBCOMMANDS):
        assert cmd in r.stdout, f"`zonaprop --help` no lista {cmd!r}"


# ---- datos y subpaquetes ----------------------------------------------------------------------------------------

def matches(rel: str, pattern: str) -> bool:
    """Glob como el de package-data: `*` no cruza carpetas."""
    parts, pats = rel.split("/"), pattern.split("/")
    return len(parts) == len(pats) and pathlib.PurePosixPath(rel).match(pattern)


def test_every_non_python_file_in_the_package_matches_package_data():
    patterns = PYPROJECT["tool"]["setuptools"]["package-data"]["zonaprop"]
    loose = [rel for p in PKG.rglob("*")
             if p.is_file() and "__pycache__" not in p.parts and p.suffix not in (".py", ".pyc")
             and not any(matches(rel := p.relative_to(PKG).as_posix(), pat) for pat in patterns)]
    assert not loose, f"el wheel saldría sin {loose}: sumá el patrón a [tool.setuptools.package-data]"


def test_package_data_files_are_exactly_the_expected_and_readable_through_the_package():
    assert "zonaprop.data" in SETUPTOOLS["packages"]
    on_disk = {p.name for p in (PKG / "data").iterdir() if p.is_file() and p.suffix != ".py"}
    assert on_disk == DATA_FILES
    for name in sorted(DATA_FILES):
        text = (res.files("zonaprop") / "data" / name).read_text(encoding="utf-8")
        assert text.strip() and json.loads(text), name


def test_data_files_opened_by_the_code_are_the_expected_ones():
    opened = set()
    for src in py_sources():
        opened |= set(re.findall(r"_data\(\"([^\"]+)\"\)", src.read_text(encoding="utf-8")))
        opened |= set(re.findall(r"\"data\" / \"([^\"/]+\.(?:geo)?json)\"", src.read_text(encoding="utf-8")))
    assert opened == {"barrios_caba.geojson", "zonas_aproximadas.json", "zonaprop_location_ids.json", "subte_caba.json"}
    assert opened <= DATA_FILES


def test_every_package_directory_is_listed_in_packages():
    listed = set(SETUPTOOLS["packages"])
    dirs = {".".join(["zonaprop", *p.parent.relative_to(PKG).parts]) for p in PKG.rglob("*.py")
            if "__pycache__" not in p.parts}
    dirs |= {".".join(["zonaprop", *p.parent.relative_to(PKG).parts]) for p in PKG.rglob("__init__.py")}
    assert dirs <= listed, f"el wheel no incluiría {sorted(dirs - listed)}: sumalos a [tool.setuptools].packages"


# ---- versión y Python soportado --------------------------------------------------------------------------------------

def test_single_version_everywhere():
    import zonaprop
    assert PROJECT["version"] == zonaprop.__version__ == md.version("zonaprop-mcp")
    assert re.search(rf"^## {re.escape(PROJECT['version'])}\b", read("CHANGELOG.md"), re.M), "CHANGELOG sin sección"


def _min_matrix_python() -> str:
    versions = re.search(r"python:\s*\[([^\]]*)\]", read(".github/workflows/gate.yml")).group(1)
    return min(re.findall(r"\d+\.\d+", versions), key=lambda v: tuple(map(int, v.split("."))))


def test_supported_python_is_the_same_everywhere():
    found = {
        "pyproject requires-python": re.match(r">=\s*(\d+\.\d+)", PROJECT["requires-python"]).group(1),
        "pyproject [tool.ruff] target-version": re.fullmatch(r"py(\d)(\d+)", RUFF_TARGET).expand(r"\1.\2"),
        "gate.yml matrix (mínimo)": _min_matrix_python(),
        "install.yml python-version": re.search(r"python-version:\s*[\"']?(\d+\.\d+)", INSTALL_YML).group(1),
        "README ('Python X.Y+')": re.search(r"Python (\d+\.\d+)\+", read("README.md")).group(1),
    }
    assert len(set(found.values())) == 1, f"Python soportado desalineado: {found}"


# ---- dependencias ----------------------------------------------------------------------------------------------------

def imported_third_party() -> set[str]:
    found = set()
    for src in py_sources():
        for node in ast.walk(ast.parse(src.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                found |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                found.add(node.module.split(".")[0])
    return found - set(sys.stdlib_module_names) - {"zonaprop"}


def test_every_third_party_import_is_a_declared_runtime_dependency():
    declared = {req_name(r) for r in PROJECT["dependencies"]}
    needed = {norm(IMPORT_TO_DIST.get(name, name)) for name in imported_third_party()}
    assert {"curl_cffi", "mcp", "openpyxl"} <= needed  # el recorrido de imports no está vacío
    assert needed <= declared, f"import sin declarar en [project].dependencies: {sorted(needed - declared)}"


def test_no_dev_dependency_is_imported_by_the_package():
    dev = {req_name(r) for r in PROJECT["optional-dependencies"]["dev"]}
    leaked = {norm(n) for n in imported_third_party()} & dev
    assert not leaked, f"zonaprop/ importa dependencias de dev: {sorted(leaked)}"


def test_runtime_dependencies_have_a_major_version_ceiling():
    assert PROJECT["dependencies"]
    no_ceiling = [r for r in PROJECT["dependencies"] if not re.search(r"<\s*\d+\s*(;|$)", r.split("#")[0].strip())]
    assert not no_ceiling, f"sin techo de versión mayor (<N): {no_ceiling}"


# ---- instrucciones de los docs ---------------------------------------------------------------------------------------

def bash_lines(name: str) -> list[str]:
    blocks = re.findall(r"```bash\n(.*?)```", read(name), re.S)
    return [re.sub(r"\s#.*", "", ln) for b in blocks for ln in b.splitlines()]


def test_readme_install_commands_point_at_the_project_repository():
    repo = PROJECT["urls"]["Repository"]
    urls = [u for ln in bash_lines("README.md") if re.search(r"(pipx|uv tool|pip) install", ln)
            for u in re.findall(r"git\+(https://\S+)", ln)]
    assert urls, "el README no tiene un comando de instalación con git+https://"
    for url in urls:
        assert re.sub(r"(\.git)?(@\S*)?$", "", url) == repo, url


# `zonaprop` en posición de comando (al inicio, tras `&&`, `;` o `|`, con ruta o variables delante): no como argumento
# de otro programa (`gemini mcp add -s user zonaprop zonaprop-mcp`).
CLI_CALL = r"(?:^|&&|;|\|)\s*(?:[A-Z_]+=\S+\s+)*(?:[\w.~/-]*/)?zonaprop\s+([a-z][\w-]*)"


def test_documented_zonaprop_subcommands_exist():
    real = cli_subcommands()
    for doc in ("README.md", "AGENTS.md"):
        used = {m for ln in bash_lines(doc) for m in re.findall(CLI_CALL, ln)}
        assert used, f"{doc} no tiene comandos `zonaprop <subcomando>` en bloques bash"
        assert used <= real, f"{doc} documenta subcomandos que no existen: {sorted(used - real)}"
