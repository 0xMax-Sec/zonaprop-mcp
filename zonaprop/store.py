"""SQLite: avisos, snapshots de precio, búsquedas vistas e índice de ubicaciones."""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, UTC
from pathlib import Path
from collections.abc import Iterable
from typing import Any

from .urlparse import slugify

DEFAULT_DB = os.getenv("ZP_DB", str(Path.home() / ".zonaprop" / "zonaprop.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS listings (
    id TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    operation TEXT, property_type TEXT,
    price_amount REAL, price_currency TEXT,
    neighborhood TEXT, city TEXT,
    first_seen TEXT NOT NULL, last_seen TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_listings_first_seen ON listings(first_seen);
CREATE INDEX IF NOT EXISTS ix_listings_hood ON listings(neighborhood);

CREATE TABLE IF NOT EXISTS price_snapshots (
    snap_id INTEGER PRIMARY KEY AUTOINCREMENT,
    listing_id TEXT NOT NULL,
    seen_at TEXT NOT NULL,
    amount REAL, currency TEXT, expenses REAL
);
CREATE INDEX IF NOT EXISTS ix_snap_listing ON price_snapshots(listing_id, snap_id);

-- qué avisos vio cada búsqueda guardada (para new_since)
CREATE TABLE IF NOT EXISTS search_hits (
    search_key TEXT NOT NULL,
    listing_id TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    PRIMARY KEY (search_key, listing_id)
);
CREATE TABLE IF NOT EXISTS searches (
    search_key TEXT PRIMARY KEY,
    source TEXT, last_run TEXT
);

-- ubicaciones aprendidas de los propios avisos: slug -> locationId
CREATE TABLE IF NOT EXISTS locations (
    slug TEXT NOT NULL, name TEXT NOT NULL, level TEXT, location_id TEXT NOT NULL,
    parent_id TEXT,
    PRIMARY KEY (slug, location_id)
);
CREATE TABLE IF NOT EXISTS config (k TEXT PRIMARY KEY, v TEXT);
"""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str = DEFAULT_DB) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    # -- config ------------------------------------------------------------
    def get_config(self, k: str, default: str | None = None) -> str | None:
        r = self.db.execute("SELECT v FROM config WHERE k=?", (k,)).fetchone()
        return r["v"] if r else default

    def set_config(self, k: str, v: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO config(k,v) VALUES(?,?)", (k, v))
        self.db.commit()

    def config_prefix(self, prefix: str) -> dict[str, str]:
        """Claves que empiezan con `prefix` (sin el prefijo) -> valor, ordenadas."""
        rows = self.db.execute("SELECT k, v FROM config WHERE substr(k, 1, ?) = ? ORDER BY k", (len(prefix), prefix))
        return {r["k"][len(prefix):]: r["v"] for r in rows.fetchall()}

    def del_config(self, k: str) -> bool:
        cur = self.db.execute("DELETE FROM config WHERE k=?", (k,))
        self.db.commit()
        return cur.rowcount > 0

    # -- listings ----------------------------------------------------------
    def upsert(self, items: Iterable[dict[str, Any]], search_key: str | None = None) -> list[str]:
        """Guarda avisos. Devuelve los IDs nuevos para la búsqueda (o globales si no hay key)."""
        ts = now()
        new_ids: list[str] = []
        cur = self.db.cursor()
        for it in items:
            pr = it["price"]
            exp = (it.get("expenses") or {}).get("amount")
            row = cur.execute("SELECT price_amount, price_currency FROM listings WHERE id=?", (it["id"],)).fetchone()
            if row is None:
                cur.execute(
                    "INSERT INTO listings VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (it["id"], json.dumps(it, ensure_ascii=False), it["operation"], it["propertyType"],
                     pr["amount"], pr["currency"], it["location"]["neighborhood"], it["location"]["city"], ts, ts),
                )
                if not search_key:
                    new_ids.append(it["id"])
            else:
                cur.execute(
                    "UPDATE listings SET data=?, price_amount=?, price_currency=?, last_seen=? WHERE id=?",
                    (json.dumps(it, ensure_ascii=False), pr["amount"], pr["currency"], ts, it["id"]),
                )
            # snapshot sólo si cambió el precio (o es el primero)
            last = cur.execute(
                "SELECT amount, currency, expenses FROM price_snapshots WHERE listing_id=? ORDER BY snap_id DESC LIMIT 1",
                (it["id"],),
            ).fetchone()
            if last is None or (last["amount"], last["currency"], last["expenses"]) != (pr["amount"], pr["currency"], exp):
                cur.execute("INSERT INTO price_snapshots(listing_id, seen_at, amount, currency, expenses) VALUES (?,?,?,?,?)",
                            (it["id"], ts, pr["amount"], pr["currency"], exp))
            if search_key:
                c = cur.execute("INSERT OR IGNORE INTO search_hits VALUES (?,?,?)", (search_key, it["id"], ts))
                if c.rowcount:
                    new_ids.append(it["id"])
            self._learn_locations(cur, it["location"]["hierarchy"])
        if search_key:
            cur.execute("INSERT OR REPLACE INTO searches VALUES (?,?,?)", (search_key, search_key, ts))
        self.db.commit()
        return new_ids

    def search_has_history(self, search_key: str) -> bool:
        return self.db.execute("SELECT 1 FROM searches WHERE search_key=?", (search_key,)).fetchone() is not None

    def get(self, listing_id: str) -> dict[str, Any] | None:
        r = self.db.execute("SELECT data, first_seen, last_seen FROM listings WHERE id=?", (listing_id,)).fetchone()
        if not r:
            return None
        d = json.loads(r["data"])
        d["firstSeen"], d["lastSeen"] = r["first_seen"], r["last_seen"]
        return d

    def price_history(self, listing_id: str) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT seen_at, amount, currency, expenses FROM price_snapshots WHERE listing_id=? ORDER BY snap_id",
            (listing_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def price_changes(self, since: str | None = None, only_drops: bool = True, limit: int = 50) -> list[dict[str, Any]]:
        q = """
        WITH s AS (
          SELECT listing_id, seen_at, amount, currency,
                 LAG(amount) OVER (PARTITION BY listing_id ORDER BY snap_id) AS prev_amount,
                 LAG(currency) OVER (PARTITION BY listing_id ORDER BY snap_id) AS prev_currency
          FROM price_snapshots)
        SELECT s.*, l.data FROM s JOIN listings l ON l.id = s.listing_id
        WHERE prev_amount IS NOT NULL AND amount IS NOT NULL AND currency = prev_currency
          AND amount != prev_amount
        """
        args: list[Any] = []
        if only_drops:
            q += " AND amount < prev_amount"
        if since:
            q += " AND seen_at >= ?"
            args.append(since)
        q += " ORDER BY (prev_amount - amount) * 1.0 / prev_amount DESC LIMIT ?"
        args.append(limit)
        out = []
        for r in self.db.execute(q, args).fetchall():
            d = json.loads(r["data"])
            out.append({"id": r["listing_id"], "title": d["title"], "url": d["url"],
                        "barrio": d["location"]["neighborhood"], "currency": r["currency"],
                        "before": r["prev_amount"], "after": r["amount"],
                        "pct": round(100 * (r["amount"] - r["prev_amount"]) / r["prev_amount"], 1),
                        "seenAt": r["seen_at"]})
        return out

    # -- ubicaciones -------------------------------------------------------
    def _learn_locations(self, cur, hierarchy: list[dict[str, Any]]) -> None:
        for i, node in enumerate(hierarchy):
            if not node.get("id") or not node.get("name"):
                continue
            parent = hierarchy[i + 1]["id"] if i + 1 < len(hierarchy) else None
            cur.execute("INSERT OR IGNORE INTO locations VALUES (?,?,?,?,?)",
                        (slugify(node["name"]), node["name"], node.get("level"), node["id"], parent))

    def find_location(self, slug: str) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT * FROM locations WHERE slug=?", (slug,)).fetchall()
        return [dict(r) for r in rows]

    def search_items(self, search_key: str) -> list[dict[str, Any]]:
        """Todos los avisos que vio alguna vez esta búsqueda (último estado guardado de cada uno)."""
        rows = self.db.execute(
            "SELECT l.data FROM search_hits h JOIN listings l ON l.id = h.listing_id WHERE h.search_key=? "
            "ORDER BY h.first_seen", (search_key,)).fetchall()
        return [json.loads(r["data"]) for r in rows]

    def all_listings(self) -> list[dict[str, Any]]:
        return [json.loads(r["data"]) for r in self.db.execute("SELECT data FROM listings ORDER BY id")]

    def stats(self) -> dict[str, Any]:
        tables = {"listings": "listings", "snapshots": "price_snapshots",
                  "searches": "searches", "locationsLearned": "locations"}
        # nombres de tabla fijos de este diccionario, nunca entrada externa
        return {k: self.db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for k, t in tables.items()}  # noqa: S608  # nosec B608
