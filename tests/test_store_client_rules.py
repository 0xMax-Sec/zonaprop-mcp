"""Reglas de store, client, outputs y fsutil con valores literales: qué se guarda, cuándo se reintenta, qué se escribe.

Sin red (la sesión HTTP es un fake y `time.sleep` no duerme) y con SQLite en un directorio temporal.
"""
import json
import os
import re

import pytest

from zonaprop import client as client_mod
from zonaprop import fsutil, geo, outputs
from zonaprop import store as store_mod
from zonaprop.client import BASE_URL, BODY_TEMPLATE, BlockedError, ZonapropClient, ZonapropError, build_body
from zonaprop.store import Store

# ======================================================================================================== fsutil


def test_atomic_write_returns_the_path_and_leaves_no_temporaries(tmp_path):
    dest = tmp_path / "out.xlsx"
    got = fsutil.atomic_write(dest, lambda tmp: open(tmp, "w").write("nuevo"))  # noqa: SIM115  # handle de un solo uso en el test
    assert got == str(dest)
    assert dest.read_text() == "nuevo"
    assert os.listdir(tmp_path) == ["out.xlsx"]


def test_atomic_write_hands_a_temporary_next_to_the_destination(tmp_path):
    dest = tmp_path / "out.xlsx"
    seen = []

    def write(tmp):
        seen.append((os.path.dirname(tmp), os.path.basename(tmp), os.path.exists(tmp), dest.exists()))
        with open(tmp, "w") as fh:
            fh.write("x")

    fsutil.atomic_write(dest, write)
    folder, name, existed, dest_existed = seen[0]
    assert folder == str(tmp_path)
    assert name.startswith(".out.xlsx.") and name.endswith(".tmp")
    assert existed is True and dest_existed is False      # el temporal ya existe; el destino todavía no


def test_atomic_write_failure_keeps_the_previous_file_and_cleans_up(tmp_path):
    dest = tmp_path / "seg.xlsx"
    dest.write_text("notas del usuario")

    def write(tmp):
        with open(tmp, "w") as fh:
            fh.write("a medias")
        raise RuntimeError("se cortó")

    with pytest.raises(RuntimeError, match="se cortó"):
        fsutil.atomic_write(dest, write, backup=True)
    assert dest.read_text() == "notas del usuario"
    assert os.listdir(tmp_path) == ["seg.xlsx"]            # ni temporal ni .bak


def test_atomic_write_cleans_up_on_keyboard_interrupt(tmp_path):
    dest = tmp_path / "seg.xlsx"

    def write(tmp):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        fsutil.atomic_write(dest, write)
    assert os.listdir(tmp_path) == []


def test_atomic_write_backup_keeps_the_previous_content_and_metadata(tmp_path):
    dest = tmp_path / "seg.xlsx"
    dest.write_text("viejo")
    os.utime(dest, (1_000_000_000, 1_000_000_000))
    fsutil.atomic_write(dest, lambda tmp: open(tmp, "w").write("nuevo"), backup=True)  # noqa: SIM115  # handle de un solo uso
    assert dest.read_text() == "nuevo"
    assert (tmp_path / "seg.xlsx.bak").read_text() == "viejo"
    assert (tmp_path / "seg.xlsx.bak").stat().st_mtime == 1_000_000_000
    assert sorted(os.listdir(tmp_path)) == ["seg.xlsx", "seg.xlsx.bak"]


@pytest.mark.parametrize("backup,previous", [(False, True), (True, False)])
def test_atomic_write_makes_no_backup_unless_asked_and_there_is_something_to_save(tmp_path, backup, previous):
    dest = tmp_path / "seg.xlsx"
    if previous:
        dest.write_text("viejo")
    fsutil.atomic_write(dest, lambda tmp: open(tmp, "w").write("nuevo"), backup=backup)  # noqa: SIM115  # handle de un solo uso
    assert not (tmp_path / "seg.xlsx.bak").exists()
    assert dest.read_text() == "nuevo"


def test_atomic_write_backup_failure_keeps_destination_and_cleans_the_temporaries(tmp_path, monkeypatch):
    dest = tmp_path / "seg.xlsx"
    dest.write_text("viejo")

    def boom(src, dst):
        raise OSError("disco lleno")

    monkeypatch.setattr(fsutil.shutil, "copy2", boom)
    with pytest.raises(OSError, match="disco lleno"):
        fsutil.atomic_write(dest, lambda tmp: open(tmp, "w").write("nuevo"), backup=True)  # noqa: SIM115  # handle de un solo uso
    assert dest.read_text() == "viejo"
    assert os.listdir(tmp_path) == ["seg.xlsx"]


def test_atomic_write_over_a_symlink_replaces_the_link_and_not_its_target(tmp_path):
    target = tmp_path / "secreto.txt"
    target.write_text("no tocar")
    dest = tmp_path / "out.xlsx"
    dest.symlink_to(target)
    fsutil.atomic_write(dest, lambda tmp: open(tmp, "w").write("nuevo"), backup=True)  # noqa: SIM115  # handle de un solo uso
    assert target.read_text() == "no tocar"
    assert not dest.is_symlink() and dest.read_text() == "nuevo"
    assert not (tmp_path / "out.xlsx.bak").exists()        # el destino era un link: no se copia el archivo al que apunta


def test_atomic_write_backup_replaces_a_planted_bak_symlink_instead_of_writing_through_it(tmp_path):
    victim = tmp_path / "victima.txt"
    victim.write_text("intacta")
    (tmp_path / "out.xlsx.bak").symlink_to(victim)
    dest = tmp_path / "out.xlsx"
    dest.write_text("viejo")
    fsutil.atomic_write(dest, lambda tmp: open(tmp, "w").write("nuevo"), backup=True)  # noqa: SIM115  # handle de un solo uso
    assert victim.read_text() == "intacta"
    bak = tmp_path / "out.xlsx.bak"
    assert not bak.is_symlink() and bak.read_text() == "viejo"


def test_atomic_write_does_not_touch_an_old_bak_when_the_write_fails(tmp_path):
    dest = tmp_path / "seg.xlsx"
    dest.write_text("actual")
    (tmp_path / "seg.xlsx.bak").write_text("respaldo anterior")

    def write(tmp):
        raise ValueError("no pude escribir")

    with pytest.raises(ValueError, match="no pude"):
        fsutil.atomic_write(dest, write, backup=True)
    assert (tmp_path / "seg.xlsx.bak").read_text() == "respaldo anterior"


