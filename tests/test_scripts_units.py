"""Tests en proceso de scripts/*.py: cada rama por separado, sin subproceso y sin red.

tests/test_scripts.py prueba los scripts como los corre el usuario (subproceso); acá se importan para ejercitar
cada filtro, cada borde y cada mensaje de error. Los datos son sintéticos o del propio kit.
"""
import argparse
import functools
import hashlib
import importlib.util
import json
import os
import pathlib
import shutil
import sys
import types

import pytest
from openpyxl import load_workbook

KIT = pathlib.Path(__file__).resolve().parents[1]
DATASET = KIT / "data" / "2026-11-25_deptos-2amb-balcon" / "listings.json"
CORPUS = KIT / "tests" / "fixtures" / "corpus_belgrano_2amb.jsonl"


@functools.cache
def _load(name):
    """Importa scripts/<name>.py sin dejar su sys.path modificado (varios lo tocan al importarse)."""
    saved = list(sys.path)
    try:
        spec = importlib.util.spec_from_file_location(f"kit_script_{name}", KIT / "scripts" / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path[:] = saved
    return mod


query = _load("query")
check_data = _load("check_data")
check_secrets = _load("check_secrets")
scorecard = _load("scorecard")
build_examples = _load("build_examples")
measure_geo = _load("measure_geo")
measure_attributes = _load("measure_attributes")


def _write_jsonl(path, rows):
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- query.py

@pytest.mark.parametrize(("raw", "expected"), [
    ("Núñez", "nunez"), ("Las Cañitas", "las canitas"), ("BELGRANO", "belgrano"), ("Ñandú", "nandu"),
    ("", ""), (None, ""),
])
def test_query_norm_folds_accents_and_case(raw, expected):
    assert query.norm(raw) == expected


@pytest.mark.parametrize(("raw", "expected"), [
    ("=1+1", "'=1+1"), ("+54 11", "'+54 11"), ("-2", "'-2"), ("@usuario", "'@usuario"),
    ("Belgrano", "Belgrano"), ("", ""), ("a=b", "a=b"), ("'=x", "'=x"), ("1+1", "1+1"),
    (123, 123), (None, None), (["=x"], ["=x"]),
])
def test_query_csv_safe_neutralizes_formula_prefixes_only(raw, expected):
    assert query.csv_safe(raw) == expected


@pytest.mark.parametrize("raw", ["\t=1+1", "\r=1+1"])
def test_query_csv_safe_neutralizes_tab_and_cr_prefixes(raw):
    assert query.csv_safe(raw).startswith("'")


@pytest.mark.parametrize(("n", "expected"), [
    (None, ""), (0, "$0"), (999, "$999"), (1000, "$1.000"), (1234567, "$1.234.567"), (-5000, "$-5.000"),
])
def test_query_money(n, expected):
    assert query.money(n) == expected


def _args(**kw):
    base = {"sub": None, "max_precio": None, "max_total": None, "min_m2": None, "calle": None, "con_duplicados": False}
    return argparse.Namespace(**{**base, **kw})


def _row(**kw):
    base = {"zona": "Belgrano", "subBarrio": None, "precioARS": 500000, "totalARS": 600000, "m2Cubiertos": 40,
            "direccion": "Av. Cabildo 1200", "posibleDuplicadoDe": None}
    return {**base, **kw}


def test_query_matches_without_filters_accepts_everything():
    assert query.matches(_row(), _args(), None)


@pytest.mark.parametrize(("zonas", "zona", "expected"), [
    ({"nunez"}, "Núñez", True), ({"nunez"}, "Belgrano", False),
    ({"belgrano", "nunez"}, "Núñez", True), ({"las canitas"}, "Las Cañitas", True), (None, "Cualquiera", True),
])
def test_query_matches_zona(zonas, zona, expected):
    assert query.matches(_row(zona=zona), _args(), zonas) is expected


@pytest.mark.parametrize(("sub", "row_sub", "expected"), [
    ("belgrano r", "Belgrano R", True), ("Olivos", "Olivos", True), ("Olivos", "Florida", False),
    ("Olivos", None, False), (None, "Olivos", True),
])
def test_query_matches_sub_barrio(sub, row_sub, expected):
    assert query.matches(_row(subBarrio=row_sub), _args(sub=sub), None) is expected


def test_query_matches_sub_barrio_missing_key_does_not_match():
    row = _row()
    del row["subBarrio"]
    assert query.matches(row, _args(sub="Olivos"), None) is False


@pytest.mark.parametrize(("kw", "row_kw", "expected"), [
    # max_precio es inclusivo: el precio igual al tope entra, un peso más no
    ({"max_precio": 500000}, {"precioARS": 500000}, True),
    ({"max_precio": 500000}, {"precioARS": 500001}, False),
    ({"max_precio": 500000}, {"precioARS": 499999}, True),
    # max_total es inclusivo y sin total (None) no pasa
    ({"max_total": 600000}, {"totalARS": 600000}, True),
    ({"max_total": 600000}, {"totalARS": 600001}, False),
    ({"max_total": 600000}, {"totalARS": None}, False),
    ({"max_total": 0}, {"totalARS": 0}, True),
    # min_m2 es inclusivo; sin m² cuenta como 0
    ({"min_m2": 40}, {"m2Cubiertos": 40}, True),
    ({"min_m2": 40}, {"m2Cubiertos": 39}, False),
    ({"min_m2": 1}, {"m2Cubiertos": None}, False),
    ({"min_m2": 0}, {"m2Cubiertos": None}, True),
    # calle: subcadena sin tildes ni mayúsculas
    ({"calle": "cabildo"}, {"direccion": "Av. Cabildo 1200"}, True),
    ({"calle": "Húsares"}, {"direccion": "Husares 2200"}, True),
    ({"calle": "libertador"}, {"direccion": "Av. Cabildo 1200"}, False),
    # duplicados: se ocultan salvo con --con-duplicados
    ({}, {"posibleDuplicadoDe": "123"}, False),
    ({"con_duplicados": True}, {"posibleDuplicadoDe": "123"}, True),
    ({}, {"posibleDuplicadoDe": ""}, True),
])
def test_query_matches_each_filter_and_its_border(kw, row_kw, expected):
    assert query.matches(_row(**row_kw), _args(**kw), None) is expected


def test_query_matches_requires_every_filter_at_once():
    args = _args(max_precio=500000, max_total=600000, min_m2=40, calle="cabildo")
    assert query.matches(_row(), args, {"belgrano"})
    worse_rows = ({"zona": "Núñez"}, {"precioARS": 500001}, {"totalARS": 600001}, {"m2Cubiertos": 39},
                  {"direccion": "Libertador 1"})
    for worse in worse_rows:
        assert not query.matches(_row(**worse), args, {"belgrano"}), worse


def _run_query(monkeypatch, capsys, *argv, file=DATASET):
    monkeypatch.setattr(sys, "argv", ["query.py", str(file), *argv])
    query.main()
    return capsys.readouterr()


@pytest.mark.parametrize(("argv", "count"), [
    ((), 531),
    (("--con-duplicados",), 545),
    (("--zona", "Belgrano"), 253),
    (("--zona", "Núñez", "--zona", "Las Cañitas"), 161),
    (("--sub", "Olivos"), 39),
    (("--max-precio", "600000"), 14),
    (("--max-total", "800000"), 18),
    (("--min-m2", "50"), 74),
    (("--calle", "libertador"), 32),
    (("--limit", "3"), 3),
    (("--max-precio", "1"), 0),
])
def test_query_main_counts_on_the_kit_dataset(monkeypatch, capsys, argv, count):
    out = _run_query(monkeypatch, capsys, *argv, "--format", "json")
    assert len(json.loads(out.out)) == count


@pytest.mark.parametrize(("sort", "first_ids"), [
    ("precio", ["60132676", "60226793"]),
    ("total", ["60356386", "60226793"]),
    ("m2", ["60397004", "58890637"]),
])
def test_query_main_sort_orders(monkeypatch, capsys, sort, first_ids):
    out = _run_query(monkeypatch, capsys, "--sort", sort, "--limit", "2", "--format", "json")
    assert [r["id"] for r in json.loads(out.out)] == first_ids


def test_query_main_sort_by_total_puts_rows_without_total_last(monkeypatch, capsys):
    rows = json.loads(_run_query(monkeypatch, capsys, "--sort", "total", "--format", "json").out)
    assert rows[-1]["totalARS"] is None
    assert rows[0]["totalARS"] == 635000
    assert [r["totalARS"] is None for r in rows].count(True) == 35   # filtro por defecto: sin posibles duplicados


def test_query_main_table_prints_count_on_stderr_and_one_line_per_row(monkeypatch, capsys, tmp_path):
    src = tmp_path / "l.json"
    src.write_text(json.dumps([{
        "zona": "Belgrano", "subBarrio": None, "precioARS": 550000, "totalARS": 690000, "m2Cubiertos": 35,
        "direccion": "Calle Demo 100", "url": "https://www.zonaprop.com.ar/propiedades/-1.html", "posibleDuplicadoDe": None,
    }]), encoding="utf-8")
    out = _run_query(monkeypatch, capsys, file=src)
    assert out.err == "1 avisos\n"
    assert out.out == ("Belgrano                        $550.000    $690.000  35m²  Calle Demo 100"
                       "                         https://www.zonaprop.com.ar/propiedades/-1.html\n")


def test_query_main_csv_joins_lists_and_neutralizes_formulas(monkeypatch, capsys, tmp_path):
    src = tmp_path / "l.json"
    src.write_text(json.dumps([_row(id="1", direccion="=HYPERLINK(\"x\")", notas=["a", "b"], posibleDuplicadoDe=None)]),
                   encoding="utf-8")
    out = _run_query(monkeypatch, capsys, "--format", "csv", file=src)
    lines = out.out.splitlines()
    assert lines[0] == "zona,subBarrio,precioARS,totalARS,m2Cubiertos,direccion,posibleDuplicadoDe,id,notas"
    assert lines[1] == 'Belgrano,,500000,600000,40,"\'=HYPERLINK(""x"")",,1,a; b'


def test_query_main_csv_without_rows_prints_only_the_header(monkeypatch, capsys):
    out = _run_query(monkeypatch, capsys, "--max-precio", "1", "--format", "csv")
    assert out.out.splitlines() == ["id"]


# ----------------------------------------------------------- check_data.py

def test_check_data_schema_errors_valid_document_is_clean():
    doc = json.loads((KIT / "api" / "normalized.example.json").read_text(encoding="utf-8"))
    assert check_data.schema_errors("schemas/listing.schema.json", [doc]) == []


def test_check_data_schema_errors_reports_invalid_document():
    errors = check_data.schema_errors("schemas/listing.schema.json", [{}, {"id": 5}])
    assert len(errors) >= 2
    assert all(e.startswith("schemas/listing.schema.json: ") for e in errors)
    assert all(len(e) <= len("schemas/listing.schema.json: ") + 120 for e in errors)
    assert any("is a required property" in e for e in errors)


@pytest.mark.parametrize(("text", "expected"), [
    ("Escribinos a ejemplo@example.com", ["usuario, email o teléfono"]),
    ("Seguinos en @inmo.ejemplo", ["usuario, email o teléfono"]),
    ("Tel 11 5555-0199", ["usuario, email o teléfono"]),
    ("Llamá al +54 9 11 5555 0199", ["usuario, email o teléfono"]),
    ("Departamento luminoso de 45 m2 con balcón", []),
    ("Matrícula 1234", ["matrícula con número"]),
    ("Matrícula 000", []),
    ("Inscripta en Tomo 2 Folio 31", ["tomo, folio u oficina con número"]),
    ("Atención en oficina 402", ["tomo, folio u oficina con número"]),
    ("Oficina 40 m2 luminosa", []),
    ("Av. Siempreviva 742 caba", ["altura exacta de una calle"]),
    ("Av. Siempreviva 700 caba", []),
])
def test_check_data_personal_text_errors_table(text, expected):
    assert check_data.personal_text_errors(text) == expected


def test_check_data_personal_text_errors_exact_height_of_the_listing_street():
    assert check_data.personal_text_errors("Departamento en Calle Falsa 123", street="Calle Falsa") == [
        "altura exacta de su calle", "altura exacta de una calle"]
    assert check_data.personal_text_errors("Departamento en Calle Falsa al 100", street="Calle Falsa") == []
    assert check_data.personal_text_errors("Departamento en Calle Falsa", street="Calle Falsa") == []
    assert check_data.personal_text_errors("Zapiola 1234, 1° B", street="Zapiola") == [
        "altura exacta de su calle", "altura exacta de una calle"]   # "1234, 1°" también delata una dirección


def test_check_data_personal_text_errors_uses_the_known_streets_pattern():
    known = check_data.street_names(["Zapiola 1200", "Av. Húsares 2200"])
    assert check_data.personal_text_errors("Sobre Husares al 1234, entre avenidas", streets=known) == [
        "altura exacta de una calle"]
    assert check_data.personal_text_errors("Sobre Husares al 1200, entre avenidas", streets=known) == []
    assert check_data.personal_text_errors("Sobre Husares, entre avenidas", streets=known) == []


def test_check_data_personal_text_errors_collects_every_kind_once():
    text = "Mat. 1234, Tomo 2 Folio 31, ejemplo@example.com, Av. Siempreviva 742 caba"
    assert check_data.personal_text_errors(text) == [
        "usuario, email o teléfono", "matrícula con número", "altura exacta de una calle", "tomo, folio u oficina con número"]


@pytest.mark.parametrize(("address", "expected"), [
    ("Av. Congreso 2100", False), ("Zapiola 1234", True), (None, False), ("", False), ("Calle sin numero", False),
    ("Calle 100", False), ("Calle 101", True), ("Calle 2100 y 300", False), ("Calle 2100 y 350", True),
])
def test_check_data_exact_number(address, expected):
    assert check_data._exact_number(address) is expected


@pytest.mark.parametrize(("address", "expected"), [
    ("Av. Congreso 2100", "Av. Congreso"), ("Palpa al 2600", "Palpa"), ("Zapiola", "Zapiola"),
    ("Av 1234", None), (None, None), ("", None), ("  Zapiola , 1200", "Zapiola"),
])
def test_check_data_street(address, expected):
    assert check_data._street(address) == expected


@pytest.mark.parametrize(("raw", "expected"), [("Núñez", "nunez"), ("ÁÉÍÓÚ", "aeiou"), ("Av. Cañitas", "av. canitas")])
def test_check_data_fold(raw, expected):
    assert check_data._fold(raw) == expected


def test_check_data_street_names_strips_prefixes_and_accents():
    pattern = check_data.street_names(["Av. Húsares 2200", "Zapiola 1200", "Dr. Pedro Goyena 800", "Av 12"])
    assert pattern.findall("husares al 2255") == ["2255"]
    assert pattern.findall("zapiola, n° 1234") == ["1234"]
    assert pattern.findall("pedro goyena 8000") == ["8000"]
    assert pattern.findall("otra calle 1234") == []
    assert pattern.findall("zapiola 12345") == ["12345"]
    assert pattern.findall("zapiola 123456") == []


def test_check_data_street_names_without_streets_matches_nothing():
    assert check_data.street_names([]).findall("el 1234") == []


def test_check_data_main_passes_on_the_real_kit(capsys):
    assert check_data.main() == 0
    assert capsys.readouterr().out == "datos: OK\n"


@pytest.fixture
def kit(tmp_path, monkeypatch):
    """Copia mínima del kit (api, schemas, data, fixtures) que check_data lee como si fuera su raíz."""
    for rel in ("api", "schemas", "data"):
        shutil.copytree(KIT / rel, tmp_path / rel)
    shutil.copytree(KIT / "tests" / "fixtures", tmp_path / "tests" / "fixtures", ignore=shutil.ignore_patterns("leaflet*"))
    monkeypatch.setattr(check_data, "ROOT", tmp_path)
    return tmp_path


def _edit_json(path, edit):
    doc = json.loads(path.read_text(encoding="utf-8"))
    edit(doc)
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


def _edit_jsonl(path, edit):
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    edit(rows)
    _write_jsonl(path, rows)


def _check(capsys):
    code = check_data.main()
    return code, capsys.readouterr().out


def test_check_data_main_passes_on_an_untouched_copy(kit, capsys):
    assert _check(capsys) == (0, "datos: OK\n")


def test_check_data_main_reports_repeated_ids_and_foreign_urls(kit, capsys):
    def edit(rows):
        rows[1]["id"] = rows[0]["id"]
        rows[2]["url"] = "https://example.com/aviso"
    _edit_json(kit / "data" / "2026-11-25_deptos-2amb-balcon" / "listings.json", edit)
    code, out = _check(capsys)
    assert code == 1
    assert "✗ data/2026-11-25_deptos-2amb-balcon: ids repetidos" in out
    assert "✗ data/2026-11-25_deptos-2amb-balcon: url fuera de zonaprop.com.ar" in out
    assert out.splitlines()[-1] == "datos: 2 errores"


@pytest.mark.parametrize(("direccion", "message"), [
    ("Calle Falsa 1234", "altura exacta"),
    ("Calle Falsa 1200 piso 8", "piso, unidad o código en la dirección"),
    ("Calle Falsa 1200 B", "piso, unidad o código en la dirección"),
])
def test_check_data_main_reports_exact_addresses_in_the_dataset(kit, capsys, direccion, message):
    def edit(rows):
        rows[0]["direccion"] = direccion
    _edit_json(kit / "data" / "2026-11-25_deptos-2amb-balcon" / "listings.json", edit)
    code, out = _check(capsys)
    assert code == 1
    assert f"✗ data 60132676: {message}" in out


def test_check_data_main_reports_schema_errors_in_the_dataset(kit, capsys):
    def edit(rows):
        del rows[0]["precioARS"]
    _edit_json(kit / "data" / "2026-11-25_deptos-2amb-balcon" / "listings.json", edit)
    code, out = _check(capsys)
    assert code == 1
    assert "✗ schemas/snapshot-listing.schema.json: 'precioARS' is a required property" in out


@pytest.mark.parametrize(("field", "value", "message"), [
    ("publisher", "Inmobiliaria Falsa SA", "anunciante sin anonimizar"),
    ("title", "Depto luminoso en Calle Falsa 1234", "altura exacta en el título"),
    ("addr", "Calle Falsa 1234", "altura o coordenadas exactas"),
    ("addr", "Calle Falsa 1200 piso 3", "piso, unidad o entrecalles en la dirección"),
    ("lat", -34.123456, "altura o coordenadas exactas"),
    ("desc", "Llamar al 11 5555-0199", "usuario, email o teléfono"),
])
def test_check_data_main_reports_what_leaks_in_the_corpus(kit, capsys, field, value, message):
    def edit(rows):
        rows[0][field] = value
    _edit_jsonl(kit / "tests" / "fixtures" / "corpus_belgrano_2amb.jsonl", edit)
    code, out = _check(capsys)
    assert code == 1
    assert f"✗ corpus 42166522: {message}" in out


def test_check_data_main_reports_gold_evidence_that_is_not_a_corpus_quote(kit, capsys):
    def edit(rows):
        rows[0]["evidence"]["balcon"] = "una frase que no está en ningún aviso"
        rows[0]["notes"] = "comentario libre"
    _edit_jsonl(kit / "tests" / "fixtures" / "gold_attributes.jsonl", edit)
    code, out = _check(capsys)
    assert code == 1
    assert "✗ gold_attributes.jsonl 42166522: evidencia que no es cita del corpus anonimizado" in out
    assert "✗ gold_attributes.jsonl 42166522: notas libres del etiquetador" in out


def test_check_data_main_reports_personal_data_in_gold_conditions(kit, capsys):
    def edit(rows):
        rows[0]["evidence"]["piso"] = "ventas@ejemplo.com.ar"
    _edit_jsonl(kit / "tests" / "fixtures" / "gold_conditions.jsonl", edit)
    code, out = _check(capsys)
    assert code == 1
    assert "✗ gold_conditions.jsonl 42166522: usuario, email o teléfono" in out


@pytest.mark.parametrize("rel", ["api/response.example.json", "api/normalized.example.json"])
def test_check_data_main_reports_examples_with_a_real_publisher(kit, capsys, rel):
    def edit(doc):
        post = doc["listPostings"][0] if "listPostings" in doc else doc
        holder = post["publisher"] if "publisher" in post else post["contact"]
        holder["name" if "name" in holder else "agencyName"] = "Inmobiliaria Falsa SA"
    _edit_json(kit / rel, edit)
    code, out = _check(capsys)
    assert code == 1
    assert f"✗ {rel}: anunciante sin anonimizar" in out


def test_check_data_main_reports_catalogs_out_of_sync(kit, capsys):
    def edit(cat):
        cat["tipoDePropiedad"][0]["slug"] = "slug-inventado"
    _edit_json(kit / "api" / "catalogs.json", edit)
    code, out = _check(capsys)
    assert code == 1
    assert "✗ api/catalogs.json no coincide con zonaprop/urlparse.py (regenerar)" in out


def test_check_data_main_prints_at_most_twenty_errors_but_counts_all(kit, capsys):
    def edit(rows):
        for r in rows[:25]:
            r["direccion"] = "Calle Falsa 1234"
    _edit_json(kit / "data" / "2026-11-25_deptos-2amb-balcon" / "listings.json", edit)
    code, out = _check(capsys)
    assert code == 1
    assert out.count("✗") == 20
    assert out.splitlines()[-1] == "datos: 25 errores"


# -------------------------------------------------------- check_secrets.py
# El valor con forma de secreto se arma en tiempo de ejecución y sólo vive en tmp_path.

def _fake_aws_key():
    return "AKIA" + "IOSFODNN7" + "EXAMPLE"


def _sha1(text):
    return hashlib.sha1(text.encode(), usedforsecurity=False).hexdigest()


@pytest.fixture
def secrets_root(tmp_path, monkeypatch):
    """Raíz falsa para check_secrets, con detect-secrets del venv en el PATH y una línea base vacía."""
    monkeypatch.setattr(check_secrets, "ROOT", tmp_path)
    monkeypatch.setenv("PATH", os.path.dirname(sys.executable) + os.pathsep + os.environ["PATH"])
    (tmp_path / ".secrets.baseline").write_text(json.dumps({"results": {}}), encoding="utf-8")
    return tmp_path


def test_check_secrets_main_passes_on_the_real_repo(monkeypatch, capsys):
    monkeypatch.setenv("PATH", os.path.dirname(sys.executable) + os.pathsep + os.environ["PATH"])
    assert check_secrets.main() == 0
    out = capsys.readouterr().out
    assert out.startswith("secretos: ") and ", 0 nuevos, " in out


def test_check_secrets_main_clean_tree_passes(secrets_root, capsys):
    (secrets_root / "ok.py").write_text("x = 1\n", encoding="utf-8")
    assert check_secrets.main() == 0
    assert capsys.readouterr().out == "secretos: 1 archivos, 0 nuevos, 0 en línea base\n"


def test_check_secrets_main_fails_on_a_new_secret(secrets_root, capsys):
    (secrets_root / "cred.py").write_text(f'k = "{_fake_aws_key()}"\n', encoding="utf-8")
    assert check_secrets.main() == 1
    out = capsys.readouterr().out
    assert "  ✗ cred.py:1 AWS Access Key\n" in out
    assert out.splitlines()[-1] == "secretos: 1 archivos, 1 nuevos, 0 en línea base"


def test_check_secrets_main_accepts_a_secret_in_the_baseline(secrets_root, capsys):
    (secrets_root / "cred.py").write_text(f'k = "{_fake_aws_key()}"\n', encoding="utf-8")
    baseline = {"results": {"cred.py": [{"type": "AWS Access Key", "hashed_secret": _sha1(_fake_aws_key()), "line_number": 1}]}}
    (secrets_root / ".secrets.baseline").write_text(json.dumps(baseline), encoding="utf-8")
    assert check_secrets.main() == 0
    assert capsys.readouterr().out == "secretos: 1 archivos, 0 nuevos, 1 en línea base\n"


def test_check_secrets_baseline_entry_is_per_file(secrets_root, capsys):
    """La misma clave en otro archivo es un hallazgo nuevo: la línea base no es global."""
    (secrets_root / "otro.py").write_text(f'k = "{_fake_aws_key()}"\n', encoding="utf-8")
    baseline = {"results": {"cred.py": [{"type": "AWS Access Key", "hashed_secret": _sha1(_fake_aws_key()), "line_number": 1}]}}
    (secrets_root / ".secrets.baseline").write_text(json.dumps(baseline), encoding="utf-8")
    assert check_secrets.main() == 1
    assert "  ✗ otro.py:1 AWS Access Key\n" in capsys.readouterr().out


def test_check_secrets_baseline_entry_is_per_secret_value(secrets_root, capsys):
    (secrets_root / "cred.py").write_text(f'k = "{_fake_aws_key()}"\n', encoding="utf-8")
    baseline = {"results": {"cred.py": [{"type": "AWS Access Key", "hashed_secret": _sha1("otro valor"), "line_number": 1}]}}
    (secrets_root / ".secrets.baseline").write_text(json.dumps(baseline), encoding="utf-8")
    assert check_secrets.main() == 1
    capsys.readouterr()


@pytest.mark.parametrize(("rel", "scanned"), [
    ("cred.py", True), ("sub/dir/cred.md", True), (".env.local", True), (".env", True), ("cred.txt", True),
    (".venv/cred.py", False), (".git/cred.py", False), ("gate-report/cred.md", False), ("graphify-out/cred.json", False),
    ("__pycache__/cred.py", False), ("cred.bin", False), ("cred", False),
])
def test_check_secrets_scans_only_known_extensions_outside_skipped_dirs(secrets_root, capsys, rel, scanned):
    path = secrets_root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'k = "{_fake_aws_key()}"\n', encoding="utf-8")
    assert check_secrets.main() == (1 if scanned else 0)
    out = capsys.readouterr().out
    assert out.splitlines()[-1] == f"secretos: {int(scanned)} archivos, {int(scanned)} nuevos, 0 en línea base"


