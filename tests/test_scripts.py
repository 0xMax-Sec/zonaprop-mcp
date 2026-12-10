"""Scripts del kit (consultas sin red y gate de datos)."""
import csv
import io
import json
import pathlib
import subprocess  # nosec B404
import sys

KIT = pathlib.Path(__file__).resolve().parents[1]
DATA = KIT / "data" / "2026-11-25_deptos-2amb-balcon" / "listings.json"


def run(*args):
    return subprocess.run([sys.executable, *map(str, args)], capture_output=True, text=True, cwd=KIT, check=False)  # noqa: S603  # nosec B603


def test_query_filters_and_formats():
    r = run(KIT / "scripts/query.py", DATA, "--zona", "Núñez", "--max-total", "1100000", "--format", "json")
    rows = json.loads(r.stdout)
    assert r.returncode == 0 and rows
    assert all(x["zona"] == "Núñez" and x["totalARS"] <= 1100000 and not x["posibleDuplicadoDe"] for x in rows)
    r = run(KIT / "scripts/query.py", DATA, "--sort", "m2", "--limit", "5", "--format", "json")
    m2 = [x["m2Cubiertos"] for x in json.loads(r.stdout)]
    assert m2 == sorted(m2, reverse=True)
    r = run(KIT / "scripts/query.py", DATA, "--format", "csv")
    cells = [v for row in csv.reader(io.StringIO(r.stdout)) for v in row]
    assert cells and not any(v and v[0] in "=+@" for v in cells)


def test_check_data_passes_on_the_kit():
    r = run(KIT / "scripts/check_data.py")
    assert r.returncode == 0, r.stdout


def test_personal_data_guard_catches_what_must_not_be_published():
    """El control Q4 de datos personales: cada forma que apareció en el corpus real tiene que saltar."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("check_data", KIT / "scripts" / "check_data.py")
    check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check)
    dirty = {   # valores inventados: ninguno sale de un aviso real
        "Consultas a @inmo.ejemplo": "usuario, email o teléfono",
        "Escribinos a ventas@ejemplo.com.ar": "usuario, email o teléfono",
        "Tel 11 5555-0199": "usuario, email o teléfono",
        "Corredor responsable CUCICBA 1234": "matrícula con número",
        "C.U.C.I.C.B.A Mat. N° 9999": "matrícula con número",
        "cucicba: 1111 / cmcpsi 2.222": "matrícula con número",
        "Departamento sobre Zapiola 1234, 1° B": "altura exacta de su calle",
        "Sobre la calle Husares al 1234, entre dos avenidas": "altura exacta de una calle",   # otra calle del kit, sin tilde
        "Oficinas en Av. Siempreviva 742 caba": "altura exacta de una calle",
        "Nuestra sede: Santa Fe 1234, Oficina": "altura exacta de una calle",
        "Unidad en Zapiola 1234piso 8": "altura exacta de una calle",
        "Inscripta en Tomo 2 Folio 31": "tomo, folio u oficina con número",
        "Matrícula 0000 - Tº 3 - Fº 45": "tomo, folio u oficina con número",
        "Atención en oficina 402": "tomo, folio u oficina con número",
    }
    known = check.street_names(["Zapiola 1200", "Húsares 2200"])
    for text, problem in dirty.items():
        assert problem in check.personal_text_errors(text, street="Zapiola", streets=known), text
    for clean in ("Matrícula CUCICBA 0000", "Sobre Zapiola 2200, a 300 m del subte", "2 ambientes de 45 m2 por $ 850.000",
                  "[anunciante] alquila", "Matrícula 0000 - Tº 0 - Fº 0", "Tomo 0 Folio 0", "Ley 2340 art. 57"):
        assert check.personal_text_errors(clean, street="Zapiola", streets=known) == [], clean
    assert check.personal_data_errors() == []   # los fixtures del repo están limpios


def test_version_is_the_same_everywhere():
    import tomllib

    import zonaprop

    declared = tomllib.loads((KIT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    assert zonaprop.__version__ == declared
    assert f"## {declared} " in (KIT / "CHANGELOG.md").read_text(encoding="utf-8")


def test_scorecard_shows_only_the_latest_measurement_and_matches_its_data():
    """La tarjeta publica el estado actual contra la meta; el historial por etiqueta queda en el JSON."""
    r = run("-c", "import json, sys; sys.path.insert(0, 'scripts'); import scorecard as s; "
                  "print(s.render(json.loads(s.DATA.read_text(encoding='utf-8'))), end='')")
    card = (KIT / "docs/SCORECARD.md").read_text(encoding="utf-8")
    assert r.returncode == 0 and r.stdout == card
    assert "| Qué se mide | Hoy | Meta |" in card and "v0.5" not in card
