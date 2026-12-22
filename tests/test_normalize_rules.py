"""normalize: qué dato sale de cada campo crudo (precio, moneda, ubicación, flags, descarte) con avisos sintéticos."""
import pytest

from zonaprop.normalize import (
    clean_text,
    compact,
    csv_safe,
    is_complete,
    is_suspicious_price,
    normalize,
    quality_flags,
)

NOW = "2026-12-01T10:00:00+00:00"


def _chain(*levels):
    """[(label, name, id), ...] de lo más chico a lo más grande -> nodo `location` anidado."""
    node = None
    for label, name, lid in reversed(levels):
        node = {"label": label, "name": name, "locationId": lid, "parent": node}
    return node


def _posting_location(levels, lat=-34.5, lon=-58.4, address=None):
    pl = {"location": _chain(*levels)}
    if address:
        pl["address"] = address
    if lat is not None or lon is not None:
        pl["postingGeolocation"] = {"geolocation": {"latitude": lat, "longitude": lon}}
    return pl


def _raw(**over):
    base = {
        "postingId": 111,
        "title": "Depto 2 amb",
        "url": "/propiedades/clasificado/x-111.html?utm=1",
        "postingType": "PROPERTY",
        "realEstateType": {"name": "Departamentos", "realEstateTypeId": "2"},
        "priceOperationTypes": [{
            "operationType": {"name": "Alquiler", "operationTypeId": "2"},
            "prices": [{"amount": 600000, "currency": "$", "currencyId": "1", "formattedAmount": "600.000"}],
        }],
        "expenses": {"amount": 140000, "currency": "$"},
        "mainFeatures": {
            "CFT100": {"label": "Superficie total", "value": "32"},
            "CFT101": {"label": "Superficie cubierta", "value": "30"},
            "CFT1": {"label": "Ambientes", "value": "2"},
            "CFT2": {"label": "Dormitorio", "value": "1"},
            "CFT3": {"label": "Baño", "value": "1"},
            "CFT5": {"label": "Antigüedad", "value": "40"},
            "CFT7": {"label": "Cocheras", "value": "1"},
        },
        "publisher": {"name": "Inmo X", "publisherId": 777},
        "whatsApp": "+54 11 5555-0000",
        "postingLocation": _posting_location(
            [("BARRIO", "Núñez", "V1-C-1"), ("CIUDAD", "Capital Federal", "V1-B-6")],
            address={"name": "Av Cabildo al 4200", "visibility": "EXACT"}),
        "visiblePictures": {"pictures": [{"url360x266": "https://img/a-360.jpg", "url730x532": "https://img/a-730.jpg"}]},
        "avisoDuplicado": "aviso_sinduplicado_111",
        "modified_date": "2026-11-25T11:48:25-0500",
        "status": "ONLINE",
    }
    base.update(over)
    return base


def _op(op_id, name, amount, currency="$", currency_id=None, formatted="1"):
    return {"operationType": {"name": name, "operationTypeId": op_id},
            "prices": [{"amount": amount, "currency": currency, "currencyId": currency_id, "formattedAmount": formatted}]}


def _n(**over):
    return normalize(_raw(**over), scraped_at=NOW)


# -- el aviso completo --------------------------------------------------------
def test_full_posting_maps_every_field():
    assert normalize(_raw(), scraped_at=NOW) == {
        "id": "111",
        "url": "https://www.zonaprop.com.ar/propiedades/clasificado/x-111.html",
        "source": "zonaprop",
        "country": "AR",
        "scrapedAt": NOW,
        "title": "Depto 2 amb",
        "description": None,
        "operation": "rent",
        "propertyType": "apartment",
        "postingType": "PROPERTY",
        "price": {"amount": 600000, "currency": "ARS", "raw": "$ 600.000", "onRequest": False},
        "expenses": {"amount": 140000, "currency": "ARS"},
        "totalAreaM2": 32,
        "coveredAreaM2": 30,
        "rooms": 2,
        "bedrooms": 1,
        "bathrooms": 1,
        "parkingSpaces": 1,
        "ageYears": 40,
        "location": {
            "address": "Av Cabildo al 4200",
            "addressVisibility": "EXACT",
            "neighborhood": "Núñez",
            "subNeighborhood": None,
            "city": "Capital Federal",
            "province": None,
            "country": "AR",
            "latitude": -34.5,
            "longitude": -58.4,
            "hierarchy": [{"level": "BARRIO", "name": "Núñez", "id": "V1-C-1"},
                          {"level": "CIUDAD", "name": "Capital Federal", "id": "V1-B-6"}],
        },
        "images": ["https://img/a-730.jpg"],
        "contact": {"agencyName": "Inmo X", "publisherId": "777", "whatsapp": "+54 11 5555-0000"},
        "modifiedAt": "2026-11-25T11:48:25-0500",
        "isDuplicate": False,
        "status": "ONLINE",
        "flags": [],
    }