def test_check_secrets_never_scans_the_baseline_itself(secrets_root, capsys):
    (secrets_root / ".secrets.baseline").write_text(json.dumps({"results": {}, "x": _fake_aws_key()}), encoding="utf-8")
    assert check_secrets.main() == 0
    assert capsys.readouterr().out == "secretos: 0 archivos, 0 nuevos, 0 en línea base\n"


# ------------------------------------------------------------ scorecard.py

@pytest.mark.parametrize(("value", "expected"), [
    (0.966, "0,966"), (5.18, "5,18"), (0.0, "0,0"), (79, "79"), ("sí", "sí"), ("n/d", "n/d"), (None, "None"), (True, "True"),
])
def test_scorecard_cell_uses_decimal_comma_only_for_floats(value, expected):
    assert scorecard._cell(value) == expected


def test_scorecard_render_shows_only_the_last_measurement():
    data = {"v0.5": {"m": {"tests_ok": 111, "contraste_acento": 4.3}}, "v1.0": {"m": {"tests_ok": 222, "contraste_acento": 5.18}}}
    text = scorecard.render(data)
    assert text.startswith("# Tarjeta de puntaje\n\n")
    assert "| Tests que pasan | 222 | todos |\n" in text
    assert "| Contraste del color de acento sobre blanco (AA ≥ 4,5) | 5,18 | ≥ 4,5 |\n" in text
    assert "111" not in text and "4,3" not in text


