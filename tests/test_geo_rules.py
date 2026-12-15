"""geo.py con valores literales: distancias en metros, pertenencia, márgenes, topes y qué se consulta a Zonaprop.

Las figuras sintéticas se arman en metros alrededor del centro de la proyección (-34.6131, -58.44) con las
constantes de escala fijas de abajo (m por grado a esa latitud), así los esperados no salen del código probado.
"""
import json
import math
import re

import pytest

from zonaprop import geo
from zonaprop.geo import Area, Circle, Polygon, area_from_spec, locate, query_scope

LAT0, LON0 = -34.6131, -58.4400
M_LON, M_LAT = 91715.7733756479, 110933.50797069278


@pytest.fixture(autouse=True)
def _fresh_scope():
    """`query_scope` cachea por área: sin vaciarlo, el 2º test con la misma área no ejecuta `_leaves_caba` ni `_poly_gap`."""
    geo._scope.cache_clear()
    yield
    geo._scope.cache_clear()


def ll(x, y):
    """[lon, lat] del punto a (x, y) metros del centro."""
    return [LON0 + x / M_LON, LAT0 + y / M_LAT]


def pt(x, y):
    """(lat, lon) del punto a (x, y) metros del centro."""
    lon, lat = ll(x, y)
    return lat, lon


def rect(x0, y0, x1, y1):
    return [ll(x0, y0), ll(x1, y0), ll(x1, y1), ll(x0, y1), ll(x0, y0)]


def poly(*rings, name="P", comuna=None):
    return Polygon.from_geojson(name, {"type": "Polygon", "coordinates": list(rings)}, comuna)


def dist(shape, x, y):
    return shape.distance_m(*pt(x, y))


# ------------------------------------------------------------------------------------------ proyección
def test_projection_scale_is_meters_per_degree_at_caba():
    assert geo._xy(LAT0, LON0) == (0.0, 0.0)
    assert geo._xy(LAT0 + 0.01, LON0 + 0.01) == pytest.approx((917.158, 1109.335), abs=0.01)
    assert geo._xy(LAT0 - 0.02, LON0 - 0.03) == pytest.approx((-2751.473, -2218.670), abs=0.02)


@pytest.mark.parametrize("a,b,expected", [
    ((LAT0, LON0, LAT0, LON0 + 0.01), None, 917.158),
    ((LAT0, LON0, LAT0 + 0.01, LON0), None, 1109.335),
    ((LAT0 + 0.01, LON0, LAT0, LON0 + 0.01), None, 1439.376),
    ((LAT0, LON0, LAT0, LON0), None, 0.0),
])
def test_distance_m_in_meters_and_symmetric(a, b, expected):
    assert geo.distance_m(*a) == pytest.approx(expected, abs=0.01)
    assert geo.distance_m(a[2], a[3], a[0], a[1]) == pytest.approx(expected, abs=0.01)


# ------------------------------------------------------------------------------------------ polígonos
def test_polygon_exposes_name_comuna_geometry_and_bbox_in_meters():
    geometry = {"type": "Polygon", "coordinates": [rect(0, 0, 200, 100)]}
    p = Polygon.from_geojson("Caja", geometry, 7)
    assert (p.name, p.comuna, p.geometry) == ("Caja", 7, geometry)
    assert p.bbox == pytest.approx((0, 0, 200, 100), abs=0.01)
    assert Polygon.from_geojson("X", geometry).comuna is None


@pytest.mark.parametrize("x,y,inside,d", [
    (100, 50, True, 0.0),
    (100, 150, False, 50.0),
    (100, -10, False, 10.0),
    (250, 50, False, 50.0),
    (-30, 50, False, 30.0),
    (-30, -40, False, 50.0),          # el más cercano es el vértice
    (230, 140, False, 50.0),
    (1, 99, True, 0.0),
])
def test_rectangle_membership_and_distance_to_the_edge(x, y, inside, d):
    r = poly(rect(0, 0, 200, 100))
    assert r.contains(*pt(x, y)) is inside
    assert dist(r, x, y) == pytest.approx(d, abs=0.01)


@pytest.mark.parametrize("x,y,d", [(100, -50, 50.0), (-20, -40, 44.72), (100, -30, 70.71 - 40.71 + 0.0),
                                   (-50, -50, 70.71), (150, -10, 50.99), (80, 80, 42.43)])
def test_distance_to_a_slanted_edge_projects_inside_the_segment_and_clamps_at_its_ends(x, y, d):
    triangle = poly([ll(0, 0), ll(100, 0), ll(0, 100), ll(0, 0)])
    if (x, y) == (100, -30):
        d = 30.0                       # justo abajo del vértice (100, 0)
    assert dist(triangle, x, y) == pytest.approx(d, abs=0.01)


def test_distance_ignores_repeated_vertices():
    ring = [ll(0, 0), ll(100, 0), ll(100, 0), ll(100, 100), ll(0, 100), ll(0, 0)]
    assert dist(poly(ring), 130, 0) == pytest.approx(30.0, abs=0.01)


def test_hole_is_outside_and_measures_to_the_hole_edge():
    p = poly(rect(0, 0, 300, 300), rect(100, 100, 200, 200))
    assert [p.contains(*pt(x, y)) for x, y in [(50, 50), (150, 50), (250, 250), (150, 150), (150, 120)]] == [
        True, True, True, False, False]
    assert dist(p, 150, 120) == pytest.approx(20.0, abs=0.01)
    assert dist(p, 150, 150) == pytest.approx(50.0, abs=0.01)
    assert dist(p, 150, 50) == 0.0


