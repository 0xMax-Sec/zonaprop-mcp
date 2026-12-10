"""Cierra las bases SQLite que abre cada test: sin esto Python 3.13+ avisa `unclosed database` en cada corrida."""
import pytest

from zonaprop.store import Store


@pytest.fixture(autouse=True)
def _close_stores(monkeypatch):
    opened = []
    init = Store.__init__

    def tracked(self, *args, **kwargs):
        init(self, *args, **kwargs)
        opened.append(self)

    monkeypatch.setattr(Store, "__init__", tracked)
    yield
    for store in opened:
        store.db.close()
