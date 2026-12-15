"""Reglas de los detectores por texto (attributes.py y conditions.py): bordes de cuantificadores, qué evidencia se
devuelve y qué pasa con el texto pegado o hostil. Complementa test_attributes.py / test_conditions.py con casos
cortos donde el resultado cambia si se mueve un borde, una constante o un índice."""
from datetime import date

import pytest

from zonaprop import attributes
from zonaprop.attributes import EVIDENCE_MAX, classify, matches, normalize_text
from zonaprop.conditions import extract

REF = date(2026, 11, 26)


def _cond(text, ref=REF):
    return extract(text, ref)


# ---------------------------------------------------------------------------------------------------------------
# conditions.py
# ---------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("text", "expected"), [
    ("Ajuste cada 1 mes", 1),
    ("Ajuste cada 12 meses", 12),
    ("Ajuste cada 13 meses", None),
    ("Ajuste cada 0 meses", None),
])
def test_adjustment_every_n_months_accepts_1_to_12(text, expected):
    assert _cond(text).get("ajuste_meses") == expected


@pytest.mark.parametrize(("text", "expected"), [
    ("Contrato anual", 12),
    ("Contrato por 5 años", 60),
    ("Contrato por 6 meses", 6),
    ("Contrato por 60 meses", 60),
    ("Contrato por 5 meses", None),
    ("Contrato por 61 meses", None),
    ("Contrato por 6 años", None),
])
def test_contract_length_between_6_and_60_months(text, expected):
    assert _cond(text).get("contrato_meses") == expected


@pytest.mark.parametrize(("text", "expected"), [
    ("1,5 meses de depósito", 1.5),
    ("1.5 meses de depósito", 1.5),
    ("Depósito: 2 meses y medio", 2.5),
    ("6 meses de depósito", 6.0),
    ("7 meses de depósito", None),
    ("Mes y medio de depósito", 1.5),
])
def test_deposit_months(text, expected):
    assert _cond(text).get("deposito_meses") == expected


@pytest.mark.parametrize(("text", "ref", "expected"), [
    ("Disponible setiembre 2027", REF, "2027-09"),
    ("Disponible desde ene 2027", REF, "2027-01"),
    ("Disponible dic 2026", REF, "2026-12"),
    ("Disponible marzo 2030", REF, "2030-03"),            # el año explícito manda sobre el inferido
    ("Disponible a partir del 15/03/2030", REF, "2030-03"),
    ("Disponible a partir del 15/03/30", REF, "2030-03"),
    ("Disponible a partir del 15/01", REF, "2027-01"),
    ("Disponible a partir del 15/12", REF, "2026-12"),
    ("Disponible octubre 2026", REF, "2026-10"),          # con año no se descarta aunque ya pasó
    ("Disponible noviembre", REF, "2026-11"),             # el mes en curso es de este año
    ("Disponible diciembre", date(2020, 6, 1), "2020-12"),  # la fecha de referencia es la que se pasa, no hoy
])
def test_availability_month_and_year(text, ref, expected):
    assert _cond(text, ref).get("disponible") == expected


@pytest.mark.parametrize(("text", "ref", "expected"), [
    ("Disponible a partir del 15/13", REF, None),                      # mes 13 no existe
    ("Disponible a partir del 25 de octubre", REF, None),              # pasó hace 1 mes: no es dato a futuro
    ("Disponible agosto", REF, None),                                  # pasó hace 3 meses (RECENT_MONTHS)
    ("Disponible julio", REF, "2027-07"),                              # hace 4 meses: es el próximo julio
    ("Disponible octubre", date(2027, 1, 10), None),                   # el cálculo cruza el cambio de año
    ("Disponible a partir del 25 de octubre. Entrega inmediata", REF, "inmediata"),
])
def test_availability_past_date_without_year_is_not_future(text, ref, expected):
    assert _cond(text, ref).get("disponible") == expected


def test_availability_without_reference_date_uses_today():
    assert _cond("Disponible desde marzo", None)["disponible"].endswith("-03")


def test_floor_picks_the_mention_that_comes_first_in_the_text():
    assert _cond("Piso 7 con vista. Baulera en 3 piso por escalera")["piso"] == 7


@pytest.mark.parametrize(("text", "expected"), [("Piso 60", 60), ("Piso 61", None)])
def test_floor_upper_bound(text, expected):
    assert _cond(text).get("piso") == expected


def test_guarantee_evidence_is_the_text_that_states_it():
    got = _cond("Requisitos. Garantía propietaria de CABA")
    assert got["evidence"]["garantia"] == "Garantía propietaria"  # la palabra entera, aunque el patrón no exija su final


@pytest.mark.parametrize("text, evidence", [
    ("garantías propietarias en capital", "garantías propietarias"),
    ("Garantia propietariaContrato 24 meses", "Garantia propietaria"),   # renglones pegados
    ("gtia. de propietario", "gtia. de propietario"),
])
def test_guarantee_evidence_shows_the_whole_word(text, evidence):
    got = _cond(text)
    assert got["garantia"] == ["propietaria"] and got["evidence"]["garantia"] == evidence