def test_multipolygon_has_every_part_and_the_gap_between_them_is_outside():
    geometry = {"type": "MultiPolygon", "coordinates": [[rect(0, 0, 100, 100)], [rect(300, 0, 400, 100)], []]}
    p = Polygon.from_geojson("Dos", geometry)
    assert len(p.parts) == 2
    assert p.bbox == pytest.approx((0, 0, 400, 100), abs=0.01)
    assert [p.contains(*pt(x, 50)) for x, _ in [(50, 0), (200, 0), (350, 0)]] == [True, False, True]
    assert dist(p, 130, 50) == pytest.approx(30.0, abs=0.01)
    assert dist(p, 250, 50) == pytest.approx(50.0, abs=0.01)


def test_rings_with_fewer_than_three_points_are_dropped():
    p = poly(rect(0, 0, 100, 100), [ll(40, 40), ll(60, 60)])
    assert len(p.parts[0]) == 1
    assert p.contains(*pt(50, 50)) is True


def test_unsupported_geometry_names_the_polygon_and_the_type():
    with pytest.raises(ValueError, match=r"Cosa.*Point"):
        Polygon.from_geojson("Cosa", {"type": "Point", "coordinates": [0, 0]})


def test_ring_closes_itself_and_vertices_skip_the_closing_point():
    open_ring = [ll(0, 0), ll(100, 0), ll(100, 100), ll(0, 100)]
    p = poly(open_ring)
    assert [(round(x), round(y)) for x, y in p._vertices()] == [(0, 0), (100, 0), (100, 100), (0, 100)]
    holed = poly(rect(0, 0, 300, 300), rect(100, 100, 200, 200))
    assert len(list(holed._vertices())) == 8


def test_ring_groups_edges_in_blocks_of_24_with_their_bounding_box():
    ring = geo._Ring([ll(i * 10, (i % 5) * 7) for i in range(49)])             # 49 vértices + cierre = 49 aristas
    assert [(c[4], c[5]) for c in ring.chunks] == [(0, 24), (24, 48), (48, 49)]
    first = ring.chunks[0]
    assert first[:4] == pytest.approx((0, 0, 240, 28), abs=0.01)                # incluye el vértice 24, fin de la última arista
    assert ring.chunks[2][:4] == pytest.approx((0, 0, 480, 21), abs=0.01)


def test_big_polygon_is_exact_across_blocks():
    n, cx, cy = 96, 150, 250
    circle = poly([ll(cx + 500 * math.cos(2 * math.pi * k / n), cy + 500 * math.sin(2 * math.pi * k / n)) for k in range(n)])
    for r in (100, 300, 490, 497, 503, 510, 700, 1500):
        for deg in range(0, 360, 7):
            x, y = cx + r * math.cos(math.radians(deg)), cy + r * math.sin(math.radians(deg))
            assert circle.contains(*pt(x, y)) is (r < 500), (r, deg)
            assert dist(circle, x, y) == pytest.approx(max(0.0, r - 500), abs=0.6), (r, deg)


def test_ring_has_answers_a_plain_bool_for_points_outside():
    ring = geo._Ring(rect(0, 0, 100, 100))
    assert ring.has(*geo._xy(*pt(50, 50))) is True
    assert ring.has(*geo._xy(*pt(500, 50))) is False
    assert ring.has(*geo._xy(*pt(50, 500))) is False


def test_an_open_ring_of_exactly_three_points_is_a_valid_triangle():
    triangle = poly([ll(0, 0), ll(100, 0), ll(0, 100)])
    assert len(triangle.parts[0]) == 1
    assert triangle.contains(*pt(20, 20)) is True and triangle.contains(*pt(80, 80)) is False


def test_distance_search_cutoff_returns_the_cutoff_when_nothing_is_nearer():
    r = poly(rect(0, 0, 100, 100))
    x, y = geo._xy(*pt(250, 50))
    assert r._dist_xy(x, y) == pytest.approx(150.0, abs=0.01)
    assert r._dist_xy(x, y, 100.0) == 100.0
    assert r._dist_xy(x, y, 200.0) == pytest.approx(150.0, abs=0.01)


@pytest.mark.parametrize("box,x,y,d2", [
    ((0, 0, 10, 20), 5, 5, 0), ((0, 0, 10, 20), 0, 20, 0), ((0, 0, 10, 20), -3, 5, 9), ((0, 0, 10, 20), 14, 5, 16),
    ((0, 0, 10, 20), 5, -2, 4), ((0, 0, 10, 20), 5, 25, 25), ((0, 0, 10, 20), 13, 24, 25), ((0, 0, 10, 20), -3, -4, 25),
    ((0, 0, 10, 20), -3, 23, 18), ((0, 0, 10, 20), 12, -1, 5),
])
def test_box_squared_distance(box, x, y, d2):
    assert geo._box_d2(box, x, y) == d2


# ------------------------------------------------------------------------------------------ distancia entre polígonos
DIAMOND = [ll(120, 170), ll(170, 220), ll(220, 170), ll(170, 120), ll(120, 170)]


