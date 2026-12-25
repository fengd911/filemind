from __future__ import annotations

import sqlite3
import time

from filemind.db import init_db
from filemind.indexer import backfill_v2_name_keys, search_files

V1_SCHEMA_SQL = """
CREATE TABLE roots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT UNIQUE NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('work', 'backup', 'source')),
    label TEXT NOT NULL,
    source_app TEXT NULL,
    online INTEGER NOT NULL DEFAULT 1,
    last_scan_at REAL NULL
);

CREATE TABLE files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    root_id INTEGER NOT NULL,
    path TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    ext TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    hash TEXT NULL,
    source_app TEXT NULL,
    where_from TEXT NULL,
    indexed_at REAL NOT NULL,
    parse_status TEXT NOT NULL DEFAULT 'skipped',
    FOREIGN KEY (root_id) REFERENCES roots(id) ON DELETE CASCADE
);

CREATE TABLE file_text (
    file_id INTEGER PRIMARY KEY,
    text TEXT NOT NULL,
    FOREIGN KEY (file_id) REFERENCES files(id) ON DELETE CASCADE
);

CREATE VIRTUAL TABLE files_fts USING fts5(
    name_tok,
    content_tok,
    tokenize='unicode61'
);

CREATE TABLE ops (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    action TEXT NOT NULL,
    src TEXT NOT NULL,
    dst TEXT NOT NULL DEFAULT '',
    hash TEXT NULL,
    status TEXT NOT NULL DEFAULT 'ok',
    note TEXT NOT NULL DEFAULT ''
);
"""


def test_v1_database_migration_and_backfill(tmp_path):
    db_file = tmp_path / "legacy_v1.db"
    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row
    conn.executescript(V1_SCHEMA_SQL)

    now = time.time()
    rid = conn.execute(
        "INSERT INTO roots (path, kind, label, online) VALUES (?, 'work', '工作盘', 1)",
        (str(tmp_path / "work"),),
    ).lastrowid
    conn.execute(
        """
        INSERT INTO files
            (root_id, path, name, ext, size, mtime, hash, source_app, where_from, indexed_at, parse_status)
        VALUES (?, ?, '2025客户报价条款.docx', '.docx', 1024, ?, NULL, NULL, NULL, ?, 'ok')
        """,
        (rid, str(tmp_path / "work" / "2025客户报价条款.docx"), now, now),
    )
    # Edge-case filename with no searchable characters must not loop forever
    conn.execute(
        """
        INSERT INTO files
            (root_id, path, name, ext, size, mtime, hash, source_app, where_from, indexed_at, parse_status)
        VALUES (?, ?, '---', '', 1, ?, NULL, NULL, NULL, ?, 'skipped')
        """,
        (rid, str(tmp_path / "work" / "---"), now, now),
    )
    conn.commit()

    # Must migrate cleanly without OperationalError: no such column: open_count
    init_db(conn)

    cols = {r["name"] for r in conn.execute("PRAGMA table_info(files)").fetchall()}
    assert "open_count" in cols
    assert "last_opened_at" in cols
    assert "name_pinyin_abbr" in cols

    indexes = {
        r["name"]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='files'"
        ).fetchall()
    }
    assert "idx_files_open_count" in indexes

    tables = {
        r["name"]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    assert "files_trigram" in tables

    updated = backfill_v2_name_keys(conn)
    assert updated >= 1
    row_docx = conn.execute(
        "SELECT name_pinyin_abbr FROM files WHERE name = '2025客户报价条款.docx'"
    ).fetchone()
    assert "bjtk" in row_docx["name_pinyin_abbr"]

    hits = search_files(conn, q="bjtk")
    assert len(hits) == 1
    assert hits[0]["name"] == "2025客户报价条款.docx"
    conn.close()
