"""parse_url: qué filtros produce cada regla de slug, y qué queda como ubicación o sin entender."""
import pytest

from zonaprop.urlparse import ParsedUrl, parse_url, slugify


def _p(slug: str) -> ParsedUrl:
    return parse_url(f"https://www.zonaprop.com.ar/{slug}.html")


# -- tipo de propiedad y operación --------------------------------------------
@pytest.mark.parametrize("slug,tipo,oper,loc", [
    ("inmuebles-venta", "", "1", None),
    ("departamentos-alquiler-palermo", "2", "2", "palermo"),
    ("casas-venta-belgrano", "1", "1", "belgrano"),
    ("ph-alquiler", "2001", "2", None),
    ("locales-comerciales-alquiler-nunez", "5", "2", "nunez"),
    ("oficinas-comerciales-venta", "4", "1", None),
    ("galpones-alquiler", "8", "2", None),
    ("departamentos-alquiler-temporal-palermo", "2", "4", "palermo"),   # el slug más largo gana a "alquiler"
    ("departamentos-venta-alquiler", "2", "1", "alquiler"),             # sólo la primera operación se consume
])
def test_type_operation_and_location(slug, tipo, oper, loc):
    p = _p(slug)
    assert p.filters["tipoDePropiedad"] == tipo
    assert p.filters["tipoDeOperacion"] == oper
    assert p.location_slug == loc


def test_no_operation_leaves_it_out_and_keeps_location():
    p = _p("departamentos-palermo")
    assert p.filters == {"tipoDePropiedad": "2"}
    assert p.location_slug == "palermo"


def test_type_prefix_must_end_at_a_dash():
    # "casas" no es prefijo de "casasx": tipo desconocido, no "casas" + "x"
    with pytest.raises(ValueError, match="Tipo de propiedad"):
        _p("casasx-venta")


def test_longest_type_wins():
    assert _p("locales-comerciales-venta").filters["tipoDePropiedad"] == "5"
    assert _p("quintas-vacacionales-venta").filters["tipoDePropiedad"] == "11"


# -- rangos de precio y moneda ------------------------------------------------
@pytest.mark.parametrize("slug,want", [
    ("menos-900000-pesos", {"preciomax": 900000, "moneda": "1"}),
    ("menos-150000-dolares", {"preciomax": 150000, "moneda": "2"}),
    ("menos-150000-dolar", {"preciomax": 150000, "moneda": "2"}),
    ("mas-500000-pesos", {"preciomin": 500000, "moneda": "1"}),
    ("mas-90000-dolares", {"preciomin": 90000, "moneda": "2"}),
    ("500000-900000-pesos", {"preciomin": 500000, "preciomax": 900000, "moneda": "1"}),
    ("80000-120000-dolares", {"preciomin": 80000, "preciomax": 120000, "moneda": "2"}),
])
def test_price_slug_filters(slug, want):
    p = _p(f"departamentos-alquiler-palermo-{slug}")
    assert {k: p.filters[k] for k in ("preciomin", "preciomax", "moneda") if k in p.filters} == want
    assert p.location_slug == "palermo"          # el precio se consume: no queda en la ubicación


def test_price_without_location_has_no_location():
    p = _p("departamentos-alquiler-menos-900000-pesos")
    assert p.filters["preciomax"] == 900000
    assert p.location_slug is None


def test_price_range_does_not_set_other_bound_for_open_slugs():
    assert "preciomin" not in _p("departamentos-alquiler-menos-900000-pesos").filters
    assert "preciomax" not in _p("departamentos-alquiler-mas-500000-pesos").filters


# -- ambientes y habitaciones -------------------------------------------------
@pytest.mark.parametrize("slug,want", [
    ("2-ambientes", {"ambientesminimo": 2, "ambientesmaximo": 2}),
    ("1-ambiente", {"ambientesminimo": 1, "ambientesmaximo": 1}),
    ("2-habitaciones", {"habitacionesminimo": 2, "habitacionesmaximo": 2}),
    ("1-habitacion", {"habitacionesminimo": 1, "habitacionesmaximo": 1}),
])
def test_rooms_slug_filters(slug, want):
    p = _p(f"departamentos-alquiler-nunez-{slug}")
    got = {k: v for k, v in p.filters.items() if k.startswith(("ambientes", "habitaciones"))}
    assert got == want
    assert p.location_slug == "nunez"


def test_mas_de_ambientes_means_more_than_n():
    p = _p("departamentos-alquiler-mas-de-3-ambientes")
    assert p.filters["ambientesminimo"] == 4
    assert "ambientesmaximo" not in p.filters
    assert p.location_slug is None


def test_mas_de_un_ambiente_in_singular_is_the_same_rule():
    p = _p("departamentos-alquiler-palermo-mas-de-1-ambiente")
    assert (p.filters["ambientesminimo"], p.location_slug) == (2, "palermo") and "ambientesmaximo" not in p.filters