def test_default_scraped_at_is_utc_iso_seconds():
    got = normalize(_raw())["scrapedAt"]
    assert got.endswith("+00:00")
    assert "." not in got
    assert len(got) == len("2026-12-01T10:00:00+00:00")


def test_missing_posting_id_is_the_string_none_and_incomplete():
    item = normalize({"title": "x"}, scraped_at=NOW)
    assert item["id"] == "None"
    assert not is_complete(item)


def test_title_and_description_fallbacks():
    assert _n(title=None, generatedTitle="Generado")["title"] == "Generado"
    assert _n(title="Propio", generatedTitle="Generado")["title"] == "Propio"
    assert _n(title=None)["title"] is None
    assert _n(description="<b>vieja</b>", descriptionNormalized="nueva")["description"] == "nueva"
    assert _n(description="<b>vieja</b>")["description"] == "vieja"
    assert len(_n(description="a" * 5000)["description"]) == 4000
    assert len(_n(title="a" * 300)["title"]) == 200


def test_contact_fields_are_cleaned_and_bounded():
    item = _n(publisher={"name": "N" * 200}, whatsApp="9" * 50)
    assert item["contact"] == {"agencyName": "N" * 120, "publisherId": None, "whatsapp": "9" * 30}
    assert _n(publisher={"name": "A", "publisherId": 0})["contact"]["publisherId"] is None
    assert _n(publisher=None)["contact"] == {"agencyName": None, "publisherId": None, "whatsapp": "+54 11 5555-0000"}


@pytest.mark.parametrize("rt,want", [
    ({"realEstateTypeId": "1"}, "house"),
    ({"realEstateTypeId": 2001}, "ph"),
    ({"realEstateTypeId": "32"}, "garage"),
    ({"realEstateTypeId": "999", "name": "Terrenos Raros"}, "terrenos raros"),
    ({"realEstateTypeId": "999"}, None),
    ({"name": "Cocheras"}, "cocheras"),
])
def test_property_type(rt, want):
    assert _n(realEstateType=rt)["propertyType"] == want


def test_listing_url_only_keeps_zonaprop_links():
    base = "https://www.zonaprop.com.ar"
    assert _n(url="/propiedades/a-1.html?x=1")["url"] == base + "/propiedades/a-1.html"
    assert _n(url=base + "/propiedades/a-1.html?x=1")["url"] == base + "/propiedades/a-1.html"
    for bad in ("//evil.com/x", "https://evil.com/x", "javascript:alert(1)", base + ".evil.com/x", None):
        assert _n(url=bad)["url"] == base + "/propiedades/-111.html"


def test_duplicate_markers():
    assert _n(avisoDuplicado="aviso_sinduplicado_111")["isDuplicate"] is False
    assert _n(avisoDuplicado=None)["isDuplicate"] is False
    assert _n(avisoDuplicado="aviso_999")["isDuplicate"] is True
    assert _n(avisoDuplicado="aviso_sinduplicado_1", duplicated=True)["isDuplicate"] is True


def test_images_prefer_largest_and_skip_non_http():
    pics = [
        {"url360x266": "https://i/1-360.jpg", "url730x532": "https://i/1-730.jpg"},
        "https://i/2.jpg",
        {"url360x266": "ftp://i/3.jpg", "other": 5},
        {"url360x266": "https://i/4-360.jpg"},
    ]
    assert _n(visiblePictures={"pictures": pics})["images"] == ["https://i/1-730.jpg", "https://i/2.jpg", "https://i/4-360.jpg"]
    assert _n(visiblePictures=None)["images"] == []


