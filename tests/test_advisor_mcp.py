"""Tests del asesor guiado MCP, alias de tipos, modo no_confirmado y filtros extendidos."""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import Any

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from zonaprop import mcp_server
from zonaprop.attributes import ATTRIBUTES, MODES, classify, matches
from zonaprop.service import ZonapropService
from zonaprop.store import Store


class _FakeClient:
    def __init__(self, postings: list[dict[str, Any]]) -> None:
        self.postings = postings
        self.calls: list[dict[str, Any]] = []

    def iter_pages(self, filters: dict[str, Any], max_pages: int = 1, referer_path: str = "/inmuebles.html"):
        self.calls.append(dict(filters))
        yield 1, {"paging": {"total": len(self.postings), "totalPages": 1, "lastPage": True},
                  "listPostings": self.postings}


def _raw_posting(
    posting_id: str,
    *,
    title: str = "Depto 2 ambientes",
    description: str = "Muy luminoso al frente.",
    amount: int = 800_000,
    currency: str = "ARS",
    expenses: int | None = 150_000,
    covered_m2: int | None = 48,
    total_m2: int | None = 52,
) -> dict[str, Any]:
    features: dict[str, Any] = {}
    if total_m2 is not None:
        features["CFT100"] = {"label": "Sup. tot.", "value": str(total_m2)}
    if covered_m2 is not None:
        features["CFT101"] = {"label": "Sup. cub.", "value": str(covered_m2)}
    exp_block = {"amount": expenses, "currency": "ARS"} if expenses is not None else None
    return {
        "postingId": posting_id,
        "url": f"/propiedades/clasificado/alclapin-depto-{posting_id}.html",
        "title": title,
        "descriptionNormalized": description,
        "priceOperationTypes": [{
            "operationType": {"operationTypeId": "2", "name": "Alquiler"},
            "prices": [{"amount": amount, "currency": currency, "formattedAmount": f"$ {amount}"}],
        }],
        "expenses": exp_block,
        "mainFeatures": features,
        "realEstateType": {"realEstateTypeId": "2", "name": "Departamento"},
        "postingLocation": {
            "address": {"name": "Av. Cabildo 2000", "visibility": "EXACT"},
            "postingGeolocation": {"geolocation": {"latitude": -34.562, "longitude": -58.456}},
            "location": {"locationId": "V1-C-1003681", "name": "Belgrano", "label": "ZONA", "parent": {
                "locationId": "V1-B-6", "name": "Capital Federal", "label": "PROVINCIA", "parent": None,
            }},
        },
        "publisher": {"name": "Inmobiliaria Demo", "publisherId": "100"},
        "visiblePictures": {"pictures": []},
    }


def _make_service(tmp_path: Path, postings: list[dict[str, Any]] | None = None) -> tuple[ZonapropService, _FakeClient]:
    client = _FakeClient(postings or [])
    store = Store(tmp_path / "test.db")
    return ZonapropService(store=store, client=client), client  # type: ignore[arg-type]


@pytest.mark.parametrize(("alias", "expected"), [
    ("depto", "2"),
    ("departamento", "2"),
    ("casa", "1"),
    ("galpon", "8"),
    ("galpón", "8"),
    ("deposito", "45"),
    ("local", "5"),
    ("local-comercial", "5"),
    ("oficina", "4"),
    ("consultorio", "10"),
    ("cochera", "32"),
    ("terreno", "26"),
    ("lote", "26"),
    ("todos", ""),
])
def test_property_type_friendly_aliases(tmp_path: Path, alias: str, expected: str) -> None:
    service, _ = _make_service(tmp_path)
    rs = service.resolve(operation="rent", property_type=alias, location="capital-federal")
    assert rs.filters["tipoDePropiedad"] == expected