def test_scorecard_render_fills_missing_metrics_with_a_dash_and_lists_every_metric():
    text = scorecard.render({"v1": {"m": {"mcp_tools": 12}}})
    lines = text.splitlines()
    table = [ln for ln in lines if ln.startswith("|")]
    assert table[:2] == ["| Qué se mide | Hoy | Meta |", "|---|---|---|"]
    assert len(table) == 2 + 14
    assert "| Tools del MCP | 12 | — |" in table
    assert "| Tests que pasan | — | todos |" in table
    assert text.endswith("\n")


def test_scorecard_capacidades_on_the_kit():
    assert scorecard.capacidades() == {"cond_min": 0.966, "mcp_tools": 12}


def test_scorecard_capacidades_without_gold_file_only_counts_tools(monkeypatch, tmp_path):
    monkeypatch.setattr(scorecard, "ROOT", tmp_path)
    assert scorecard.capacidades() == {"mcp_tools": 12}


def test_scorecard_capacidades_skips_conditions_when_the_module_is_missing(monkeypatch):
    monkeypatch.setitem(sys.modules, "zonaprop.conditions", None)   # import falla como en una versión vieja
    assert scorecard.capacidades() == {"mcp_tools": 12}


def test_scorecard_capacidades_reports_unknown_tool_count(monkeypatch):
    from zonaprop import mcp_server
    monkeypatch.setattr(mcp_server, "mcp", types.SimpleNamespace())
    assert scorecard.capacidades()["mcp_tools"] == "n/d"


