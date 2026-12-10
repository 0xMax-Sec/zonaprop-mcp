"""Normalizador (helpers privados) y parser de URL: bordes que no cubren test_zonaprop.py ni test_security.py."""
import pytest

from zonaprop import normalize as nz
from zonaprop.normalize import (
    BASE_URL,
    ON_REQUEST,
    _currency,
    _dubious_expenses,
    _images,
    _is_duplicate,
    _listing_url,
    _num,
    _price,
)
from zonaprop.urlparse import parse_url


# -- _num ---------------------------------------------------------------------
@pytest.mark.parametrize("raw,want", [
    (None, None),
    ("", None),
    ("consultar", None),                 # sin dígitos
    ("1.234,5", 1234.5),                 # formato argentino
    ("1.300.000", 1300000),              # punto de miles
    ("85.5", 85.5),                      # un solo decimal no es miles
    ("85.0", 85),                        # entero escrito como decimal vuelve int
    ("a estrenar", 0),
    ("En construcción", 0),
    ("en construccion", 0),
    ("$ 1.500", 1500),                   # símbolo y espacios se ignoran
    ("1.2.3,4,5", None),                 # basura: no parsea, sin excepción
    ("--", None),
    ("-", None),
])
def test_num(raw, want):
    got = _num(raw)
    assert got == want
    if isinstance(want, int):
        assert isinstance(got, int)


def test_num_passes_numbers_through():
    assert _num(7) == 7 and _num(2.5) == 2.5


# -- _currency ----------------------------------------------------------------
@pytest.mark.parametrize("cur,cur_id,want", [
    ("USD", "1", "ARS"),                 # el id conocido gana sobre el texto
    ("$", 2, "USD"),                     # id numérico también
    ("U$S", "9", "USD"),                 # id desconocido: cae al texto
    ("  US$ ", None, "USD"),             # texto con espacios
    ("EUR", None, "EUR"),                # moneda no catalogada: se devuelve tal cual
    (None, None, None),
    ("", None, None),
    ("   ", None, None),
])
def test_currency(cur, cur_id, want):
    assert _currency(cur, cur_id) == want


# -- _price -------------------------------------------------------------------
def _op(op_id, name, amount, cur="$", cur_id="1"):
    return {"operationType": {"operationTypeId": op_id, "name": name},
            "prices": [{"amount": amount, "currency": cur, "currencyId": cur_id, "formattedAmount": str(amount)}]}


def test_price_without_operations_is_on_request_and_a_copy():
    operation, price = _price({})
    assert operation is None and price["onRequest"] is True and price["amount"] is None
    price["amount"] = 99
    price["onRequest"] = False
    assert ON_REQUEST == {"amount": None, "currency": None, "raw": None, "onRequest": True}  # no se contaminó


def test_price_picks_requested_operation_else_first():
    p = {"priceOperationTypes": [_op("1", "Venta", 150000, "USD", "2"), _op("2", "Alquiler", 800000)]}
    op, price = _price(p, "2")
    assert op == "rent" and price["amount"] == 800000 and price["currency"] == "ARS"
    op, price = _price(p, "1")
    assert op == "sale" and price["currency"] == "USD"
    op, _ = _price(p, "4")               # no está: la primera
    assert op == "sale"
    op, _ = _price(p)                    # sin pedir: la primera
    assert op == "sale"


@pytest.mark.parametrize("amount", [0, "0", None])
def test_price_zero_or_missing_amount_is_on_request(amount):
    op, price = _price({"priceOperationTypes": [_op("2", "Alquiler", amount)]})
    assert op == "rent" and price["onRequest"] is True


# -- _images ------------------------------------------------------------------
def _pics(*pics):
    return {"visiblePictures": {"pictures": list(pics)}}


def test_images_string_dict_and_missing():
    assert _images(_pics("https://img/a.jpg")) == ["https://img/a.jpg"]
    assert _images({}) == [] and _images({"visiblePictures": None}) == []


def test_images_dict_takes_one_http_url_and_ignores_the_rest():
    pic = {"a": "https://img/a", "b": "https://img/b", "c": "ftp://img/c", "d": 5}
    assert _images(_pics(pic)) == ["https://img/b"]  # la clave mayor que sea URL http


def test_images_dict_without_urls_is_skipped():
    assert _images(_pics({"a": "ftp://x", "b": None}, "https://img/ok")) == ["https://img/ok"]


# -- _is_duplicate ------------------------------------------------------------
@pytest.mark.parametrize("p,want", [
    ({"duplicated": True}, True),
    ({"avisoDuplicado": "aviso_sinduplicado_123"}, False),
    ({"avisoDuplicado": "aviso_duplicado_123"}, True),
    ({}, False),
    ({"avisoDuplicado": ""}, False),
])
def test_is_duplicate(p, want):
    assert _is_duplicate(p) is want


