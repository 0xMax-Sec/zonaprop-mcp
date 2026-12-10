"""Cliente HTTP (`zonaprop/client.py`) y escritura atómica (`zonaprop/fsutil.py`), todo sin red.

La sesión `cffi.Session` se reemplaza por un fake y `time.sleep` por un acumulador: ningún test duerme.
"""
import json
import os

import pytest

from zonaprop import client as client_mod
from zonaprop import fsutil
from zonaprop.client import BASE_URL, MIN_DELAY_FLOOR, BlockedError, ZonapropClient, ZonapropError

DOMAIN = ".zonaprop.com.ar"


class Resp:
    def __init__(self, status=200, payload=None, text="", ctype="application/json"):
        self.status_code = status
        self.headers = {"content-type": ctype}
        self.text = text
        self._payload = payload

    def json(self):
        if self._payload is None:
            raise ValueError("no es JSON")
        return self._payload


class Cookies:
    def __init__(self):
        self.items = []

    def set(self, k, v, domain=None):
        self.items.append((k, v, domain))


class FakeSession:
    """Reemplaza a `cffi.Session`: guarda los kwargs del constructor y responde con `reply(method, url, kw)`."""

    reply = staticmethod(lambda method, url, kw: Resp(payload={"listPostings": [], "paging": {}}))

    def __init__(self, **kw):
        self.init_kw = kw
        self.headers = {}
        self.cookies = Cookies()
        self.calls = []

    def get(self, url, **kw):
        self.calls.append(("GET", url, kw))
        return self.reply("GET", url, kw)

    def post(self, url, **kw):
        self.calls.append(("POST", url, kw))
        return self.reply("POST", url, kw)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in ("ZP_USER_AGENT", "ZP_COOKIES", "ZP_MIN_DELAY", "ZP_MAX_DELAY", "ZP_PROXY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(client_mod.cffi, "Session", FakeSession)


@pytest.fixture
def slept(monkeypatch):
    """Lista de cada `time.sleep` pedido (no duerme)."""
    log = []
    monkeypatch.setattr(client_mod.time, "sleep", log.append)
    return log


def make(reply=None, **kw):
    """Cliente con la sesión falsa y la home ya abierta (salvo que el test pruebe `warm_up`)."""
    c = ZonapropClient(**kw)
    if reply:
        c.session.reply = reply
    c._warmed = True
    return c


def pages_requested(c):
    return [json.loads(kw["data"])["pagina"] for m, _, kw in c.session.calls if m == "POST"]


# -- __init__ ------------------------------------------------------------------------------------------------------------
def test_user_agent_from_env_goes_to_session_headers(monkeypatch):
    monkeypatch.setenv("ZP_USER_AGENT", "Mi-Navegador/1.0")
    assert ZonapropClient().session.headers["User-Agent"] == "Mi-Navegador/1.0"


def test_without_user_agent_env_headers_are_left_alone():
    assert "User-Agent" not in ZonapropClient().session.headers


def test_cookies_from_env_only_keep_pairs_with_equals(monkeypatch):
    monkeypatch.setenv("ZP_COOKIES", "a=1; b=2; basura")
    c = ZonapropClient()
    assert c.session.cookies.items == [("a", "1", DOMAIN), ("b", "2", DOMAIN)]


def test_cookie_value_may_contain_equals(monkeypatch):
    monkeypatch.setenv("ZP_COOKIES", "tok=abc==")
    assert ZonapropClient().session.cookies.items == [("tok", "abc==", DOMAIN)]


def test_invalid_min_delay_env_is_a_clear_error(monkeypatch):
    monkeypatch.setenv("ZP_MIN_DELAY", "abc")
    with pytest.raises(ZonapropError, match="ZP_MIN_DELAY"):
        ZonapropClient()


def test_min_delay_floor_holds_for_env_and_for_argument(monkeypatch):
    monkeypatch.setenv("ZP_MIN_DELAY", "0.1")
    assert ZonapropClient().min_delay == MIN_DELAY_FLOOR
    monkeypatch.delenv("ZP_MIN_DELAY")
    assert ZonapropClient(min_delay=0.2, max_delay=0.3).min_delay == MIN_DELAY_FLOOR


def test_proxy_goes_to_session_only_when_given(monkeypatch):
    assert ZonapropClient().session.init_kw["proxies"] is None
    monkeypatch.setenv("ZP_PROXY", "http://proxy.example:8080")
    assert ZonapropClient().session.init_kw["proxies"] == {
        "https": "http://proxy.example:8080", "http": "http://proxy.example:8080"}


# -- warm_up -------------------------------------------------------------------------------------------------------------
def test_blocked_home_raises_blocked_error_and_is_not_marked_warm(slept):
    c = ZonapropClient()
    c.session.reply = lambda *a: Resp(status=403, text="", ctype="text/html")
    with pytest.raises(BlockedError, match="403"):
        c.warm_up()
    assert c._warmed is False


def test_cloudflare_challenge_with_status_200_is_also_blocked(slept):
    c = ZonapropClient()
    c.session.reply = lambda *a: Resp(status=200, text="<title>Just a moment...</title>", ctype="text/html; charset=UTF-8")
    with pytest.raises(BlockedError):
        c.warm_up()


def test_warm_up_asks_for_the_home_only_once_and_announces_it(slept):
    msgs = []
    c = ZonapropClient(on_status=msgs.append)
    c.session.reply = lambda *a: Resp(status=200, text="<html>home</html>", ctype="text/html")
    c.warm_up()
    c.warm_up()
    assert [m for m, _, _ in c.session.calls] == ["GET"]
    assert c.session.calls[0][1] == BASE_URL + "/"
    assert "abriendo sesión en Zonaprop…" in msgs


# -- fetch_page ----------------------------------------------------------------------------------------------------------
def test_non_json_200_is_a_zonaprop_error(slept):
    c = make(lambda *a: Resp(status=200, payload=None, text="<html>raro</html>", ctype="text/html"))
    with pytest.raises(ZonapropError, match="no JSON"):
        c.fetch_page({})
    assert len(c.session.calls) == 1  # no reintenta


def test_json_without_listpostings_is_a_zonaprop_error(slept):
    c = make(lambda *a: Resp(payload={"otra": 1}))
    with pytest.raises(ZonapropError, match="listPostings"):
        c.fetch_page({})


def test_fetch_page_announces_the_page_it_asks_for(slept):
    msgs = []
    c = make(on_status=msgs.append)
    c.fetch_page({}, page=3)
    assert "consultando página 3…" in msgs
    assert pages_requested(c) == [3]


def test_network_error_message_has_only_the_exception_type(slept, caplog):
    def boom(*a):
        # pragma: allowlist nextline secret (credencial ficticia: el test afirma que no se filtra)
        raise ConnectionError("proxy http://user:secreto@proxy:8080 rechazó la conexión")

    c = make(boom, max_retries=2)
    with caplog.at_level("WARNING"), pytest.raises(ZonapropError) as e:
        c.fetch_page({})
    assert str(e.value) == "Error de red: ConnectionError"
    assert "secreto" not in str(e.value) and "secreto" not in caplog.text


def test_network_error_retries_max_retries_times_then_gives_up(slept):
    def boom(*a):
        raise TimeoutError("lento")

    c = make(boom, max_retries=3)
    with pytest.raises(ZonapropError, match="TimeoutError"):
        c.fetch_page({})
    assert len(c.session.calls) == 3
    assert slept  # hubo espera entre intentos (backoff), sin dormir de verdad


def test_network_error_then_success_recovers(slept):
    seq = [TimeoutError("x"), Resp(payload={"listPostings": [{"postingId": "1"}], "paging": {}})]

    def reply(*a):
        r = seq.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    msgs = []
    c = make(reply, max_retries=3, on_status=msgs.append)
    assert c.fetch_page({})["listPostings"] == [{"postingId": "1"}]
    assert len(c.session.calls) == 2
    assert "" in msgs and any(m.startswith("reintento 1/3") for m in msgs)  # limpia la línea de progreso y avisa


# -- iter_pages ----------------------------------------------------------------------------------------------------------
def paged(last=None, empty_at=None):
    """Responde con 2 avisos por página; `lastPage` en la página `last`, lista vacía en `empty_at`."""
    def reply(method, url, kw):
        n = json.loads(kw["data"])["pagina"]
        items = [] if n == empty_at else [{"postingId": f"{n}a"}, {"postingId": f"{n}b"}]
        return Resp(payload={"listPostings": items, "paging": {"lastPage": n == last}})
    return reply


def test_iter_pages_stops_at_last_page(slept):
    c = make(paged(last=2))
    assert [p for p, _ in c.iter_pages({}, max_pages=10)] == [1, 2]
    assert pages_requested(c) == [1, 2]


def test_iter_pages_stops_when_listpostings_is_empty(slept):
    c = make(paged(empty_at=3))
    assert [p for p, _ in c.iter_pages({}, max_pages=10)] == [1, 2, 3]
    assert pages_requested(c) == [1, 2, 3]


def test_iter_pages_respects_max_pages(slept):
    c = make(paged())
    assert [p for p, _ in c.iter_pages({}, max_pages=2)] == [1, 2]
    assert pages_requested(c) == [1, 2]


def test_iter_pages_start_page_shifts_the_window(slept):
    c = make(paged())
    got = list(c.iter_pages({}, max_pages=2, start_page=5))
    assert [p for p, _ in got] == [5, 6]
    assert pages_requested(c) == [5, 6]
    assert got[0][1]["listPostings"][0]["postingId"] == "5a"


# -- _wait ---------------------------------------------------------------------------------------------------------------
def test_wait_without_on_status_sleeps_once(slept):
    ZonapropClient()._wait(3.0)
    assert slept == [3.0]


def test_wait_with_on_status_ticks_in_small_steps(slept):
    msgs = []
    ZonapropClient(on_status=msgs.append)._wait(1.1, "esperando ritmo")
    assert slept and all(0 < s <= 0.25 for s in slept)
    assert sum(slept) == pytest.approx(1.1)
    assert len(msgs) == len(slept) and msgs[0].startswith("esperando ritmo (1.1 s)")


# -- fsutil.atomic_write -------------------------------------------------------------------------------------------------
def test_failed_backup_copy_propagates_and_leaves_original_and_no_temp_files(tmp_path, monkeypatch):
    """Si no se puede copiar el backup, falla fuerte: el original queda como estaba y no sobran `.tmp`."""
    dest = tmp_path / "x.json"
    dest.write_text("original")
    (tmp_path / "x.json.bak").write_text("bak previo")

    def copy_boom(*a, **k):
        raise OSError("disco lleno")

    monkeypatch.setattr(fsutil.shutil, "copy2", copy_boom)
    with pytest.raises(OSError, match="disco lleno"):
        fsutil.atomic_write(dest, lambda p: open(p, "w").write("nuevo"), backup=True)  # noqa: SIM115 (lambda de una línea)
    assert dest.read_text() == "original"
    assert (tmp_path / "x.json.bak").read_text() == "bak previo"
    assert sorted(os.listdir(tmp_path)) == ["x.json", "x.json.bak"]