def test_scorecard_motor_on_the_real_traps(tmp_path):
    assert scorecard.motor(tmp_path) == {"trampas_sin_marcar": 0, "control_marcado": 0, "informa_cobertura": "sí"}


def _traps_with(tmp_path, monkeypatch, edit):
    rows = [json.loads(line) for line in scorecard.TRAMPAS.read_text(encoding="utf-8").splitlines()]
    edit({r["caso"]: r for r in rows})
    path = tmp_path / "trampas.jsonl"
    _write_jsonl(path, rows)
    monkeypatch.setattr(scorecard, "TRAMPAS", path)


def test_scorecard_motor_counts_a_trap_whose_flag_is_missing(tmp_path, monkeypatch):
    _traps_with(tmp_path, monkeypatch, lambda by: by["expensas_1_peso"].update(espera="flag:sin_expensas"))
    assert scorecard.motor(tmp_path)["trampas_sin_marcar"] == 1


def test_scorecard_motor_counts_a_skip_that_is_not_skipped(tmp_path, monkeypatch):
    _traps_with(tmp_path, monkeypatch, lambda by: by["control_bueno"].update(espera="skip:not_requested"))
    assert scorecard.motor(tmp_path)["trampas_sin_marcar"] == 1


def test_scorecard_motor_counts_a_skip_that_was_really_skipped_as_not_missed(tmp_path, monkeypatch):
    # habitaciones_por_pax se descarta (item None): con espera "skip:" no es una trampa sin marcar
    assert scorecard.motor(tmp_path)["trampas_sin_marcar"] == 0


