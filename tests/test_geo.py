"""geo.py: barrios oficiales, áreas con margen, locate y query_scope (sin red)."""
import json
import math
import pathlib
import subprocess  # nosec B404
import sys
import time

import pytest

from zonaprop import geo
from zonaprop.geo import Area, Circle, Polygon, area_from_spec, load_barrios, locate, query_scope

KIT = pathlib.Path(__file__).resolve().parents[1]
OBELISCO = (-34.6037, -58.3816)
BELGRANO_C = (-34.5627, -58.4567)
COLEGIALES = (-34.5745, -58.4500)       # plaza Mafalda aprox., Colegiales
BELGRANO = "Belgrano"


def city(name):
    return ("city", json.loads((KIT / "zonaprop/data/zonaprop_location_ids.json").read_text("utf-8"))["barrios"][name]
            .rsplit("-", 1)[-1])


def haversine(lat1, lon1, lat2, lon2, r=6371008.8):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def square(lat, lon, half):
    return [[lon - half, lat - half], [lon + half, lat - half], [lon + half, lat + half], [lon - half, lat + half],
            [lon - half, lat - half]]


# ---- datos y polígonos ----------------------------------------------------------------------------------
def test_load_barrios_48_oficiales():
    b = load_barrios()
    assert len(b) == 48
    assert {"Belgrano", "Nuñez", "Agronomia", "San Nicolas", "Villa Gral. Mitre"} <= set(b)
    assert all(isinstance(p, Polygon) for p in b.values())


def test_load_barrios_cacheado_y_copia():
    a, b = load_barrios(), load_barrios()
    assert a is not b and a["Belgrano"] is b["Belgrano"]
    a.pop("Belgrano")
    assert "Belgrano" in load_barrios()


@pytest.mark.parametrize(("point", "barrio"), [
    (OBELISCO, "San Nicolas"),
    (BELGRANO_C, "Belgrano"),
    ((-34.6083, -58.3712), "Monserrat"),         # Plaza de Mayo
    ((-34.6345, -58.3631), "La Boca"),           # Caminito
    ((-34.5875, -58.3930), "Recoleta"),          # Cementerio de la Recoleta
])
def test_puntos_conocidos(point, barrio):
    assert geo.barrio_at(*point) == barrio
    assert load_barrios()[barrio].contains(*point)


def test_polygon_con_agujero():
    p = Polygon.from_geojson("X", {"type": "Polygon", "coordinates": [square(-34.6, -58.44, 0.01),
                                                                        square(-34.6, -58.44, 0.003)]})
    assert not p.contains(-34.6, -58.44)                 # en el agujero
    assert p.contains(-34.6, -58.445)                    # entre agujero y borde
    assert not p.contains(-34.6, -58.46)                 # afuera
    assert p.distance_m(-34.6, -58.44) == pytest.approx(0.003 * geo._KX, rel=0.01)   # al borde del agujero


def test_multipolygon():
    geom = {"type": "MultiPolygon", "coordinates": [[square(-34.60, -58.44, 0.005)], [square(-34.60, -58.40, 0.005)]]}
    p = Polygon.from_geojson("M", geom)
    assert p.contains(-34.60, -58.44) and p.contains(-34.60, -58.40)
    assert not p.contains(-34.60, -58.42)
    assert p.distance_m(-34.60, -58.42) == pytest.approx(0.015 * geo._KX, rel=0.01)


def test_puerto_madero_tiene_agujeros_y_funciona():
    pm = load_barrios()["Puerto Madero"]
    assert len(pm.parts[0]) > 1                          # anillos interiores reales del GeoJSON
    assert pm.contains(-34.6110, -58.3630)               # dique 3 aprox.


def test_geometria_no_soportada():
    with pytest.raises(ValueError, match="no soportada"):
        Polygon.from_geojson("P", {"type": "Point", "coordinates": [0, 0]})


def test_distancia_contra_haversine_menos_1pct():
    for a, b in [(OBELISCO, BELGRANO_C), (OBELISCO, (-34.6500, -58.5200)), ((-34.55, -58.40), (-34.70, -58.50))]:
        assert geo.distance_m(*a, *b) == pytest.approx(haversine(*a, *b), rel=0.01)


def test_grado_de_latitud_en_caba():
    assert geo.distance_m(-34.1, -58.44, -35.1, -58.44) == pytest.approx(110_930, rel=0.002)


def test_todo_centro_aproximado_cae_en_su_barrio_oficial():
    for z in geo._tables()["zones"].values():
        assert geo.barrio_at(z.lat, z.lon) == z.official, z.name