# -- _listing_url -------------------------------------------------------------
SHORT = f"{BASE_URL}/propiedades/-42.html"


@pytest.mark.parametrize("url,want", [
    ("/propiedades/x.html?foo=1", f"{BASE_URL}/propiedades/x.html"),
    (f"{BASE_URL}/propiedades/y.html?utm=1", f"{BASE_URL}/propiedades/y.html"),
    ("//evil.com/x", SHORT),
    ("https://evil.com/x", SHORT),
    (f"{BASE_URL}.evil.com/x", SHORT),   # prefijo del host, pero otro dominio
    ("javascript:alert(1)", SHORT),
    ("", SHORT),
    (None, SHORT),
])
def test_listing_url(url, want):
    assert _listing_url({"url": url}, "42") == want


# -- _dubious_expenses --------------------------------------------------------
def _item(exp_amount, exp_cur="ARS", ptype="apartment", price=800_000, price_cur="ARS", on_request=False):
    return {"expenses": {"amount": exp_amount, "currency": exp_cur}, "propertyType": ptype,
            "price": {"amount": price, "currency": price_cur, "onRequest": on_request}}


@pytest.mark.parametrize("item,want", [
    (_item(1), True),                                    # "$1": error de carga
    (_item(nz.DUBIOUS_EXPENSES_ARS - 1), True),
    (_item(nz.DUBIOUS_EXPENSES_ARS), False),             # el piso es estricto
    (_item(100_000, exp_cur="USD"), False),              # otra moneda: no se juzga
    (_item(1, exp_cur="USD"), False),
    (_item(1, exp_cur=None), True),                      # sin moneda se asume ARS
    (_item(2_000_000), True),                            # vivienda: expensas > alquiler
    (_item(2_000_000, ptype="house"), True),
    (_item(2_000_000, ptype="office"), False),           # oficina grande: puede pasar
    (_item(2_000_000, on_request=True, price=None), False),   # precio a consultar: no hay con qué comparar
    (_item(2_000_000, price_cur="USD", price=500), False),    # alquiler en USD: no se compara
    (_item(2_000_000, price=None), True),                # sin monto de alquiler cuenta como 0
    (_item(100_000), False),
])
def test_dubious_expenses(item, want):
    assert _dubious_expenses(item) is want


def test_dubious_expenses_never_sees_a_missing_amount_through_normalize():
    """normalize deja `expenses = None` cuando no hay monto (0 o vacío), así que `_dubious_expenses` no recibe amount=None."""
    for raw in (None, "", 0, "0", "consultar"):
        it = nz.normalize({"postingId": "1", "expenses": {"amount": raw, "currency": "$", "currencyId": "1"}})
        assert it["expenses"] is None


# -- parse_url ----------------------------------------------------------------
@pytest.mark.parametrize("url", ["/departamentos-alquiler-nunez", "/departamentos-alquiler-nunez.php",
                                 "https://www.zonaprop.com.ar/", "/"])
def test_parse_url_requires_html_slug(url):
    with pytest.raises(ValueError):
        parse_url(url)


def test_parse_url_strips_page_suffix_from_path():
    p = parse_url("/departamentos-alquiler-nunez-pagina-3.html")
    assert p.page == 3 and p.path == "/departamentos-alquiler-nunez.html" and p.location_slug == "nunez"


@pytest.mark.parametrize("slug,sort", [
    ("orden-publicado-descendente", "more_recent"),
    ("orden-precio-ascendente", "price_asc"),
    ("orden-precio-descendente", "price_desc"),
])
def test_parse_url_sort_slug_sets_sort_only(slug, sort):
    p = parse_url(f"/departamentos-alquiler-nunez-{slug}.html")
    assert p.filters == {"tipoDePropiedad": "2", "tipoDeOperacion": "2", "sort": sort}
    assert p.location_slug == "nunez" and p.unparsed == []


def test_parse_url_sort_slug_without_location_leaves_none():
    p = parse_url("/departamentos-alquiler-orden-publicado-descendente.html")
    assert p.location_slug is None and p.filters["sort"] == "more_recent"


def test_parse_url_unknown_property_type():
    with pytest.raises(ValueError, match="Tipo de propiedad"):
        parse_url("/naves-espaciales-alquiler-nunez.html")


def test_parse_url_relative_ignores_query():
    p = parse_url("/departamentos-alquiler-nunez.html?x=1&page=9")
    assert p.location_slug == "nunez" and p.page == 1 and p.path == "/departamentos-alquiler-nunez.html"