def test_scorecard_motor_counts_a_healthy_control_that_got_dropped_or_flagged(tmp_path, monkeypatch):
    def edit(by):
        by["habitaciones_por_pax"].update(caso="control_descartado", espera=None)   # se descarta: control marcado
        by["expensas_1_peso"].update(caso="control_con_flag", espera=None)          # sale con flag: control marcado
    _traps_with(tmp_path, monkeypatch, edit)
    assert scorecard.motor(tmp_path)["control_marcado"] == 2


def test_scorecard_excel_without_soffice_is_not_available(monkeypatch, tmp_path):
    monkeypatch.setattr(scorecard.shutil, "which", lambda _name: None)
    assert scorecard.excel(tmp_path / "x.xlsx", tmp_path) == {"oport_excel": "n/d"}


# --------------------------------------------------------- build_examples.py

def _raw_item(**over):
    item = {
        "id": "900001", "url": "https://www.zonaprop.com.ar/propiedades/-900001.html",
        "title": "Depto", "description": "Escribile a @inmo.ejemplo por consultas",
        "contact": {"agencyName": "Inmobiliaria Falsa SA", "publisherId": "777", "whatsapp": "5491155550199"},
        "location": {"address": "Calle Falsa 1234", "latitude": -34.123456, "longitude": -58.654321},
    }
    item.update(over)
    return item