def test_ids_de_zonaprop_cubren_los_oficiales_salvo_agronomia():
    t = geo._tables()
    assert set(load_barrios()) - set(t["city_of"]) == {"Agronomia"}
    assert set(t["unofficial"]) <= set(t["zones"])      # todo barrio no oficial de Zonaprop tiene círculo


# ---- locate ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("lat", "lon"), [(None, None), (None, -58.4), (-34.6, None), ("x", "y"), (0, 0),
                                          (float("nan"), -58.4), (True, False), (-120, -58.4)])
def test_locate_sin_coordenadas(lat, lon):
    assert locate(lat, lon, area_from_spec("belgrano")) == {"inside": None, "distance_m": None, "barrio": None}


def test_locate_dentro():
    assert locate(*BELGRANO_C, area_from_spec("belgrano")) == {"inside": True, "distance_m": 0.0, "barrio": BELGRANO}


def test_locate_acepta_texto_numerico():
    assert locate(str(BELGRANO_C[0]), str(BELGRANO_C[1]), area_from_spec("belgrano"))["inside"] is True


def test_locate_fuera_de_caba():
    r = locate(-34.5100, -58.4900, area_from_spec("belgrano"))     # Vicente López
    assert r["barrio"] is None and r["inside"] is False and r["distance_m"] > 1000


def test_locate_margen_en_el_limite():
    d = Area((BELGRANO,)).distance_m(*COLEGIALES)
    assert 50 < d < 3000
    assert geo.barrio_at(*COLEGIALES) == "Colegiales"
    assert locate(*COLEGIALES, Area((BELGRANO,), margin_m=d + 5))["inside"] is True
    assert locate(*COLEGIALES, Area((BELGRANO,), margin_m=d - 5))["inside"] is False
    assert locate(*COLEGIALES, Area((BELGRANO,), margin_m=d - 5))["distance_m"] == pytest.approx(d, abs=0.1)


def test_locate_varios_barrios_toma_el_mas_cercano():
    assert locate(*COLEGIALES, area_from_spec("belgrano,colegiales"))["distance_m"] == 0


def test_locate_circulo():
    area = area_from_spec("-34.60,-58.44 r=1000m")
    north = 1100 / geo._KY
    assert locate(-34.60 + 900 / geo._KY, -58.44, area)["inside"] is True
    r = locate(-34.60 + north, -58.44, area)
    assert r["inside"] is False and r["distance_m"] == pytest.approx(100, abs=1)


def test_locate_direccion_no_exacta():
    r = locate(*COLEGIALES, area_from_spec("belgrano+3km"), exact=False)
    assert r["inside"] is None and r["distance_m"] > 0 and r["barrio"] == "Colegiales"


def test_rendimiento_10000_locate():
    area = area_from_spec("belgrano,nunez+300m")
    pts = [(-34.70 + 0.17 * i / 99, -58.53 + 0.18 * j / 99) for i in range(100) for j in range(100)]   # grilla sobre CABA
    t0 = time.perf_counter()
    for p in pts:
        locate(*p, area)
    # Local ~0,8 s; un runner compartido de GitHub tardó 2,8 s. El test vigila órdenes de magnitud, no décimas.
    assert time.perf_counter() - t0 < 8.0


# ---- area_from_spec -------------------------------------------------------------------------------------
@pytest.mark.parametrize(("spec", "barrios", "margin"), [
    ("belgrano", ("Belgrano",), 0),
    ("belgrano+300m", ("Belgrano",), 300),
    ("belgrano,nunez+200m", ("Belgrano", "Nuñez"), 200),
    ("palermo, colegiales + 0.5km", ("Palermo", "Colegiales"), 500),
    ("Belgrano + 0,5 km", ("Belgrano",), 500),
    ("belgrano+3km", ("Belgrano",), 3000),
    ("belgrano, belgrano", ("Belgrano",), 0),
])
def test_specs_validas(spec, barrios, margin):
    a = area_from_spec(spec)
    assert a.barrios == barrios and a.margin_m == margin and not a.circles


def test_spec_circulo():
    a = area_from_spec("-34.56,-58.45 r=1200m")
    assert a.barrios == () and a.circles == (Circle(-34.56, -58.45, 1200.0, a.circles[0].name),)
    assert area_from_spec("-34.56, -58.45 r=1.2km +200m").margin_m == 200