# -- operación, precio y moneda -----------------------------------------------
def test_operation_id_picks_the_searched_operation():
    ops = [_op("1", "Venta", 100000, "USD", "2", "100.000"), _op("2", "Alquiler", 500000, "$", "1", "500.000")]
    sale = normalize(_raw(priceOperationTypes=ops), NOW, operation_id="1")
    rent = normalize(_raw(priceOperationTypes=ops), NOW, operation_id=2)        # el id puede venir como int
    assert (sale["operation"], sale["price"]["amount"], sale["price"]["currency"]) == ("sale", 100000, "USD")
    assert (rent["operation"], rent["price"]["amount"], rent["price"]["currency"]) == ("rent", 500000, "ARS")
    for oid in (None, "", "9"):                                                # sin id o que no está: la primera
        assert normalize(_raw(priceOperationTypes=ops), NOW, operation_id=oid)["operation"] == "sale"


@pytest.mark.parametrize("op_type,want", [
    ({"operationTypeId": "1"}, "sale"),
    ({"operationTypeId": 2}, "rent"),
    ({"operationTypeId": "4"}, "temporary_rent"),
    ({"name": "Venta"}, "sale"),
    ({"name": " Alquiler "}, "rent"),
    ({"name": "Alquiler temporal"}, "temporary_rent"),
    ({"name": "Permuta"}, "permuta"),
    ({"operationTypeId": "9", "name": "Alquiler"}, "rent"),          # id desconocido: cae al nombre
    ({"operationTypeId": "1", "name": "Alquiler"}, "sale"),          # el id manda sobre el nombre
    ({}, None),
])
def test_operation_from_id_or_name(op_type, want):
    ops = [{"operationType": op_type, "prices": [{"amount": 1, "currency": "$"}]}]
    assert _n(priceOperationTypes=ops)["operation"] == want


@pytest.mark.parametrize("price,want", [
    ({"amount": 100, "currency": "USD", "formattedAmount": "100"}, ("USD", "USD 100")),
    ({"amount": 100, "currency": "U$S"}, ("USD", "U$S")),
    ({"amount": 100, "currency": "$"}, ("ARS", "$")),
    ({"amount": 100, "currency": " $ "}, ("ARS", "$")),
    ({"amount": 100, "currency": "$", "currencyId": "2"}, ("USD", "$")),     # el id manda sobre el símbolo
    ({"amount": 100, "currency": "USD", "currencyId": 1}, ("ARS", "USD")),
    ({"amount": 100, "currency": "USD", "currencyId": "7"}, ("USD", "USD")),  # id desconocido: el símbolo
    ({"amount": 100, "currency": "EUR"}, ("EUR", "EUR")),
    ({"amount": 100}, (None, "")),
    ({"amount": 100, "currency": "  "}, (None, "")),
])
def test_price_currency_and_raw(price, want):
    ops = [{"operationType": {"operationTypeId": "2"}, "prices": [price]}]
    got = _n(priceOperationTypes=ops)["price"]
    assert (got["currency"], got["raw"]) == want
    assert got["amount"] == 100
    assert got["onRequest"] is False


@pytest.mark.parametrize("prices", [None, [], [{"amount": 0}], [{"amount": "0"}], [{"amount": None}], [{}]])
def test_price_on_request(prices):
    ops = [{"operationType": {"operationTypeId": "2"}, "prices": prices}]
    item = _n(priceOperationTypes=ops)
    assert item["operation"] == "rent"
    assert item["price"] == {"amount": None, "currency": None, "raw": None, "onRequest": True}
    assert "precio_a_consultar" in item["flags"]


def test_posting_without_operations_has_no_operation_and_price_on_request():
    for ops in (None, []):
        item = _n(priceOperationTypes=ops)
        assert item["operation"] is None
        assert item["price"]["onRequest"] is True


def test_on_request_price_is_a_fresh_dict_each_time():
    first = _n(priceOperationTypes=[])
    first["price"]["amount"] = 5
    assert _n(priceOperationTypes=[])["price"]["amount"] is None


def test_price_amount_is_parsed_from_text():
    ops = [_op("2", "Alquiler", "1.300.000", "$", "1")]
    assert _n(priceOperationTypes=ops)["price"]["amount"] == 1300000


# -- expensas y métricas ------------------------------------------------------
@pytest.mark.parametrize("exp,want", [
    ({"amount": 140000, "currency": "$"}, {"amount": 140000, "currency": "ARS"}),
    ({"amount": "95.000", "currency": "USD"}, {"amount": 95000, "currency": "USD"}),
    ({"amount": 50, "currency": "$", "currencyId": "2"}, {"amount": 50, "currency": "USD"}),
    ({"amount": 50}, {"amount": 50, "currency": None}),
    ({"amount": 0, "currency": "$"}, None),
    ({"amount": None}, None),
    ({}, None),
    (None, None),
])
def test_expenses(exp, want):
    assert _n(expenses=exp)["expenses"] == want


