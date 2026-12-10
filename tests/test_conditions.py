"""Extractor de condiciones del alquiler: casos escritos a mano. La medición contra avisos reales está en
test_conditions_gold.py."""
import time
from datetime import date

import pytest

from zonaprop.conditions import extract

REF = date(2026, 11, 26)


@pytest.mark.parametrize(("text", "expected"), [
    ("Ajuste trimestral por ICL.", {"ajuste_indice": "ICL", "ajuste_meses": 3}),
    ("Actualización cuatrimestral según IPC", {"ajuste_indice": "IPC", "ajuste_meses": 4}),
    ("Aumentos cada 3 meses por IPC.", {"ajuste_indice": "IPC", "ajuste_meses": 3}),
    ("Se ajusta cada seis meses con índice Casa Propia", {"ajuste_indice": "CASA_PROPIA", "ajuste_meses": 6}),
    ("Ajustes semestrales", {"ajuste_meses": 6}),
    ("Contrato por 2 años. Un mes de depósito.", {"contrato_meses": 24, "deposito_meses": 1.0}),
    ("Contrato a 36 meses, depósito: 2 meses", {"contrato_meses": 36, "deposito_meses": 2.0}),
    ("Alquiler por 2 años, amoblado", {"contrato_meses": 24}),
    ("Mes de adelanto y mes y medio de depósito", {"deposito_meses": 1.5}),
    ("Ingreso con mes de adelanto + mes de depósito", {"deposito_meses": 1.0}),
    ("SIN DEPÓSITO", {"deposito_meses": 0.0}),
    ("Disponible desde Febrero 2027.", {"disponible": "2027-02"}),
    ("Disponible a partir de enero", {"disponible": "2027-01"}),
    ("Se entrega a partir del 15/12", {"disponible": "2026-12"}),
    ("Entrega inmediata!", {"disponible": "inmediata"}),
    ("Departamento piso 12 sobre Av Congreso, por ascensor", {"piso": 12, "ascensor": "si"}),
    ("4° piso al frente, sin ascensor", {"piso": 4, "ascensor": "no", "orientacion": "frente"}),
    ("Tercer piso por escalera, contrafrente", {"piso": 3, "ascensor": "no", "orientacion": "contrafrente"}),
    ("PB interno con patio", {"piso": 0, "orientacion": "interno"}),
    ("2 ambientes al frente y contrafrente", {"orientacion": "frente"}),
])
def test_extracts_what_the_text_states(text, expected):
    got = extract(text, REF)
    assert {k: got.get(k) for k in expected} == expected
    assert set(got["evidence"]) >= set(expected) and all(ev.lower() in text.lower() for ev in got["evidence"].values())


def test_guarantees_and_negations():
    got = extract("Requisitos: garantía propietaria de CABA o seguro de caución, y recibos de sueldo.", REF)
    assert got["garantia"] == ["propietaria", "caucion", "recibos"] and "garantia" in got["evidence"]
    assert extract("Garantía propietaria. No se acepta seguro de caución.", REF)["garantia"] == ["propietaria"]
    assert extract("Se toma Finaer o aval bancario", REF)["garantia"] == ["otra"]
    assert extract("Luminoso, con balcón", REF) == {"garantia": [], "evidence": {}}


@pytest.mark.parametrize(("text", "expected"), [
    # variantes que la segunda muestra etiquetada mostró que se perdían (docs/TECNICO.md § condiciones)
    ("1 mes deposito, Gtiacaba o seguro Caucion", ["propietaria", "caucion"]),
    ("Requisitos: garante con propiedad en caba. Alternativamente, seguro de caución", ["propietaria", "caucion"]),
    ("Titulo de propiedad de la garantía o seguro de caución", ["propietaria", "caucion"]),
    ("Requisitos: seguro de canción y recibos de sueldo", ["caucion", "recibos"]),
    ("Presentar ingresos acorde alquiler", ["recibos"]),
    ("Ingresos dupliquen valor. Demostracion de haberes", ["recibos"]),
    ("Garantía propietaria o seguro de afianzadoras", ["propietaria", "otra"]),
    ("Requisitos: garantias de fianzar", ["otra"]),
    ("Garantía propietaria. No acepta seguro de caución ni garantía bancaria", ["propietaria"]),
    ("No se aceptan fianzas ni seguros de caución. Garantía de CABA", ["propietaria"]),
    ("Se entrega con título de propiedad perfecto", []),
    # "ingresos" a secas no alcanza: también son los pagos para entrar (falló 2 veces en la tercera muestra)
    ("Garantía: Seguro de Caución. Ingresos / Pagos iniciales: 1 mes de adelanto", ["caucion"]),
    ("Se requiere fianza o caución. No se acepta garantía propietaria", ["caucion", "otra"]),
    ("Propiedad en garantía o seguro de Caución", ["propietaria", "caucion"]),
    ("Seguro de caución. Recibos que tripliquen el valor del alquiler", ["caucion", "recibos"]),
])
def test_guarantee_variants(text, expected):
    assert extract(text, REF)["garantia"] == expected


@pytest.mark.parametrize(("text", "expected"), [
    ("Departamento de 2 ambientes al frente de 42 m2", "frente"),
    ("Departamento 3 ambientes frente con amplio balcon", "frente"),
    ("Departamento al frente de la plaza", None),
    ("3 ambientes frente a la estación", None),
    ("Muy luminoso a pulmón", "interno"),
    ("Dormitorio con balcón interno", None),
    ("Unidad con jardín al contrafrente", None),
    ("Living al contrafrente", "contrafrente"),
    ("5.º piso al contra-frente, con vista al pulmón de manzana", "contrafrente"),
    ("2 ambientes con patio al frente", None),
])
def test_orientation_variants(text, expected):
    assert extract(text, REF).get("orientacion") == expected


@pytest.mark.parametrize("text", [
    "Pisos de madera en todo el departamento", "Edificio de 12 pisos con amenities", "Frente a la plaza Barrancas",
    "Piso alto con vista abierta", "Dos ambientes de 45 m2", "Cocina con desayunador para 2 personas",
    "A 3 cuadras del subte y 2 meses de la inauguración", "Expensas: 2 meses bonificados", None, "",
])
def test_does_not_invent_conditions(text):
    assert extract(text, REF) == {"garantia": [], "evidence": {}}


@pytest.mark.parametrize("text", [
    "ajuste " + "a " * 50_000 + "contrato " * 5_000 + "disponible " * 5_000,
    "seguro de caución" + "." * 40,                 # caso del review: 30 puntos no terminaban en 30 s
    "caucion.... " * 300,
    "seguro de caución " + "a.b. " * 2_000 + "finaer",
    "ajuste" + " " * 20_000 + "trimestral",         # espacios en blanco sin colapsar
    "deposito " * 3_000 + "piso " * 3_000 + "garantia " * 3_000,
    "no " * 3_000 + "ni garantia " * 3_000 + "titulo de propiedad " * 2_000 + "al frente de " * 2_000,
    "gtia" * 5_000,                                 # pegado sin espacios: con `\s*` tras el ancla era cuadrático
], ids=["palabras", "puntos", "caucion-repetida", "siglas", "espacios", "anclas", "reglas-v1", "pegado"])
def test_hostile_text_is_bounded(text):
    start = time.perf_counter()
    extract(text, REF)
    assert time.perf_counter() - start < 1.0