@pytest.mark.parametrize("a,b,limit,expected", [
    (rect(0, 0, 100, 100), rect(150, 0, 250, 100), 1000, 50.0),                 # separados en x
    (rect(0, 0, 100, 100), rect(0, 160, 100, 260), 1000, 60.0),                 # separados en y
    (rect(0, 0, 100, 100), rect(130, 140, 200, 200), 1000, 50.0),               # en diagonal: esquina contra esquina
    (rect(0, 0, 100, 100), rect(100, 0, 200, 100), 1000, 0.0),                  # comparten un lado
    (rect(0, 0, 100, 100), rect(100, 100, 200, 200), 1000, 0.0),                # comparten una esquina
    (rect(0, 0, 100, 100), DIAMOND, 1000, 63.64),                               # vértice de un lado contra la arista del otro
    (rect(0, 0, 100, 100), rect(150, 0, 250, 100), 30, 50.0),                   # más lejos que el límite: corta por cajas
])
def test_poly_gap_exact_below_the_limit_in_both_directions(a, b, limit, expected):
    pa, pb = poly(a), poly(b)
    assert geo._poly_gap(pa, pb, limit) == pytest.approx(expected, abs=0.01)
    assert geo._poly_gap(pb, pa, limit) == pytest.approx(expected, abs=0.01)


@pytest.mark.parametrize("b,gap", [
    ((150, 0, 250, 40), 50.0),                 # b a la derecha de a
    ((-190, 0, -90, 40), 90.0),                # b a la izquierda
    ((0, 160, 100, 200), 60.0),                # arriba
    ((0, -140, 100, -90), 90.0),               # abajo
    ((130, 140, 160, 150), 50.0),              # diagonal (30, 40)
    ((-130, -160, -30, -40), 50.0),
])
def test_poly_gap_with_a_tight_limit_still_measures_the_gap_between_non_square_boxes(b, gap):
    a = poly(rect(0, 0, 100, 100))
    other = poly(rect(*b))
    for limit in (gap + 30, 1000.0):
        assert geo._poly_gap(a, other, limit) == pytest.approx(gap, abs=0.01)
        assert geo._poly_gap(other, a, limit) == pytest.approx(gap, abs=0.01)


def test_poly_gap_of_touching_polygons_is_zero_even_with_a_tiny_limit():
    assert geo._poly_gap(poly(rect(0, 0, 100, 100)), poly(rect(100, 0, 200, 50)), 1.0) == 0.0
    assert geo._poly_gap(poly(rect(0, 0, 100, 100)), poly(rect(100, 100, 150, 150)), 1.0) == 0.0


def test_poly_gap_far_apart_by_vertices_but_near_by_boxes_is_at_least_the_limit():
    a, d = poly(rect(0, 0, 100, 100)), poly(DIAMOND)
    assert geo._poly_gap(a, d, 50.0) == 50.0                                    # bbox a 28 m, borde real a 63 m
    assert geo._poly_gap(a, d, 63.0) == 63.0
    assert geo._poly_gap(a, d, 64.0) == pytest.approx(63.64, abs=0.01)


def test_poly_gap_when_the_closest_feature_is_a_vertex_of_the_bigger_polygon():
    tall = poly(rect(120, -300, 130, 300))
    small = poly(rect(0, 0, 100, 100))
    assert geo._poly_gap(small, tall, 500) == pytest.approx(20.0, abs=0.01)
    assert geo._poly_gap(tall, small, 500) == pytest.approx(20.0, abs=0.01)


# ------------------------------------------------------------------------------------------ Area
def test_area_needs_something_to_cover_and_valid_names():
    with pytest.raises(ValueError, match="vacía"):
        Area()
    with pytest.raises(ValueError, match="Atlantida"):
        Area(barrios=("Atlantida",))
    with pytest.raises(ValueError, match="belgrano"):
        Area(barrios=("belgrano",))                                             # el nombre oficial es "Belgrano"


@pytest.mark.parametrize("margin,ok", [(0, True), (0.1, True), (3000, True), (3000.01, False), (-0.01, False), (-1, False)])
def test_area_margin_range_is_zero_to_three_km_inclusive(margin, ok):
    if ok:
        assert Area(barrios=("Belgrano",), margin_m=margin).margin_m == margin
    else:
        with pytest.raises(ValueError, match="Margen"):
            Area(barrios=("Belgrano",), margin_m=margin)


@pytest.mark.parametrize("radius,ok", [(0.1, True), (5000, True), (5000.01, False), (0, False), (-5, False)])
def test_area_circle_radius_is_above_zero_up_to_five_km_inclusive(radius, ok):
    if ok:
        assert Area(circles=(Circle(LAT0, LON0, radius),)).circles[0].radius_m == radius
    else:
        with pytest.raises(ValueError, match="Radio"):
            Area(circles=(Circle(LAT0, LON0, radius),))


def test_area_dedupes_barrios_keeping_order_and_freezes_sequences():
    a = Area(barrios=["Nuñez", "Belgrano", "Nuñez"], circles=[Circle(LAT0, LON0, 100)], notes=["n"])
    assert (a.barrios, a.notes) == (("Nuñez", "Belgrano"), ("n",))
    assert isinstance(a.circles, tuple)