def test_features_by_id_by_label_and_first_wins():
    feats = {
        "CFT1": {"label": "Ambientes", "value": "3"},
        "ZZZ": {"label": " Dormitorios ", "value": "2"},          # id desconocido: se busca por etiqueta
        "YYY": {"label": "Baños", "value": "1"},
        "XXX": {"label": "Ambientes", "value": "9"},              # ya está rooms: gana el primero
        "NULL": None,                                             # el sitio a veces manda null
        "NOLABEL": {"value": "5"},
        "CFT5": {"label": "Antigüedad", "value": "a estrenar"},
        "CFT7": {"label": "Cocheras", "value": ""},
        "WWW": {"label": "Superficie total", "value": "1.250"},
        "VVV": {"label": "Superficie cubierta", "value": "80,5"},
        "UUU": {"label": "Toilettes", "value": "1"},
    }
    item = _n(mainFeatures=feats)
    assert (item["rooms"], item["bedrooms"], item["bathrooms"]) == (3, 2, 1)
    assert (item["ageYears"], item["parkingSpaces"]) == (0, None)
    assert (item["totalAreaM2"], item["coveredAreaM2"]) == (1250, 80.5)


def test_features_missing_leave_none():
    item = _n(mainFeatures=None)
    keys = ("rooms", "bedrooms", "bathrooms", "parkingSpaces", "ageYears", "totalAreaM2", "coveredAreaM2")
    assert [item[k] for k in keys] == [None] * 7


def test_toilets_are_not_a_listing_field():
    # CFT4 existe en FEATURE_IDS pero el aviso normalizado no lo expone
    assert "toilets" not in _n(mainFeatures={"CFT4": {"label": "Toilettes", "value": "2"}})


# -- ubicación ----------------------------------------------------------------
@pytest.mark.parametrize("levels,neigh,sub", [
    ([("BARRIO", "Palermo", 1), ("ZONA", "Las Cañitas", 2)], "Palermo", "Las Cañitas"),
    ([("ZONA", "Olivos", 1)], "Olivos", None),
    ([("ZONA", "Olivos", 1), ("SUBZONA", "Barrio Parque", 2)], "Olivos", "Barrio Parque"),
    ([("BARRIO", "Palermo", 1), ("SUBZONA", "Sub", 2)], "Palermo", "Sub"),
    ([("SUBZONA", "Sub", 1)], "Sub", "Sub"),
    ([("BARRIO", "Palermo", 1)], "Palermo", None),
    ([("BARRIO", "B", 1), ("ZONA", "Z", 2), ("SUBZONA", "S", 3)], "B", "Z"),
    ([("CIUDAD", "Vicente López", 1)], None, None),
])
def test_neighborhood_and_sub_neighborhood(levels, neigh, sub):
    loc = _n(postingLocation=_posting_location(levels))["location"]
    assert (loc["neighborhood"], loc["subNeighborhood"]) == (neigh, sub)


def test_city_province_and_hierarchy_in_order():
    levels = [("BARRIO", "Núñez", "V1-D-1"), ("CIUDAD", "Capital Federal", "V1-C-2"),
              ("PROVINCIA", "Capital Federal", "V1-B-6"), (None, "Sin nivel", "V1-A-9")]
    loc = _n(postingLocation=_posting_location(levels))["location"]
    assert (loc["city"], loc["province"]) == ("Capital Federal", "Capital Federal")
    assert loc["hierarchy"] == [{"level": lv, "name": nm, "id": i} for lv, nm, i in levels]


def test_posting_without_location_is_all_empty():
    loc = _n(postingLocation=None)["location"]
    assert loc["hierarchy"] == []
    assert (loc["neighborhood"], loc["city"], loc["address"], loc["latitude"], loc["longitude"]) == (None,) * 5
    assert loc["country"] == "AR"
    assert _n(postingLocation=None)["flags"] == []          # sin coordenadas de origen no hay "ubicación inválida"


def test_valid_coordinates_are_kept_as_floats():
    loc = _n(postingLocation=_posting_location([("BARRIO", "B", 1)], lat="-34.6", lon=-58))["location"]
    assert (loc["latitude"], loc["longitude"]) == (-34.6, -58.0)
    assert isinstance(loc["longitude"], float)


