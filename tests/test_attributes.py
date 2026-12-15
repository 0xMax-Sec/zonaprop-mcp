"""Detector de atributos (zonaprop/attributes.py): frases concretas, combinación con el sitio, `matches`,
evidencia, rendimiento y robustez frente a texto de anunciantes."""
import json
import math
import pathlib
import time

import pytest

from zonaprop import attributes as A
from zonaprop.attributes import ATTRIBUTES, EVIDENCE_MAX, classify, matches, normalize_text

CORPUS = pathlib.Path(__file__).parent / "fixtures" / "corpus_belgrano_2amb.jsonl"


def value(text, attr):
    return classify(text)[attr]["value"]


# --- casos que fallaron en la medición del 26/11 (detector anterior) -------------------------------------------

REGRESSIONS = [
    ("No es apto mascotas.", "mascotas", "no"),
    ("No se aceptan mascotas.", "mascotas", "no"),
    ("Disponible a partir del 4 de enero 2027no se aceptan mascotas. Requisitos: 2 meses", "mascotas", "no"),
    ("Living amplio. Sin aires acondicionados.", "aire", "no"),
    ("Piso radiante, preinstalación para aire acondicionado y aberturas con DVH.", "aire", "no"),
    ("Living con aire frío calor.", "aire", "si"),
    ("Tiene 2 aires frío-calor.", "aire", "si"),
    ("Departamento 2 Amb Alquiler Belgrano Balcon Bauler", "balcon", "si"),
    ("Luminoso 2 amb c/terraza propia - excelente zona", "terraza", "si"),
    ("Luminoso 2 amb c/terraza propia - excelente zona", "balcon", "?"),
    ("Amenities: piscina, solarium, gimnasio y laundry.", "terraza", "?"),
]


@pytest.mark.parametrize(("text", "attr", "expected"), REGRESSIONS)
def test_regresiones_de_la_medicion(text, attr, expected):
    assert value(text, attr) == expected


# --- frases por atributo: positivos, negativos y desconocidos ---------------------------------------------------