def test_exclude_amoblado_mode_no_confirmado(tmp_path: Path) -> None:
    assert "no_confirmado" in MODES
    assert matches(classify("Se entrega sin muebles, recién pintado."), {"amoblado": "no_confirmado"}) is True
    assert matches(classify("Hermoso 2 ambientes al frente con balcón."), {"amoblado": "no_confirmado"}) is True
    assert matches(classify("Departamento totalmente amoblado y equipado."), {"amoblado": "no_confirmado"}) is False

    postings = [
        _raw_posting("101", description="Departamento totalmente amoblado listo para mudarse."),
        _raw_posting("102", description="Alquiler 24 meses sin muebles, impecable estado."),
        _raw_posting("103", description="Excelente ubicación a metros del subte D."),
    ]
    service, _ = _make_service(tmp_path, postings)
    rs = service.resolve(operation="rent", property_type="depto", location="belgrano", exclude=["amoblado"])
    assert rs.want == {"amoblado": "no_confirmado"}
    res = service.run(rs, max_pages=1)
    assert [it["id"] for it in res["items"]] == ["102", "103"]
    assert res["skippedByAttributes"] == 1


def test_want_precedence(tmp_path: Path) -> None:
    service, _ = _make_service(tmp_path)
    rs_excl = service.resolve(avoid_no=["amoblado"], exclude=["amoblado"])
    assert rs_excl.want["amoblado"] == "no_confirmado"
    rs_need = service.resolve(exclude=["amoblado"], need=["amoblado"])
    assert rs_need.want["amoblado"] == "si"


def test_usage_modes_and_validation(tmp_path: Path) -> None:
    service, _ = _make_service(tmp_path)

    hab_default = service.resolve(operation="rent", location="belgrano", usage="habitacional")
    assert hab_default.filters["tipoDePropiedad"] == "2"

    hab_casa = service.resolve(operation="rent", property_type="casa", location="belgrano", usage="habitacional")
    assert hab_casa.filters["tipoDePropiedad"] == "1"

    prof_depto = service.resolve(operation="rent", property_type="depto", location="belgrano", usage="profesional")
    assert prof_depto.want["apto_profesional"] == "si"

    prof_oficina = service.resolve(operation="rent", property_type="oficina", location="belgrano", usage="profesional")
    assert "apto_profesional" not in prof_oficina.want

    comercial_open = service.resolve(operation="rent", location="belgrano", usage="comercial")
    assert any("comercial" in n.lower() for n in comercial_open.notes)

    with pytest.raises(ValueError, match="usage inválido"):
        service.resolve(operation="rent", usage="industrial_pesado")


def test_m2_expenses_and_total_budget_filters(tmp_path: Path) -> None:
    postings = [
        _raw_posting("201", amount=800_000, expenses=150_000, covered_m2=55, total_m2=60),  # total 950k, 55 m2 -> entra
        _raw_posting("202", amount=850_000, expenses=250_000, covered_m2=55, total_m2=60),  # total 1.1M > 1M -> budget
        _raw_posting("203", amount=700_000, expenses=100_000, covered_m2=35, total_m2=38),  # 35 m2 < 45 -> m2
        _raw_posting("204", amount=750_000, expenses=None, covered_m2=None, total_m2=None),  # sin m2 ni exp -> entra
        _raw_posting("205", amount=750_000, expenses=100_000, covered_m2=95, total_m2=100),  # 95 m2 > 80 -> m2
    ]
    service, client = _make_service(tmp_path, postings)
    rs = service.resolve(
        operation="rent", property_type="depto", location="belgrano",
        m2_min=45, m2_max=80, bedrooms_min=1, bathrooms_min=1, garages_min=1,
        expenses_max=200_000, total_max=1_000_000,
    )
    assert rs.filters["metroscuadradomin"] == 45
    assert rs.filters["metroscuadradomax"] == 80
    assert rs.filters["habitacionesminimo"] == 1
    assert rs.filters["banos"] == 1
    assert rs.filters["garages"] == 1
    assert rs.filters["expensasmaximo"] == 200_000
    assert rs.filters["preciomax"] == 1_000_000

    rs_higher = service.resolve(operation="rent", property_type="depto", location="belgrano",
                                price_max=1_200_000, total_max=1_100_000)
    rs_lower = service.resolve(operation="rent", property_type="depto", location="belgrano",
                               price_max=1_200_000, total_max=1_000_000)
    assert rs_higher.key != rs_lower.key

    res = service.run(rs, max_pages=1)
    assert client.calls
    assert [it["id"] for it in res["items"]] == ["201", "204"]
    assert res["skippedBudget"] == 1
    assert res["skippedByM2"] == 2