def test_atomic_write_makes_no_backup_by_default(tmp_path):
    dest = tmp_path / "seg.xlsx"
    dest.write_text("viejo")
    fsutil.atomic_write(dest, lambda tmp: open(tmp, "w").write("nuevo"))  # noqa: SIM115  # handle de un solo uso
    assert os.listdir(tmp_path) == ["seg.xlsx"]


def test_atomic_write_backup_goes_through_a_temporary_in_the_destination_folder(tmp_path, monkeypatch):
    sub = tmp_path / "sub"
    sub.mkdir()
    elsewhere = tmp_path / "otro"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    dest = sub / "seg.xlsx"
    dest.write_text("viejo")
    real, seen = fsutil.shutil.copy2, []

    def spy(src, dst):
        seen.append((str(src), os.path.dirname(dst), os.path.basename(dst)))
        return real(src, dst)

    monkeypatch.setattr(fsutil.shutil, "copy2", spy)
    fsutil.atomic_write(dest, lambda tmp: open(tmp, "w").write("nuevo"), backup=True)  # noqa: SIM115  # handle de un solo uso
    (src, folder, name), = seen
    assert (src, folder) == (str(dest), str(sub))
    assert name.startswith(".seg.xlsx.") and name.endswith(".bak.tmp")
    assert os.listdir(elsewhere) == []


def test_atomic_write_failure_reports_the_original_error_even_if_the_temporary_is_already_gone(tmp_path, monkeypatch):
    dest = tmp_path / "seg.xlsx"
    dest.write_text("viejo")

    def write(tmp):
        os.unlink(tmp)
        raise RuntimeError("original")

    with pytest.raises(RuntimeError, match="original"):
        fsutil.atomic_write(dest, write)

    def copy_then_vanish(src, dst):
        os.unlink(dst)
        raise OSError("original del respaldo")

    monkeypatch.setattr(fsutil.shutil, "copy2", copy_then_vanish)
    with pytest.raises(OSError, match="original del respaldo"):
        fsutil.atomic_write(dest, lambda tmp: open(tmp, "w").write("nuevo"), backup=True)  # noqa: SIM115  # handle de un solo uso


# ======================================================================================================== store


@pytest.fixture
def clock(monkeypatch):
    """`store.now()` controlado: `clock[0] = "..."` fija la hora de la próxima escritura."""
    t = ["2026-01-01T00:00:00+00:00"]
    monkeypatch.setattr(store_mod, "now", lambda: t[0])
    return t


@pytest.fixture
def db(tmp_path):
    return Store(str(tmp_path / "carpeta" / "z.db"))


def item(pid="1", amount=100000, currency="ARS", expenses=None, title="Depto", hierarchy=None, **loc):
    return {
        "id": pid, "title": title, "url": f"https://www.zonaprop.com.ar/propiedades/-{pid}.html",
        "operation": "rent", "propertyType": "apartment",
        "price": {"amount": amount, "currency": currency},
        "expenses": {"amount": expenses} if expenses is not None else None,
        "location": {"neighborhood": "Belgrano", "city": "Capital Federal",
                     "hierarchy": hierarchy if hierarchy is not None else [], **loc},
    }


def rows(db, sql):
    return [tuple(r) for r in db.db.execute(sql).fetchall()]


def test_now_is_utc_iso_with_seconds_precision():
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00", store_mod.now())


def test_store_creates_the_missing_parent_folder(tmp_path):
    s = Store(str(tmp_path / "a" / "b" / "z.db"))
    assert (tmp_path / "a" / "b" / "z.db").exists() and s.stats()["listings"] == 0


def test_config_roundtrip_default_overwrite_and_delete(db):
    assert db.get_config("k") is None and db.get_config("k", "por defecto") == "por defecto"
    db.set_config("k", "1")
    db.set_config("k", "2")
    assert db.get_config("k", "por defecto") == "2"
    assert db.del_config("k") is True and db.del_config("k") is False
    assert db.get_config("k") is None


def test_config_prefix_strips_the_prefix_matches_only_the_start_and_sorts(db):
    for k, v in [("saved:b", "2"), ("saved:a", "1"), ("xsaved:c", "3"), ("other", "4"), ("saved:", "vacio")]:
        db.set_config(k, v)
    assert db.config_prefix("saved:") == {"": "vacio", "a": "1", "b": "2"}
    assert list(db.config_prefix("saved:")) == ["", "a", "b"]
    assert db.config_prefix("zzz") == {}


def test_upsert_first_time_stores_each_column_and_returns_new_ids(db, clock):
    got = db.upsert([item("a", 1500, "USD", neighborhood="Núñez", city="Capital Federal"), item("b")])
    assert got == ["a", "b"]
    assert rows(db, "SELECT id, operation, property_type, price_amount, price_currency, neighborhood, city, "
                    "first_seen, last_seen FROM listings ORDER BY id") == [
        ("a", "rent", "apartment", 1500.0, "USD", "Núñez", "Capital Federal", clock[0], clock[0]),
        ("b", "rent", "apartment", 100000.0, "ARS", "Belgrano", "Capital Federal", clock[0], clock[0])]
    assert json.loads(rows(db, "SELECT data FROM listings WHERE id='a'")[0][0])["title"] == "Depto"


def test_upsert_keeps_non_ascii_text_readable_in_the_stored_json_on_insert_and_update(db):
    db.upsert([item("a", title="Cañitas ñandú")])
    assert "Cañitas ñandú" in rows(db, "SELECT data FROM listings")[0][0]
    db.upsert([item("a", title="Núñez ñoño")])
    assert "Núñez ñoño" in rows(db, "SELECT data FROM listings")[0][0]


def test_store_can_be_used_from_another_thread(db):
    import threading
    got = []
    t = threading.Thread(target=lambda: got.append(db.stats()["listings"]))
    t.start()
    t.join()
    assert got == [0]


def test_upsert_again_without_search_key_returns_nothing_new(db):
    assert db.upsert([item("a")]) == ["a"]
    assert db.upsert([item("a"), item("b")]) == ["b"]
    assert db.upsert([item("a"), item("b")]) == []


def test_upsert_existing_listing_updates_data_price_and_last_seen_but_not_first_seen(db, clock):
    db.upsert([item("a", 100000, title="Viejo")])
    clock[0] = "2026-02-01T00:00:00+00:00"
    db.upsert([item("a", 90000, "USD", title="Nuevo")])
    assert rows(db, "SELECT price_amount, price_currency, first_seen, last_seen FROM listings") == [
        (90000.0, "USD", "2026-01-01T00:00:00+00:00", "2026-02-01T00:00:00+00:00")]
    got = db.get("a")
    assert got["title"] == "Nuevo" and got["price"]["amount"] == 90000
    assert (got["firstSeen"], got["lastSeen"]) == ("2026-01-01T00:00:00+00:00", "2026-02-01T00:00:00+00:00")
    assert rows(db, "SELECT COUNT(*) FROM listings") == [(1,)]