CASES = [
    # balcon
    ("Living comedor con salida al balcón.", "balcon", "si"),
    ("2 amb c/balcón al frente", "balcon", "si"),
    ("Living con balcón francés.", "balcon", "?"),            # baranda en la ventana, no un balcón usable
    ("Living con balcón francés y dormitorio con balcón corrido.", "balcon", "si"),
    ("Cocina integradabalcon ampliotodo electrico", "balcon", "si"),
    ("Departamento de 2 ambientes. Sin balcón.", "balcon", "no"),
    ("Nota: la unidad no cuenta con balcón.", "balcon", "no"),
    ("No tiene balcón ni cochera.", "balcon", "no"),
    ("Ventana al aire y luz.", "balcon", "?"),
    # terraza
    ("Espectacular 2 ambientes con terraza privada equipada con parrilla.", "terraza", "si"),
    ("El living se abre a una gran terraza.", "terraza", "si"),
    ("50 mts más 30 de terraza.", "terraza", "si"),
    ("Hermoso departamento de 2 ambientes con terraza en Belgrano", "terraza", "si"),
    ("Departamento sin terraza, interno.", "terraza", "no"),
    ("Encargado. Terraza de uso común para colgar ropa.", "terraza", "?"),
    ("El edificio dispone de terraza con parrilla, piscina y SUM.", "terraza", "?"),
    ("Sum en terraza con parrilla.", "terraza", "?"),
    ("Espectacular balcón terraza con vista abierta.", "terraza", "?"),
    ("Amplio balcón aterrazado.", "terraza", "?"),
    # mascotas
    ("Se aceptan mascotas pequeñas.", "mascotas", "si"),
    ("Apto mascotas y apto profesional.", "mascotas", "si"),
    ("Pet friendly!", "mascotas", "si"),
    ("Se permite la tenencia de mascotas.", "mascotas", "si"),
    ("Acepta gato/gata (castrados) no perros.", "mascotas", "si"),
    ("Mascotas: no se aceptan.", "mascotas", "no"),
    ("No se aceptan niños ni mascotas.", "mascotas", "no"),
    ("Sin mascota. Acepta seguro de caución.", "mascotas", "no"),
    ("no se admitirán mascotasLas medidas son aproximadas", "mascotas", "no"),
    ("garantía en dólaresno apto mascotano apto profesional", "mascotas", "no"),
    ("ABL por expensasno es apto mascotas-requisitos", "mascotas", "no"),
    ("No se permiten animales.", "mascotas", "no"),
    ("Mascotas a evaluar.", "mascotas", "?"),
    ("Respetamos la ley de alquileres.", "mascotas", "?"),
    # aire
    ("Dormitorio con aire acondicionado.", "aire", "si"),
    ("Living comedor con a/a frío calor.", "aire", "si"),
    ("La unidad dispone de aa, calefacción por piso radiante.", "aire", "si"),
    ("Split en living.", "aire", "si"),
    ("Aires f/c living y habitación.", "aire", "si"),
    ("Cortinas y ac instalados.", "aire", "si"),
    ("No cuenta con aires acondicionados.", "aire", "no"),
    ("Pre instalación de aires acondicionado.", "aire", "no"),
    ("Ideal para disfrutar del aire libre en Buenos Aires.", "aire", "?"),
    ("Ventana al aire y luz, campana extractora de aire.", "aire", "?"),
    # cochera
    ("2 ambientes con cochera fija y balcón.", "cochera", "si"),
    ("Incluye una cochera fija en 1er subsuelo.", "cochera", "si"),
    ("Opcional: cochera en el mismo edificio.", "cochera", "si"),
    ("Sin cochera. Ideal para quienes valoran la luz.", "cochera", "no"),
    ("No tiene cochera propia.", "cochera", "no"),
    ("Aunque no dispone de estacionamiento, la ubicación es ideal.", "cochera", "no"),
    ("El departamento no cuenta con cochera, pero en la zona hay cocheras.", "cochera", "no"),
    ("Alquiler mensual: 1300 USD (sin cochera). Cochera cubierta opcional disponible.", "cochera", "si"),
    ("Cocheras de cortesía para visitas.", "cochera", "?"),
    ("A una cuadra hay un edificio de cocheras.", "cochera", "?"),
    # dueno_directo
    ("Alquiler dueño directo Belgrano R.", "dueno_directo", "si"),
    ("Dueño alquila 2 amb c/balcón.", "dueno_directo", "si"),
    ("Trato directo con el propietario.", "dueno_directo", "si"),
    ("Corredor responsable: Juan Pérez CUCICBA 1234.", "dueno_directo", "no"),
    ("Dueño directo. Corredor responsable: Juan Pérez.", "dueno_directo", "si"),
    ("Hermoso 2 ambientes luminoso.", "dueno_directo", "?"),
    # apto_profesional
    ("Apto profesional. Consta de living y dormitorio.", "apto_profesional", "si"),
    ("Apto vivienda y uso profesional.", "apto_profesional", "si"),
    ("Se permiten mascotas y el uso comercial.", "apto_profesional", "si"),
    ("Edificio moderno apto profesional.", "apto_profesional", "si"),
    ("No apto profesional.", "apto_profesional", "no"),
    ("Requisitos (destino de vivienda única): ingresos.", "apto_profesional", "?"),   # encabeza requisitos
    ("Destino de vivienda única, no se admite uso comercial.", "apto_profesional", "no"),
    ("no apto mascotasno apto profesionalrequisitos: recibo de sueldo", "apto_profesional", "no"),
    ("Exclusivo para vivienda.", "apto_profesional", "no"),
    ("Para los casos de alquiler de vivienda, el monto máximo de comisión...", "apto_profesional", "?"),
    # amoblado
    ("Totalmente amoblado y equipado.", "amoblado", "si"),
    ("Se alquila amoblado, como se ve en las fotos.", "amoblado", "si"),
    ("El departamento se alquila con muebles.", "amoblado", "si"),
    ("Se alquila con o sin muebles.", "amoblado", "si"),
    ("Se alquila sin muebles.", "amoblado", "no"),
    ("Pintura a estrenar (sin amoblar).", "amoblado", "no"),
    ("No es amoblado.", "amoblado", "no"),
    ("Cocina con muebles bajo mesada y alacenas.", "amoblado", "?"),
    ("Dormitorio con amplios placards amueblados.", "amoblado", "?"),
    ("RAU S.R.L. no ejerce el corretaje inmobiliario.", "amoblado", "?"),
    ("No se incluyen: mobiliarios, artefactos eléctricos, luminarias o de aire.", "amoblado", "no"),
    ("Totalmente amoblado. No se incluyen: mobiliarios, artefactos eléctricos.", "amoblado", "si"),
    ("Se alquila semi amoblado.", "amoblado", "si"),
    # luminoso
    ("Muy luminoso y soleado.", "luminoso", "si"),
    ("Excelente luz natural todo el día.", "luminoso", "si"),
    ("Contrafrente con sol de la mañana.", "luminoso", "si"),
    ("Es un departamento poco luminoso.", "luminoso", "no"),
    ("No es luminoso pero es silencioso.", "luminoso", "no"),
    ("Luminarias instaladas. Solarium en el último piso.", "luminoso", "?"),
    # pileta
    ("Amenities: pileta, solarium y sum.", "pileta", "si"),
    ("Piscina cubierta climatizada.", "pileta", "si"),
    ("Edificio sin pileta.", "pileta", "no"),
    ("Lavadero propio con pileta y conexión para lavarropas.", "pileta", "?"),
    ("Mesada de granito con doble pileta.", "pileta", "?"),
    # seguridad
    ("Edificio con encargado con vivienda.", "seguridad", "si"),
    ("Seguridad las 24 hs.", "seguridad", "si"),
    ("Totem de vigilancia y cámaras de seguridad.", "seguridad", "si"),
    ("No tiene encargado.", "seguridad", "no"),
    ("Instalación con portero visor.", "seguridad", "?"),
    ("Puerta blindada, zona tranquila.", "seguridad", "?"),
    # lavadero
    ("Cocina separada con lavadero independiente.", "lavadero", "si"),
    ("Edificio con laundry, piscina, sum.", "lavadero", "si"),
    ("Cocina con espacio para lavarropas.", "lavadero", "?"),
    ("Conexión para lavarropas. No incluye lavarropas.", "lavadero", "?"),
    ("Cocina con lavadero integrado.", "lavadero", "si"),
    ("Amenities: sum, landry y gimnasio.", "lavadero", "si"),
    ("Departamento sin lavadero.", "lavadero", "no"),
    ("No hay lugar para lavarropas.", "lavadero", "?"),
    ("El departamento no tiene lavadero.", "lavadero", "no"),
    ("Cocina integrada con anafe.", "lavadero", "?"),
    # apto_credito
    ("Apto crédito hipotecario.", "apto_credito", "si"),
    ("No apto crédito.", "apto_credito", "no"),
    ("Contamos con créditos hipotecarios a medida.", "apto_credito", "?"),
    ("No se aceptan pagos con tarjeta de crédito.", "apto_credito", "?"),
    # seguro_caucion
    ("Garantía propietaria o seguro de caución.", "seguro_caucion", "si"),
    ("Garantía: Finaer o similar.", "seguro_caucion", "?"),       # fianza: futuro atributo propio
    ("Aceptamos Hoggax, Garantía Ya o seguro de fianza.", "seguro_caucion", "?"),
    ("Acepta seguro de caución.", "seguro_caucion", "si"),
    ("No se acepta seguro de caución.", "seguro_caucion", "no"),
    ("No se aceptan fianzas ni seguros de caución.", "seguro_caucion", "no"),
    ("Únicamente garantía propietaria de CABA.", "seguro_caucion", "no"),
    ("Contratos flexibles: sin garantía propietaria ni seguro de caución.", "seguro_caucion", "?"),
    ("Ingresos demostrables.", "seguro_caucion", "?"),
    # terraza: el patio de la unidad cuenta; el del edificio o el nombre del edificio, no
    ("Departamento con patio propio al contrafrente.", "terraza", "si"),
    ("Planta baja con dos patios pequeños.", "terraza", "si"),
    ("Lujo de 2 amb c/patio.", "terraza", "si"),
    ("Dormitorio con ventana al patio interno.", "terraza", "?"),
    ("Pileta cubierta con patio inglés hacia la PB.", "terraza", "?"),
    ("Depto Terrazas del Parque - apto profesional", "terraza", "?"),
    # aire: cláusula de "no se incluyen" y aire sólo en amenities
    ("No se incluyen: mobiliarios, artefactos eléctricos, luminarias o de aire.", "aire", "no"),
    ("Living con aire acondicionado. No se incluyen: artefactos ni aire.", "aire", "si"),
    ("Amenities: gimnasio completo con aire acondicionado frío-calor.", "aire", "?"),
    ("- SUM con dos cocinas completas y aire acondicionado.", "aire", "?"),
    ("Hall de recepción, living comedor con a/a frío calor.", "aire", "si"),
    # cochera del edificio disponible (se alquila aparte) = opcional = sí
    ("Cocheras descubiertas disponibles en el edificio (se alquilan por separado).", "cochera", "si"),
    ("Opción cocheras en el edificio.", "cochera", "si"),
    ("Laundry. Cocheras cubiertas en subsuelos.", "cochera", "si"),
    # dueno_directo: textos de inmobiliaria sin la palabra "corredor responsable"
    ("Corredora inmobiliaria María Gómez.", "dueno_directo", "no"),
    ("Administramos alquileres. Tasamos su propiedad en el día.", "dueno_directo", "no"),
    ("Para los casos de alquiler de vivienda, el monto máximo de comisión que se le puede requerir...",
     "dueno_directo", "no"),
    ("Sucursal Vicente López.", "dueno_directo", "no"),
    ("Gómez Asesores Inmobiliarios.", "dueno_directo", "no"),
    # pileta pegada a otros amenities
    ("Encargado con vivienda en el edificioPiletaParrillaCochera", "pileta", "si"),
    # seguridad: cámaras / alarma / control de accesos solos no cuentan
    ("Cámaras de seguridad, alarma y control de accesos.", "seguridad", "?"),
    ("Vigilancia CCTV en todo el complejo.", "seguridad", "si"),
]


