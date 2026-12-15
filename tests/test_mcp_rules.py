"""Servidor MCP en proceso (sin levantar nada): arranque y transportes, el middleware Bearer, la app HTTP, el
comparador y los topes de páginas. Los tests que hablan el protocolo por stdio están en test_mcp_stdio.py."""
from __future__ import annotations

import asyncio
import json
import logging
import sys
from types import SimpleNamespace
from typing import Any

import pytest
from test_advisor_mcp import _make_service, _raw_posting

from zonaprop import mcp_server

TOKEN = "t" * 16


# ---------------------------------------------------------------------------------------------------------------
# main / run_server
# ---------------------------------------------------------------------------------------------------------------

@pytest.fixture
def served(monkeypatch):
    """Reemplaza lo que arranca de verdad (run_server) y devuelve lo que `main` le pide."""
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(mcp_server, "run_server", lambda **kw: calls.append(kw))
    monkeypatch.setattr(logging, "basicConfig", lambda **kw: calls.append({"logging": kw}))
    return calls


@pytest.mark.parametrize(("argv", "expected"), [
    ([], {"transport": "stdio", "host": "127.0.0.1", "port": 8765, "allow_hosts": []}),
    (["--http"], {"transport": "streamable-http", "host": "127.0.0.1", "port": 8765, "allow_hosts": []}),
    (["--sse", "--port", "9000"], {"transport": "sse", "host": "127.0.0.1", "port": 9000, "allow_hosts": []}),
    (["--http", "--host", "192.168.1.9", "--allow-host", "a.example", "--allow-host", "b.example"],
     {"transport": "streamable-http", "host": "192.168.1.9", "port": 8765, "allow_hosts": ["a.example", "b.example"]}),
    (["mcp", "--http"],        # `zonaprop mcp --http`: el subcomando se descarta
     {"transport": "streamable-http", "host": "127.0.0.1", "port": 8765, "allow_hosts": []}),
])
def test_main_translates_flags_into_run_server_arguments(served, argv, expected):
    mcp_server.main(argv)
    assert served[-1] == expected


def test_main_logs_to_stderr_because_stdout_belongs_to_the_protocol(served):
    mcp_server.main([])
    assert served[0] == {"logging": {"level": logging.INFO, "stream": sys.stderr}}


def test_main_reads_sys_argv_when_called_without_arguments(served, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["zonaprop-mcp", "--sse", "--host", "10.0.0.5"])
    mcp_server.main()
    assert served[-1]["transport"] == "sse" and served[-1]["host"] == "10.0.0.5"


def test_main_rejects_http_and_sse_together(served):
    with pytest.raises(SystemExit) as exc:
        mcp_server.main(["--http", "--sse"])
    assert exc.value.code == 2 and served == []


@pytest.fixture
def launched(monkeypatch):
    """Intercepta stdio, la app HTTP y uvicorn; deja anotado el transporte activo en cada momento."""
    import uvicorn

    log: dict[str, Any] = {"stdio": [], "app": [], "uvicorn": []}
    monkeypatch.setattr(mcp_server.mcp, "run", lambda **kw: log["stdio"].append((kw, dict(mcp_server._state))))
    monkeypatch.setattr(mcp_server, "build_http_app",
                        lambda **kw: log["app"].append((kw, dict(mcp_server._state))) or "APP")
    monkeypatch.setattr(uvicorn, "run", lambda *a, **kw: log["uvicorn"].append((a, kw, dict(mcp_server._state))))
    monkeypatch.setitem(mcp_server._state, "transport", "stdio")
    return log


def test_run_server_defaults_to_stdio_and_restores_the_active_transport(launched):
    mcp_server.run_server()
    assert launched["stdio"] == [({"transport": "stdio"}, {"transport": "stdio"})]
    assert launched["app"] == [] and launched["uvicorn"] == []
    assert mcp_server._state["transport"] == "stdio"


@pytest.mark.parametrize(("transport", "mode"), [("http", "streamable-http"), ("streamable-http", "streamable-http"),
                                                 ("sse", "sse")])
def test_run_server_http_modes_build_the_app_and_hand_it_to_uvicorn(launched, transport, mode):
    mcp_server.run_server(transport, host="10.0.0.5", port=9001, allow_hosts=["a.example"])
    assert launched["app"] == [({"mode": mode, "host": "10.0.0.5", "allow_hosts": ["a.example"]}, {"transport": mode})]
    assert launched["uvicorn"] == [(("APP",), {"host": "10.0.0.5", "port": 9001}, {"transport": mode})]
    assert launched["stdio"] == []
    assert mcp_server._state["transport"] == "stdio"       # vuelve a lo de antes