def test_anonymize_removes_every_identifier_it_promises_to():
    raw = _raw_item()
    out = build_examples.anonymize([raw])
    blob = json.dumps(out, ensure_ascii=False)
    for leaked in ("Inmobiliaria Falsa", "777", "5491155550199", "@inmo", "1234", "34.123456", "58.654321"):
        assert leaked not in blob, leaked
    assert out[0]["contact"] == {"agencyName": "Anunciante 1", "publisherId": None, "whatsapp": None}
    assert out[0]["description"] == "Escribile a @… por consultas"
    assert out[0]["location"] == {"address": "Calle Falsa 1200", "latitude": -34.123, "longitude": -58.654}


def test_anonymize_numbers_publishers_in_order_and_reuses_the_number_for_the_same_one():
    items = [_raw_item(id=str(i), contact={"agencyName": name, "publisherId": "1", "whatsapp": "1"})
             for i, name in enumerate(["Inmo A", "Inmo B", "Inmo A", None, "Inmo B"])]
    got = [it["contact"]["agencyName"] for it in build_examples.anonymize(items)]
    assert got == ["Anunciante 1", "Anunciante 2", "Anunciante 1", "Anunciante 3", "Anunciante 2"]


@pytest.mark.parametrize(("address", "expected"), [
    ("Calle Falsa 1234", "Calle Falsa 1200"), ("Av. Cabildo 99", "Av. Cabildo 99"), ("Calle 100", "Calle 100"),
    ("Calle 101", "Calle 100"), ("Calle 12345", "Calle 12300"), ("Entre 1050 y 2099", "Entre 1000 y 2000"),
    ("", None), (None, None),
])
def test_anonymize_rounds_street_heights_down_to_the_hundred(address, expected):
    item = _raw_item(location={"address": address, "latitude": None, "longitude": None})
    assert build_examples.anonymize([item])[0]["location"]["address"] == expected


def test_anonymize_only_rounds_float_coordinates_and_tolerates_missing_description():
    item = _raw_item(location={"address": "X", "latitude": 5, "longitude": None}, description=None)
    out = build_examples.anonymize([item])[0]
    assert out["location"]["latitude"] == 5 and out["location"]["longitude"] is None
    assert out["description"] == ""


def test_anonymize_scrubs_every_handle_in_the_description():
    item = _raw_item(description="@a_b.c y también @otra.cuenta, no @x")
    assert build_examples.anonymize([item])[0]["description"] == "@… y también @…, no @x"


def test_anonymize_scrubs_handles_in_the_title_too():
    item = _raw_item(title="Depto luminoso, consultas @inmo.ejemplo")
    assert "@inmo" not in build_examples.anonymize([item])[0]["title"]


def test_anonymize_on_the_test_corpus_leaves_no_exact_address_nor_contact():
    sys.path.insert(0, str(KIT / "tests"))
    try:
        from salidas_corpus import corpus_items
    finally:
        sys.path.remove(str(KIT / "tests"))
    items = build_examples.anonymize(corpus_items(with_extras=False))
    assert len(items) == 264
    assert {it["contact"]["agencyName"] for it in items} <= {f"Anunciante {n}" for n in range(1, 265)}
    assert all(it["contact"]["whatsapp"] is None and it["contact"]["publisherId"] is None for it in items)
    assert all(not any(int(n) % 100 for n in build_examples.ALTURA.findall(it["location"]["address"] or "")) for it in items)
    assert all(round(it["location"][k], 3) == it["location"][k] for it in items for k in ("latitude", "longitude")
               if isinstance(it["location"][k], float))
    assert not any(build_examples.HANDLE.search(it["description"] or "") and "@…" not in it["description"] for it in items)


def _file_digests(folder):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.iterdir())}