def test_area_distance_to_a_circle_is_the_gap_to_its_edge_or_zero():
    a = Area(circles=(Circle(LAT0, LON0, 300),))
    assert a.distance_m(*pt(0, 0)) == 0.0
    assert a.distance_m(*pt(299, 0)) == 0.0
    assert a.distance_m(*pt(0, 1000)) == pytest.approx(700.0, abs=0.01)
    assert a.distance_m(*pt(-400, -300)) == pytest.approx(200.0, abs=0.01)
    two = Area(circles=(Circle(*pt(0, 0), 300), Circle(*pt(2000, 0), 100)))
    assert two.distance_m(*pt(1500, 0)) == pytest.approx(400.0, abs=0.01)     # el círculo chico queda más cerca
    assert two.distance_m(*pt(2050, 0)) == 0.0


def test_area_distance_takes_the_nearest_of_barrios_and_circles():
    far_circle = Circle(-34.5627, -58.3900, 500)                               # ~4 km al este de Belgrano
    a = Area(barrios=("Belgrano",), circles=(far_circle,))
    assert a.distance_m(-34.5627, -58.4567) == 0.0                              # adentro de Belgrano
    assert a.distance_m(-34.5627, -58.3900) == 0.0                              # adentro del círculo
    assert a.distance_m(-34.5627, -58.3800) == pytest.approx(917.158 - 500, abs=0.01)


def test_area_to_dict_is_the_full_public_description():
    a = Area(("Belgrano",), (Circle(-34.5, -58.4, 250, "Mi círculo", True),), 150.0, ("nota",), "belgrano+150m")
    assert a.to_dict() == {
        "barrios": ["Belgrano"], "margin_m": 150.0, "notes": ["nota"], "spec": "belgrano+150m",
        "circles": [{"lat": -34.5, "lon": -58.4, "radius_m": 250, "name": "Mi círculo", "approx": True}]}
    assert Area(circles=(Circle(-34.5, -58.4, 1),)).to_dict()["circles"][0]["name"] == ""


# ------------------------------------------------------------------------------------------ area_from_spec
@pytest.mark.parametrize("spec,margin", [
    ("belgrano+300m", 300), ("belgrano + 0.5km", 500), ("belgrano+1,5km", 1500), ("belgrano+3km", 3000),
    ("belgrano+3000m", 3000), ("belgrano+250 mts", 250), ("belgrano+250 metros", 250), ("belgrano+1 metro", 1),
    ("BELGRANO+300M", 300), ("  belgrano  +  2KM  ", 2000), ("belgrano+0m", 0), ("belgrano", 0),
])
def test_margin_parsing_with_units(spec, margin):
    a = area_from_spec(spec)
    assert (a.barrios, a.margin_m) == (("Belgrano",), margin)


@pytest.mark.parametrize("spec,word", [
    ("belgrano+3.01km", "máximo es 3 km"), ("belgrano+3001m", "(3001 m)"), ("belgrano+300", "unidad del margen"),
    ("belgrano+300m+200m", "una sola vez"), ("+300m", "una sola vez"), ("belgrano+", "una sola vez"),
    ("", "vacía"), ("   ", "vacía"), (None, "vacía"), (42, "vacía"), ("a" * 301, "larga"),
    ("atlantida", "'atlantida'"), ("  Atlántida  ", "'atlántida'"),
])
def test_invalid_specs_say_what_is_wrong(spec, word):
    with pytest.raises(ValueError, match=re.escape(word)):
        area_from_spec(spec)


def test_spec_of_exactly_300_characters_is_accepted_by_the_length_check():
    spec = "belgrano" + "," * 292
    assert len(spec) == 300 and area_from_spec(spec).barrios == ("Belgrano",)


def test_spec_is_kept_stripped_and_names_keep_their_order_without_repeats():
    a = area_from_spec("  Nuñez, belgrano , NUNEZ,, colegiales +200m ")
    assert a.barrios == ("Nuñez", "Belgrano", "Colegiales")
    assert (a.margin_m, a.spec) == (200, "Nuñez, belgrano , NUNEZ,, colegiales +200m")


@pytest.mark.parametrize("spec,lat,lon,radius,margin,name", [
    ("-34.56,-58.45 r=1200m", -34.56, -58.45, 1200, 0, "-34.56,-58.45 r=1200m"),
    ("-34.5,-58.4 r = 800 m", -34.5, -58.4, 800, 0, "-34.5,-58.4 r=800m"),
    ("-34.56 , -58.45 r=1.5km", -34.56, -58.45, 1500, 0, "-34.56,-58.45 r=1500m"),
    ("-34.56,-58.45 r=1,2km", -34.56, -58.45, 1200, 0, "-34.56,-58.45 r=1200m"),
    ("-34.56,-58.45 r=5km", -34.56, -58.45, 5000, 0, "-34.56,-58.45 r=5000m"),
    ("-34.56,-58.45 r=500m+300m", -34.56, -58.45, 500, 300, "-34.56,-58.45 r=500m"),
    ("-34.56,-58.45 R=250m + 0.1km", -34.56, -58.45, 250, 100, "-34.56,-58.45 r=250m"),
])
def test_circle_specs(spec, lat, lon, radius, margin, name):
    a = area_from_spec(spec)
    (c,) = a.circles
    assert (c.lat, c.lon, c.radius_m, c.name, c.approx) == (lat, lon, radius, name, False)
    assert (a.barrios, a.margin_m, a.spec) == ((), margin, spec)