def test_run_server_http_defaults_listen_on_loopback_8765(launched):
    mcp_server.run_server("http")
    assert launched["app"][0][0] == {"mode": "streamable-http", "host": "127.0.0.1", "allow_hosts": ()}
    assert launched["uvicorn"][0][1] == {"host": "127.0.0.1", "port": 8765}


def test_run_server_rejects_unknown_transport_without_touching_state(launched):
    with pytest.raises(ValueError, match="transporte inválido: 'ws'"):
        mcp_server.run_server("ws")
    assert mcp_server._state["transport"] == "stdio" and launched["stdio"] == [] and launched["app"] == []


def test_run_server_restores_the_transport_when_the_server_dies(launched, monkeypatch):
    import uvicorn

    def boom(*_a, **_kw):
        raise OSError("puerto ocupado")

    monkeypatch.setattr(uvicorn, "run", boom)
    with pytest.raises(OSError, match="puerto ocupado"):
        mcp_server.run_server("sse")
    assert mcp_server._state["transport"] == "stdio"


# ---------------------------------------------------------------------------------------------------------------
# build_http_app
# ---------------------------------------------------------------------------------------------------------------

@pytest.fixture
def sdk_apps(monkeypatch):
    """Anota con qué se pide la app ASGI al SDK, sin construir la real."""
    log: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(mcp_server.mcp, "sse_app", lambda **kw: log.append(("sse", kw)) or "SSE-APP")
    monkeypatch.setattr(mcp_server.mcp, "streamable_http_app", lambda **kw: log.append(("http", kw)) or "HTTP-APP")
    return log


@pytest.mark.parametrize(("mode", "kind", "inner"), [("sse", "sse", "SSE-APP"), ("streamable-http", "http", "HTTP-APP")])
def test_build_http_app_wraps_the_sdk_app_in_bearer_auth(sdk_apps, mode, kind, inner):
    app = mcp_server.build_http_app(mode, "10.0.0.5", (), token=TOKEN)
    assert isinstance(app, mcp_server._BearerAuthApp)
    assert app.app == inner and app.expected == b"Bearer " + TOKEN.encode()
    ((used, kw),) = sdk_apps
    assert used == kind and kw["host"] == "10.0.0.5"
    assert kw["transport_security"].allowed_hosts[:2] == ["127.0.0.1:*", "localhost:*"]   # los dos modos lo reciben


def test_build_http_app_defaults_to_streamable_http_on_loopback(sdk_apps):
    mcp_server.build_http_app(token=TOKEN)
    ((kind, kw),) = sdk_apps
    assert kind == "http" and kw["host"] == "127.0.0.1"


def test_build_http_app_enables_dns_rebinding_protection_for_loopback_and_the_allowed_hosts(sdk_apps):
    mcp_server.build_http_app(allow_hosts=("a.example", " b.example ", "", "   "), token=TOKEN)
    ts = sdk_apps[0][1]["transport_security"]
    assert ts.enable_dns_rebinding_protection is True
    assert ts.allowed_hosts == ["127.0.0.1:*", "localhost:*", "[::1]:*", "a.example", "b.example"]


def test_build_http_app_without_extra_hosts_only_allows_loopback(sdk_apps):
    mcp_server.build_http_app(token=TOKEN)
    assert sdk_apps[0][1]["transport_security"].allowed_hosts == ["127.0.0.1:*", "localhost:*", "[::1]:*"]


def test_build_http_app_reads_the_token_from_the_environment_and_strips_it(sdk_apps, monkeypatch):
    monkeypatch.setenv("ZP_MCP_TOKEN", f"  {TOKEN}\n")
    assert mcp_server.build_http_app().expected == b"Bearer " + TOKEN.encode()


@pytest.mark.parametrize("env", [None, "", "   ", "t" * 15, " " + "t" * 15 + " "])
def test_build_http_app_refuses_a_missing_or_short_token(sdk_apps, monkeypatch, env):
    if env is None:
        monkeypatch.delenv("ZP_MCP_TOKEN", raising=False)
    else:
        monkeypatch.setenv("ZP_MCP_TOKEN", env)
    with pytest.raises(ValueError, match=r"ZP_MCP_TOKEN.*16"):
        mcp_server.build_http_app()
    assert sdk_apps == []                                  # ni siquiera se pidió la app al SDK