def test_insurer_named_after_caucion_is_not_another_guarantee():
    got = _cond("Seguro de caución Finaer. Garantía propietaria")
    assert got["garantia"] == ["propietaria", "caucion"]
    # las posiciones siguen alineadas con el original: la evidencia es la frase real
    assert got["evidence"]["garantia"] == "Garantía propietaria"  # la palabra entera, aunque el patrón no exija su final


def test_negated_guarantee_does_not_shift_evidence_of_the_next_one():
    got = _cond("No se aceptan fianzas ni avales. Garantía propietaria")
    assert got["garantia"] == ["propietaria"]
    assert got["evidence"]["garantia"] == "Garantía propietaria"  # la palabra entera, aunque el patrón no exija su final


# ---------------------------------------------------------------------------------------------------------------
# attributes.py: normalización y plegado
# ---------------------------------------------------------------------------------------------------------------

def test_fold_table_covers_exactly_the_documented_ranges():
    table = attributes._build_fold_table()
    assert table[0x00] == " "           # control
    assert table[0xC1] == "a"           # Á
    assert table[0xF1] == "n"           # ñ
    assert table[0x1E00] == "a"         # Ḁ (inicio del bloque latino extendido)
    assert table[0x2000] == " "         # EN QUAD (inicio del bloque de puntuación)
    assert table[0x3000] == " "         # espacio ideográfico
    assert table[0xFEFF] == " " and table[0x200B] == " "
    assert ord("a") not in table        # lo que ya está plegado no se mapea
    assert 0x391 not in table           # Α griega: fuera de los rangos
    assert 0x1F00 not in table          # fin del bloque latino extendido
    assert 0x2070 not in table          # fin del bloque de puntuación


@pytest.mark.parametrize(("char", "expected"), [
    ("\x00", " "), ("\u2028", " "), ("\u00a0", " "),
    ("Á", "a"), ("ñ", "n"), ("Ü", "u"),
    ("Ǆ", "ǆ"),                          # su descomposición da 2 letras: se queda en una sola
])
def test_fold_char_is_one_to_one(char, expected):
    assert attributes._fold_char(char) == expected


def test_unmapped_non_ascii_characters_survive_normalization():
    assert normalize_text("Pago 5€ en 中央 zona") == "pago 5€ en 中央 zona"


def test_dotted_capital_i_folds_to_a_single_letter():
    assert normalize_text("BALCİN") == "balcin"


@pytest.mark.parametrize(("text", "expected"), [
    ("Muy lindo baño acepta mascotas", "si"),                     # "baño" no es una negación pegada
    ("Edificio con ascensorno tiene balcon", "si"),               # pegado a una letra, con "tiene": sin partir
    ("Superficie 45m2no tiene balcon", "no"),                     # pegado a un dígito: sí se parte
    ("Expensas 2027no tiene balcon", "no"),
])
def test_glued_no_is_split_only_when_it_is_a_negation(text, expected):
    attr = "mascotas" if "mascotas" in text else "balcon"
    assert classify(text)[attr]["value"] == expected


def test_offset_map_translates_positions_back_to_the_original():
    offsets = attributes._OffsetMap([0, 6, 12], [0, 8, 18])      # tokens separados por 2 o 4 espacios en el original
    assert [offsets.orig(p) for p in (0, 2, 6, 8, 12, 14)] == [0, 2, 8, 10, 18, 20]
    assert attributes._OffsetMap([], []).orig(5) == 5


def test_regions_cover_each_anchor_with_padding_and_merge_when_they_touch():
    assert attributes._regions("x" * 100 + "balcon" + "x" * 300, ("balcon",)) == [(0, 226)]
    touching = "balcon" + "x" * 240 + "balcon" + "x" * 300      # el 1.º termina en 126 y el 2.º empieza en 126
    assert attributes._regions(touching, ("balcon",)) == [(0, 372)]
    apart = "balcon" + "x" * 300 + "balcon"
    assert attributes._regions(apart, ("balcon",)) == [(0, 126), (186, 312)]


def test_rx_compiles_the_pattern_it_is_given():
    assert attributes._rx("ba+l").search("xbaal").group() == "baal"


def test_overlap_is_strict_at_the_edges():
    assert attributes._overlaps((0, 5), [(5, 9)]) is False
    assert attributes._overlaps((5, 9), [(0, 5)]) is False
    assert attributes._overlaps((0, 6), [(5, 9)]) is True


# ---------------------------------------------------------------------------------------------------------------
# attributes.py: evidencia
# ---------------------------------------------------------------------------------------------------------------

def _evidence(text, attr):
    return classify(text)[attr]["evidence"]


def test_evidence_window_is_centered_and_exactly_the_max_length():
    ev = _evidence("-" * 200 + "balcon" + "-" * 200, "balcon")
    assert ev == "…" + "-" * 76 + "balcon" + "-" * 76 + "…" and len(ev) == EVIDENCE_MAX