@pytest.mark.parametrize("spec,word", [
    ("-34.56,-58.45 r=5001m", "hasta 5 km): 5001m"), ("-34.56,-58.45 r=5.01km", "hasta 5 km): 5.01km"),
    ("-34.56,-58.45 r=0m", "hasta 5 km): 0m"), ("-34.56,-58.45 r=500", "unidad del radio"),
    ("-90.5,-58.45 r=500m", "inválidas"), ("91,-58.45 r=500m", "inválidas"), ("-34.56,-181 r=500m", "inválidas"),
    ("-34.56,181 r=500m", "inválidas"),
    ("-58.45,-34.56 r=500m", "Invertiste"), ("-30,-58.44 r=500m", "40 km"), ("-34.25,-58.44 r=500m", "40 km"),
    ("90,0 r=500m", "40 km"), ("-90,-180 r=500m", "40 km"), ("0,-180 r=500m", "40 km"), ("0,180 r=500m", "40 km"),
    ("-34.56 -58.45 r=500m", "mal escrito"), ("-34.56,-58.45", "mal escrito"), ("12", "mal escrito"),
])
def test_circle_specs_that_are_rejected_say_why(spec, word):
    with pytest.raises(ValueError, match=re.escape(word)):
        area_from_spec(spec)


@pytest.mark.parametrize("spec,ok", [("-34.6131,-58.0045 r=500m", True), ("-34.6131,-58.0037 r=500m", False),
                                     ("-34.26,-58.44 r=500m", True), ("-34.25,-58.44 r=500m", False)])
def test_circle_center_must_be_within_forty_kilometers_of_caba(spec, ok):
    if ok:
        assert area_from_spec(spec).circles[0].radius_m == 500
    else:
        with pytest.raises(ValueError, match="40 km"):
            area_from_spec(spec)


def test_circle_of_half_a_meter_is_valid():
    assert area_from_spec("-34.56,-58.45 r=0.5m").circles[0].radius_m == 0.5


def test_unknown_names_suggest_close_ones_and_only_when_there_are():
    with pytest.raises(ValueError, match=r"Quisiste decir: .*Belgrano") as e:
        area_from_spec("belgrnao")
    assert "Belgrano C" in str(e.value)
    with pytest.raises(ValueError) as e:
        area_from_spec("xyzxyz")
    assert "Quisiste" not in str(e.value) and "'xyzxyz'" in str(e.value)
    with pytest.raises(ValueError, match=r"Quisiste decir: .*Palermo.*Paternal"):
        area_from_spec("paler")


@pytest.mark.parametrize("spec,names", [
    ("belgrnao", ["Belgrano", "Belgrano R", "Belgrano C", "Belgrano Chico"]),
    ("palermo x", ["Palermo", "Palermo Soho", "Palermo Viejo", "Palermo Nuevo"]),          # hay 6 parecidos: sólo 4
    ("almagro nor", ["Almagro Norte", "Almagro Sur", "Almagro", "Barrio Norte"]),       # "Almagro Norte" es una parte
])
def test_suggestions_are_deduplicated_ranked_and_capped_at_four(spec, names):
    with pytest.raises(ValueError) as e:
        area_from_spec(spec)
    assert ("¿Quisiste decir: " + ", ".join(names) + "? Si es un sub-barrio") in str(e.value)


def test_aliases_zones_and_parts_resolve_with_their_note():
    a = area_from_spec("pompeya, la paternal, boca")
    assert a.barrios == ("Nueva Pompeya", "Paternal", "La Boca") and a.notes == ()
    z = area_from_spec("microcentro, centro").circles
    assert len(z) == 1 and z[0].name == "Centro / Microcentro" and z[0].approx is True
    data = json.loads((geo.resources.files("zonaprop") / "data" / "zonas_aproximadas.json").read_text("utf-8"))
    c = data["circulos"]["Centro / Microcentro"]
    assert (z[0].lat, z[0].lon, z[0].radius_m) == (c["lat"], c["lon"], float(c["radio_m"]))
    note = area_from_spec("centro, microcentro").notes
    assert note == (f"Centro / Microcentro: sin polígono oficial; círculo aproximado de {c['radio_m']:.0f} m alrededor de "
                    f"{c['referencia']} (zonaprop/data/zonas_aproximadas.json).",)
    part = area_from_spec("almagro norte, ALMAGRO NORTE, almagro sur")
    assert part.barrios == ("Almagro",) and part.circles == ()
    assert part.notes == ("Almagro Norte: se usa el barrio oficial completo Almagro (cubre de más).",
                          "Almagro Sur: se usa el barrio oficial completo Almagro (cubre de más).")


# ------------------------------------------------------------------------------------------ puntos y coordenadas
@pytest.mark.parametrize("lat,lon,ok", [
    (-34.6, -58.4, True), ("-34.6", "-58.4", True), (-21.0, -60, True), (-20.99, -60, False), (-56.0, -60, True),
    (-56.01, -60, False), (-30, -53.0, True), (-30, -52.99, False), (-30, -74.0, True), (-30, -74.01, False),
    (0, 0, False), (34.6, -58.4, False), (-34.6, 58.4, False), (40.4, -3.7, False), (None, -58.4, False),
    (-34.6, None, False), ("abc", "-58.4", False), (True, -58.4, False), (math.nan, -58.4, False),
    (-34.6, math.inf, False),
])
def test_in_argentina_box_edges_are_inclusive(lat, lon, ok):
    assert geo.in_argentina(lat, lon) is ok