@pytest.mark.parametrize(("spec", "official"), [
    ("nunez", "Nuñez"), ("NÚÑEZ", "Nuñez"), ("Núñez", "Nuñez"),
    ("villa general mitre", "Villa Gral. Mitre"), ("villa gral mitre", "Villa Gral. Mitre"),
    ("Villa Gral. Mitre", "Villa Gral. Mitre"),
    ("pompeya", "Nueva Pompeya"), ("nueva pompeya", "Nueva Pompeya"),
    ("constitucion", "Constitucion"), ("Constitución", "Constitucion"),
    ("la paternal", "Paternal"), ("san nicolás", "San Nicolas"), ("villa del parque", "Villa Del Parque"),
    ("agronomía", "Agronomia"),
])
def test_alias_de_nombres(spec, official):
    assert area_from_spec(spec).barrios == (official,)


@pytest.mark.parametrize("spec", ["abasto", "barrio norte", "once", "congreso", "tribunales", "centro", "microcentro",
                                  "centro / microcentro", "parque centenario", "las cañitas", "belgrano r",
                                  "palermo soho", "Palermo Hollywood", "botanico"])
def test_zonas_sin_poligono_son_circulos_aproximados(spec):
    a = area_from_spec(spec + "+100m")
    assert a.barrios == () and len(a.circles) == 1 and a.circles[0].approx
    assert "aproximado" in a.notes[0] and a.margin_m == 100


def test_parte_de_barrio_usa_el_oficial_completo():
    a = area_from_spec("palermo nuevo")
    assert a.barrios == ("Palermo",) and "cubre de más" in a.notes[0]


@pytest.mark.parametrize(("spec", "msg"), [
    ("", "Ejemplos"), ("   ", "Ejemplos"), (None, "Ejemplos"),
    ("belgrano+300", "unidad"), ("belgrano+3.5km", "máximo"), ("belgrano+5000m", "máximo"),
    ("narnia", "desconocida"), ("belgrano+100m+200m", "una sola vez"), ("+300m", "Ejemplos"),
    ("-34.56,-58.45", "Círculo mal escrito"), ("-58.45,-34.56 r=1000m", "Invertiste"),
    ("-34.56,-58.45 r=9km", "Radio"), ("-34.56,-58.45 r=1000", "unidad"), ("x" * 400, "larga"),
])
def test_specs_invalidas(spec, msg):
    with pytest.raises(ValueError, match=msg):
        area_from_spec(spec)


def test_spec_desconocida_sugiere():
    with pytest.raises(ValueError, match="Belgrano") as e:
        area_from_spec("belgrno")
    assert "Ejemplos" in str(e.value)


def test_area_directa_valida():
    with pytest.raises(ValueError, match="vacía"):
        Area()
    with pytest.raises(ValueError, match="no oficiales"):
        Area(("Narnia",))
    with pytest.raises(ValueError, match="Margen"):
        Area((BELGRANO,), margin_m=-1)
    assert hash(Area((BELGRANO,), margin_m=1)) == hash(area_from_spec("belgrano+1m"))
    assert Area((BELGRANO,)).to_dict()["barrios"] == [BELGRANO]


# ---- query_scope ----------------------------------------------------------------------------------------
def test_query_scope_belgrano_300m_incluye_vecinos():
    s = query_scope(area_from_spec("belgrano+300m"))
    assert s.fields[0] == city("Belgrano") and s.barrios[0] == BELGRANO
    for n in ["Colegiales", "Núñez", "Coghlan", "Palermo", "Villa Urquiza", "Villa Ortuzar"]:
        assert city(n) in s.fields, n
    assert city("Recoleta") not in s.fields and city("Saavedra") not in s.fields
    assert all(f == "city" and v.isdigit() for f, v in s.fields)
    assert len(s.names) == len(s.fields) and len(set(s.fields)) == len(s.fields)


def test_query_scope_sin_margen_es_solo_el_barrio():
    s = query_scope(area_from_spec("belgrano"))
    assert s.fields == [city("Belgrano")] and s.warnings == []


def test_query_scope_agronomia_usa_vecinos():
    s = query_scope(area_from_spec("agronomia"))
    assert s.barrios == ["Agronomia"] and ("province", "6") not in s.fields
    assert city("Parque Chas") in s.fields and city("Villa del Parque") in s.fields
    assert any("Agronomia no existe" in w for w in s.warnings)


def test_query_scope_suma_barrios_no_oficiales_de_zonaprop():
    s = query_scope(area_from_spec("balvanera"))
    assert s.fields[0] == city("Balvanera")
    assert city("Once") in s.fields and city("Abasto") in s.fields
    assert any("Once" in w and "aproximado" in w for w in s.warnings)


def test_query_scope_circulo_de_sub_barrio():
    s = query_scope(area_from_spec("las canitas+200m"))
    assert s.fields == [city("Palermo")] and "Las Cañitas" in s.warnings[0]