@pytest.mark.parametrize("lat,lon", [(40.4, -3.7), (-34.6, 58.4), (0.0, 0.0), (-34.6, None), (None, -58.4)])
def test_coordinates_outside_argentina_leave_listing_unlocated(lat, lon):
    item = _n(postingLocation=_posting_location([("BARRIO", "B", 1)], lat=lat, lon=lon))
    assert item["location"]["latitude"] is None
    assert item["location"]["longitude"] is None
    assert item["location"]["neighborhood"] == "B"            # el aviso y su barrio se conservan
    assert ("ubicacion_invalida" in item["flags"]) is (lat is not None)


# -- flags de calidad ---------------------------------------------------------
def _flags(op_id="2", op_name="Alquiler", rt="2", exp=None, amount=600000, cur_id="1", **over):
    ops = [{"operationType": {"name": op_name, "operationTypeId": op_id},
            "prices": [{"amount": amount, "currency": "$", "currencyId": cur_id}]}]
    return _n(priceOperationTypes=ops, realEstateType={"realEstateTypeId": rt}, expenses=exp, **over)["flags"]


@pytest.mark.parametrize("kwargs,want", [
    # sin expensas: sólo deptos en alquiler
    (dict(), ["sin_expensas"]),
    (dict(rt="1"), []),
    (dict(rt="2001"), []),
    (dict(op_id="1", op_name="Venta"), []),
    (dict(op_id="4", op_name="Alquiler temporal"), []),
    # expensas dudosas: piso de 5.000 y, en vivienda, más que el alquiler
    (dict(exp={"amount": 4999, "currency": "$"}), ["expensas_dudosas"]),
    (dict(exp={"amount": 5000, "currency": "$"}), []),
    (dict(exp={"amount": 1, "currency": "$"}, rt="1"), ["expensas_dudosas"]),
    (dict(exp={"amount": 1, "currency": "$"}, op_id="4", op_name="Alquiler temporal"), ["expensas_dudosas"]),
    (dict(exp={"amount": 1, "currency": "$"}, op_id="1", op_name="Venta"), []),
    (dict(exp={"amount": 1, "currency": "USD"}), []),                          # el piso es en pesos
    (dict(exp={"amount": 1}), ["expensas_dudosas"]),                           # sin moneda se asume pesos
    (dict(exp={"amount": 600001, "currency": "$"}), ["expensas_dudosas"]),
    (dict(exp={"amount": 600000, "currency": "$"}), []),                       # igual al alquiler no es dudoso
    (dict(exp={"amount": 600001, "currency": "$"}, rt="1"), ["expensas_dudosas"]),
    (dict(exp={"amount": 600001, "currency": "$"}, rt="2001"), ["expensas_dudosas"]),
    (dict(exp={"amount": 600001, "currency": "$"}, rt="4"), []),               # en una oficina puede pasar
    (dict(exp={"amount": 600001, "currency": "$"}, cur_id="2"), []),           # alquiler en USD: no se compara
    (dict(exp={"amount": 140000, "currency": "$"}, amount=0), ["precio_a_consultar"]),
    (dict(exp={"amount": 140000, "currency": "$"}, amount=0, op_id="1", op_name="Venta"), ["precio_a_consultar"]),
    # el resto
    (dict(avisoDuplicado="aviso_5", exp={"amount": 140000, "currency": "$"}), ["posible_duplicado"]),
])
def test_quality_flags(kwargs, want):
    assert _flags(**kwargs) == want


@pytest.mark.parametrize("text,flagged", [
    ("Se alquila exclusivamente para uso profesional", True),      # caso real del corpus
    ("SÓLO USO COMERCIAL", True), ("Uso exclusivo profesional", True), ("No apto vivienda", True),
    ("Exclusivo para uso profesional o vivienda", False), ("Apto profesional", False),
    ("Alquiler sólo a profesionales", False),                      # habla del inquilino
    ("Exclusivo para vivienda", False), ("Zona exclusiva, residencial y comercial", False),
])
def test_professional_only_homes_are_flagged(text, flagged):
    exp = {"amount": 140000, "currency": "$"}
    assert _flags(exp=exp, title=text) == (["solo_profesional"] if flagged else [])
    assert _flags(exp=exp, rt="4", title=text) == []               # en una oficina es lo esperable