def test_upsert_with_search_key_reports_new_per_search_not_per_listing(db, clock):
    assert db.upsert([item("a"), item("b")], "s1") == ["a", "b"]
    assert db.upsert([item("a"), item("b"), item("c")], "s1") == ["c"]
    assert db.upsert([item("a")], "s2") == ["a"]               # ya existía en la base, pero es nueva para s2
    assert db.upsert([item("a")], "s2") == []
    assert rows(db, "SELECT search_key, listing_id, first_seen FROM search_hits ORDER BY search_key, listing_id") == [
        ("s1", "a", clock[0]), ("s1", "b", clock[0]), ("s1", "c", clock[0]), ("s2", "a", clock[0])]


def test_search_hit_keeps_its_first_seen_when_the_listing_comes_back(db, clock):
    db.upsert([item("a")], "s1")
    clock[0] = "2026-03-01T00:00:00+00:00"
    db.upsert([item("a")], "s1")
    assert rows(db, "SELECT first_seen FROM search_hits") == [("2026-01-01T00:00:00+00:00",)]


def test_search_history_is_recorded_only_with_a_key(db, clock):
    assert db.search_has_history("s1") is False
    db.upsert([item("a")])
    assert db.search_has_history("s1") is False and rows(db, "SELECT COUNT(*) FROM searches") == [(0,)]
    db.upsert([item("a")], "s1")
    clock[0] = "2026-02-01T00:00:00+00:00"
    db.upsert([item("a")], "s1")
    assert db.search_has_history("s1") is True and db.search_has_history("s2") is False
    assert rows(db, "SELECT search_key, source, last_run FROM searches") == [("s1", "s1", "2026-02-01T00:00:00+00:00")]


def test_upsert_without_items_still_registers_the_search(db):
    assert db.upsert([], "vacia") == []
    assert db.search_has_history("vacia") is True


def test_snapshot_only_when_price_currency_or_expenses_change(db, clock):
    db.upsert([item("a", 100000, "ARS", expenses=20000)])
    db.upsert([item("a", 100000, "ARS", expenses=20000)])                      # igual: nada
    clock[0] = "2026-01-02T00:00:00+00:00"
    db.upsert([item("a", 110000, "ARS", expenses=20000)])                      # cambia el precio
    clock[0] = "2026-01-03T00:00:00+00:00"
    db.upsert([item("a", 110000, "ARS", expenses=25000)])                      # cambian sólo las expensas
    clock[0] = "2026-01-04T00:00:00+00:00"
    db.upsert([item("a", 110000, "USD", expenses=25000)])                      # cambia sólo la moneda
    clock[0] = "2026-01-05T00:00:00+00:00"
    db.upsert([item("a", 110000, "USD")])                                      # desaparecen las expensas
    assert db.price_history("a") == [
        {"seen_at": "2026-01-01T00:00:00+00:00", "amount": 100000.0, "currency": "ARS", "expenses": 20000.0},
        {"seen_at": "2026-01-02T00:00:00+00:00", "amount": 110000.0, "currency": "ARS", "expenses": 20000.0},
        {"seen_at": "2026-01-03T00:00:00+00:00", "amount": 110000.0, "currency": "ARS", "expenses": 25000.0},
        {"seen_at": "2026-01-04T00:00:00+00:00", "amount": 110000.0, "currency": "USD", "expenses": 25000.0},
        {"seen_at": "2026-01-05T00:00:00+00:00", "amount": 110000.0, "currency": "USD", "expenses": None}]
    assert db.price_history("nadie") == []


def test_snapshots_are_kept_per_listing(db):
    db.upsert([item("a", 100), item("b", 100)])
    db.upsert([item("a", 100), item("b", 90)])
    assert [len(db.price_history(i)) for i in ("a", "b")] == [1, 2]


def test_get_returns_the_stored_listing_with_first_and_last_seen_or_none(db, clock):
    db.upsert([item("a", title="Uno")])
    got = db.get("a")
    assert got["title"] == "Uno" and got["firstSeen"] == got["lastSeen"] == clock[0]
    assert db.get("zzz") is None


def test_locations_are_learned_from_the_hierarchy_with_parent_and_level(db):
    hier = [{"id": "V1-D-1", "name": "Las Cañitas", "level": "D"}, {"id": "V1-C-2", "name": "Palermo", "level": "C"},
            {"id": "V1-B-3", "name": "Capital Federal", "level": "B"}]
    db.upsert([item("a", hierarchy=hier)])
    db.upsert([item("a", hierarchy=hier)])                                     # idempotente
    assert db.find_location("las-canitas") == [
        {"slug": "las-canitas", "name": "Las Cañitas", "level": "D", "location_id": "V1-D-1", "parent_id": "V1-C-2"}]
    assert db.find_location("palermo")[0]["parent_id"] == "V1-B-3"
    assert db.find_location("capital-federal")[0]["parent_id"] is None         # el último no tiene padre
    assert db.find_location("no-existe") == []
    assert db.stats()["locationsLearned"] == 3


def test_locations_skip_nodes_without_id_or_name_but_keep_the_parent_link(db):
    hier = [{"id": "V1-D-1", "name": "A"}, {"id": "", "name": "Sin id"}, {"id": "V1-C-9", "name": ""},
            {"id": "V1-B-3", "name": "Cap"}]
    db.upsert([item("a", hierarchy=hier)])
    assert rows(db, "SELECT slug, location_id, parent_id, level FROM locations ORDER BY slug") == [
        ("a", "V1-D-1", "", None), ("cap", "V1-B-3", None, None)]


def test_search_items_come_in_first_seen_order_and_only_for_that_search(db, clock):
    db.upsert([item("b", title="Be")], "s1")
    clock[0] = "2026-01-02T00:00:00+00:00"
    db.upsert([item("a", title="Ay")], "s1")
    db.upsert([item("c", title="Ce")], "otra")
    assert [i["title"] for i in db.search_items("s1")] == ["Be", "Ay"]
    assert db.search_items("nunca") == []


def test_search_items_return_the_latest_state_of_each_listing(db):
    db.upsert([item("a", 100)], "s1")
    db.upsert([item("a", 80)], "s1")
    assert [i["price"]["amount"] for i in db.search_items("s1")] == [80]