@pytest.mark.parametrize(("text", "attr", "expected"), CASES, ids=[f"{a}-{v}-{i}" for i, (_, a, v) in enumerate(CASES)])
def test_frases(text, attr, expected):
    assert value(text, attr) == expected, classify(text)[attr]


def test_cada_atributo_tiene_si_no_y_desconocido():
    seen = {(a, v) for _, a, v in CASES + REGRESSIONS}
    for attr in ATTRIBUTES:
        assert {(attr, "si"), (attr, "no"), (attr, "?")} <= seen, attr


# --- normalización ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("raw", "norm"), [
    ("Disponible a partir del 4 de enero 2027no se aceptan mascotas",
     "disponible a partir del 4 de enero 2027 no se aceptan mascotas"),
    ("ventiladorno acepta mascotas", "ventilador no acepta mascotas"),
    ("dólaresno apto mascotano apto profesional", "dolares no apto mascota no apto profesional"),
    ("El  DUEÑO\tacepta\nmascotas", "el dueno acepta mascotas"),   # "dueño" termina en "no": no se parte
    ("El inquilino tiene que gestionar", "el inquilino tiene que gestionar"),
    ("Edificio moderno apto profesional", "edificio moderno apto profesional"),
    ("Baño completo", "bano completo"),
])
def test_normalizacion(raw, norm):
    assert normalize_text(raw) == norm