def test_build_writes_the_excel_and_the_dashboard_only_in_the_given_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("ZP_GOOGLE_MAPS_KEY", "CLAVE-DE-PRUEBA")
    before = _file_digests(KIT / "examples" / "salidas")
    out = tmp_path / "salidas"
    xlsx, page = build_examples.build(out)
    assert (xlsx, page) == (out / "ejemplo_seguimiento.xlsx", out / "ejemplo_dashboard.html")
    assert sorted(p.name for p in out.iterdir()) == ["ejemplo_dashboard.html", "ejemplo_seguimiento.xlsx"]
    assert load_workbook(xlsx)["Avisos"].max_row == 265   # encabezado + 264 avisos
    html = page.read_text(encoding="utf-8")
    assert "Ejemplo · alquiler 2 ambientes · belgrano+300m (datos anonimizados)" in html
    assert "CLAVE-DE-PRUEBA" not in html   # clave "" = nunca va al repo aunque la variable esté seteada
    assert _file_digests(KIT / "examples" / "salidas") == before


def test_build_overwrites_a_previous_excel(tmp_path):
    out = tmp_path / "salidas"
    out.mkdir()
    (out / "ejemplo_seguimiento.xlsx").write_bytes(b"viejo")
    xlsx, _page = build_examples.build(out)
    assert load_workbook(xlsx)["Avisos"].max_row == 265