def test_all_listings_are_ordered_by_id(db):
    db.upsert([item("b"), item("a"), item("c")])
    assert [i["id"] for i in db.all_listings()] == ["a", "b", "c"]


def test_stats_counts_every_table_under_its_public_name(db):
    assert db.stats() == {"listings": 0, "snapshots": 0, "searches": 0, "locationsLearned": 0}
    db.upsert([item("a", hierarchy=[{"id": "V1-D-1", "name": "X"}]), item("b")], "s1")
    db.upsert([item("a", 90)], "s2")
    assert db.stats() == {"listings": 2, "snapshots": 3, "searches": 2, "locationsLearned": 1}


# -- price_changes -------------------------------------------------------------------------------------------------------
def history(db, clock, pid, steps, currency="ARS"):
    """Un aviso con una serie de precios, un día por paso."""
    for day, amount in steps:
        clock[0] = f"2026-02-{day:02d}T00:00:00+00:00"
        db.upsert([item(pid, amount, currency, title=f"T{pid}")])


def test_price_changes_lists_drops_by_biggest_percentage_first_with_all_fields(db, clock):
    history(db, clock, "a", [(1, 100), (2, 90)])
    history(db, clock, "b", [(1, 200), (2, 100)])
    history(db, clock, "c", [(1, 50), (2, 49)])
    history(db, clock, "d", [(1, 100), (2, 120)])
    got = db.price_changes()
    assert [c["id"] for c in got] == ["b", "a", "c"]
    assert got[0] == {"id": "b", "title": "Tb", "url": "https://www.zonaprop.com.ar/propiedades/-b.html",
                      "barrio": "Belgrano", "currency": "ARS", "before": 200.0, "after": 100.0, "pct": -50.0,
                      "seenAt": "2026-02-02T00:00:00+00:00"}
    assert [c["pct"] for c in got] == [-50.0, -10.0, -2.0]


def test_price_changes_can_include_increases_and_rounds_the_percentage_to_one_decimal(db, clock):
    history(db, clock, "a", [(1, 100), (2, 90)])
    history(db, clock, "d", [(1, 100), (2, 120)])
    history(db, clock, "e", [(1, 90), (2, 95)])
    got = db.price_changes(only_drops=False)
    assert [(c["id"], c["pct"]) for c in got] == [("a", -10.0), ("e", 5.6), ("d", 20.0)]


def test_price_changes_compares_each_snapshot_with_the_one_before(db, clock):
    history(db, clock, "a", [(1, 100), (2, 90), (3, 80), (4, 85)])
    got = db.price_changes(only_drops=False)
    assert sorted((c["before"], c["after"]) for c in got) == [(80.0, 85.0), (90.0, 80.0), (100.0, 90.0)]
    assert [(c["before"], c["after"]) for c in db.price_changes()] == [(90.0, 80.0), (100.0, 90.0)]


def test_price_changes_since_is_inclusive_and_limit_keeps_the_biggest(db, clock):
    history(db, clock, "a", [(1, 100), (2, 90)])
    history(db, clock, "b", [(1, 100), (5, 50)])
    assert [c["id"] for c in db.price_changes(since="2026-02-02T00:00:00+00:00")] == ["b", "a"]
    assert [c["id"] for c in db.price_changes(since="2026-02-03T00:00:00+00:00")] == ["b"]
    assert db.price_changes(since="2026-02-06T00:00:00+00:00") == []
    assert [c["id"] for c in db.price_changes(limit=1)] == ["b"]


def test_price_changes_returns_at_most_50_by_default(db, clock):
    for n in range(52):
        history(db, clock, f"id{n:02d}", [(1, 1000), (2, 1000 - n - 1)])
    got = db.price_changes()
    assert len(got) == 50 and got[0]["id"] == "id51"
    assert len(db.price_changes(limit=3)) == 3


def test_price_changes_ignores_currency_changes_and_missing_prices_and_expense_only_changes(db, clock):
    clock[0] = "2026-02-01T00:00:00+00:00"
    db.upsert([item("m", 100, "ARS")])
    clock[0] = "2026-02-02T00:00:00+00:00"
    db.upsert([item("m", 90, "USD")])                                          # otra moneda: no es una baja
    db.upsert([item("n", None)])
    clock[0] = "2026-02-03T00:00:00+00:00"
    db.upsert([item("n", 80)])                                                 # de "a consultar" a 80: no hay "antes"
    db.upsert([item("x", 100, expenses=10)])
    clock[0] = "2026-02-04T00:00:00+00:00"
    db.upsert([item("x", 100, expenses=5)])                                    # sólo bajan las expensas
    assert db.price_changes(only_drops=False) == []


# ======================================================================================================== client


class Resp:
    def __init__(self, status=200, payload=None, text="", ctype="application/json"):
        self.status_code = status
        self.headers = {"content-type": ctype} if ctype is not None else {}
        self.text = text
        self._payload = payload

    def json(self):
        if self._payload is None:
            raise ValueError("no es JSON")
        return self._payload


OK = {"listPostings": [{"postingId": "1"}], "paging": {}}


class Cookies:
    def __init__(self):
        self.items = []

    def set(self, k, v, domain=None):
        self.items.append((k, v, domain))