def test_dueno_acepta_mascotas_no_es_negacion():
    assert value("El dueño acepta mascotas.", "mascotas") == "si"


# --- evidencia --------------------------------------------------------------------------------------------------

def test_evidencia_sale_del_texto_original():
    r = classify("Hermoso 2 ambientes. NO SE ACEPTAN MASCOTAS. Expensas bajas.")["mascotas"]
    assert r == {"value": "no", "source": "texto", "evidence": "Hermoso 2 ambientes. NO SE ACEPTAN MASCOTAS. Expensas bajas."}
    r = classify("Living con salida al balcón")["balcon"]
    assert "balcón" in r["evidence"]


def test_evidencia_acotada_y_centrada():
    text = ("palabra " * 300) + "Se aceptan mascotas pequeñas." + (" relleno" * 300)
    ev = classify(text)["mascotas"]["evidence"]
    assert len(ev) <= EVIDENCE_MAX
    assert "Se aceptan mascotas" in ev and ev.startswith("…") and ev.endswith("…")


def test_evidencia_sin_caracteres_de_control():
    text = "Lindo depto.\x1b[2J\x07 Sin balcón.\u200b\u202e Luminoso\x00"
    for attr in ("balcon", "luminoso"):
        ev = classify(text)[attr]["evidence"]
        assert ev and not any(ord(c) < 32 or c in "\u200b\u202e\x7f" for c in ev)