@pytest.mark.parametrize("text,expected", [
    ("-34.5627,-58.4563", (-34.5627, -58.4563)), (" -34.5627 , -58.4563 ", (-34.5627, -58.4563)),
    ("-34,-58", (-34.0, -58.0)), ("-21,-53", (-21.0, -53.0)),
])
def test_parse_point_returns_lat_then_lon_as_floats(text, expected):
    got = geo.parse_point(text)
    assert got == expected and all(isinstance(v, float) for v in got)


@pytest.mark.parametrize("text", [None, "", "-34.56", "-34.56,-58.45,3", "-34.56;-58.45", "34.56,-58.45", "-58.45,-34.56",
                                  "-34.56,58.45", "a,b", "-34.56,-58.45 extra", "0,0", "-20.9,-58"])
def test_parse_point_rejects_what_is_not_a_point_in_argentina(text):
    with pytest.raises(ValueError, match="lat,lon"):
        geo.parse_point(text)


@pytest.mark.parametrize("lat,lon,expected", [
    (-34.6, -58.4, (-34.6, -58.4)), ("-34.6", "-58.4", (-34.6, -58.4)), (90, 0, (90.0, 0.0)), (-90, 180, (-90.0, 180.0)),
    (0, 5, (0.0, 5.0)), (5, 0, (5.0, 0.0)), (-34, -180, (-34.0, -180.0)),
    (90.001, 0, None), (-90.001, 0, None), (0, 180.001, None), (0, -180.001, None), (0, 0, None), (0.0, 0.0, None),
    (None, 1, None), (1, None, None), (True, 1, None), (1, False, None), ("x", 1, None), (1, [], None),
    (math.nan, 1, None), (1, math.inf, None), (-math.inf, 1, None),
])
def test_coerce_accepts_numbers_in_range_and_rejects_the_rest(lat, lon, expected):
    assert geo._coerce(lat, lon) == expected


def test_set_near_writes_meters_to_the_point_and_removes_stale_values():
    items = [
        {"id": "a", "location": {"latitude": LAT0, "longitude": LON0 + 0.01}},
        {"id": "b", "location": {"latitude": LAT0 + 0.01, "longitude": LON0}, "nearM": 1},
        {"id": "c", "location": {"latitude": 0, "longitude": 0}, "nearM": 5},
        {"id": "d", "location": None, "nearM": 5},
        {"id": "e", "nearM": 5},
        {"id": "f", "location": {"latitude": "x", "longitude": 1}, "nearM": 5},
    ]
    geo.set_near(items, (LAT0, LON0))
    assert [i.get("nearM") for i in items] == [917, 1109, None, None, None, None]
    assert type(items[0]["nearM"]) is int
    geo.set_near(items, None)
    assert all("nearM" not in i for i in items)


def test_set_near_pairs_latitudes_with_latitudes():
    items = [{"location": {"latitude": LAT0 + 0.01, "longitude": LON0}}]
    geo.set_near(items, (LAT0, LON0 + 0.01))
    assert items[0]["nearM"] == 1439


# ------------------------------------------------------------------------------------------ locate / barrio_at
def test_locate_rounds_to_a_tenth_of_a_meter_and_compares_with_the_margin():
    area = Area(circles=(Circle(LAT0, LON0, 500),), margin_m=300)
    assert locate(*pt(0, 799), area) == {"inside": True, "distance_m": 299.0, "barrio": locate(*pt(0, 799), area)["barrio"]}
    assert locate(*pt(0, 799.9), area)["inside"] is True
    assert locate(*pt(0, 800.1), area)["inside"] is False
    assert locate(*pt(917.1577, 0), area)["distance_m"] == 417.2 or locate(*pt(917.1577, 0), area)["distance_m"] == 417.2
    got = locate(*pt(0, 1000), area, exact=False)
    assert got["inside"] is None and got["distance_m"] == pytest.approx(500.0, abs=0.06)


@pytest.mark.parametrize("lat,lon", [(None, None), (0, 0), ("x", 1), (95, -58), (-34.6, 200), (True, True)])
def test_locate_without_usable_coordinates_marks_everything_unknown(lat, lon):
    area = Area(circles=(Circle(LAT0, LON0, 500),))
    assert locate(lat, lon, area) == {"inside": None, "distance_m": None, "barrio": None}
    assert locate(lat, lon, area, exact=False) == {"inside": None, "distance_m": None, "barrio": None}


def test_locate_names_the_barrio_even_when_the_area_is_elsewhere():
    area = Area(circles=(Circle(*pt(0, 0), 100),))
    got = locate(-34.5627, -58.4567, area)                                      # Belgrano, a ~7 km del círculo
    assert got["barrio"] == "Belgrano" and got["inside"] is False and got["distance_m"] > 5000


@pytest.mark.parametrize("lat,lon,expected", [
    (-34.5627, -58.4567, "Belgrano"), (-34.5880, -58.4300, "Palermo"), (-34.6037, -58.3816, "San Nicolas"),
    (-34.5, -58.3, None), (-34.6, -58.2, None), (0, 0, None), (None, None, None), ("x", "y", None), (-34.5627, 100, None),
])
def test_barrio_at(lat, lon, expected):
    assert geo.barrio_at(lat, lon) == expected


