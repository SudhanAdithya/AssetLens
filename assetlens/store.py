"""The asset register store.

Two backends behind one interface:

* SQLite (default): zero setup, a file at ASSETLENS_DB (var/assetlens.db)
* Postgres with PostGIS (ASSETLENS_DATABASE_URL=postgresql://...): assets carry
  a geography(Point) column with a GiST index, and event footprints are
  pre-filtered in the database with ST_DWithin before exact zoning

Records are stored as JSON documents plus the columns needed for querying.
Every reviewer action (approve, reject, edit) is written to an audit log with
the record before and after.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Optional

from .schema import AssetRecord, DocumentSummary

DEFAULT_DB = Path(os.getenv("ASSETLENS_DB", "var/assetlens.db"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store(ABC):
    spatial = False

    # -- documents
    @abstractmethod
    def save(self, summary: DocumentSummary, records: list[AssetRecord], trace: list[dict]) -> None: ...

    @abstractmethod
    def load_documents(self) -> list[DocumentSummary]: ...

    @abstractmethod
    def get_document(self, doc_id: str) -> Optional[DocumentSummary]: ...

    @abstractmethod
    def load_trace(self, doc_id: str) -> list[dict]: ...

    @abstractmethod
    def delete_document(self, doc_id: str) -> bool: ...

    # -- assets
    @abstractmethod
    def load_assets(self, status: Optional[str] = None, doc_id: Optional[str] = None) -> list[AssetRecord]: ...

    @abstractmethod
    def get_asset(self, asset_id: str) -> Optional[AssetRecord]: ...

    @abstractmethod
    def _write_asset(self, rec: AssetRecord) -> None: ...

    @abstractmethod
    def history_for(self, fund_name: Optional[str], before: Optional[str]) -> list[AssetRecord]: ...

    @abstractmethod
    def count_assets(self) -> int: ...

    # -- review log and alerts
    @abstractmethod
    def _log_review(self, asset_id: str, action: str, reviewer: str, note: str, before: dict, after: dict) -> None: ...

    @abstractmethod
    def review_log(self, asset_id: Optional[str] = None, limit: int = 200) -> list[dict]: ...

    @abstractmethod
    def save_alert(self, alert: dict) -> int: ...

    @abstractmethod
    def list_alerts(self, limit: int = 50) -> list[dict]: ...

    # -- spatial pre-filter (PostGIS only)
    def candidates_near(self, wkt: str, km: float) -> Optional[set[str]]:
        return None

    # -- reviewer actions, shared
    def review(self, asset_id: str, action: str, reviewer: str = "reviewer", note: str = "",
               changes: Optional[dict] = None) -> Optional[AssetRecord]:
        rec = self.get_asset(asset_id)
        if rec is None:
            return None
        before = rec.model_dump()
        if action == "approve":
            rec.status = "accepted"
            rec.add_flag("approved_by_reviewer")
        elif action == "reject":
            rec.status = "rejected"
            rec.add_flag("rejected_by_reviewer")
        elif action == "edit":
            allowed = {"asset_name", "asset_type", "address", "city", "state", "zip", "size_sqft", "value_usd",
                       "ownership_pct", "location_precision", "lat", "lon"}
            for k, v in (changes or {}).items():
                if k in allowed:
                    setattr(rec, k, v)
            rec.add_flag("edited_by_reviewer")
            if (changes or {}).keys() & {"address", "city", "state", "location_precision"} and \
                    not (changes or {}).keys() & {"lat", "lon"}:
                from .geo import geocode

                rec.lat = rec.lon = None
                rec.flags = [f for f in rec.flags if f not in {"geocode_failed", "vague_location"}]
                geocode(rec)
        else:
            raise ValueError(f"unknown review action {action!r}")
        self._write_asset(rec)
        self._log_review(asset_id, action, reviewer, note, before, rec.model_dump())
        return rec

    def approve(self, asset_id: str, reviewer: str = "reviewer", note: str = "") -> Optional[AssetRecord]:
        return self.review(asset_id, "approve", reviewer, note)


# ---------------------------------------------------------------------- SQLite

SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (doc_id TEXT PRIMARY KEY, fund_name TEXT, report_date TEXT, body TEXT NOT NULL,
                                      created_at TEXT);
CREATE TABLE IF NOT EXISTS assets (asset_id TEXT PRIMARY KEY, doc_id TEXT NOT NULL, fund_name TEXT, report_date TEXT,
                                   status TEXT NOT NULL, lat REAL, lon REAL, body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS assets_doc ON assets(doc_id);
CREATE INDEX IF NOT EXISTS assets_fund ON assets(fund_name, report_date);
CREATE TABLE IF NOT EXISTS traces (doc_id TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reviews (id INTEGER PRIMARY KEY AUTOINCREMENT, asset_id TEXT NOT NULL, action TEXT NOT NULL,
                                    reviewer TEXT, note TEXT, before TEXT, after TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS alerts (id INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT, event_name TEXT,
                                   created_at TEXT, body TEXT NOT NULL);
"""


