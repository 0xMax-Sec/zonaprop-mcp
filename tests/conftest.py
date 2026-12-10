"""Cierra las bases SQLite que abre cada test: sin esto Python 3.13+ avisa `unclosed database` en cada corrida."""
import pytest

from zonaprop import mcp_server
from zonaprop.store import Store


@pytest.fixture(autouse=True)
def _close_stores(monkeypatch):
    opened = []
    real_svc = mcp_server.svc             # los tests la parchean con monkeypatch: guardo la real para vaciar su caché
    init = Store.__init__

    def tracked(self, *args, **kwargs):
        init(self, *args, **kwargs)
        opened.append(self)

    monkeypatch.setattr(Store, "__init__", tracked)
    yield
    for store in opened:
        store.db.close()
    real_svc.cache_clear()                # `svc` tiene lru_cache: no dejar un store ya cerrado para el test siguiente