class FakeSession:
    reply = staticmethod(lambda method, url, kw: Resp(payload=OK))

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
def _fake_session(monkeypatch):
    for var in ("ZP_USER_AGENT", "ZP_COOKIES", "ZP_MIN_DELAY", "ZP_MAX_DELAY", "ZP_PROXY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(client_mod.cffi, "Session", FakeSession)


@pytest.fixture
def slept(monkeypatch):
    """Cada `time.sleep` pedido, sin dormir; el reloj monótono salta 1000 s por lectura: el ritmo nunca espera."""
    log = []
    monkeypatch.setattr(client_mod.time, "sleep", log.append)
    tick = iter(range(10**6, 10**12, 1000))
    monkeypatch.setattr(client_mod.time, "monotonic", lambda: next(tick))
    return log


def make(reply=None, **kw):
    c = ZonapropClient(**kw)
    if reply:
        c.session.reply = reply
    c._warmed = True
    return c


def posts(c):
    return [(url, kw) for m, url, kw in c.session.calls if m == "POST"]


# -- build_body ----------------------------------------------------------------------------------------------------------
def test_build_body_merges_filters_sets_the_page_and_does_not_touch_the_template():
    body = build_body({"moneda": "ARS", "city": "1003652"}, page=4)
    assert (body["moneda"], body["city"], body["pagina"]) == ("ARS", "1003652", 4)
    assert body["tipoDeOperacion"] == "" and body["sort"] == "relevance"
    assert build_body({})["pagina"] == 1
    body["sort"] = "x"
    body["pagina"] = 99
    assert BODY_TEMPLATE["sort"] == "relevance" and BODY_TEMPLATE["pagina"] == 1


def test_build_body_names_the_unknown_filters():
    with pytest.raises(ValueError, match="zzz") as e:
        build_body({"zzz": 1, "city": "1"})
    assert "city" not in str(e.value)


# -- __init__ ------------------------------------------------------------------------------------------------------------
def test_client_defaults():
    c = ZonapropClient()
    assert (c.min_delay, c.max_delay, c.max_retries, c.timeout, c._last_request, c._warmed) == (2.0, 4.0, 4, 30.0, 0.0, False)
    assert c.session.init_kw == {"impersonate": "chrome", "proxies": None}


@pytest.mark.parametrize("kw,env,expected", [
    ({"min_delay": 0.2, "max_delay": 0.3}, {}, (1.0, 1.0)),                      # piso duro de 1 s
    ({"min_delay": 5.0}, {}, (5.0, 5.0)),                                         # el máximo nunca baja del mínimo
    ({"min_delay": 1.5, "max_delay": 9.0}, {}, (1.5, 9.0)),
    ({}, {"ZP_MIN_DELAY": "0.1"}, (1.0, 4.0)),
    ({}, {"ZP_MIN_DELAY": "3", "ZP_MAX_DELAY": "7"}, (3.0, 7.0)),
    ({}, {"ZP_MIN_DELAY": "6"}, (6.0, 6.0)),
    ({"min_delay": 1.5}, {"ZP_MAX_DELAY": "2.5"}, (1.5, 2.5)),
])
def test_delays_respect_the_floor_and_the_environment(monkeypatch, kw, env, expected):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    c = ZonapropClient(**kw)
    assert (c.min_delay, c.max_delay) == expected


@pytest.mark.parametrize("var", ["ZP_MIN_DELAY", "ZP_MAX_DELAY"])
def test_a_non_numeric_delay_variable_names_itself_in_the_error(monkeypatch, var):
    monkeypatch.setenv(var, "rapido")
    with pytest.raises(ZonapropError, match=var):
        ZonapropClient()


def test_constructor_arguments_reach_the_session_and_the_instance(monkeypatch):
    monkeypatch.setenv("ZP_PROXY", "http://del-entorno:1")
    msgs = []
    c = ZonapropClient(max_retries=7, impersonate="safari", proxy="http://explicito:2", timeout=12.5, on_status=msgs.append)
    assert (c.max_retries, c.timeout, c.on_status) == (7, 12.5, msgs.append)
    assert c.session.init_kw == {"impersonate": "safari",
                                 "proxies": {"https": "http://explicito:2", "http": "http://explicito:2"}}


def test_cookies_are_set_for_the_zonaprop_domain(monkeypatch):
    monkeypatch.setenv("ZP_COOKIES", "a=1;  b = 2 ")
    assert ZonapropClient().session.cookies.items == [("a", "1", ".zonaprop.com.ar"), ("b ", " 2", ".zonaprop.com.ar")]


# -- _looks_blocked ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("resp,blocked", [
    (Resp(403, text="", ctype="text/html"), True),
    (Resp(429, ctype="application/json"), True),
    (Resp(503, ctype=None), True),
    (Resp(200, text="<title>Just a moment...</title>", ctype="text/html; charset=UTF-8"), True),
    (Resp(200, text="<script src='/cdn-cgi/cf-chl-bypass'>", ctype="text/html"), True),
    (Resp(200, text="<html>una página normal</html>", ctype="text/html"), False),
    (Resp(200, text="Just a moment", ctype="application/json"), False),       # sólo cuenta si la respuesta es HTML
    (Resp(200, text="cf-chl", ctype="application/json"), False),
    (Resp(200, text="Just a moment", ctype=None), False),
    (Resp(200, payload=OK), False),
    (Resp(404, ctype="text/html", text="no hay"), False),
    (Resp(500, ctype="text/html", text="error"), False),
    (Resp(502, ctype="text/html", text="error"), False),
    (Resp(402, ctype="application/json"), False),
    (Resp(404, ctype="application/json"), False),
])
def test_looks_blocked_table(resp, blocked):
    assert ZonapropClient._looks_blocked(resp) is blocked