def test_build_examples_main_prints_the_two_paths(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(build_examples, "build", lambda: (tmp_path / "a.xlsx", tmp_path / "b.html"))
    build_examples.main()
    assert capsys.readouterr().out == f"{tmp_path / 'a.xlsx'}\n{tmp_path / 'b.html'}\n"


# ------------------------------------------------------------ measure_geo.py

def _geo_row(rid, lat, lon, addr="Calle Demo 100"):
    return {"id": rid, "lat": lat, "lon": lon, "addr": addr}


def test_measure_geo_classifies_inside_outside_and_missing_coordinates():
    rows = [
        _geo_row("in", -34.5627, -58.4565),          # plaza Belgrano
        _geo_row("sin", None, None),
        _geo_row("sn", -34.6037, -58.3816),          # Obelisco: San Nicolás, a más de 1 km
        _geo_row("gba", -34.72, -58.25),             # fuera de CABA
    ]
    m = measure_geo.measure(rows, "belgrano")
    assert (m["barrio"], m["total"], m["sin_coordenadas"], m["dentro"], m["fuera"]) == ("Belgrano", 4, 1, 1, 2)
    assert m["fuera_por_distancia"] == {"0–100 m": 0, "100–300 m": 0, "300–1000 m": 0, ">1000 m": 2}
    assert m["fuera_por_barrio_oficial"] == {"San Nicolas": 1, "fuera de CABA": 1}
    assert [e["id"] for e in m["fuera_ejemplos"]] == ["gba", "sn"]   # el más lejano primero
    assert m["fuera_ejemplos"][0]["barrio"] is None and m["fuera_ejemplos"][0]["addr"] == "Calle Demo 100"


@pytest.mark.parametrize(("distance", "bucket"), [
    (0.0, "0–100 m"), (100.0, "0–100 m"), (100.1, "100–300 m"), (300.0, "100–300 m"), (300.1, "300–1000 m"),
    (1000.0, "300–1000 m"), (1000.1, ">1000 m"), (50000.0, ">1000 m"),
])
def test_measure_geo_distance_buckets_are_closed_on_the_upper_bound(monkeypatch, distance, bucket):
    monkeypatch.setattr(measure_geo, "locate", lambda *_a: {"inside": False, "distance_m": distance, "barrio": "Palermo"})
    m = measure_geo.measure([_geo_row("x", 1.0, 1.0)], "belgrano")
    assert m["fuera_por_distancia"][bucket] == 1 and sum(m["fuera_por_distancia"].values()) == 1


def test_measure_geo_uses_the_requested_barrio_and_falls_back_to_the_given_name(monkeypatch):
    plaza_italia = [_geo_row("p", -34.5808, -58.4207)]
    assert measure_geo.measure(plaza_italia, "palermo")["dentro"] == 1
    assert measure_geo.measure(plaza_italia, "belgrano")["fuera"] == 1
    monkeypatch.setattr(measure_geo, "area_from_spec", lambda _spec: types.SimpleNamespace(barrios=[]))
    assert measure_geo.measure([], "zona-rara")["barrio"] == "zona-rara"


def _geo_summary(**over):
    base = {"barrio": "Belgrano", "total": 10, "sin_coordenadas": 2, "dentro": 6, "fuera": 2,
            "fuera_por_distancia": {"0–100 m": 1, "100–300 m": 1, "300–1000 m": 0, ">1000 m": 0},
            "fuera_por_barrio_oficial": {"Palermo": 2}, "fuera_ejemplos": []}
    return {**base, **over}


def test_measure_geo_report_formats_counts_and_percentages():
    far = {"id": "7", "distance_m": 150.4, "barrio": "Palermo", "addr": "Calle 1"}
    text = measure_geo.report(_geo_summary(fuera_ejemplos=[far]))
    lines = text.splitlines()
    assert lines[0] == "Avisos cargados como Belgrano: 10 (2 sin coordenadas, 8 con)"
    assert lines[1] == "  dentro del polígono oficial: 6 (75.0 %)"
    assert lines[2] == "  fuera:                       2 (25.0 %)"
    assert "    0–100 m     1" in lines and "    Palermo            2" in lines
    assert lines[-2] == "    7      150 m  Palermo        Calle 1"
    assert lines[-1].startswith("Nota: mide sólo avisos etiquetados")


def test_measure_geo_report_without_coordinates_uses_a_dash_and_omits_examples():
    text = measure_geo.report(_geo_summary(total=3, sin_coordenadas=3, dentro=0, fuera=0, fuera_por_barrio_oficial={}))
    assert "  dentro del polígono oficial: 0 (-)" in text
    assert "los más lejanos" not in text


def test_measure_geo_report_lists_at_most_five_far_examples():
    examples = [{"id": str(i), "distance_m": 1000.0 - i, "barrio": None, "addr": None} for i in range(8)]
    text = measure_geo.report(_geo_summary(fuera_ejemplos=examples))
    far = text.split("los más lejanos:\n")[1].splitlines()[:-1]
    assert [ln.split()[0] for ln in far] == ["0", "1", "2", "3", "4"]
    assert far[0] == "    0     1000 m  -              "


def test_measure_geo_main_on_the_kit_corpus(capsys):
    assert measure_geo.main([]) == 0
    out = capsys.readouterr().out
    assert "Avisos cargados como Belgrano: 264 (12 sin coordenadas, 252 con)" in out
    assert "  dentro del polígono oficial: 180 (71.4 %)" in out
    assert "  fuera:                       72 (28.6 %)" in out


def test_measure_geo_main_json_totals(capsys):
    assert measure_geo.main(["--json"]) == 0
    m = json.loads(capsys.readouterr().out)
    assert (m["total"], m["sin_coordenadas"], m["dentro"], m["fuera"]) == (264, 12, 180, 72)
    assert m["fuera_por_distancia"] == {"0–100 m": 19, "100–300 m": 21, "300–1000 m": 25, ">1000 m": 7}
    assert sum(m["fuera_por_barrio_oficial"].values()) == 72


def test_measure_geo_main_with_a_custom_corpus_skips_blank_lines(tmp_path, capsys):
    path = tmp_path / "c.jsonl"
    path.write_text(json.dumps(_geo_row("p", -34.5808, -58.4207)) + "\n\n   \n" + json.dumps(_geo_row("q", None, None)) + "\n",
                    encoding="utf-8")
    assert measure_geo.main([str(path), "--barrio", "palermo", "--json"]) == 0
    m = json.loads(capsys.readouterr().out)
    assert (m["barrio"], m["total"], m["dentro"], m["sin_coordenadas"]) == ("Palermo", 2, 1, 1)


# ------------------------------------------------------ measure_attributes.py

def test_measure_attributes_load_skips_blank_lines(tmp_path):
    path = tmp_path / "c.jsonl"
    path.write_text('{"id": "1"}\n\n  \n{"id": "2"}\n', encoding="utf-8")
    assert measure_attributes.load(path) == [{"id": "1"}, {"id": "2"}]


@pytest.mark.parametrize(("row", "expected"), [
    ({"title": "Depto", "desc": "Luminoso"}, "Depto. Luminoso"),
    ({"title": None, "desc": "Solo desc"}, ". Solo desc"),
    ({"desc": None}, ". "),
    ({}, ". "),
])
def test_measure_attributes_listing_text(row, expected):
    assert measure_attributes.listing_text(row) == expected


def _att(value):
    return {"balcon": {"value": value, "evidence": f"ev-{value}"}}


def test_measure_attributes_table_crosses_text_value_with_the_site_flag():
    rows = [{"id": "1", "site": {"balcon": True}}, {"id": "2", "site": {"balcon": False}}, {"id": "3", "site": {}},
            {"id": "4", "site": {"balcon": True}}]
    results = [_att("si"), _att("si"), _att("no"), _att("?")]
    assert measure_attributes.table(rows, results, "balcon", "balcon") == {
        ("si", True): 1, ("si", False): 1, ("no", True): 0, ("no", False): 1, ("?", True): 1, ("?", False): 0}


def test_measure_attributes_table_refuses_rows_and_results_of_different_length():
    with pytest.raises(ValueError, match="zip"):
        measure_attributes.table([{"site": {}}], [], "balcon", "balcon")


def test_measure_attributes_print_table_layout(capsys):
    counts = {("si", True): 3, ("si", False): 1, ("no", True): 0, ("no", False): 2, ("?", True): 5, ("?", False): 7}
    measure_attributes.print_table("balcon", counts)
    assert capsys.readouterr().out.splitlines() == [
        "", "## balcon", "   texto |  dentro |   fuera |  total",
        "      si |       3 |       1 |      4", "      no |       0 |       2 |      2", "       ? |       5 |       7 |     12"]


def test_measure_attributes_print_examples_filters_by_value_site_and_limit(capsys):
    rows = [{"id": str(i), "site": {"balcon": i % 2 == 0}} for i in range(6)]
    results = [_att("si") for _ in rows]
    measure_attributes.print_examples(rows, results, "balcon", "balcon", "si", False, 2, "titulo")
    assert capsys.readouterr().out.splitlines() == ["  titulo: 3", "    - 1: ev-si", "    - 3: ev-si"]
    measure_attributes.print_examples(rows, results, "balcon", "balcon", "no", True, 2, "nada")
    assert capsys.readouterr().out == "  nada: 0\n"


def test_measure_attributes_main_on_the_kit_corpus(capsys):
    assert measure_attributes.main(["--attr", "balcon", "--examples", "0"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("264 avisos clasificados en ") and out.splitlines()[0].endswith("s (sin `site`)")
    assert out.splitlines()[1:] == [
        "", "## balcon", "   texto |  dentro |   fuera |  total",
        "      si |     143 |       1 |    144", "      no |       0 |       2 |      2", "       ? |      40 |      78 |    118",
        "  texto dice sí, el sitio lo dejó afuera: 1", "  texto dice no, el sitio lo incluyó: 0"]


def test_measure_attributes_main_measures_every_attribute_by_default(capsys):
    assert measure_attributes.main(["--examples", "0"]) == 0
    out = capsys.readouterr().out
    assert [ln for ln in out.splitlines() if ln.startswith("## ")] == [
        "## balcon", "## mascotas", "## aire", "## cochera", "## dueno_directo"]


def test_measure_attributes_main_prints_evidence_examples_from_a_custom_corpus(tmp_path, capsys):
    path = tmp_path / "c.jsonl"
    _write_jsonl(path, [
        {"id": "1", "title": "Departamento con balcón", "desc": "Luminoso.", "site": {"balcon": False}},
        {"id": "2", "title": "Departamento", "desc": "Sin balcón.", "site": {"balcon": True}},
        {"id": "3", "title": "Departamento", "desc": "Nada especial.", "site": {}},
    ])
    assert measure_attributes.main([str(path), "--attr", "balcon", "--examples", "5"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("3 avisos clasificados en ")
    assert "  texto dice sí, el sitio lo dejó afuera: 1" in lines
    assert "  texto dice no, el sitio lo incluyó: 1" in lines
    assert any(ln.startswith("    - 1: ") and "balc" in ln.lower() for ln in lines)
    assert any(ln.startswith("    - 2: ") and "balc" in ln.lower() for ln in lines)