@pytest.mark.parametrize("slug", [
    "departamentos-alquiler-palermo-mas-de-2-habitaciones",
    "departamentos-alquiler-palermo-desde-2-hasta-3-ambientes",
    "departamentos-alquiler-hasta-2-ambientes",
])
def test_an_unknown_range_is_an_error_and_never_a_location_to_look_up(slug):
    """Si quedara como ubicación («palermo-mas-de»), el servicio leería 8 páginas del sitio buscándola."""
    with pytest.raises(ValueError, match="rango no reconocido"):
        _p(slug)


def test_rooms_and_price_combine():
    p = _p("departamentos-alquiler-belgrano-2-ambientes-menos-900000-pesos")
    assert p.filters == {
        "tipoDePropiedad": "2", "tipoDeOperacion": "2",
        "ambientesminimo": 2, "ambientesmaximo": 2, "preciomax": 900000, "moneda": "1",
    }
    assert p.location_slug == "belgrano"


def test_multiword_location_survives_filter_removal():
    p = _p("departamentos-alquiler-villa-devoto-2-ambientes-mas-100-dolares")
    assert p.location_slug == "villa-devoto"
    assert p.filters["preciomin"] == 100


def test_rooms_digits_need_word_boundary():
    # "12-ambientes" no es "2-ambientes"
    assert _p("departamentos-alquiler-12-ambientes").filters["ambientesminimo"] == 12


# -- orden, página, ruta y errores --------------------------------------------
def test_sort_slug_removed_from_location_and_page_parsed():
    p = _p("departamentos-alquiler-palermo-orden-precio-ascendente-pagina-4")
    assert p.filters["sort"] == "price_asc"
    assert p.location_slug == "palermo"
    assert p.page == 4
    assert p.path == "/departamentos-alquiler-palermo-orden-precio-ascendente.html"


def test_default_page_and_path():
    p = _p("departamentos-alquiler-palermo")
    assert p.page == 1
    assert p.path == "/departamentos-alquiler-palermo.html"
    assert p.unparsed == []


@pytest.mark.parametrize("url", [
    "http://www.zonaprop.com.ar/departamentos-venta.html",      # sin https
    "https://zonaprop.com.ar.evil.com/departamentos-venta.html",
    "https://evil.com/departamentos-venta.html",
    "https://www.zonaprop.com.ar/Departamentos-venta.html",    # mayúsculas: fuera de [a-z0-9-]
    "https://www.zonaprop.com.ar/departamentos venta.html",
    "/departamentos-venta%0d%0a.html",
])
def test_rejected_urls(url):
    with pytest.raises(ValueError):
        parse_url(url)


def test_host_without_www_is_accepted():
    assert parse_url("https://zonaprop.com.ar/departamentos-venta.html").filters["tipoDeOperacion"] == "1"


def test_error_message_names_the_input():
    with pytest.raises(ValueError, match=r"evil\.com"):
        parse_url("https://evil.com/departamentos-venta.html")
    with pytest.raises(ValueError, match="naves"):
        parse_url("/naves-venta.html")


# -- slugify ------------------------------------------------------------------
@pytest.mark.parametrize("text,want", [
    ("Núñez", "nunez"),
    ("Las Cañitas", "las-canitas"),
    ("  Villa   Devoto! ", "villa-devoto"),
    ("Palermo Hollywood", "palermo-hollywood"),
    ("A/B_C", "a-b-c"),
])
def test_slugify(text, want):
    assert slugify(text) == want


# -- bordes de la ruta --------------------------------------------------------
def test_relative_path_with_directories_uses_last_segment():
    assert parse_url("/inmuebles/listado/departamentos-venta.html").filters["tipoDeOperacion"] == "1"


def test_relative_slug_without_leading_slash():
    assert parse_url("departamentos-venta.html").filters["tipoDeOperacion"] == "1"


def test_only_first_question_mark_cuts_the_query():
    assert parse_url("/departamentos-venta.html?a=1?b=2").filters["tipoDeOperacion"] == "1"


def test_location_around_a_filter_is_joined_with_one_dash():
    p = _p("departamentos-alquiler-belgrano-2-ambientes-nunez")
    assert p.filters["ambientesminimo"] == 2
    assert p.location_slug == "belgrano-nunez"


@pytest.mark.parametrize("url,keyword", [
    ("/departamentos-venta", "No parece"),                       # sin .html
    ("/Departamentos-venta.html", "caracteres no permitidos"),
])
def test_errors_say_what_is_wrong(url, keyword):
    with pytest.raises(ValueError, match=keyword):
        parse_url(url)


@pytest.mark.parametrize("tail,keyword", [
    (".txt", "No parece"),
    ("-X.html", "caracteres no permitidos"),
])
def test_errors_echo_only_80_chars_of_the_url(tail, keyword):
    url = "/" + "a" * 100 + tail
    with pytest.raises(ValueError, match=keyword) as exc:
        parse_url(url)
    assert url[:80] in str(exc.value)
    assert url[:81] not in str(exc.value)


def test_foreign_host_error_echoes_only_80_chars():
    url = "https://evil.example/" + "a" * 100 + ".html"
    with pytest.raises(ValueError, match=r"zonaprop\.com\.ar") as exc:
        parse_url(url)
    assert url[:80] in str(exc.value)
    assert url[:81] not in str(exc.value)
