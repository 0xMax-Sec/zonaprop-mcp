"""Diagnósticos: probe y calibración de campos de ubicación."""
import pytest

from zonaprop.client import ZonapropError
from zonaprop.service import ZonapropService
from zonaprop.store import Store

from test_cli import Scripted
from test_zonaprop import page, posting


def test_probe_reports_unexpected_errors(tmp_path):
    s = ZonapropService(Store(str(tmp_path / "p.db")), Scripted(error=RuntimeError("boom")))
    res = s.probe()
    assert res == {"ok": False, "blocked": False, "error": "RuntimeError: boom"}


def test_probe_location_calibrates_unknown_level(tmp_path):
    torre = posting("1")
    torre["postingLocation"]["location"] = {"label": "SUBZONA", "name": "Torre X", "locationId": "V1-E-9",
                                            "parent": {"label": "CIUDAD", "name": "Capital Federal",
                                                       "locationId": "V1-B-6", "parent": None}}

    class ByField(Scripted):
        def fetch_page(self, filters, page_n=1, referer_path="/"):
            self.calls.append(dict(filters))
            if filters.get("subZone") == "9":
                return page([torre], total=5)
            if "subZone" in filters or "valueZone" in filters:
                raise ZonapropError("HTTP 500: filtro inválido")
            return page([torre, posting("2")], total=1000)

    store = Store(str(tmp_path / "c.db"))
    s = ZonapropService(store, ByField())
    s.run(s.resolve("/inmuebles-venta-capital-federal.html"))
    res = s.probe_location_field("torre-x")
    assert res["field"] == "subZone" and store.get_config("field_E") == "subZone"
    assert s.resolve("/inmuebles-venta-torre-x.html").filters["subZone"] == "9"


def test_probe_location_none_works(tmp_path):
    torre = posting("1")
    torre["postingLocation"]["location"] = {"label": "SUBZONA", "name": "Torre Y", "locationId": "V1-E-8",
                                            "parent": {"label": "CIUDAD", "name": "Capital Federal",
                                                       "locationId": "V1-B-6", "parent": None}}
    s = ZonapropService(Store(str(tmp_path / "n.db")), Scripted(page([torre], total=10)))
    s.run(s.resolve("/inmuebles-venta-capital-federal.html"))
    assert s.probe_location_field("torre-y")["field"] is None
    with pytest.raises(ZonapropError):
        s.probe_location_field("inexistente")