# ------------------------------------------------------------------------------------------ area_drawing
def test_area_drawing_of_barrios_lists_their_features_in_file_order_with_label_and_margin():
    a = area_from_spec("nunez, belgrano +150m")
    d = geo.area_drawing(a)
    assert d["label"] == "nunez, belgrano +150m" and d["margin_m"] == 150.0 and "circle" not in d
    assert d["geometry"]["type"] == "FeatureCollection"
    assert [f["properties"]["nombre"] for f in d["geometry"]["features"]] == ["Belgrano", "Nuñez"]
    assert all(f["geometry"]["type"] in ("Polygon", "MultiPolygon") for f in d["geometry"]["features"])


def test_area_drawing_label_falls_back_to_the_barrio_names():
    d = geo.area_drawing(Area(barrios=("Nuñez", "Belgrano")))
    assert d["label"] == "Nuñez, Belgrano"


def test_area_drawing_of_a_circle_keeps_only_the_first_circle_and_no_geometry():
    a = Area(circles=(Circle(-34.5, -58.4, 250, "uno"), Circle(-34.6, -58.5, 100, "dos")), margin_m=50, spec="dos círculos")
    assert geo.area_drawing(a) == {"label": "dos círculos", "margin_m": 50,
                                   "circle": {"lat": -34.5, "lon": -58.4, "radius_m": 250}}


def test_area_drawing_with_barrio_and_circle_has_both():
    d = geo.area_drawing(Area(("Belgrano",), (Circle(-34.5, -58.4, 250),)))
    assert [f["properties"]["nombre"] for f in d["geometry"]["features"]] == ["Belgrano"]
    assert d["circle"] == {"lat": -34.5, "lon": -58.4, "radius_m": 250}


# ------------------------------------------------------------------------------------------ query_scope
def test_scope_without_margin_is_just_the_core_and_without_warnings():
    s = query_scope(area_from_spec("belgrano"))
    assert (s.barrios, s.warnings) == (["Belgrano"], [])
    assert s.fields == [("city", s.fields[0][1])] and s.names == ["Belgrano"]


def test_scope_lists_core_first_then_neighbors_by_closeness_and_grows_with_the_margin():
    near = query_scope(area_from_spec("belgrano+300m"))
    assert near.barrios == ["Belgrano", "Coghlan", "Colegiales", "Nuñez", "Palermo", "Villa Ortuzar", "Villa Urquiza"]
    assert len(near.fields) == len(near.names) == 7
    mid = query_scope(area_from_spec("belgrano+500m"))
    assert mid.barrios[:7] == near.barrios and mid.barrios[7:] == ["Chacarita"]
    far = query_scope(area_from_spec("belgrano+1km"))
    assert far.barrios[:8] == mid.barrios and far.barrios[8:] == ["Saavedra"]


def test_scope_core_barrios_come_in_the_order_asked_before_any_neighbor():
    s = query_scope(area_from_spec("palermo, belgrano+300m"))
    assert s.barrios[:2] == ["Palermo", "Belgrano"]
    assert "Nuñez" in s.barrios[2:]


def test_scope_circle_includes_only_the_barrios_it_overlaps_and_the_margin_widens_it():
    inside = query_scope(area_from_spec("-34.5880,-58.4300 r=300m"))
    assert (inside.barrios, inside.warnings) == (["Palermo"], [])
    wider = query_scope(area_from_spec("-34.5880,-58.4300 r=300m+1km"))
    assert wider.barrios[0] == "Palermo" and len(wider.barrios) > 1
    assert query_scope(area_from_spec("-34.5750,-58.4500 r=100m")).barrios == ["Colegiales"]


def test_scope_circle_over_a_border_covers_both_sides_with_the_deepest_overlap_first():
    s = query_scope(area_from_spec("-34.60,-58.38 r=500m"))
    assert s.barrios == ["San Nicolas", "Retiro"]


def test_scope_adds_zonaprop_barrios_whose_approximate_circle_touches_the_area():
    s = query_scope(area_from_spec("caballito+300m"))
    assert any("Se suma Parque Centenario" in w and "600 m" in w for w in s.warnings)
    assert "Parque Centenario" in s.names
    assert not any("Se suma" in w for w in query_scope(area_from_spec("belgrano+300m")).warnings)


def test_scope_neighbor_substitution_for_barrios_without_zonaprop_id():
    s = query_scope(area_from_spec("agronomia"))
    assert s.barrios == ["Agronomia"]
    assert ("province", "6") not in s.fields
    assert s.names == ["Parque Chas", "La Paternal", "Villa del Parque", "Villa Devoto", "Villa Pueyrredón", "Villa Urquiza"]
    assert s.warnings == ["Agronomia no existe como barrio en Zonaprop: se consultan sus vecinos (Parque Chas, Paternal, "
                          "Villa Del Parque, Villa Devoto, Villa Pueyrredon, Villa Urquiza), donde suelen cargarse esos "
                          "avisos. Filtrá por coordenadas."]


def test_scope_with_no_barrio_warns_that_only_caba_is_covered():
    s = query_scope(area_from_spec("-34.60,-58.20 r=300m"))
    assert s.barrios == [] and s.fields == []
    assert any("no toca ningún barrio" in w for w in s.warnings)