def test_catalog_info_and_advisor_prompt() -> None:
    assert "asesor inmobiliario" in (mcp_server.mcp.instructions or "")
    assert "SEGURIDAD:" in (mcp_server.mcp.instructions or "")

    info = mcp_server.catalog_info()
    assert {"rent", "sale", "temporary_rent"} <= set(info["operations"])
    accepted = set(info["property_types"]["accepted"])
    for sample in ("depto", "casa", "ph", "galpon", "deposito", "local", "oficina", "consultorio", "cochera", "terreno"):
        assert sample in accepted
    assert {"habitacional", "profesional", "comercial"} <= set(info["usages"])
    assert info["attributes"]["items"] == dict(ATTRIBUTES)
    assert {"need", "avoid_no", "exclude"} <= set(info["attributes"]["modes"])
    assert info["area"]["examples"]

    prompt_empty = mcp_server.asesor_zonaprop()
    assert "exclude=['amoblado']" in prompt_empty
    assert "export_outputs" in prompt_empty

    prompt_custom = mcp_server.asesor_zonaprop("busco galpón en alquiler")
    assert "busco galpón en alquiler" in prompt_custom


def test_mcp_tools_extended_filters_and_export(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    postings = [
        _raw_posting("301", description="Sin muebles, apto profesional.", amount=750_000, expenses=120_000, covered_m2=52),
        _raw_posting("302", description="Totalmente amoblado, apto profesional.",
                     amount=750_000, expenses=120_000, covered_m2=52),
    ]
    service, _ = _make_service(tmp_path, postings)
    monkeypatch.setattr(mcp_server, "svc", lambda: service)
    monkeypatch.setenv("HOME", str(tmp_path))

    out = mcp_server.search_listings(
        operation="rent", property_type="depto", location="belgrano",
        exclude=["amoblado"], usage="profesional", m2_min=45, total_max=950_000,
    )
    assert out["returned"] == 1
    assert out["items"][0]["id"] == "301"

    fresh = mcp_server.new_listings(
        operation="rent", property_type="depto", location="belgrano",
        exclude=["amoblado"], usage="profesional", m2_min=45, total_max=950_000,
    )
    assert "error" not in fresh

    monkeypatch.setattr(mcp_server, "output_paths",
                        lambda name: (tmp_path / f"{name}.xlsx", tmp_path / f"{name}.html"))
    monkeypatch.setattr(mcp_server.outputs, "open_file", lambda _p: True, raising=False)
    exported = mcp_server.export_outputs(out["searchKey"], name="asesor-test", open_files=True)
    assert exported["items"] == 1
    tracker_info = exported["tracker"]
    dash_info = exported["dashboard"]
    tracker_path = Path(tracker_info["path"] if isinstance(tracker_info, dict) else tracker_info)
    dash_path = Path(dash_info["path"] if isinstance(dash_info, dict) else dash_info)
    assert tracker_path.exists()
    assert dash_path.exists()
    # Los atributos que pidió la búsqueda quedan a la vista en el Excel; el resto va plegado.
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    ws = load_workbook(tracker_path)["Avisos"]
    hidden = {c.value: bool(ws.column_dimensions[get_column_letter(c.column)].hidden) for c in ws[1]}
    assert hidden["Apto profesional"] is False and hidden["Pileta"] is True


def test_run_server_transports(monkeypatch: pytest.MonkeyPatch) -> None:
    import uvicorn

    calls: list[Any] = []
    monkeypatch.setattr(mcp_server.mcp, "run", lambda *a, **kw: calls.append(("mcp", kw)))
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: calls.append(("uvicorn", kw)))
    monkeypatch.setenv("ZP_MCP_TOKEN", "x" * 16)

    mcp_server.main([])
    assert calls[-1] == ("mcp", {"transport": "stdio"})
    mcp_server.main(["mcp"])
    assert calls[-1] == ("mcp", {"transport": "stdio"})
    mcp_server.main(["--http", "--host", "127.0.0.1", "--port", "8777"])
    assert calls[-1] == ("uvicorn", {"host": "127.0.0.1", "port": 8777})
    assert mcp_server._state["transport"] == "stdio"  # se restaura al salir

    with pytest.raises(ValueError, match="transporte inválido"):
        mcp_server.run_server(transport="gopher")


