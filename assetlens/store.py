"""Small SQLite store. Postgres with PostGIS is planned; SQLite keeps v0 zero setup."""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

from .schema import AssetRecord, DocumentSummary

DEFAULT_DB = Path(os.getenv("ASSETLENS_DB", "var/assetlens.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (doc_id TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS assets (asset_id TEXT PRIMARY KEY, doc_id TEXT NOT NULL, status TEXT NOT NULL, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS traces (doc_id TEXT PRIMARY KEY, body TEXT NOT NULL);
"""


def connect(path: Path | str = DEFAULT_DB) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    return con


def save(con, summary: DocumentSummary, records: list[AssetRecord], trace: list[dict]) -> None:
    con.execute("DELETE FROM assets WHERE doc_id = ?", (summary.doc_id,))
    con.execute("INSERT OR REPLACE INTO documents VALUES (?, ?)", (summary.doc_id, summary.model_dump_json()))
    for r in records:
        con.execute("INSERT OR REPLACE INTO assets VALUES (?, ?, ?, ?)",
                    (r.asset_id, r.doc_id, r.status, r.model_dump_json()))
    con.execute("INSERT OR REPLACE INTO traces VALUES (?, ?)", (summary.doc_id, json.dumps(trace)))
    con.commit()


def load_assets(con) -> list[AssetRecord]:
    return [AssetRecord.model_validate_json(b) for (b,) in con.execute("SELECT body FROM assets ORDER BY asset_id")]


def load_documents(con) -> list[DocumentSummary]:
    return [DocumentSummary.model_validate_json(b) for (b,) in con.execute("SELECT body FROM documents ORDER BY doc_id")]


def load_trace(con, doc_id: str) -> list[dict]:
    row = con.execute("SELECT body FROM traces WHERE doc_id = ?", (doc_id,)).fetchone()
    return json.loads(row[0]) if row else []


def approve(con, asset_id: str) -> AssetRecord | None:
    row = con.execute("SELECT body FROM assets WHERE asset_id = ?", (asset_id,)).fetchone()
    if not row:
        return None
    rec = AssetRecord.model_validate_json(row[0])
    rec.status = "accepted"
    if "approved_by_reviewer" not in rec.flags:
        rec.flags.append("approved_by_reviewer")
    con.execute("UPDATE assets SET status = ?, body = ? WHERE asset_id = ?", (rec.status, rec.model_dump_json(), asset_id))
    con.commit()
    return rec