def test_build_http_app_explicit_token_wins_over_the_environment(sdk_apps, monkeypatch):
    monkeypatch.setenv("ZP_MCP_TOKEN", "e" * 16)
    assert mcp_server.build_http_app(token=TOKEN).expected == b"Bearer " + TOKEN.encode()
    monkeypatch.setenv("ZP_MCP_TOKEN", TOKEN)
    with pytest.raises(ValueError, match="ZP_MCP_TOKEN"):   # un token explícito corto no cae al del entorno
        mcp_server.build_http_app(token="corto")


# ---------------------------------------------------------------------------------------------------------------
# _BearerAuthApp
# ---------------------------------------------------------------------------------------------------------------

def _run_bearer(scope: dict[str, Any]) -> tuple[list[dict[str, Any]], list[tuple[Any, Any, Any]]]:
    """Pasa `scope` por el middleware: (mensajes que salieron, llamadas que llegaron a la app de adentro)."""
    reached: list[tuple[Any, Any, Any]] = []
    sent: list[dict[str, Any]] = []

    async def inner(sc: Any, receive: Any, send: Any) -> None:
        reached.append((sc, receive, send))

    async def receive() -> dict[str, Any]:
        return {"type": "http.request"}

    async def send(msg: dict[str, Any]) -> None:
        sent.append(msg)

    asyncio.run(mcp_server._BearerAuthApp(inner, TOKEN)(scope, receive, send))
    assert all(r[1] is receive and r[2] is send for r in reached)    # la app de adentro recibe los mismos canales
    return sent, reached


def test_bearer_rejection_is_a_complete_json_401_that_asks_for_a_bearer_token():
    sent, reached = _run_bearer({"type": "http", "headers": [(b"authorization", b"Bearer nope")]})
    start, body = sent
    headers = dict(start["headers"])
    payload = b"".join(m.get("body", b"") for m in sent[1:])
    assert (start["type"], start["status"]) == ("http.response.start", 401)
    assert body == {"type": "http.response.body", "body": payload}
    assert json.loads(payload) == {"error": "Bearer token requerido o inválido"}
    assert headers == {b"content-type": b"application/json; charset=utf-8",
                       b"www-authenticate": b'Bearer realm="zonaprop-mcp"',
                       b"content-length": str(len(payload)).encode()}
    assert reached == []


@pytest.mark.parametrize("headers", [
    None,                                                       # request sin cabeceras
    [],
    [(b"authorization", b"")],
    [(b"authorization", b"Bearer " + b"t" * 15)],               # prefijo del token
    [(b"authorization", b"Bearer " + TOKEN.encode() + b"x")],   # token + algo más
    [(b"authorization", TOKEN.encode())],                       # sin el esquema
    [(b"authorization", b"bearer " + TOKEN.encode())],          # esquema en minúsculas
    [(b"x-authorization", b"Bearer " + TOKEN.encode())],        # cabecera de otro nombre
])
def test_bearer_rejects_anything_but_the_exact_token(headers):
    sent, reached = _run_bearer({"type": "http", "headers": headers})
    assert sent[0]["status"] == 401 and reached == []


def test_bearer_accepts_the_token_with_stray_whitespace_around_the_header_value():
    scope = {"type": "http", "headers": [(b"host", b"localhost"), (b"AUTHORIZATION", b" Bearer " + TOKEN.encode() + b" ")]}
    sent, reached = _run_bearer(scope)
    assert sent == [] and [r[0] for r in reached] == [scope]


def test_bearer_lets_the_lifespan_through_without_credentials():
    sent, reached = _run_bearer({"type": "lifespan"})
    assert sent == [] and reached[0][0] == {"type": "lifespan"}


# ---------------------------------------------------------------------------------------------------------------
# Topes de páginas y resumen
# ---------------------------------------------------------------------------------------------------------------

def _zones(n: int) -> Any:
    return SimpleNamespace(scope_fields=[f"z{i}" for i in range(n)], notes=[])


@pytest.mark.parametrize(("zones", "requested", "cap", "expected", "notes"), [
    (0, 5, 50, 5, []),                                   # sin zonas cuenta como una
    (1, 5, 50, 5, []),
    (1, 99, 50, 50, []),                                 # una sola zona: el tope recorta, y no hay nota de reparto
    (1, 0, 50, 1, []),                                   # nunca menos de una página
    (2, 10, 10, 5, ["2 zonas: leo hasta 5 página(s) por zona (tope 10 por llamada)."]),
    (2, 5, 10, 5, []),                                   # entra justo: no hay nota
    (3, 5, 3, 1, ["3 zonas: leo hasta 1 página(s) por zona (tope 3 por llamada)."]),   # tantas zonas como tope
    (4, 20, 50, 12, ["4 zonas: leo hasta 12 página(s) por zona (tope 50 por llamada)."]),
])
def test_pages_per_zone_splits_the_cap_between_zones(zones, requested, cap, expected, notes):
    rs = _zones(zones)
    assert mcp_server._pages_per_zone(rs, requested, cap) == expected
    assert rs.notes == notes