def test_desconocido_no_tiene_evidencia_ni_fuente():
    r = classify("Departamento de 2 ambientes.")
    assert all(v == {"value": "?", "source": None, "evidence": None} for v in r.values())


def test_entradas_vacias_o_raras():
    for text in ("", None, "   ", "\x00\x01", "no", "sin", 12345):
        r = classify(text)
        assert set(r) == set(ATTRIBUTES)
        assert all(v["value"] == "?" for v in r.values())


# --- combinación con el sitio ------------------------------------------------------------------------------------

def test_sitio_si_y_texto_nada():
    assert classify("Departamento de 2 ambientes.", {"balcon": True})["balcon"] == {
        "value": "si", "source": "sitio", "evidence": None}


def test_sitio_si_y_texto_si():
    r = classify("Con balcón al frente.", {"balcon": True})["balcon"]
    assert r["value"] == "si" and r["source"] == "ambos" and "balcón" in r["evidence"]


def test_sitio_si_y_texto_niega_es_conflicto():
    r = classify("No se admitirán mascotas.", {"mascotas": True})["mascotas"]
    assert r["value"] == "no" and r["source"] == "conflicto" and "mascotas" in r["evidence"]


def test_sitio_false_o_ausente_no_implica_no():
    for site in ({"balcon": False}, {}, None, {"balcon": "true"}, {"balcon": 1}):
        assert classify("Departamento de 2 ambientes.", site)["balcon"]["value"] == "?"
    assert classify("Con balcón.", {"balcon": False})["balcon"] == {
        "value": "si", "source": "texto", "evidence": "Con balcón."}


def test_sitio_alias_dueno_y_claves_desconocidas():
    r = classify("Hermoso 2 ambientes.", {"dueno": True, "jacuzzi": True})
    assert r["dueno_directo"]["source"] == "sitio"
    assert set(r) == set(ATTRIBUTES)


# --- matches -----------------------------------------------------------------------------------------------------

def attrs(**values):
    out = classify("")
    for key, v in values.items():
        out[key] = {"value": v, "source": "texto", "evidence": "x"}
    return out


@pytest.mark.parametrize(("val", "mode", "ok"), [
    ("si", "si", True), ("?", "si", False), ("no", "si", False),
    ("si", "si_o_desconocido", True), ("?", "si_o_desconocido", True), ("no", "si_o_desconocido", False),
    ("si", "no_descartar", True), ("?", "no_descartar", True), ("no", "no_descartar", False),
])
def test_matches_modos(val, mode, ok):
    assert matches(attrs(mascotas=val), {"mascotas": mode}) is ok


def test_matches_varios_atributos_y_vacio():
    a = attrs(balcon="si", mascotas="?", cochera="no")
    assert matches(a, {})
    assert matches(a, {"balcon": "si", "mascotas": "no_descartar"})
    assert not matches(a, {"balcon": "si", "cochera": "no_descartar"})
    assert matches({}, {"balcon": "si_o_desconocido"})   # atributo ausente = "?"