def test_mcp_stdio_prompt_and_catalog(tmp_path: Path) -> None:
    async def scenario() -> tuple[set[str], set[str], str]:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "zonaprop", "mcp"],
            env={**os.environ, "ZP_DB": str(tmp_path / "stdio.db")},
        )
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            tools = {t.name for t in (await session.list_tools()).tools}
            prompts = {p.name for p in (await session.list_prompts()).prompts}
            prompt_res = await session.get_prompt("asesor_zonaprop", {"pedido_inicial": "depto 2 amb sin amoblar"})
            text = prompt_res.messages[0].content.text  # type: ignore[union-attr]
            return tools, prompts, text

    tools, prompts, text = asyncio.run(asyncio.wait_for(scenario(), timeout=30))
    assert "catalog_info" in tools
    assert "asesor_zonaprop" in prompts
    assert "depto 2 amb sin amoblar" in text



def test_mcp_save_search_check_updates_and_compare(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    postings = [_raw_posting("301", amount=800_000, expenses=150_000, description="Con balcón. No se aceptan mascotas."),
                _raw_posting("302", amount=700_000, expenses=None, covered_m2=40, description="Con balcón, luminoso.")]
    service, client = _make_service(tmp_path, postings)
    monkeypatch.setattr(mcp_server, "svc", lambda: service)

    out = mcp_server.search_listings(operation="rent", property_type="depto", location="belgrano", need=["balcon"])
    assert out["returned"] == 2
    assert "error" in mcp_server.save_search("no-existe", "x")
    assert mcp_server.save_search(out["searchKey"], "Belgrano con balcón") == {"saved": "belgrano-con-balcon"}
    assert mcp_server.saved_searches() == {"searches": {"belgrano-con-balcon": {
        "operation": "rent", "property_type": "depto", "location": "belgrano", "need": ["balcon"]}}}

    client.postings.append(_raw_posting("303", amount=650_000, description="Balcón al frente."))
    upd = mcp_server.check_updates(max_pages=10_000)
    (one,) = upd["searches"]
    assert one["name"] == "belgrano-con-balcon" and [i["id"] for i in one["new"]] == ["303"]
    assert upd["priceDrops"] == []

    cmp = mcp_server.compare_listings(["301", "302"])
    a, b = cmp["listings"]
    assert (a["id"], a["total"], b["total"]) == ("301", 950_000, None)
    assert a["atributos"]["Acepta mascotas"] == "no" and b["aVerificar"] == ["No declara expensas"]
    assert {"precio", "expensas", "m2", "Acepta mascotas"} <= set(cmp["difieren"]) and "ambientes" not in cmp["difieren"]
    assert "error" in mcp_server.compare_listings(["301"]) and "error" in mcp_server.compare_listings(["301", "nope"])
    assert "error" in mcp_server.compare_listings(["301", "302", "303", "301", "302"])

    assert mcp_server.saved_searches(remove="belgrano-con-balcon") == {"searches": {}}
    assert "error" in mcp_server.saved_searches(remove="nope")


def test_mcp_near_and_entry_cost_reach_compare_and_exports(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service, _ = _make_service(tmp_path, [_raw_posting("401", amount=800_000, expenses=150_000),
                                          _raw_posting("402", amount=700_000, expenses=100_000)])
    monkeypatch.setattr(mcp_server, "svc", lambda: service)
    monkeypatch.setattr(mcp_server, "output_paths", lambda name: (tmp_path / f"{name}.xlsx", tmp_path / f"{name}.html"))
    assert "lat,lon" in mcp_server.search_listings(operation="rent", location="belgrano", near="obelisco")["error"]
    out = mcp_server.search_listings(operation="rent", property_type="depto", location="belgrano",
                                     near="-34.5627,-58.4563")
    assert out["near"] == {"lat": -34.5627, "lon": -58.4563} and out["items"][0]["nearM"] > 0

    cmp = mcp_server.compare_listings(["401", "402"], deposit_months=2, fee_months=1)
    a, b = cmp["listings"]
    assert a["paraEntrar"] == 950_000 + 800_000 * 3 and b["paraEntrar"] == 800_000 + 700_000 * 3
    assert a["aTuPunto"] == out["items"][0]["nearM"] and "paraEntrar" in cmp["difieren"]
    assert "meses" in mcp_server.compare_listings(["401", "402"], deposit_months=99)["error"]

    exported = mcp_server.export_outputs(out["searchKey"], name="near", deposit_months=2)
    from openpyxl import load_workbook

    ws = load_workbook(exported["tracker"]["path"])["Avisos"]
    row = {c.value: ws.cell(row=2, column=c.column).value for c in ws[1]}
    assert row["A tu punto (m)"] == out["items"][0]["nearM"] and row["Para entrar (estimado)"] == 950_000 + 800_000 * 2
    assert "meses" in mcp_server.export_outputs(out["searchKey"], name="near", deposit_months=-3)["error"]
    page_html = Path(exported["dashboard"]["path"]).read_text(encoding="utf-8").replace(" ", "")
    assert '"near":{"lat":-34.5627,"lon":-58.4563}' in page_html
    assert '"entry":{"dep":2.0,"fee":0.0}' in page_html  # los mismos supuestos llegan al Excel y al dashboard


def test_check_updates_has_a_total_page_budget_per_call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service, client = _make_service(tmp_path, [_raw_posting("501")])
    monkeypatch.setattr(mcp_server, "svc", lambda: service)
    for n in range(service.MAX_WATCHES):                    # 10 áreas de 16 zonas: antes, 160 requests en una llamada
        service.watch_save(f"area-{n}", {"operation": "rent", "property_type": "depto", "area": "almagro+1500m"})
    out = mcp_server.check_updates(max_pages=10_000)
    assert len(client.calls) <= mcp_server.MAX_PAGES_UPDATES
    assert any("new" in s for s in out["searches"]) and any("tope" in s.get("error", "") for s in out["searches"])


def test_search_listings_limit_truncates_and_says_how_many_are_left(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`limit` acota lo que vuelve al agente; el resto queda en la base y se avisa cuántos son."""
    service, _ = _make_service(tmp_path, [_raw_posting(str(600 + n)) for n in range(3)])
    monkeypatch.setattr(mcp_server, "svc", lambda: service)
    out = mcp_server.search_listings(operation="rent", property_type="depto", location="belgrano", limit=1)
    assert len(out["items"]) == 1 and "2 avisos más" in out["truncated"] and "get_listing" in out["truncated"]


@pytest.mark.parametrize("name", ["!!!", "   "])
def test_save_search_invalid_name_is_an_error_dict(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    service, _ = _make_service(tmp_path, [_raw_posting("701")])
    monkeypatch.setattr(mcp_server, "svc", lambda: service)
    key = mcp_server.search_listings(operation="rent", property_type="depto", location="belgrano")["searchKey"]
    out = mcp_server.save_search(key, name)
    assert list(out) == ["error"] and "nombre inválido" in out["error"] and "Traceback" not in out["error"]
    assert mcp_server.saved_searches() == {"searches": {}}


def test_save_search_over_the_cap_is_an_error_dict(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service, _ = _make_service(tmp_path, [_raw_posting("711")])
    monkeypatch.setattr(mcp_server, "svc", lambda: service)
    key = mcp_server.search_listings(operation="rent", property_type="depto", location="belgrano")["searchKey"]
    for n in range(service.MAX_WATCHES):
        assert "saved" in mcp_server.save_search(key, f"busqueda {n}")
    out = mcp_server.save_search(key, "una de más")
    assert list(out) == ["error"] and str(service.MAX_WATCHES) in out["error"]
    assert len(mcp_server.saved_searches()["searches"]) == service.MAX_WATCHES


def test_check_updates_service_failure_is_an_error_dict(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Si el chequeo entero falla (no una búsqueda suelta), la tool devuelve el error como dato."""
    service, _ = _make_service(tmp_path)
    monkeypatch.setattr(mcp_server, "svc", lambda: service)

    def boom(pages: Any = None) -> Any:
        raise mcp_server.ZonapropError("HTTP 403 bloqueado")

    monkeypatch.setattr(service, "check_updates", boom)
    assert mcp_server.check_updates() == {"error": "HTTP 403 bloqueado"}


def test_export_outputs_ignores_open_files_outside_stdio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Por HTTP/SSE nunca se abre nada en la máquina del servidor: open_files se ignora y se avisa."""
    service, _ = _make_service(tmp_path, [_raw_posting("721")])
    monkeypatch.setattr(mcp_server, "svc", lambda: service)
    monkeypatch.setattr(mcp_server, "output_paths", lambda name: (tmp_path / f"{name}.xlsx", tmp_path / f"{name}.html"))
    opened: list[Any] = []
    monkeypatch.setattr(mcp_server.outputs, "open_file", lambda p: opened.append(p) or True)
    monkeypatch.setitem(mcp_server._state, "transport", "streamable-http")
    key = mcp_server.search_listings(operation="rent", property_type="depto", location="belgrano")["searchKey"]
    out = mcp_server.export_outputs(key, name="http", open_files=True)
    assert "se ignora fuera de stdio" in out["note"] and opened == []


def test_price_history_lists_snapshots_and_is_empty_for_unknown_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service, client = _make_service(tmp_path, [_raw_posting("731", amount=800_000)])
    monkeypatch.setattr(mcp_server, "svc", lambda: service)
    kw = {"operation": "rent", "property_type": "depto", "location": "belgrano"}
    mcp_server.search_listings(**kw)
    client.postings[:] = [_raw_posting("731", amount=700_000)]
    mcp_server.search_listings(**kw)
    assert [h["amount"] for h in mcp_server.price_history("731")] == [800_000, 700_000]
    assert mcp_server.price_history("no-existe") == []


def _asgi_bearer(token: str, scope: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Pasa `scope` por _BearerAuthApp: devuelve (mensajes que salieron, scopes que llegaron a la app de adentro)."""
    sent: list[dict[str, Any]] = []
    reached: list[dict[str, Any]] = []

    async def inner(sc: Any, receive: Any, send: Any) -> None:
        reached.append(sc)

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg: dict[str, Any]) -> None:
        sent.append(msg)

    asyncio.run(mcp_server._BearerAuthApp(inner, token)(scope, receive, send))
    return sent, reached


def test_bearer_wrong_token_is_401_and_never_reaches_the_app() -> None:
    secret = "s" * 16
    scope = {"type": "http", "headers": [(b"authorization", b"Bearer " + b"x" * 16)]}
    sent, reached = _asgi_bearer(secret, scope)
    assert sent[0]["status"] == 401 and reached == []
    assert secret.encode() not in b"".join(m.get("body", b"") for m in sent)


def test_bearer_valid_token_reaches_the_app_and_lifespan_passes_through() -> None:
    secret = "s" * 16
    ok = {"type": "http", "headers": [(b"Authorization", f"Bearer {secret}".encode())]}
    sent, reached = _asgi_bearer(secret, ok)
    assert sent == [] and reached == [ok]
    lifespan = {"type": "lifespan"}                      # no es una request: sin cabeceras, igual tiene que arrancar
    sent, reached = _asgi_bearer(secret, lifespan)
    assert sent == [] and reached == [lifespan]