def test_pages_per_zone_refuses_more_zones_than_the_cap():
    with pytest.raises(ValueError, match=r"4 zonas.*3 páginas por llamada: achicala"):
        mcp_server._pages_per_zone(_zones(4), 1, 3)


def test_remember_keeps_the_last_runs_in_order_and_evicts_the_oldest(monkeypatch):
    monkeypatch.setattr(mcp_server, "_runs", {})
    rs = SimpleNamespace(area=None, want={"mascotas": "no_descartar", "balcon": "si"}, near=(1.0, 2.0))

    def remember(key, **kw):
        res = {"searchKey": key, "items": [{"id": "1"}, {"id": "2"}]}
        assert mcp_server._remember(rs, res, "titulo", **kw) is res

    remember("a")
    remember("b", params={"operation": "rent"})
    remember("a")                                        # volver a correr una búsqueda la pasa al final
    assert list(mcp_server._runs) == ["b", "a"]
    assert mcp_server._runs["b"] == {"ids": ["1", "2"], "area": None, "title": "titulo", "need": ["balcon", "mascotas"],
                                     "near": (1.0, 2.0), "params": {"operation": "rent"}}
    assert mcp_server._runs["a"]["params"] == {}
    for n in range(mcp_server.MAX_RUNS):
        remember(f"k{n}")
    assert len(mcp_server._runs) == mcp_server.MAX_RUNS
    assert "a" not in mcp_server._runs and "b" not in mcp_server._runs and f"k{mcp_server.MAX_RUNS - 1}" in mcp_server._runs


def test_summary_only_says_truncated_when_something_was_left_out(tmp_path, monkeypatch):
    service, _ = _make_service(tmp_path, [_raw_posting(str(800 + n)) for n in range(3)])
    monkeypatch.setattr(mcp_server, "svc", lambda: service)
    kw = {"operation": "rent", "property_type": "depto", "location": "belgrano"}
    exact = mcp_server.search_listings(limit=3, **kw)
    assert len(exact["items"]) == 3 and "truncated" not in exact
    assert "1 avisos más" in mcp_server.search_listings(limit=2, **kw)["truncated"]


# ---------------------------------------------------------------------------------------------------------------
# compare_listings: la ficha de cada aviso
# ---------------------------------------------------------------------------------------------------------------

def test_compare_listings_card_has_what_the_user_decides_with(tmp_path, monkeypatch):
    with_all = _raw_posting("901", title="Depto con balcón", description="Con balcón. No se aceptan mascotas.",
                            amount=800_000, expenses=150_000, covered_m2=48)
    with_all["mainFeatures"]["CFT1"] = {"label": "Ambientes", "value": "3"}
    bare = _raw_posting("902", description="Departamento.", amount=500_000, expenses=None, covered_m2=None, total_m2=None)
    bare["postingLocation"]["postingGeolocation"] = None            # sin coordenadas
    service, _ = _make_service(tmp_path, [with_all, bare])
    monkeypatch.setattr(mcp_server, "svc", lambda: service)
    mcp_server.search_listings(operation="rent", property_type="depto", location="belgrano")

    a, b = mcp_server.compare_listings(["901", "902"])["listings"]
    assert (a["id"], a["title"], a["moneda"], a["ambientes"]) == ("901", "Depto con balcón", "ARS", 3)
    assert a["url"].endswith("-901.html") and a["url"].startswith("https://www.zonaprop.com.ar/")
    assert (a["precio"], a["expensas"], a["total"], a["m2"], a["precioPorM2"]) == (800_000, 150_000, 950_000, 48, 16_667)
    assert a["atributos"] == {"Balcón": "si", "Acepta mascotas": "no"}      # lo que el texto no dice no figura
    assert a["subte"] is not None and a["subte"]["d"] > 0                    # con coordenadas, la estación más cercana
    assert (b["moneda"], b["ambientes"], b["m2"], b["precioPorM2"], b["subte"], b["atributos"]) == (
        "ARS", None, None, None, None, {})
    assert b["total"] is None and b["precio"] == 500_000
