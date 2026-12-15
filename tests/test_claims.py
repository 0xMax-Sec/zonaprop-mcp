"""Cada número que el proyecto publica (README, docs/SCORECARD.md, CHANGELOG) se recalcula acá con el código real.

Si cambia el código sin actualizar el texto, o el texto sin el código, falla un test que dice qué frase quedó vieja.
Lo que no se puede recalcular sin red ni etiquetas nuevas (la precisión de las condiciones en avisos que el extractor
nunca vio) sólo se controla contra el documento donde se midió: ver test_readme_heldout_range_*.
Los números de los tests de navegador (celular 390 px) los fija tests/test_dashboard.py.
"""
import json
import re
import sys
from pathlib import Path

import pytest
from openpyxl import load_workbook

from zonaprop.tracker import COLUMNS, DEAL_MAX

KIT = Path(__file__).resolve().parents[1]
FIX = Path(__file__).parent / "fixtures"
sys.path.insert(0, str(KIT / "scripts"))

import build_examples  # noqa: E402  (vive en scripts/, se agrega al path arriba)
import measure_geo  # noqa: E402
import scorecard  # noqa: E402

README = (KIT / "README.md").read_text(encoding="utf-8")
CARD = (KIT / "docs" / "SCORECARD.md").read_text(encoding="utf-8")
TECNICO = (KIT / "docs" / "TECNICO.md").read_text(encoding="utf-8")
CHANGELOG = (KIT / "CHANGELOG.md").read_text(encoding="utf-8")
HEADERS = {key: header for key, header, _ in COLUMNS}


def _jsonl(name):
    return [json.loads(line) for line in (FIX / name).read_text(encoding="utf-8").splitlines() if line.strip()]


def _num(text):
    """'26,6' -> 26.6 (coma decimal, como en los textos)."""
    return float(text.replace(",", "."))


def _phrase(source, label, pattern):
    """Los grupos de `pattern` dentro de `source`; si la frase no está, el assert dice cuál buscar."""
    m = re.search(pattern, source)
    assert m, f"{label}: la frase que cita este número ya no existe o cambió de forma ({pattern})"
    return m.groups()


def _card_value(metric):
    """El valor de la columna 'Hoy' de la fila de docs/SCORECARD.md cuya descripción es `metric`."""
    (value,) = _phrase(CARD, f"docs/SCORECARD.md '{metric}'", rf"\| {re.escape(metric)} \| ([^|]+?) \|")
    return value


@pytest.fixture(scope="module")
def example(tmp_path_factory):
    """El Excel y el dashboard de ejemplo, construidos con el código real (los mismos de scripts/scorecard.py)."""
    xlsx, page = build_examples.build(tmp_path_factory.mktemp("salidas"))
    return xlsx, page


# ---- 264 avisos etiquetados -----------------------------------------------------------------------------
def test_labeled_corpus_has_exactly_264_listings_and_readme_says_so():
    corpus, attrs, conds = (_jsonl(n) for n in ("corpus_belgrano_2amb.jsonl", "gold_attributes.jsonl", "gold_conditions.jsonl"))
    ids = {r["id"] for r in corpus}
    assert len(corpus) == len(ids) == 264 and {g["id"] for g in attrs} == {g["id"] for g in conds} == ids
    (stated,) = _phrase(README, "README: atributos", r"sobre (\d+) avisos reales etiquetados a mano")
    assert int(stated) == len(ids), f"README dice {stated} avisos etiquetados y el corpus tiene {len(ids)}"
    assert f"corpus de {len(ids)} avisos" in CARD, "docs/SCORECARD.md: 'corpus de N avisos' quedó desactualizado"