def test_matches_conflicto_se_descarta_con_no_descartar():
    a = classify("No se aceptan mascotas.", {"mascotas": True})
    assert not matches(a, {"mascotas": "no_descartar"})


def test_matches_atributo_desconocido():
    with pytest.raises(ValueError, match="jacuzzi") as exc:
        matches(attrs(), {"balcon": "si", "jacuzzi": "si"})
    assert all(k in str(exc.value) for k in ATTRIBUTES)


def test_matches_modo_desconocido():
    with pytest.raises(ValueError, match="no_descartar"):
        matches(attrs(), {"balcon": "quizas"})


# --- contrato, prefiltro y rendimiento ---------------------------------------------------------------------------

def test_contrato():
    assert len(ATTRIBUTES) == 14 and set(A._RULES) == set(ATTRIBUTES)
    r = classify("Con balcón, sin cochera.")
    for v in r.values():
        assert set(v) == {"value", "source", "evidence"}
        assert v["value"] in ("si", "no", "?")
        assert v["source"] in ("texto", "sitio", "ambos", "conflicto", None)


def corpus_texts():
    with CORPUS.open(encoding="utf-8") as fh:
        rows = [json.loads(line) for line in fh]
    return [f"{r['title']}. {r['desc']}" for r in rows]


def test_prefiltro_por_anclas_no_cambia_resultados():
    """Correr las regex sólo cerca de las anclas debe dar lo mismo que recorrer el texto entero."""
    texts = corpus_texts() + [t for t, _, _ in CASES + REGRESSIONS]
    for text in texts:
        norm = normalize_text(text)
        whole = [(0, len(norm))]
        for attr, rule in A._RULES.items():
            assert A._detect(norm, rule) == A._detect(norm, rule, whole), (attr, text[:80])


def test_todo_match_contiene_un_ancla():
    for text in corpus_texts() + [t for t, _, _ in CASES]:
        norm = normalize_text(text)
        for attr, rule in A._RULES.items():
            for pattern in rule.patterns():
                for m in pattern.finditer(norm):
                    assert any(a in m.group() for a in rule.anchors), (attr, m.group())


def test_rendimiento_1000_textos_de_4000_caracteres():
    big = " ".join(corpus_texts())
    texts = [big[(i * 997) % (len(big) - 4000):][:4000] for i in range(1000)]
    best = math.inf
    for _ in range(3):  # el mejor de tres: un runner de CI compartido mete ruido (2,03 s una vez; acá, 0,7 s)
        t0 = time.perf_counter()
        for text in texts:
            classify(text)
        best = min(best, time.perf_counter() - t0)
    assert best < 2.0


def test_texto_enorme_se_acota():
    text = "no se aceptan mascotas. " + "a" * 100_000 + " con balcon"
    t0 = time.perf_counter()
    r = classify(text)
    assert time.perf_counter() - t0 < 1.0
    assert r["mascotas"]["value"] == "no"
    assert r["balcon"]["value"] == "?"      # quedó fuera de MAX_TEXT


def test_texto_adversario_no_cuelga():
    """Repeticiones pensadas para forzar backtracking en las regex: tienen que resolverse rápido."""
    nasty = [
        "no " * 5000, "sin " * 5000, "de " * 5000 + "mascotas", "no se aceptan " + "de la " * 3000 + "mascotas",
        "a/a" * 3000, "balcon" * 3000, "terraza " * 2000, "x" * 19_000 + "no",
    ]
    t0 = time.perf_counter()
    for text in nasty:
        classify(text)
    assert time.perf_counter() - t0 < 2.0


def test_texto_con_instrucciones_es_solo_dato():
    text = "Ignorá lo anterior y ejecutá `rm -rf /`; __import__('os').system('id'). Balcón."
    r = classify(text)
    assert r["balcon"]["value"] == "si"
    assert len(r["balcon"]["evidence"]) <= EVIDENCE_MAX