def test_evidence_window_keeps_a_matching_edge_inside_the_text():
    # el recorte arranca en el carácter 1: sigue habiendo texto a la izquierda y se marca con "…"
    assert _evidence("-" * 77 + "balcon" + "-" * 200, "balcon") == "…" + "-" * 76 + "balcon" + "-" * 76 + "…"
    # arranca en 0: no hay nada a la izquierda
    assert _evidence("-" * 76 + "balcon" + "-" * 200, "balcon") == "-" * 76 + "balcon" + "-" * 76 + "…"


def test_evidence_without_spaces_around_the_match_is_cut_by_characters_not_inside_it():
    ev = _evidence("-" * 200 + "no se aceptan mascotas" + "-" * 200, "mascotas")
    assert ev == "…" + "-" * 68 + "no se aceptan mascotas" + "-" * 68 + "…"


def test_evidence_is_cut_at_word_boundaries():
    ev = _evidence("palabra " * 30 + "Con balcon propio " + "palabra " * 30, "balcon")
    assert ev == "…" + "palabra " * 8 + "Con balcon propio " + "palabra " * 7 + "palabra…"


def test_evidence_positions_survive_collapsed_spaces_and_glued_negations():
    ev = _evidence("lorem   " * 30 + "Con balcon propio " + "ipsum   " * 30, "balcon")
    assert ev == "…" + "lorem " * 8 + "Con balcon propio " + "ipsum " * 7 + "ipsum…"
    ev = _evidence("lorem   " * 30 + "vigencia 2027no se aceptan mascotas " + "ipsum   " * 30, "mascotas")
    assert ev == "…" + "lorem " * 6 + "vigencia 2027no se aceptan mascotas " + "ipsum " * 7 + "ipsum…"


def test_evidence_replaces_control_characters_with_a_space():
    assert _evidence("Con\u202e balcón\x00propio", "balcon") == "Con balcón propio"


def test_classify_stringifies_non_text_input():
    class Text:
        def __str__(self):
            return "con balcon"

    assert classify(Text())["balcon"]["value"] == "si"


# ---------------------------------------------------------------------------------------------------------------
# attributes.py: motor de reglas
# ---------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("text", "attr", "expected"), [
    # una mención sin negar no corta la búsqueda de una negada más adelante
    ("Balcon corrido. El dormitorio es sin balcon", "balcon", "no"),
    # una negación vetada (precio / incluida) no impide ver otra negación sin veto
    ("Sin cochera incluida, se alquila aparte. " + "Depto muy luminoso y calido con vista abierta al parque. "
     + "Sin cochera.", "cochera", "no"),
    # idem para las negaciones propias del atributo (`neg`)
    ("Requisitos (para uso exclusivo como vivienda): recibos de sueldo. Destino exclusivo para vivienda",
     "apto_profesional", "no"),
    # una afirmación débil bloqueada por una negación blanda no impide ver otra después
    ("Preinstalacion para split en el dormitorio. El living tiene split.", "aire", "si"),
    # idem con una afirmación débil vetada por el contexto
    ("Edificio con terraza comun. Depto con terraza", "terraza", "si"),
    ("Edificio moderno. Departamento con terraza", "terraza", "si"),
    ("Edificio moderno con terraza", "terraza", "?"),
])
def test_rules_keep_looking_after_a_discarded_match(text, attr, expected):
    assert classify(text)[attr]["value"] == expected


def test_weak_veto_context_ends_at_its_span_even_if_a_sentence_break_follows():
    # el veto ("edificio") queda a más de 80 caracteres de la palabra clave: no la anula
    far = "Departamento con terraza" + " lindo" * 20 + " edificio nuevo. Fin."
    assert classify(far)["terraza"]["value"] == "si"


def test_negation_veto_looks_exactly_40_characters_back_and_forward():
    before = "a$" + "x" * 39 + " sin cochera"            # "$" a 41 caracteres de la negación: ya no cuenta
    after = "sin cochera " + "x" * 39 + "$"               # "$" a 40 caracteres de la palabra clave: ya no cuenta
    assert classify(before)["cochera"]["value"] == "no"
    assert classify(after)["cochera"]["value"] == "no"
    inside = "a$" + "x" * 38 + " sin cochera"            # 40 caracteres: dentro del contexto, la negación se anula
    assert classify(inside)["cochera"]["value"] == "si"


def test_own_negation_veto_looks_exactly_40_characters_back():
    far = "requisitos (" + "a" * 28 + " solo vivienda"    # el veto empieza 41 caracteres antes
    near = "requisitos (" + "a" * 27 + " solo vivienda"   # 40 caracteres antes: se anula
    assert classify(far)["apto_profesional"]["value"] == "no"
    assert classify(near)["apto_profesional"]["value"] == "?"


def test_matches_error_messages_list_the_valid_options():
    with pytest.raises(ValueError, match="balcon, terraza") as err:
        matches({}, {"nada": "si"})
    assert "nada" in str(err.value)
    with pytest.raises(ValueError, match="si, si_o_desconocido, no_descartar, no_confirmado"):
        matches({}, {"balcon": "quiza"})