class SQLiteStore(Store):
    def __init__(self, path: str | Path = DEFAULT_DB):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.con = sqlite3.connect(self.path, check_same_thread=False)
        self.con.executescript(SQLITE_SCHEMA)

    def execute(self, sql: str, args: tuple = ()):
        with self._lock:
            return self.con.execute(sql, args)

    def save(self, summary, records, trace):
        with self._lock:
            self.con.execute("DELETE FROM assets WHERE doc_id = ?", (summary.doc_id,))
            self.con.execute("INSERT OR REPLACE INTO documents VALUES (?, ?, ?, ?, ?)",
                             (summary.doc_id, summary.fund_name, summary.report_date, summary.model_dump_json(), _now()))
            for r in records:
                self.con.execute("INSERT OR REPLACE INTO assets VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                 (r.asset_id, r.doc_id, r.fund_name, r.report_date, r.status, r.lat, r.lon,
                                  r.model_dump_json()))
            self.con.execute("INSERT OR REPLACE INTO traces VALUES (?, ?)", (summary.doc_id, json.dumps(trace)))
            self.con.commit()

    def load_documents(self):
        return [DocumentSummary.model_validate_json(b) for (b,) in
                self.execute("SELECT body FROM documents ORDER BY doc_id")]

    def get_document(self, doc_id):
        row = self.execute("SELECT body FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
        return DocumentSummary.model_validate_json(row[0]) if row else None

    def load_trace(self, doc_id):
        row = self.execute("SELECT body FROM traces WHERE doc_id = ?", (doc_id,)).fetchone()
        return json.loads(row[0]) if row else []

    def delete_document(self, doc_id):
        with self._lock:
            n = self.con.execute("DELETE FROM documents WHERE doc_id = ?", (doc_id,)).rowcount
            self.con.execute("DELETE FROM assets WHERE doc_id = ?", (doc_id,))
            self.con.execute("DELETE FROM traces WHERE doc_id = ?", (doc_id,))
            self.con.commit()
        return n > 0

    def load_assets(self, status=None, doc_id=None):
        sql, args = "SELECT body FROM assets WHERE 1=1", []
        if status:
            sql += " AND status = ?"
            args.append(status)
        if doc_id:
            sql += " AND doc_id = ?"
            args.append(doc_id)
        return [AssetRecord.model_validate_json(b) for (b,) in self.execute(sql + " ORDER BY asset_id", tuple(args))]

    def get_asset(self, asset_id):
        row = self.execute("SELECT body FROM assets WHERE asset_id = ?", (asset_id,)).fetchone()
        return AssetRecord.model_validate_json(row[0]) if row else None

    def _write_asset(self, rec):
        with self._lock:
            self.con.execute("UPDATE assets SET status = ?, lat = ?, lon = ?, body = ? WHERE asset_id = ?",
                             (rec.status, rec.lat, rec.lon, rec.model_dump_json(), rec.asset_id))
            self.con.commit()

    def history_for(self, fund_name, before):
        if not fund_name or not before:
            return []
        return [AssetRecord.model_validate_json(b) for (b,) in self.execute(
            "SELECT body FROM assets WHERE fund_name = ? AND report_date < ? AND status != 'rejected'",
            (fund_name, before))]

    def count_assets(self):
        return self.execute("SELECT COUNT(*) FROM assets").fetchone()[0]

    def _log_review(self, asset_id, action, reviewer, note, before, after):
        with self._lock:
            self.con.execute("INSERT INTO reviews (asset_id, action, reviewer, note, before, after, at) "
                             "VALUES (?, ?, ?, ?, ?, ?, ?)",
                             (asset_id, action, reviewer, note, json.dumps(before), json.dumps(after), _now()))
            self.con.commit()

    def review_log(self, asset_id=None, limit=200):
        sql, args = "SELECT id, asset_id, action, reviewer, note, at FROM reviews", ()
        if asset_id:
            sql, args = sql + " WHERE asset_id = ?", (asset_id,)
        rows = self.execute(sql + " ORDER BY id DESC LIMIT ?", args + (limit,)).fetchall()
        return [dict(zip(("id", "asset_id", "action", "reviewer", "note", "at"), r)) for r in rows]

    def save_alert(self, alert):
        with self._lock:
            cur = self.con.execute("INSERT INTO alerts (event_id, event_name, created_at, body) VALUES (?, ?, ?, ?)",
                                   (alert.get("event_id"), alert.get("event_name"), alert.get("created_at") or _now(),
                                    json.dumps(alert)))
            self.con.commit()
            return int(cur.lastrowid)

    def list_alerts(self, limit=50):
        rows = self.execute("SELECT id, body FROM alerts ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(json.loads(b), id=i) for i, b in rows]


# ---------------------------------------------------------------------- Postgres + PostGIS

PG_SCHEMA = """
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE TABLE IF NOT EXISTS documents (doc_id TEXT PRIMARY KEY, fund_name TEXT, report_date TEXT, body JSONB NOT NULL,
                                      created_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS assets (asset_id TEXT PRIMARY KEY, doc_id TEXT NOT NULL, fund_name TEXT, report_date TEXT,
                                   status TEXT NOT NULL, lat DOUBLE PRECISION, lon DOUBLE PRECISION,
                                   geom geography(Point, 4326), body JSONB NOT NULL);
CREATE INDEX IF NOT EXISTS assets_doc ON assets(doc_id);
CREATE INDEX IF NOT EXISTS assets_fund ON assets(fund_name, report_date);
CREATE INDEX IF NOT EXISTS assets_geom ON assets USING GIST (geom);
CREATE TABLE IF NOT EXISTS traces (doc_id TEXT PRIMARY KEY, body JSONB NOT NULL);
CREATE TABLE IF NOT EXISTS reviews (id SERIAL PRIMARY KEY, asset_id TEXT NOT NULL, action TEXT NOT NULL,
                                    reviewer TEXT, note TEXT, before JSONB, after JSONB, at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS alerts (id SERIAL PRIMARY KEY, event_id TEXT, event_name TEXT,
                                   created_at TIMESTAMPTZ DEFAULT now(), body JSONB NOT NULL);
"""


class PostgresStore(Store):
    spatial = True

    def __init__(self, url: str):
        import psycopg

        self.url = url
        self.con = psycopg.connect(url, autocommit=True)
        self._lock = threading.RLock()
        with self._lock:
            self.con.execute(PG_SCHEMA)

    def _q(self, sql: str, args: tuple = ()):
        with self._lock:
            return self.con.execute(sql, args)

    @staticmethod
    def _geom(r: AssetRecord):
        return (r.lon, r.lat) if r.lat is not None and r.lon is not None else (None, None)

    def save(self, summary, records, trace):
        with self._lock, self.con.transaction():
            self.con.execute("DELETE FROM assets WHERE doc_id = %s", (summary.doc_id,))
            self.con.execute(
                "INSERT INTO documents (doc_id, fund_name, report_date, body) VALUES (%s, %s, %s, %s) "
                "ON CONFLICT (doc_id) DO UPDATE SET fund_name = EXCLUDED.fund_name, "
                "report_date = EXCLUDED.report_date, body = EXCLUDED.body, created_at = now()",
                (summary.doc_id, summary.fund_name, summary.report_date, summary.model_dump_json()))
            for r in records:
                lon, lat = self._geom(r)
                self.con.execute(
                    "INSERT INTO assets (asset_id, doc_id, fund_name, report_date, status, lat, lon, geom, body) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, CASE WHEN %s::float8 IS NULL THEN NULL ELSE "
                    "ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography END, %s) "
                    "ON CONFLICT (asset_id) DO UPDATE SET doc_id = EXCLUDED.doc_id, fund_name = EXCLUDED.fund_name, "
                    "report_date = EXCLUDED.report_date, status = EXCLUDED.status, lat = EXCLUDED.lat, "
                    "lon = EXCLUDED.lon, geom = EXCLUDED.geom, body = EXCLUDED.body",
                    (r.asset_id, r.doc_id, r.fund_name, r.report_date, r.status, r.lat, r.lon, lat, lon, lat,
                     r.model_dump_json()))
            self.con.execute("INSERT INTO traces VALUES (%s, %s) ON CONFLICT (doc_id) DO UPDATE SET body = "
                             "EXCLUDED.body", (summary.doc_id, json.dumps(trace)))

    @staticmethod
    def _body(v) -> str:
        return v if isinstance(v, str) else json.dumps(v)

    def load_documents(self):
        return [DocumentSummary.model_validate_json(self._body(b)) for (b,) in
                self._q("SELECT body FROM documents ORDER BY doc_id").fetchall()]

    def get_document(self, doc_id):
        row = self._q("SELECT body FROM documents WHERE doc_id = %s", (doc_id,)).fetchone()
        return DocumentSummary.model_validate_json(self._body(row[0])) if row else None

    def load_trace(self, doc_id):
        row = self._q("SELECT body FROM traces WHERE doc_id = %s", (doc_id,)).fetchone()
        return (row[0] if not isinstance(row[0], str) else json.loads(row[0])) if row else []

    def delete_document(self, doc_id):
        with self._lock, self.con.transaction():
            n = self.con.execute("DELETE FROM documents WHERE doc_id = %s", (doc_id,)).rowcount
            self.con.execute("DELETE FROM assets WHERE doc_id = %s", (doc_id,))
            self.con.execute("DELETE FROM traces WHERE doc_id = %s", (doc_id,))
        return n > 0

    def load_assets(self, status=None, doc_id=None):
        sql, args = "SELECT body FROM assets WHERE TRUE", []
        if status:
            sql += " AND status = %s"
            args.append(status)
        if doc_id:
            sql += " AND doc_id = %s"
            args.append(doc_id)
        return [AssetRecord.model_validate_json(self._body(b)) for (b,) in
                self._q(sql + " ORDER BY asset_id", tuple(args)).fetchall()]

    def get_asset(self, asset_id):
        row = self._q("SELECT body FROM assets WHERE asset_id = %s", (asset_id,)).fetchone()
        return AssetRecord.model_validate_json(self._body(row[0])) if row else None

    def _write_asset(self, rec):
        lon, lat = self._geom(rec)
        self._q("UPDATE assets SET status = %s, lat = %s, lon = %s, geom = CASE WHEN %s::float8 IS NULL THEN NULL "
                "ELSE ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography END, body = %s WHERE asset_id = %s",
                (rec.status, rec.lat, rec.lon, lat, lon, lat, rec.model_dump_json(), rec.asset_id))

    def history_for(self, fund_name, before):
        if not fund_name or not before:
            return []
        rows = self._q("SELECT body FROM assets WHERE fund_name = %s AND report_date < %s AND status != 'rejected'",
                       (fund_name, before)).fetchall()
        return [AssetRecord.model_validate_json(self._body(b)) for (b,) in rows]

    def count_assets(self):
        return self._q("SELECT COUNT(*) FROM assets").fetchone()[0]

    def _log_review(self, asset_id, action, reviewer, note, before, after):
        self._q("INSERT INTO reviews (asset_id, action, reviewer, note, before, after) VALUES (%s, %s, %s, %s, %s, %s)",
                (asset_id, action, reviewer, note, json.dumps(before), json.dumps(after)))

    def review_log(self, asset_id=None, limit=200):
        sql, args = "SELECT id, asset_id, action, reviewer, note, at FROM reviews", ()
        if asset_id:
            sql, args = sql + " WHERE asset_id = %s", (asset_id,)
        rows = self._q(sql + " ORDER BY id DESC LIMIT %s", args + (limit,)).fetchall()
        return [dict(zip(("id", "asset_id", "action", "reviewer", "note", "at"), (*r[:5], r[5].isoformat())))
                for r in rows]

    def save_alert(self, alert):
        row = self._q("INSERT INTO alerts (event_id, event_name, body) VALUES (%s, %s, %s) RETURNING id",
                      (alert.get("event_id"), alert.get("event_name"), json.dumps(alert))).fetchone()
        return int(row[0])

    def list_alerts(self, limit=50):
        rows = self._q("SELECT id, body FROM alerts ORDER BY id DESC LIMIT %s", (limit,)).fetchall()
        return [dict(b if not isinstance(b, str) else json.loads(b), id=i) for i, b in rows]

    def candidates_near(self, wkt: str, km: float) -> Optional[set[str]]:
        """Asset ids within `km` of a WKT geometry (lon lat order), using the GiST index."""
        rows = self._q("SELECT asset_id FROM assets WHERE geom IS NOT NULL AND "
                       "ST_DWithin(geom, ST_GeogFromText(%s), %s)", (f"SRID=4326;{wkt}", km * 1000.0)).fetchall()
        return {r[0] for r in rows}


# ---------------------------------------------------------------------- factory and v0 helpers

_STORES: dict[str, Store] = {}


def get_store(url: Optional[str] = None, path: Optional[str | Path] = None) -> Store:
    url = url if url is not None else os.getenv("ASSETLENS_DATABASE_URL", "")
    if url.startswith(("postgres://", "postgresql://")):
        key = url
        if key not in _STORES:
            _STORES[key] = PostgresStore(url)
        return _STORES[key]
    p = str(path or os.getenv("ASSETLENS_DB", "var/assetlens.db"))
    if p not in _STORES:
        _STORES[p] = SQLiteStore(p)
    return _STORES[p]


def reset_cache() -> None:
    _STORES.clear()


def connect(path: Path | str | None = None) -> Store:
    """v0 compatible: returns a store (SQLite unless ASSETLENS_DATABASE_URL is set)."""
    return get_store(path=path)


def save(store: Store, summary: DocumentSummary, records: list[AssetRecord], trace: list[dict]) -> None:
    store.save(summary, records, trace)


def load_assets(store: Store) -> list[AssetRecord]:
    return store.load_assets()


def load_documents(store: Store) -> list[DocumentSummary]:
    return store.load_documents()


def load_trace(store: Store, doc_id: str) -> list[dict]:
    return store.load_trace(doc_id)


def approve(store: Store, asset_id: str) -> Optional[AssetRecord]:
    return store.approve(asset_id)


def event_wkt(event: dict) -> str:
    """WKT (lon lat) of an event footprint for the PostGIS pre-filter."""
    if event.get("polygon"):
        from shapely.geometry import shape

        return shape(event["polygon"]).wkt
    lines = []
    for z in event.get("zones", []):
        for t in z.get("tracks") or []:
            if len(t) >= 2:
                lines.append(t)
    if not lines and event.get("track"):
        lines = [event["track"]] if len(event["track"]) >= 2 else []
    if not lines:
        lat, lon = event["track"][0]
        return f"POINT({lon} {lat})"
    parts = ", ".join("(" + ", ".join(f"{p[1]} {p[0]}" for p in line) + ")" for line in lines)
    return f"MULTILINESTRING({parts})"


def iter_records(stores: Iterable[Store]):
    for s in stores:
        yield from s.load_assets()