def test_flags_order_and_combination():
    loc = _posting_location([("BARRIO", "B", 1)], lat=40.4, lon=-3.7)
    assert _flags(amount=0, postingLocation=loc, avisoDuplicado="aviso_5") == [
        "precio_a_consultar", "sin_expensas", "ubicacion_invalida", "posible_duplicado"]


def test_quality_flags_had_coords_defaults_to_false():
    item = _n(postingLocation=_posting_location([("BARRIO", "B", 1)], lat=40.4, lon=-3.7))
    assert "ubicacion_invalida" in item["flags"]
    assert "ubicacion_invalida" not in quality_flags(item)
    assert "ubicacion_invalida" in quality_flags(item, had_coords=True)


# -- is_suspicious_price ------------------------------------------------------
def _item(amount, currency, operation="rent", ptype="apartment", on_request=False):
    return {"price": {"amount": amount, "currency": currency, "onRequest": on_request},
            "operation": operation, "propertyType": ptype}


@pytest.mark.parametrize("amount,currency,operation,ptype,want", [
    (99_999, "ARS", "rent", "apartment", True),
    (100_000, "ARS", "rent", "apartment", False),
    (99, "USD", "rent", "apartment", True),
    (100, "USD", "rent", "apartment", False),
    (20_000, "USD", "rent", "apartment", False),
    (20_001, "USD", "rent", "apartment", True),               # "alquiler" que es una venta mal categorizada
    (900_000_000, "ARS", "rent", "apartment", False),         # sin tope en pesos
    (99_999, "ARS", "temporary_rent", "apartment", True),     # temporario usa el piso de alquiler
    (99_999, "ARS", None, "apartment", True),
    (4_999_999, "ARS", "sale", "apartment", True),
    (5_000_000, "ARS", "sale", "apartment", False),
    (4_999, "USD", "sale", "apartment", True),
    (5_000, "USD", "sale", "apartment", False),
    (9_000_000, "USD", "sale", "house", False),               # una venta no tiene tope
    (50_000, "ARS", "sale", "apartment", True),               # no se aplica el piso de alquiler a una venta
    (500, "EUR", "rent", "apartment", False),                 # moneda sin piso: no se juzga
    (9_999, "ARS", "rent", "garage", True),
    (10_000, "ARS", "rent", "garage", False),
    (9, "USD", "rent", "garage", True),
    (10, "USD", "rent", "garage", False),
    (20_001, "USD", "rent", "garage", True),
    (999_999, "ARS", "sale", "garage", True),
    (1_000_000, "ARS", "sale", "garage", False),
    (999, "USD", "sale", "garage", True),
    (1_000, "USD", "sale", "garage", False),
    (50_000, "ARS", "rent", "house", True),
])
def test_is_suspicious_price(amount, currency, operation, ptype, want):
    assert is_suspicious_price(_item(amount, currency, operation, ptype)) is want


def test_price_on_request_or_without_amount_is_never_suspicious():
    assert is_suspicious_price(_item(1, "ARS", on_request=True)) is False
    assert is_suspicious_price(_item(None, "ARS")) is False


def test_garage_without_property_type_uses_home_floors():
    item = _item(50_000, "ARS")
    del item["propertyType"]
    assert is_suspicious_price(item) is True


# -- is_complete --------------------------------------------------------------
@pytest.mark.parametrize("item,want", [
    ({"id": "1", "title": "x"}, True),
    ({"id": "None", "title": "x"}, False),
    ({"id": "", "title": "x"}, False),
    ({"title": "x"}, False),
    ({"id": "1", "title": None}, False),
    ({"id": "1", "title": ""}, False),
    ({"id": "1"}, False),
])
def test_is_complete(item, want):
    assert is_complete(item) is want


# -- clean_text / csv_safe ----------------------------------------------------
@pytest.mark.parametrize("raw,want", [
    (None, None),
    ("", None),
    ("   ", None),
    ("<b></b>", None),
    (123, "123"),
    ("Cocina &amp; living", "Cocina & living"),
    ("&lt;b&gt;hola&lt;/b&gt;", "hola"),                       # una entidad que forma un tag también se limpia
    ("uno<br>dos", "uno dos"),
    ("uno<br/>dos<b>tres</b>", "uno dos tres"),
    ("a\x1b[31mb", "a [31mb"),                                  # secuencia de terminal: se pierde el ESC
    ("a\nb\tc\rd", "a b c d"),
    ("a\u200bb", "a b"),                                        # carácter de formato invisible
    ("  muchos    espacios  ", "muchos espacios"),
    ("ñandú Núñez", "ñandú Núñez"),                             # el texto normal no se toca
    ("a<b", "a<b"),                                             # un < suelto no es un tag
])
def test_clean_text(raw, want):
    assert clean_text(raw) == want