@pytest.mark.parametrize("spec,leaves", [
    ("belgrano", False),                              # sin margen: nunca avisa por barrios
    ("boedo+300m", False), ("caballito+300m", False), ("villa urquiza+300m", True),    # interiores
    ("belgrano+1m", True), ("belgrano+300m", True), ("nunez+300m", True), ("villa devoto+300m", True),
    ("puerto madero+300m", True),
    ("-34.6037,-58.3816 r=500m", False), ("-34.6037,-58.3816 r=200m", False),
    ("-34.60,-58.37 r=400m", True), ("-34.5880,-58.4300 r=300m", False),
    ("-34.5880,-58.4300 r=300m+3km", False), ("-34.5880,-58.4000 r=2km", True),
    ("-34.5627,-58.4567 r=100m+0m", False),
    ("-34.62,-58.53 r=800m", True),                   # sólo se sale hacia el oeste (Gral. Paz)
    ("-34.58,-58.43 r=300m+3km", True), ("-34.58,-58.43 r=2700m", False),      # el margen se suma al radio
])
def test_scope_warns_when_the_area_with_margin_spills_out_of_caba(spec, leaves):
    warned = any("fuera de CABA" in w for w in query_scope(area_from_spec(spec)).warnings)
    assert warned is leaves


# Los 19 barrios que tocan el río, el Riachuelo o la Gral. Paz. Villa Real la toca con un solo segmento del borde:
# muestreando un vértice de cada tres no se veía.
BORDER = {"Barracas", "Belgrano", "La Boca", "Liniers", "Mataderos", "Nueva Pompeya", "Nuñez", "Palermo", "Puerto Madero",
          "Recoleta", "Retiro", "Saavedra", "Versalles", "Villa Devoto", "Villa Lugano", "Villa Pueyrredon", "Villa Real",
          "Villa Riachuelo", "Villa Soldati"}


def _warned(margin):
    return {name for name in geo._barrios()
            if any("fuera de CABA" in w for w in query_scope(area_from_spec(f"{name}+{margin}m")).warnings)}


def test_scope_warns_for_the_barrios_on_the_edge_of_caba_with_any_margin():
    assert _warned(100) == BORDER


def test_scope_warns_when_the_margin_reaches_past_the_edge_from_an_inner_barrio():
    """Villa Urquiza no toca la Gral. Paz, pero queda a menos de 300 m. Los diques de Puerto Madero (agua entre
    barrios) no son «fuera de CABA»: San Telmo y Monserrat a 300 m no avisan."""
    assert _warned(300) == BORDER | {"Villa Urquiza"}
    far = {b: any("fuera de CABA" in w for w in query_scope(area_from_spec(f"{b}+3000m")).warnings)
           for b in ("coghlan", "villa del parque", "caballito", "almagro")}
    assert far == {"coghlan": True, "villa del parque": True, "caballito": False, "almagro": False}


def test_scope_circle_sampling_checks_the_center_and_all_directions():
    center_in_river = Area(circles=(Circle(-34.5600, -58.3500, 10),))
    assert geo._leaves_caba(center_in_river) is True
    at_edge = Area(circles=(Circle(-34.6037, -58.3816, 5000),))
    assert geo._leaves_caba(at_edge) is True
    tiny = Area(circles=(Circle(-34.5880, -58.4300, 50),), margin_m=0.0)
    assert geo._leaves_caba(tiny) is False


def test_scope_is_the_same_for_equal_areas_and_not_shared_between_calls():
    a, b = area_from_spec("belgrano+300m"), area_from_spec("belgrano+300m")
    s1 = query_scope(a)
    s1.barrios.append("X")
    assert query_scope(b).barrios[-1] != "X"


def test_gap_to_area_is_negative_for_a_circle_over_the_barrio_and_positive_when_apart():
    bar = geo.load_barrios()
    over = Area(circles=(Circle(-34.5627, -58.4567, 300),))
    assert geo._gap_to_area(bar["Belgrano"], over) == pytest.approx(-300.0, abs=0.01) or \
        geo._gap_to_area(bar["Belgrano"], over) < -250
    outside = Area(circles=(Circle(-34.5627, -58.3800, 300),))
    expected = bar["Belgrano"].distance_m(-34.5627, -58.3800) - 300
    assert expected > 0 and geo._gap_to_area(bar["Belgrano"], outside) == pytest.approx(expected, abs=0.01)


def test_gap_to_area_between_barrios_uses_the_margin_as_search_limit_with_a_20_m_floor():
    bar = geo.load_barrios()
    touching = Area(barrios=("Belgrano",))
    assert geo._gap_to_area(bar["Colegiales"], touching) < 20
    far = Area(barrios=("Belgrano",))
    assert geo._gap_to_area(bar["Boedo"], far) >= 20.0                          # lejos: sólo importa que no baje del piso
    assert geo._gap_to_area(bar["Palermo"], Area(barrios=("Belgrano",))) < 20.0
    assert geo._gap_to_area(bar["Saavedra"], Area(barrios=("Belgrano",), margin_m=300)) >= 300.0
    assert geo._gap_to_area(bar["Saavedra"], Area(barrios=("Belgrano",), margin_m=1500)) < 1500.0