# ---- condiciones del alquiler ---------------------------------------------------------------------------
def test_scorecard_worst_condition_field_and_mcp_tools_are_recomputed():
    cap = scorecard.capacidades()
    assert cap["cond_min"] == 0.966 and cap["mcp_tools"] == 12
    assert _card_value("Condiciones del alquiler: peor campo contra los 264 etiquetados") == scorecard._cell(cap["cond_min"])
    assert _card_value("Tools del MCP") == str(cap["mcp_tools"])


def test_readme_heldout_range_matches_the_measurement_in_tecnico():
    """El 95,3-100 % sale de dos muestras de 150 avisos que no están en el repo: no se recalcula, se cruza con el doc.

    Vale lo último medido de cada campo: la 2ª muestra, y la 3ª para garantías y orientación (que reemplaza a la 2ª).
    """
    second = TECNICO[TECNICO.index("Contra una muestra nueva"):TECNICO.index("Contra una tercera muestra")]
    third = TECNICO[TECNICO.index("Contra una tercera muestra"):TECNICO.index("Cómo leer esos números")]
    labels = ("índice de ajuste", "frecuencia", "ascensor", "depósito", "disponibilidad", "contrato", "piso",
              "orientación", "garantías")
    latest = {f: _num(_phrase(second, f"docs/TECNICO.md 2ª muestra '{f}'", rf"{f} (\d+(?:,\d)?) %")[0]) for f in labels}
    both = _phrase(third, "docs/TECNICO.md 3ª muestra", r"\*\*garantías (\d+,\d) % y orientación (\d+,\d) %\*\*")
    latest["garantías"], latest["orientación"] = _num(both[0]), _num(both[1])
    lo, hi = _phrase(README, "README: condiciones", r"entre (\d+,\d) % y (\d+) % según el campo")
    assert (min(latest.values()), max(latest.values())) == (_num(lo), _num(hi)) == (95.3, 100.0), (
        f"README dice entre {lo} % y {hi} %; docs/TECNICO.md da {min(latest.values())} % y {max(latest.values())} %")


# ---- casos trampa ---------------------------------------------------------------------------------------
def test_seven_real_traps_all_flagged_and_no_healthy_listing_flagged(tmp_path):
    rows = _jsonl("trampas.jsonl")
    assert sum(r["espera"] is not None for r in rows) == 7
    assert sum(r["caso"].startswith("control") for r in rows) == 1
    got = scorecard.motor(tmp_path)
    assert got == {"trampas_sin_marcar": 0, "control_marcado": 0, "informa_cobertura": "sí"}
    (stated,) = _phrase(README, "README: trampas", r"los (\d+) casos trampa reales salen marcados")
    assert int(stated) == 7, f"README dice {stated} casos trampa y trampas.jsonl tiene 7"
    assert "Casos reales dudosos que pasan sin marcar (de 7) | 0 |" in CARD
    assert "Aviso sano marcado o descartado por error | 0 |" in CARD
    assert "La respuesta dice cuántas páginas quedaron sin leer | sí |" in CARD


# ---- 79 oportunidades -----------------------------------------------------------------------------------
def _excel_deals(xlsx):
    """Lo que calculan las fórmulas de 'Vs. Zona (%)' con los valores que trae la hoja (sin LibreOffice)."""
    ws = load_workbook(xlsx)["Avisos"]
    col = {c.value: c.column_letter for c in ws[1]}
    cell = lambda key, r: ws[f"{col[HEADERS[key]]}{r}"].value
    q, zm = col["Precio por m²"], col[HEADERS["zona_med"]]
    assert cell("vs_zona", 2) == f'=IF(OR({zm}2="",{q}2=""),"",{q}2/{zm}2-1)'   # la fórmula que se emula
    assert cell("ppm2", 2) == (f'=IF(AND(ISNUMBER({col[HEADERS["precio"]]}2),ISNUMBER({col[HEADERS["m2"]]}2),'
                               f'N({col[HEADERS["m2"]]}2)>0),{col[HEADERS["precio"]]}2/{col[HEADERS["m2"]]}2,"")')
    deals = 0
    for r in range(2, ws.max_row + 1):
        price, m2, median = cell("precio", r), cell("m2", r), cell("zona_med", r)
        if median and isinstance(price, (int, float)) and isinstance(m2, (int, float)) and m2 > 0:
            deals += price / m2 / median - 1 <= DEAL_MAX
    return deals