# -- _throttle / _wait ---------------------------------------------------------------------------------------------------
def test_throttle_waits_only_the_missing_part_of_a_random_delay_between_min_and_max(monkeypatch):
    clock, log, asked = [1000.0], [], []
    monkeypatch.setattr(client_mod.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(client_mod.time, "sleep", lambda s: (log.append(s), clock.__setitem__(0, clock[0] + s)))
    monkeypatch.setattr(client_mod.random, "uniform", lambda a, b: (asked.append((a, b)), 3.0)[1])
    c = ZonapropClient(min_delay=2.0, max_delay=4.0)
    c._throttle()
    assert log == [] and c._last_request == 1000.0                             # primera vez: ya pasó de sobra
    c._throttle()
    assert log == [3.0] and c._last_request == 1003.0                          # el reloj avanzó mientras dormía
    clock[0] += 1.0
    c._throttle()
    assert log == [3.0, 2.0]
    clock[0] += 3.0                                                             # justo el tiempo del delay: no espera
    c._throttle()
    assert log == [3.0, 2.0]
    assert asked == [(2.0, 4.0)] * 4


def test_throttle_also_waits_a_fraction_of_a_second(monkeypatch):
    clock, log = [100.0], []
    monkeypatch.setattr(client_mod.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(client_mod.time, "sleep", log.append)
    monkeypatch.setattr(client_mod.random, "uniform", lambda a, b: 3.0)
    c = ZonapropClient()
    c._last_request = 97.5
    c._throttle()
    assert log == [0.5]


def test_wait_with_a_status_callback_ticks_every_quarter_second_with_the_remaining_time(slept):
    msgs = []
    ZonapropClient(on_status=msgs.append)._wait(1.0)
    assert slept == [0.25] * 4
    assert msgs == ["esperando ritmo (1.0 s)…", "esperando ritmo (0.8 s)…", "esperando ritmo (0.5 s)…",
                    "esperando ritmo (0.2 s)…"]
    msgs.clear()
    slept.clear()
    ZonapropClient(on_status=msgs.append)._wait(0.1, "otra cosa")
    assert slept == [0.1] and msgs == ["otra cosa (0.1 s)…"]
    msgs.clear()
    ZonapropClient(on_status=msgs.append)._wait(0)
    assert msgs == []


# -- warm_up -------------------------------------------------------------------------------------------------------------
def test_warm_up_gets_the_home_with_the_timeout_and_only_then_is_warm(slept):
    c = ZonapropClient(timeout=9.0)
    c.session.reply = lambda *a: Resp(200, text="<html>home</html>", ctype="text/html")
    c.warm_up()
    assert c._warmed is True
    assert c.session.calls == [("GET", BASE_URL + "/", {"timeout": 9.0})]


def test_blocked_home_reports_the_status_code_and_asks_for_nothing_else(slept):
    c = ZonapropClient()
    c.session.reply = lambda *a: Resp(429, text="", ctype="text/html")
    with pytest.raises(BlockedError, match="429"):
        c.warm_up()
    assert c._warmed is False


def test_warm_up_respects_the_pace_before_the_home_request(slept, monkeypatch):
    monkeypatch.setattr(client_mod.time, "monotonic", lambda: 0.5)             # recién se hizo "un request"
    c = ZonapropClient(min_delay=2.0, max_delay=2.0)
    c.session.reply = lambda *a: Resp(200, text="<html></html>", ctype="text/html")
    c.warm_up()
    assert slept == [1.5]


# -- fetch_page ----------------------------------------------------------------------------------------------------------
def test_fetch_page_opens_the_session_first_and_posts_the_body_with_browser_headers(slept):
    c = ZonapropClient(timeout=7.0)
    c.session.reply = lambda m, u, kw: Resp(200, text="<html></html>", ctype="text/html") if m == "GET" else Resp(payload=OK)
    assert c.fetch_page({"moneda": "ARS"}, page=3, referer_path="/alquiler.html") == OK
    assert [m for m, _, _ in c.session.calls] == ["GET", "POST"]
    (url, kw), = posts(c)
    assert url == BASE_URL + "/rplis-api/postings"
    assert kw["headers"] == {"content-type": "application/json", "accept": "application/json", "origin": BASE_URL,
                             "referer": BASE_URL + "/alquiler.html"}
    assert kw["timeout"] == 7.0
    sent = json.loads(kw["data"])
    assert (sent["moneda"], sent["pagina"]) == ("ARS", 3)


def test_fetch_page_default_referer_and_page(slept):
    c = make()
    c.fetch_page({})
    (_, kw), = posts(c)
    assert kw["headers"]["referer"] == BASE_URL + "/inmuebles.html" and json.loads(kw["data"])["pagina"] == 1


@pytest.mark.parametrize("status", [403, 429, 503])
def test_blocked_responses_back_off_3_times_two_to_the_attempt_capped_at_30_s(slept, status):
    c = make(lambda *a: Resp(status, text="", ctype="text/html"), max_retries=5)
    with pytest.raises(BlockedError, match=f"HTTP {status}.*página 2"):
        c.fetch_page({}, page=2)
    assert len(posts(c)) == 5
    assert slept == [6, 12, 24, 30, 30]


@pytest.mark.parametrize("status", [502, 504])
def test_transient_server_errors_retry_with_two_to_the_attempt_seconds(slept, status):
    c = make(lambda *a: Resp(status, text="", ctype="text/html"), max_retries=3)
    with pytest.raises(ZonapropError, match=f"HTTP {status} transitorio") as e:
        c.fetch_page({})
    assert not isinstance(e.value, BlockedError)
    assert len(posts(c)) == 3 and slept == [2, 4, 8]


def test_network_errors_retry_with_two_to_the_attempt_seconds_and_report_only_the_error_type(slept):
    def boom(*a):
        raise ConnectionError("el proxy con la clave-secreta-123 rechazó")

    c = make(boom, max_retries=3)
    with pytest.raises(ZonapropError) as e:
        c.fetch_page({})
    assert str(e.value) == "Error de red: ConnectionError"                       # el mensaje de curl puede traer credenciales
    assert "clave-secreta-123" not in str(e.value)
    assert slept == [2, 4, 8]


def test_retry_logs_the_error_and_the_attempt_and_announces_the_wait(slept, caplog):
    msgs = []
    seq = [Resp(403, text="", ctype="text/html"), Resp(502, text="", ctype="text/html"), Resp(payload=OK)]
    c = make(lambda *a: seq.pop(0), max_retries=3, on_status=msgs.append)
    with caplog.at_level("WARNING", logger="zonaprop.client"):
        assert c.fetch_page({}) == OK
    assert [r.getMessage() for r in caplog.records] == [
        "HTTP 403 en /rplis-api/postings (página 1); backoff (intento 1)",
        "HTTP 502 transitorio en /rplis-api/postings (intento 2)"]
    assert "reintento 1/3 (6.0 s)…" in msgs and "reintento 2/3 (4.0 s)…" in msgs
    assert sum(s for s in slept) == pytest.approx(10.0)


def test_success_after_retries_stops_asking(slept):
    seq = [Resp(503, text="", ctype="text/html"), Resp(payload=OK), Resp(payload={"listPostings": []})]
    c = make(lambda *a: seq.pop(0), max_retries=4)
    assert c.fetch_page({}) == OK
    assert len(posts(c)) == 2


def test_http_500_is_a_bad_filter_and_is_not_retried(slept):
    c = make(lambda *a: Resp(500, text="boom", ctype="text/html"))
    with pytest.raises(ZonapropError, match="500") as e:
        c.fetch_page({})
    assert not isinstance(e.value, BlockedError)
    assert len(posts(c)) == 1 and slept == []


def test_non_json_reply_shows_the_status_and_at_most_200_characters_of_the_body(slept):
    c = make(lambda *a: Resp(200, payload=None, text="x" * 500, ctype="text/html"))
    with pytest.raises(ZonapropError) as e:
        c.fetch_page({})
    assert str(e.value) == "Respuesta no JSON (HTTP 200): " + "x" * 200


def test_reply_without_listpostings_lists_at_most_15_keys(slept):
    payload = {f"k{i:02d}": i for i in range(20)}
    c = make(lambda *a: Resp(payload=payload))
    with pytest.raises(ZonapropError) as e:
        c.fetch_page({})
    assert "k00" in str(e.value) and "k14" in str(e.value) and "k15" not in str(e.value)


def test_without_retries_there_is_no_response_error(slept):
    c = make(max_retries=0)
    with pytest.raises(ZonapropError, match="Sin respuesta"):
        c.fetch_page({})
    assert posts(c) == []


def test_fetch_page_clears_the_status_line_before_each_retry_and_announces_the_page(slept):
    msgs = []
    c = make(lambda *a: Resp(502, text="", ctype="text/html"), max_retries=2, on_status=msgs.append)
    with pytest.raises(ZonapropError):
        c.fetch_page({}, page=5)
    assert msgs.count("consultando página 5…") == 2
    assert msgs.count("") == 2


# -- iter_pages ----------------------------------------------------------------------------------------------------------
def listing_reply(last=None):
    def reply(method, url, kw):
        n = json.loads(kw["data"])["pagina"]
        return Resp(payload={"listPostings": [{"postingId": str(n)}], "paging": {"lastPage": n == last}})
    return reply


def test_iter_pages_defaults_to_a_single_page_and_yields_page_and_data(slept):
    c = make(listing_reply())
    got = list(c.iter_pages({"city": "1"}))
    assert got == [(1, {"listPostings": [{"postingId": "1"}], "paging": {"lastPage": False}})]
    assert json.loads(posts(c)[0][1]["data"])["city"] == "1"


def test_iter_pages_uses_the_default_referer(slept):
    c = make(listing_reply())
    list(c.iter_pages({}))
    assert posts(c)[0][1]["headers"]["referer"] == BASE_URL + "/inmuebles.html"


def test_iter_pages_passes_the_referer_and_start_page(slept):
    c = make(listing_reply())
    assert [p for p, _ in c.iter_pages({}, max_pages=3, start_page=4, referer_path="/x.html")] == [4, 5, 6]
    assert {kw["headers"]["referer"] for _, kw in posts(c)} == {BASE_URL + "/x.html"}


def test_iter_pages_stops_after_the_last_page_even_if_it_still_has_listings(slept):
    c = make(listing_reply(last=2))
    assert [p for p, _ in c.iter_pages({}, max_pages=9)] == [1, 2]


def test_iter_pages_tolerates_a_missing_or_null_paging_block(slept):
    seq = [{"listPostings": [{"postingId": "1"}], "paging": None}, {"listPostings": [{"postingId": "2"}]},
           {"listPostings": []}, {"listPostings": [{"postingId": "4"}]}]
    c = make(lambda *a: Resp(payload=seq.pop(0)))
    assert [p for p, _ in c.iter_pages({}, max_pages=9)] == [1, 2, 3]


def test_iter_pages_stops_when_the_page_has_no_listings_even_if_not_marked_last(slept):
    c = make(lambda *a: Resp(payload={"listPostings": [], "paging": {"lastPage": False}}))
    assert [p for p, _ in c.iter_pages({}, max_pages=5)] == [1]
    assert len(posts(c)) == 1


# ======================================================================================================== outputs


@pytest.mark.parametrize("raw,expected", [
    ("ñandú", "nandu"), ("Belgrano 2 amb!", "belgrano-2-amb"), ("A   B", "a-b"), ("a.b", "a-b"), ("a_b-c", "a_b-c"),
    ("  --_x_--  ", "x"), ("_-a-_", "a"), ("---", "busqueda"), ("???", "busqueda"), ("", "busqueda"), (None, "busqueda"),
    ("a" * 61, "a" * 60), ("ab" * 40, "ab" * 30),
    ("CON", "con-"), ("nul", "nul-"), ("prn", "prn-"), ("aux", "aux-"), ("com0", "com0-"), ("com9", "com9-"),
    ("lpt0", "lpt0-"), ("lpt1", "lpt1-"), ("conx", "conx"), ("com10", "com10"), ("acon", "acon"),
])
def test_safe_name_table(raw, expected):
    assert outputs.safe_name(raw) == expected


def test_output_paths_creates_nested_folder_and_names_both_files(tmp_path, monkeypatch):
    monkeypatch.setattr(outputs, "OUTPUT_DIR", tmp_path / "a" / "b")
    xlsx, html = outputs.output_paths(None)
    assert (tmp_path / "a" / "b").is_dir()
    assert (xlsx, html) == (tmp_path / "a" / "b" / "busqueda.xlsx", tmp_path / "a" / "b" / "busqueda.html")


def test_output_paths_refuses_a_symlinked_output_dir(tmp_path, monkeypatch):
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    monkeypatch.setattr(outputs, "OUTPUT_DIR", tmp_path / "link")
    with pytest.raises(ValueError, match="symlink"):
        outputs.output_paths("x")
    assert list((tmp_path / "real").iterdir()) == []


BELGRANO = geo.area_from_spec("belgrano")
IN_BELGRANO = (-34.5627, -58.4563)
IN_PALERMO = (-34.5880, -58.4300)


def test_relocate_recomputes_geo_against_this_search_area_and_honours_visibility():
    lat, lon = IN_BELGRANO
    items = [
        {"id": "exacta", "geo": {"inside": False}, "location": {"latitude": lat, "longitude": lon}},
        {"id": "explicita", "location": {"latitude": lat, "longitude": lon, "addressVisibility": "EXACT"}},
        {"id": "aprox", "location": {"latitude": lat, "longitude": lon, "addressVisibility": "ZONE"}},
        {"id": "afuera", "location": {"latitude": IN_PALERMO[0], "longitude": IN_PALERMO[1]}},
        {"id": "sin-coords", "location": {"latitude": None, "longitude": None}},
        {"id": "sin-location"},
    ]
    out = outputs.relocate(items, BELGRANO)
    assert out is items
    by_id = {i["id"]: i["geo"] for i in items}
    assert by_id["exacta"] == {"inside": True, "distance_m": 0.0, "barrio": "Belgrano"}
    assert by_id["explicita"] == by_id["exacta"]
    assert by_id["aprox"] == {"inside": None, "distance_m": 0.0, "barrio": "Belgrano"}
    assert by_id["afuera"]["inside"] is False and by_id["afuera"]["barrio"] == "Palermo" and by_id["afuera"]["distance_m"] > 0
    assert by_id["sin-coords"] == by_id["sin-location"] == {"inside": None, "distance_m": None, "barrio": None}


@pytest.fixture
def opener(monkeypatch, tmp_path):
    """Linux con pantalla y `xdg-open`; registra cada Popen en vez de lanzar nada."""
    launched = []
    monkeypatch.setattr(outputs.sys, "platform", "linux")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(outputs.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(outputs.subprocess, "Popen", lambda *a, **k: launched.append((a, k)))
    f = tmp_path / "mapa.html"
    f.write_text("<html></html>")
    return f, launched


def test_open_file_launches_xdg_open_detached_on_the_resolved_path(opener):
    f, launched = opener
    assert outputs.open_file(f) is True
    (args, kw), = launched
    assert args == (["/usr/bin/xdg-open", str(f.resolve())],)
    assert kw == {"stdout": outputs.subprocess.DEVNULL, "stderr": outputs.subprocess.DEVNULL, "start_new_session": True}


def test_open_file_accepts_uppercase_suffix_and_str_paths(opener, tmp_path):
    f, launched = opener
    up = tmp_path / "SEG.XLSX"
    up.write_text("x")
    assert outputs.open_file(str(up)) is True and outputs.open_file(str(f)) is True
    assert len(launched) == 2


def test_open_file_refuses_symlinks_directories_missing_files_and_other_suffixes(opener, tmp_path):
    f, launched = opener
    (tmp_path / "link.html").symlink_to(f)
    (tmp_path / "carpeta.html").mkdir()
    (tmp_path / "script.sh").write_text("echo")
    (tmp_path / "sin_sufijo").write_text("x")
    for name in ("link.html", "carpeta.html", "script.sh", "sin_sufijo", "no-existe.html"):
        assert outputs.open_file(tmp_path / name) is False
    assert launched == []


@pytest.mark.parametrize("display,wayland,expected", [(None, None, False), (":0", None, True), (None, "wayland-1", True)])
def test_open_file_on_linux_needs_a_display(opener, monkeypatch, display, wayland, expected):
    f, launched = opener
    monkeypatch.delenv("DISPLAY")
    for var, val in (("DISPLAY", display), ("WAYLAND_DISPLAY", wayland)):
        if val:
            monkeypatch.setenv(var, val)
    assert outputs.open_file(f) is expected
    assert len(launched) == int(expected)


def test_open_file_on_macos_uses_open_without_needing_a_display(opener, monkeypatch):
    f, launched = opener
    monkeypatch.setattr(outputs.sys, "platform", "darwin")
    monkeypatch.delenv("DISPLAY")
    assert outputs.open_file(f) is True
    assert launched[0][0] == (["/usr/bin/open", str(f.resolve())],)


def test_open_file_on_windows_uses_startfile(opener, monkeypatch):
    f, launched = opener
    opened = []
    monkeypatch.setattr(outputs.sys, "platform", "win32")
    monkeypatch.setattr(outputs.os, "startfile", opened.append, raising=False)
    assert outputs.open_file(f) is True
    assert opened == [str(f)] and launched == []


def test_open_file_reports_false_when_the_launch_fails(opener, monkeypatch):
    f, _ = opener

    def boom(*a, **k):
        raise OSError("sin permisos")

    monkeypatch.setattr(outputs.subprocess, "Popen", boom)
    assert outputs.open_file(f) is False


@pytest.fixture
def writers(monkeypatch):
    """Reemplaza al Excel y al dashboard por registros: lo que importa acá es qué se les pasa."""
    calls = {}

    def export_tracker(items, path, previous=None, need=(), entry=None):
        calls["tracker"] = {"items": items, "path": path, "previous": previous, "need": need, "entry": entry}
        return {"rows": len(items)}

    def build_dashboard(items, path, title, area=None, near=None, entry=None):
        calls["dashboard"] = {"items": items, "path": path, "title": title, "area": area, "near": near, "entry": entry}
        return path + ".final"

    monkeypatch.setattr("zonaprop.tracker.export_tracker", export_tracker)
    monkeypatch.setattr("zonaprop.dashboard.build_dashboard", build_dashboard)
    return calls


def test_save_outputs_writes_nothing_unless_asked(writers):
    items = [{"id": "1", "location": {"latitude": -34.6, "longitude": -58.4}}]
    assert outputs.save_outputs(items, title="T", need=["balcon"]) == {}
    assert writers == {} and "nearM" not in items[0]


def test_save_outputs_tracker_merges_only_with_an_existing_file_and_forwards_need_and_entry(writers, tmp_path):
    path = tmp_path / "seg.xlsx"
    res = outputs.save_outputs([{"id": "1"}], title="T", tracker=path, need=("balcon",), entry=(2.0, 1.0))
    assert res == {"tracker": {"path": str(path), "rows": 1}}
    t = writers["tracker"]
    assert (t["path"], t["previous"], t["need"], t["entry"]) == (str(path), None, ("balcon",), (2.0, 1.0))
    path.write_text("ya existe")
    outputs.save_outputs([{"id": "1"}], title="T", tracker=str(path))
    assert writers["tracker"]["previous"] == str(path)
    assert writers["tracker"]["entry"] == (1.0, 0.0) and writers["tracker"]["need"] == ()
    assert "dashboard" not in writers


def test_save_outputs_dashboard_gets_title_near_entry_and_the_drawn_area(writers, tmp_path):
    html = tmp_path / "mapa.html"
    res = outputs.save_outputs([{"id": "1"}], title="Mi mapa", dashboard=html, area=BELGRANO, near=(-34.56, -58.45),
                               entry=(2.0, 0.5))
    assert res == {"dashboard": {"path": f"{html}.final"}}
    d = writers["dashboard"]
    assert (d["path"], d["title"], d["near"], d["entry"]) == (str(html), "Mi mapa", (-34.56, -58.45), (2.0, 0.5))
    assert d["area"]["label"] == "belgrano" and d["area"]["margin_m"] == 0.0
    outputs.save_outputs([{"id": "1"}], title="T", dashboard=html)
    assert writers["dashboard"]["area"] is None and writers["dashboard"]["near"] is None
    assert writers["dashboard"]["entry"] == (1.0, 0.0)
    assert "tracker" not in writers


def test_save_outputs_near_adds_the_distance_to_every_listing_with_coordinates(writers):
    items = [{"id": "1", "location": {"latitude": -34.6131, "longitude": -58.4300}}, {"id": "2", "location": {}}]
    outputs.save_outputs(items, title="T", near=(-34.6131, -58.4400))
    assert items[0]["nearM"] == pytest.approx(920, abs=10) and "nearM" not in items[1]


def test_save_outputs_opens_only_what_it_wrote_and_only_when_asked(writers, tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(outputs, "open_file", lambda p: opened.append(str(p)) or p.endswith(".xlsx"))
    kw = {"tracker": tmp_path / "a.xlsx", "dashboard": tmp_path / "b.html"}
    res = outputs.save_outputs([], title="T", **kw)
    assert opened == [] and "opened" not in res["tracker"] and "opened" not in res["dashboard"]
    res = outputs.save_outputs([], title="T", open_files=True, **kw)
    assert res["tracker"]["opened"] is True and res["dashboard"]["opened"] is False
    assert opened == [str(tmp_path / "a.xlsx"), f"{tmp_path / 'b.html'}.final"]
    res = outputs.save_outputs([], title="T", open_files=True, tracker=tmp_path / "a.xlsx")
    assert list(res) == ["tracker"]
