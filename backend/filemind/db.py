"""SQLite database initialization, tuning, and V1 -> V2 schema migration."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from .config import get_db_path

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS roots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT UNIQUE NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('work', 'backup', 'source')),
    label TEXT NOT NULL,
    source_app TEXT NULL,
    online INTEGER NOT NULL DEFAULT 1,
    last_scan_at REAL NULL
);

CREATE TABLE IF NOT EXISTS files (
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
    name_pinyin_full TEXT NOT NULL DEFAULT '',
    name_pinyin_abbr TEXT NOT NULL DEFAULT '',
    name_en_abbr TEXT NOT NULL DEFAULT '',
    open_count INTEGER NOT NULL DEFAULT 0,
    last_opened_at REAL NULL,
    FOREIGN KEY (root_id) REFERENCES roots(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_files_root_id ON files(root_id);
CREATE INDEX IF NOT EXISTS idx_files_hash ON files(hash);
CREATE INDEX IF NOT EXISTS idx_files_ext ON files(ext);
CREATE INDEX IF NOT EXISTS idx_files_mtime ON files(mtime);
CREATE INDEX IF NOT EXISTS idx_files_size ON files(size);
CREATE INDEX IF NOT EXISTS idx_files_source_app ON files(source_app);
CREATE INDEX IF NOT EXISTS idx_files_open_count ON files(open_count);

CREATE TABLE IF NOT EXISTS file_text (
    file_id INTEGER PRIMARY KEY,
    text TEXT NOT NULL,
    FOREIGN KEY (file_id) REFERENCES files(id) ON DELETE CASCADE
);

CREATE VIRTUAL TABLE IF NOT EXISTS files_fts USING fts5(
    name_tok,
    content_tok,
    tokenize='unicode61'
);

CREATE VIRTUAL TABLE IF NOT EXISTS files_trigram USING fts5(
    name,
    content,
    tokenize='trigram'
);

CREATE TABLE IF NOT EXISTS ops (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    action TEXT NOT NULL,
    src TEXT NOT NULL,
    dst TEXT NOT NULL DEFAULT '',
    hash TEXT NULL,
    status TEXT NOT NULL DEFAULT 'ok',
    note TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_ops_ts ON ops(ts);
"""

MIGRATION_COLUMNS = [
    ("name_pinyin_full", "TEXT NOT NULL DEFAULT ''"),
    ("name_pinyin_abbr", "TEXT NOT NULL DEFAULT ''"),
    ("name_en_abbr", "TEXT NOT NULL DEFAULT ''"),
    ("open_count", "INTEGER NOT NULL DEFAULT 0"),
    ("last_opened_at", "REAL NULL"),
]


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or get_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=10000;")
    conn.execute("PRAGMA cache_size=-16000;")
    conn.execute("PRAGMA temp_store=MEMORY;")
    conn.execute("PRAGMA mmap_size=67108864;")
    return conn


def _migrate_v2(conn: sqlite3.Connection) -> None:
    cols = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(files)").fetchall()
    }
    for col_name, col_def in MIGRATION_COLUMNS:
        if col_name not in cols:
            conn.execute(f"ALTER TABLE files ADD COLUMN {col_name} {col_def}")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_files_open_count ON files(open_count);")
    conn.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS files_trigram USING fts5(
            name,
            content,
            tokenize='trigram'
        );
        """
    )


def init_db(conn: sqlite3.Connection | None = None) -> sqlite3.Connection:
    if conn is None:
        conn = connect()
    conn.executescript(SCHEMA_SQL)
    _migrate_v2(conn)
    conn.commit()
    return conn