def test_query_scope_avisa_si_sale_de_caba():
    assert any("fuera de CABA" in w for w in query_scope(area_from_spec("nunez+500m")).warnings)
    assert not any("fuera de CABA" in w for w in query_scope(area_from_spec("caballito+300m")).warnings)


def test_query_scope_resultado_independiente_del_cache():
    a = area_from_spec("belgrano+300m")
    s = query_scope(a)
    s.fields.clear()
    s.warnings.append("x")
    assert query_scope(a).fields and "x" not in query_scope(a).warnings


# ---- medición -------------------------------------------------------------------------------------------
def test_measure_geo_sobre_el_corpus():
    r = subprocess.run([sys.executable, str(KIT / "scripts/measure_geo.py"), "--json"],  # noqa: S603  # nosec B603
                       capture_output=True, text=True, cwd=KIT, check=False)
    assert r.returncode == 0, r.stderr
    m = json.loads(r.stdout)
    assert m["total"] == 264 and m["sin_coordenadas"] == 12
    assert m["dentro"] + m["fuera"] == 252 and sum(m["fuera_por_distancia"].values()) == m["fuera"]
    assert sum(m["fuera_por_barrio_oficial"].values()) == m["fuera"]
    assert m["dentro"] > m["fuera"] > 0


# ---- bordes de entrada y de datos -----------------------------------------------------------------------
def test_polygon_con_anillo_abierto_se_cierra_solo():
    abierto = square(-34.6, -58.44, 0.01)[:-1]          # sin repetir el primer vértice, como lo mandan algunas fuentes
    p = Polygon.from_geojson("X", {"type": "Polygon", "coordinates": [abierto]})
    assert p.contains(-34.6, -58.44) and not p.contains(-34.6, -58.46)
    assert p.distance_m(-34.6, -58.4525) == pytest.approx(0.0025 * geo._KX, rel=0.01)  # a la arista de cierre (borde oeste)


@pytest.mark.parametrize("radius", [0, -50.0, geo.MAX_RADIUS_M + 1])
def test_area_directa_rechaza_radio_fuera_de_rango(radius):
    with pytest.raises(ValueError, match="Radio fuera de rango"):
        Area(circles=(Circle(-34.56, -58.45, radius),))


@pytest.mark.parametrize("spec", ["-95,-58.4 r=300m", "-34.5,-181 r=300m", "91.0,-58.4 r=300m"])
def test_spec_circulo_con_coordenadas_imposibles(spec):
    with pytest.raises(ValueError, match="Coordenadas inválidas"):
        area_from_spec(spec)


def test_spec_ignora_segmentos_vacios_entre_comas():
    assert area_from_spec("belgrano,,colegiales,").barrios == ("Belgrano", "Colegiales")


def test_query_scope_de_un_circulo_en_el_rio_avisa_que_no_toca_caba():
    area = area_from_spec("-34.45,-58.30 r=300m")        # Río de la Plata, a ~15 km de la costa porteña
    s = query_scope(area)
    assert s.fields == [] and s.barrios == []
    assert any("no toca ningún barrio de CABA" in w for w in s.warnings)


def test_area_drawing_de_un_circulo_trae_el_circulo_y_no_poligonos():
    d = geo.area_drawing(area_from_spec("-34.56,-58.45 r=1200m +200m"))
    assert d["circle"] == {"lat": -34.56, "lon": -58.45, "radius_m": 1200.0}
    assert "geometry" not in d and d["margin_m"] == 200


def test_query_scope_barrio_sin_id_ni_vecinos_con_id_consulta_toda_caba(monkeypatch):
    tablas = {**geo._tables(), "city_of": {}}            # ningún barrio tiene id: caso límite de datos incompletos
    monkeypatch.setattr(geo, "_tables", lambda: tablas)
    fields, warnings, covered, names = geo._scope.__wrapped__(area_from_spec("belgrano"))
    assert fields == (("province", "6"),) and names == ("Capital Federal",)
    assert any("no tiene id en Zonaprop ni vecinos con id" in w for w in warnings) and covered == (BELGRANO,)


def test_query_scope_barrio_de_zonaprop_sin_centro_se_avisa_y_no_se_evalua(monkeypatch):
    tablas = {**geo._tables(), "unofficial": {"Barrio Fantasma": "999999"}}   # id de Zonaprop sin círculo aproximado
    monkeypatch.setattr(geo, "_tables", lambda: tablas)
    fields, warnings, _covered, _names = geo._scope.__wrapped__(area_from_spec("belgrano+300m"))
    assert ("city", "999999") not in fields
    assert any("Barrio Fantasma" in w and "no tiene centro aproximado" in w for w in warnings)