def _dashboard_deals(page):
    html = page.read_text(encoding="utf-8")
    data = json.loads(re.search(r'<script type="application/json" id="zp-data">(.*?)</script>', html, re.S).group(1))
    assert data["dealMax"] == DEAL_MAX == -0.10
    return sum(1 for it in data["items"] if it["vz"] is not None and it["vz"] <= data["dealMax"])


def test_excel_and_dashboard_mark_the_same_79_listings(example):
    xlsx, page = example
    assert _excel_deals(xlsx) == _dashboard_deals(page) == 79


def test_79_opportunities_are_the_same_in_readme_and_scorecard():
    (stated,) = _phrase(README, "README: oportunidades", r"marcan los mismos (\d+) avisos")
    assert int(stated) == 79, f"README dice {stated} oportunidades; el Excel y el dashboard marcan 79"
    assert _card_value("Oportunidades que marca el Excel (corpus de 264)") == "79"
    assert _card_value("Oportunidades que marca el dashboard (ARS + USD)") == "79"


# ---- 28,6 % de Belgrano fuera del barrio ----------------------------------------------------------------
def _belgrano():
    m = measure_geo.measure(_jsonl("corpus_belgrano_2amb.jsonl"), "belgrano")
    return m, m["total"] - m["sin_coordenadas"]


def test_belgrano_listings_outside_the_neighborhood_are_recomputed():
    m, con = _belgrano()
    assert (m["total"], con, m["dentro"], m["fuera"]) == (264, 252, 180, 72)
    assert round(100 * m["fuera"] / con, 1) == 28.6


def test_readme_and_changelog_state_the_recomputed_outside_percentage():
    m, con = _belgrano()
    pct, with_coords, total = _phrase(
        README, "README: 'fuera del barrio'", r"\((\d+,\d) % de los (\d+) con coordenadas exactas, sobre (\d+) avisos\)")
    assert (_num(pct), int(with_coords), int(total)) == (round(100 * m["fuera"] / con, 1), con, m["total"])
    assert f'Medido: {m["fuera"]} de {con} avisos cargados como "Belgrano"' in CHANGELOG, (
        "CHANGELOG: la frase 'Medido: N de 252 ... (P %)' quedó desactualizada")


# ---- tarjeta de puntaje: lo que se recalcula sin navegador ----------------------------------------------
def _contrast_on_white(hex_color):
    """Misma cuenta que MOBILE_JS de scripts/scorecard.py (luminancia WCAG contra blanco), redondeada a 2 decimales."""
    c = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in c]
    return round(1.05 / (0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2] + 0.05), 2)


def test_scorecard_dashboard_weight_and_accent_contrast_are_recomputed(example):
    _, page = example
    assert round(page.stat().st_size / 1024) == 499 and _card_value("Peso del dashboard de ejemplo (KB)") == "499"
    accent = re.search(r"--accent:\s*(#[0-9a-fA-F]{6})", page.read_text(encoding="utf-8")).group(1)
    assert _contrast_on_white(accent) == 5.18 >= 4.5
    assert _card_value("Contraste del color de acento sobre blanco (AA ≥ 4,5)") == "5,18"


def test_scorecard_published_values_come_from_the_latest_entry_of_the_json():
    data = json.loads(scorecard.DATA.read_text(encoding="utf-8"))
    last = data[list(data)[-1]]["m"]
    assert last["oport_excel"] == last["oport_dashboard"] == 79
    assert (last["trampas_sin_marcar"], last["control_marcado"], last["cond_min"], last["mcp_tools"]) == (0, 0, 0.966, 12)