def test_clean_text_length_limits():
    assert clean_text("a" * 250) == "a" * 200
    assert clean_text("a" * 250, 10) == "a" * 10
    assert clean_text("a" * 200) == "a" * 200
    assert clean_text("<" + "x" * 200 + ">y") == "y"           # un tag de 200 caracteres se saca
    assert clean_text("<" + "x" * 201 + ">y") == "<" + "x" * 199          # uno de 201 no es un tag: queda (acotado)


@pytest.mark.parametrize("value", ["=1+1", "+5", "-5", "@SUM(A1)", "\tx", "\rx"])
def test_csv_safe_quotes_formula_starts(value):
    assert csv_safe(value) == "'" + value


@pytest.mark.parametrize("value", ["hola", "", "a=b", "5-3", " =x", 5, -5, None, 1.5])
def test_csv_safe_leaves_the_rest(value):
    assert csv_safe(value) == value


# -- compact ------------------------------------------------------------------
def test_compact_of_a_full_listing():
    item = normalize(_raw(postingLocation=_posting_location(
        [("BARRIO", "Palermo", "V1-D-1"), ("ZONA", "Las Cañitas", "V1-D-2"), ("CIUDAD", "Capital Federal", "V1-C-6")])), NOW)
    assert compact(item) == {
        "id": "111", "title": "Depto 2 amb", "op": "rent", "type": "apartment",
        "price": "ARS 600.000", "expenses": "ARS 140.000", "m2": 30, "rooms": 2,
        "barrio": "Palermo", "subBarrio": "Las Cañitas", "city": "Capital Federal",
        "lat": -34.5, "lon": -58.4, "agency": "Inmo X",
        "url": "https://www.zonaprop.com.ar/propiedades/clasificado/x-111.html",
    }


def test_compact_m2_falls_back_to_total_and_price_on_request():
    item = _n(priceOperationTypes=[], expenses=None,
              mainFeatures={"CFT100": {"label": "Superficie total", "value": "45"}})
    got = compact(item)
    assert (got["m2"], got["price"], got["expenses"]) == (45, None, None)
    assert got["flags"] == ["precio_a_consultar"]


def test_compact_usd_price_uses_dot_as_thousands_separator():
    ops = [_op("1", "Venta", 1234567, "USD", "2")]
    assert compact(_n(priceOperationTypes=ops, expenses=None))["price"] == "USD 1.234.567"


def test_compact_optional_blocks_only_when_present():
    item = _n()
    assert not {"flags", "dupOf", "nearM", "cond", "attrs", "distanceM", "realBarrio", "inArea"} & set(compact(item))
    item.update({
        "flags": ["posible_duplicado"], "posibleDuplicadoDe": "99", "nearM": 0,
        "conditions": {"evidence": {"x": "y"}, "adjustment": "ipc", "contractMonths": 24, "deposit": None,
                       "guarantees": [], "floor": "", "elevator": False, "rooms": 0},
        "attributes": {"balcon": {"value": "yes", "evidence": "balcón"}, "mascotas": {"value": "?", "evidence": None}},
        "geo": {"distance_m": 120, "barrio": "Núñez", "inside": True},
    })
    got = compact(item)
    assert got["flags"] == ["posible_duplicado"]
    assert got["dupOf"] == "99"
    assert got["nearM"] == 0                                    # 0 metros es un dato, no ausencia
    assert got["cond"] == {"adjustment": "ipc", "contractMonths": 24, "elevator": False, "rooms": 0}
    assert got["attrs"] == {"balcon": "yes"}
    assert (got["distanceM"], got["realBarrio"], got["inArea"]) == (120, "Núñez", True)


@pytest.mark.parametrize("cond", [None, "texto", ["a"], {}, {"evidence": {"a": "b"}}, {"x": None, "y": []}])
def test_compact_omits_empty_or_invalid_conditions(cond):
    item = _n()
    item["conditions"] = cond
    assert "cond" not in compact(item)
