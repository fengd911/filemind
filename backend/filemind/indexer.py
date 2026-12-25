"""Two-phase file scanning, battery-aware throttling, BLAKE3 hashing, FTS5/trigram indexing, and fuzzy/abbreviation search."""

from __future__ import annotations

import concurrent.futures
import logging
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import blake3

from .config import DEFAULT_IGNORE_PATTERNS
from .fuzzy import (
    build_name_keys,
    compute_name_match_indices,
    fuzzy_score_filename,
    parse_query_syntax,
)
from .parser import (
    MAX_PREVIEW_CHARS_OFFLINE,
    MAX_PREVIEW_CHARS_ONLINE,
    compact_snippet,
    extract_text,
    tokenize,
    tokenize_query,
)
from .sources import get_where_from

logger = logging.getLogger(__name__)

MAX_HASH_BYTES = 200 * 1024 * 1024  # 200 MB
HASH_CHUNK_BYTES = 1024 * 1024  # 1 MB
SINGLE_FILE_PARSE_TIMEOUT = 15.0  # seconds
THROTTLE_BATCH_SIZE = 20
THROTTLE_SLEEP_SECONDS = 0.01

_MARK_SPACE_RE = re.compile(
    r"(?<=[\u4e00-\u9fff])\s+(?=<mark>)|(?<=</mark>)\s+(?=[\u4e00-\u9fff])"
)
_BATT_PERCENT_RE = re.compile(r"(\d+)%")

_battery_cache: tuple[float, bool] = (0.0, False)


def _windows_battery_throttled() -> bool:
    """Use Win32 GetSystemPowerStatus via ctypes (no console popup)."""
    try:
        import ctypes

        class _SystemPowerStatus(ctypes.Structure):
            _fields_ = [
                ("ACLineStatus", ctypes.c_byte),
                ("BatteryFlag", ctypes.c_byte),
                ("BatteryLifePercent", ctypes.c_byte),
                ("SystemStatusFlag", ctypes.c_byte),
                ("BatteryLifeTime", ctypes.c_ulong),
                ("BatteryFullLifeTime", ctypes.c_ulong),
            ]

        status = _SystemPowerStatus()
        if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):  # type: ignore[attr-defined]
            # ACLineStatus == 0 means offline (on battery); 255 means unknown
            if status.ACLineStatus == 0 and 0 <= status.BatteryLifePercent < 30:
                return True
    except Exception:
        return False
    return False


def should_throttle_for_battery(enabled: bool = True) -> bool:
    """Return True if running on battery power with < 30% charge (cached 60s)."""
    global _battery_cache
    if not enabled:
        return False
    now = time.monotonic()
    cached_ts, cached_val = _battery_cache
    if now - cached_ts < 60.0:
        return cached_val
    throttled = False
    if sys.platform == "win32":
        throttled = _windows_battery_throttled()
    elif sys.platform == "darwin":
        try:
            proc = subprocess.run(
                ["pmset", "-g", "batt"],
                capture_output=True,
                text=True,
                timeout=1.5,
                check=False,
            )
            out = proc.stdout or ""
            if "Battery Power" in out:
                m = _BATT_PERCENT_RE.search(out)
                if m and int(m.group(1)) < 30:
                    throttled = True
        except Exception:
            throttled = False
    _battery_cache = (now, throttled)
    return throttled


def compute_blake3(path: Path, size: int | None = None) -> str | None:
    try:
        file_size = size if size is not None else path.stat().st_size
        if file_size > MAX_HASH_BYTES:
            return None
        hasher = blake3.blake3()
        with path.open("rb") as fh:
            while True:
                chunk = fh.read(HASH_CHUNK_BYTES)
                if not chunk:
                    break
                hasher.update(chunk)
        return hasher.hexdigest()
    except OSError:
        return None


def should_ignore(name: str, patterns: list[str] | None = None) -> bool:
    import fnmatch

    pats = patterns if patterns is not None else DEFAULT_IGNORE_PATTERNS
    for pat in pats:
        if fnmatch.fnmatch(name, pat):
            return True
    return False


def _clean_snippet(raw: str) -> str:
    s = compact_snippet(raw)
    s = _MARK_SPACE_RE.sub("", s)
    return s


def _upsert_metadata_only(
    conn: sqlite3.Connection,
    *,
    root_id: int,
    path: Path,
    st: os.stat_result,
    source_app: str | None,
) -> tuple[int, bool]:
    """Phase 1: fast metadata + pinyin/en abbreviation upsert. Returns (file_id, needs_parse)."""
    path_str = str(path)
    existing = conn.execute(
        "SELECT id, size, mtime, parse_status, name_pinyin_abbr, source_app FROM files WHERE path = ?",
        (path_str,),
    ).fetchone()

    name = path.name
    ext = path.suffix.lower()
    effective_source = source_app or (existing["source_app"] if existing else None)

    if (
        existing is not None
        and existing["size"] == st.st_size
        and abs(existing["mtime"] - st.st_mtime) < 1e-6
        and existing["parse_status"] != "pending"
    ):
        # Backfill pinyin keys for migrated V1 records without re-parsing body
        if not existing["name_pinyin_abbr"]:
            py_full, py_abbr, en_abbr = build_name_keys(name)
            conn.execute(
                "UPDATE files SET name_pinyin_full = ?, name_pinyin_abbr = ?, name_en_abbr = ? WHERE id = ?",
                (py_full, py_abbr, en_abbr, existing["id"]),
            )
        return existing["id"], False

    py_full, py_abbr, en_abbr = build_name_keys(name)
    now = time.time()

    if existing is not None:
        file_id = existing["id"]
        conn.execute(
            """
            UPDATE files
               SET root_id = ?, name = ?, ext = ?, size = ?, mtime = ?,
                   source_app = ?, indexed_at = ?, parse_status = 'pending',
                   name_pinyin_full = ?, name_pinyin_abbr = ?, name_en_abbr = ?
             WHERE id = ?
            """,
            (
                root_id,
                name,
                ext,
                st.st_size,
                st.st_mtime,
                effective_source,
                now,
                py_full,
                py_abbr,
                en_abbr,
                file_id,
            ),
        )
        conn.execute("DELETE FROM files_fts WHERE rowid = ?", (file_id,))
        conn.execute("DELETE FROM files_trigram WHERE rowid = ?", (file_id,))
    else:
        cur = conn.execute(
            """
            INSERT INTO files
                (root_id, path, name, ext, size, mtime, hash, source_app, where_from,
                 indexed_at, parse_status, name_pinyin_full, name_pinyin_abbr, name_en_abbr)
            VALUES (?, ?, ?, ?, ?, ?, NULL, ?, NULL, ?, 'pending', ?, ?, ?)
            """,
            (
                root_id,
                path_str,
                name,
                ext,
                st.st_size,
                st.st_mtime,
                effective_source,
                now,
                py_full,
                py_abbr,
                en_abbr,
            ),
        )
        file_id = cur.lastrowid

    name_tok = tokenize(name)
    conn.execute(
        "INSERT INTO files_fts (rowid, name_tok, content_tok) VALUES (?, ?, '')",
        (file_id, name_tok),
    )
    conn.execute(
        "INSERT INTO files_trigram (rowid, name, content) VALUES (?, ?, '')",
        (file_id, name),
    )
    return file_id, True


def _extract_with_timeout(
    executor_box: list[concurrent.futures.ThreadPoolExecutor],
    path: Path,
    size: int,
    timeout: float = SINGLE_FILE_PARSE_TIMEOUT,
) -> tuple[str, str]:
    ex = executor_box[0]
    future = ex.submit(extract_text, path, size)
    try:
        return future.result(timeout=timeout)
    except concurrent.futures.TimeoutError:
        logger.warning("Parsing timed out (>%.0fs) for %s", timeout, path)
        try:
            ex.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
        executor_box[0] = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        return "", "timeout"
    except Exception as exc:
        logger.debug("Parsing failed for %s: %s", path, exc)
        return "", "error"


def _upsert_file_record(
    conn: sqlite3.Connection,
    *,
    root_id: int,
    path: Path,
    st: os.stat_result,
    source_app: str | None,
    root_kind: str = "work",
    compute_hash: bool = True,
    force: bool = False,
    executor_box: list[concurrent.futures.ThreadPoolExecutor] | None = None,
) -> bool:
    """Full single-file upsert (metadata + pinyin keys + body + hash)."""
    path_str = str(path)
    existing = conn.execute(
        "SELECT id, size, mtime, hash, source_app, parse_status FROM files WHERE path = ?",
        (path_str,),
    ).fetchone()

    if (
        existing is not None
        and not force
        and existing["size"] == st.st_size
        and abs(existing["mtime"] - st.st_mtime) < 1e-6
        and existing["parse_status"] != "pending"
    ):
        return False

    name = path.name
    ext = path.suffix.lower()
    if executor_box is not None:
        text, parse_status = _extract_with_timeout(executor_box, path, st.st_size)
    else:
        text, parse_status = extract_text(path, size=st.st_size)

    file_hash = compute_blake3(path, size=st.st_size) if compute_hash else None
    py_full, py_abbr, en_abbr = build_name_keys(name)

    effective_source = source_app or (existing["source_app"] if existing else None)
    where_from = None
    if effective_source == "browser" or path_str.startswith(
        str(Path.home() / "Downloads")
    ):
        where_from = get_where_from(path)

    now = time.time()
    if existing is not None:
        file_id = existing["id"]
        conn.execute(
            """
            UPDATE files
               SET root_id = ?, name = ?, ext = ?, size = ?, mtime = ?,
                   hash = ?, source_app = ?, where_from = COALESCE(?, where_from),
                   indexed_at = ?, parse_status = ?,
                   name_pinyin_full = ?, name_pinyin_abbr = ?, name_en_abbr = ?
             WHERE id = ?
            """,
            (
                root_id,
                name,
                ext,
                st.st_size,
                st.st_mtime,
                file_hash if file_hash is not None else existing["hash"],
                effective_source,
                where_from,
                now,
                parse_status,
                py_full,
                py_abbr,
                en_abbr,
                file_id,
            ),
        )
        conn.execute("DELETE FROM files_fts WHERE rowid = ?", (file_id,))
        conn.execute("DELETE FROM files_trigram WHERE rowid = ?", (file_id,))
        conn.execute("DELETE FROM file_text WHERE file_id = ?", (file_id,))
    else:
        cur = conn.execute(
            """
            INSERT INTO files
                (root_id, path, name, ext, size, mtime, hash, source_app, where_from,
                 indexed_at, parse_status, name_pinyin_full, name_pinyin_abbr, name_en_abbr)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                root_id,
                path_str,
                name,
                ext,
                st.st_size,
                st.st_mtime,
                file_hash,
                effective_source,
                where_from,
                now,
                parse_status,
                py_full,
                py_abbr,
                en_abbr,
            ),
        )
        file_id = cur.lastrowid

    preview_limit = (
        MAX_PREVIEW_CHARS_OFFLINE if root_kind == "backup" else MAX_PREVIEW_CHARS_ONLINE
    )
    preview = text[:preview_limit] if text else ""
    if preview:
        conn.execute(
            "INSERT INTO file_text (file_id, text) VALUES (?, ?)",
            (file_id, preview),
        )

    name_tok = tokenize(name)
    content_tok = tokenize(text) if text else ""
    conn.execute(
        "INSERT INTO files_fts (rowid, name_tok, content_tok) VALUES (?, ?, ?)",
        (file_id, name_tok, content_tok),
    )
    conn.execute(
        "INSERT INTO files_trigram (rowid, name, content) VALUES (?, ?, ?)",
        (file_id, name, text[:preview_limit] if text else ""),
    )
    return True


def index_single_file(
    conn: sqlite3.Connection,
    root_id: int,
    file_path: Path,
    source_app: str | None = None,
    ignore_patterns: list[str] | None = None,
    force: bool = False,
    lock: threading.Lock | None = None,
) -> bool:
    if not file_path.exists() or not file_path.is_file():
        return False
    if should_ignore(file_path.name, ignore_patterns):
        return False
    try:
        st = file_path.stat()
    except OSError:
        return False

    def _run() -> bool:
        row = conn.execute("SELECT kind FROM roots WHERE id = ?", (root_id,)).fetchone()
        root_kind = row["kind"] if row else "work"
        updated = _upsert_file_record(
            conn,
            root_id=root_id,
            path=file_path,
            st=st,
            source_app=source_app,
            root_kind=root_kind,
            force=force,
        )
        conn.commit()
        return updated

    if lock:
        with lock:
            return _run()
    return _run()


def remove_single_file(
    conn: sqlite3.Connection,
    file_path: str | Path,
    lock: threading.Lock | None = None,
) -> bool:
    path_str = str(file_path)

    def _do() -> bool:
        row = conn.execute("SELECT id FROM files WHERE path = ?", (path_str,)).fetchone()
        if row is None:
            return False
        file_id = row["id"]
        conn.execute("DELETE FROM files_fts WHERE rowid = ?", (file_id,))
        conn.execute("DELETE FROM files_trigram WHERE rowid = ?", (file_id,))
        conn.execute("DELETE FROM file_text WHERE file_id = ?", (file_id,))
        conn.execute("DELETE FROM files WHERE id = ?", (file_id,))
        conn.commit()
        return True

    if lock:
        with lock:
            return _do()
    return _do()


def record_file_open(
    conn: sqlite3.Connection, path: str | Path, lock: threading.Lock | None = None
) -> None:
    def _do() -> None:
        conn.execute(
            "UPDATE files SET open_count = open_count + 1, last_opened_at = ? WHERE path = ?",
            (time.time(), str(path)),
        )
        conn.commit()

    if lock:
        with lock:
            _do()
    else:
        _do()


def backfill_v2_name_keys(
    conn: sqlite3.Connection,
    lock: threading.Lock | None = None,
    batch_size: int = 300,
) -> int:
    """Populate pinyin/English abbreviation keys for migrated V1 rows in low-impact batches."""
    updated_total = 0
    last_id = 0
    while True:
        def _fetch() -> list[sqlite3.Row]:
            return conn.execute(
                """
                SELECT id, name
                  FROM files
                 WHERE id > ? AND name_pinyin_abbr = ''
                 ORDER BY id ASC
                 LIMIT ?
                """,
                (last_id, batch_size),
            ).fetchall()

        if lock:
            with lock:
                rows = _fetch()
        else:
            rows = _fetch()
        if not rows:
            break

        updates: list[tuple[str, str, str, int]] = []
        for r in rows:
            last_id = int(r["id"])
            py_full, py_abbr, en_abbr = build_name_keys(r["name"] or "")
            if py_full or py_abbr or en_abbr:
                updates.append((py_full, py_abbr, en_abbr, last_id))

        if updates:
            def _apply() -> None:
                conn.executemany(
                    "UPDATE files SET name_pinyin_full = ?, name_pinyin_abbr = ?, name_en_abbr = ? WHERE id = ?",
                    updates,
                )
                conn.commit()

            if lock:
                with lock:
                    _apply()
            else:
                _apply()
            updated_total += len(updates)

        time.sleep(0.01)

    return updated_total


def index_root(
    conn: sqlite3.Connection,
    root_id: int,
    ignore_patterns: list[str] | None = None,
    lock: threading.Lock | None = None,
    progress_cb=None,
    battery_saver: bool = False,
) -> dict[str, Any]:
    """Two-phase scan: fast metadata+pinyin first, then throttled body parse & hash."""
    row = conn.execute("SELECT * FROM roots WHERE id = ?", (root_id,)).fetchone()
    if row is None:
        return {"root_id": root_id, "online": False, "indexed": 0, "removed": 0}

    root_path = Path(row["path"]).expanduser()
    source_app = row["source_app"]
    root_kind = row["kind"]

    if not root_path.exists() or not root_path.is_dir():
        def _mark_offline():
            conn.execute("UPDATE roots SET online = 0 WHERE id = ?", (root_id,))
            conn.commit()

        if lock:
            with lock:
                _mark_offline()
        else:
            _mark_offline()
        return {"root_id": root_id, "online": False, "indexed": 0, "removed": 0}

    def _mark_online():
        conn.execute("UPDATE roots SET online = 1 WHERE id = ?", (root_id,))
        conn.commit()

    if lock:
        with lock:
            _mark_online()
    else:
        _mark_online()

    # Phase 1: fast metadata + pinyin/en abbreviation scan (immediately searchable by filename)
    seen: set[str] = set()
    to_parse: list[tuple[Path, os.stat_result]] = []
    scanned = 0

    for dirpath, dirnames, filenames in os.walk(root_path):
        dirnames[:] = [d for d in dirnames if not should_ignore(d, ignore_patterns)]
        for fname in filenames:
            if should_ignore(fname, ignore_patterns):
                continue
            fpath = Path(dirpath) / fname
            seen.add(str(fpath))
            scanned += 1
            try:
                st = fpath.stat()
            except OSError:
                continue

            if lock:
                with lock:
                    _fid, needs_parse = _upsert_metadata_only(
                        conn,
                        root_id=root_id,
                        path=fpath,
                        st=st,
                        source_app=source_app,
                    )
                    if scanned % 100 == 0:
                        conn.commit()
            else:
                _fid, needs_parse = _upsert_metadata_only(
                    conn,
                    root_id=root_id,
                    path=fpath,
                    st=st,
                    source_app=source_app,
                )
                if scanned % 100 == 0:
                    conn.commit()

            if needs_parse:
                to_parse.append((fpath, st))

    if lock:
        with lock:
            conn.commit()
    else:
        conn.commit()

    # Remove stale entries under this online root right away
    def _cleanup() -> int:
        existing_rows = conn.execute(
            "SELECT id, path FROM files WHERE root_id = ?", (root_id,)
        ).fetchall()
        removed_count = 0
        for er in existing_rows:
            if er["path"] not in seen:
                fid = er["id"]
                conn.execute("DELETE FROM files_fts WHERE rowid = ?", (fid,))
                conn.execute("DELETE FROM files_trigram WHERE rowid = ?", (fid,))
                conn.execute("DELETE FROM file_text WHERE file_id = ?", (fid,))
                conn.execute("DELETE FROM files WHERE id = ?", (fid,))
                removed_count += 1
        conn.commit()
        return removed_count

    if lock:
        with lock:
            removed = _cleanup()
    else:
        removed = _cleanup()

    # Phase 2: throttled content extraction & BLAKE3 hashing
    throttled = should_throttle_for_battery(battery_saver)
    indexed = 0
    if not throttled and to_parse:
        executor_box = [concurrent.futures.ThreadPoolExecutor(max_workers=1)]
        try:
            for idx, (fpath, st) in enumerate(to_parse, start=1):
                if lock:
                    with lock:
                        changed = _upsert_file_record(
                            conn,
                            root_id=root_id,
                            path=fpath,
                            st=st,
                            source_app=source_app,
                            root_kind=root_kind,
                            force=True,
                            executor_box=executor_box,
                        )
                        if changed:
                            indexed += 1
                        if idx % THROTTLE_BATCH_SIZE == 0:
                            conn.commit()
                else:
                    changed = _upsert_file_record(
                        conn,
                        root_id=root_id,
                        path=fpath,
                        st=st,
                        source_app=source_app,
                        root_kind=root_kind,
                        force=True,
                        executor_box=executor_box,
                    )
                    if changed:
                        indexed += 1
                    if idx % THROTTLE_BATCH_SIZE == 0:
                        conn.commit()

                if idx % THROTTLE_BATCH_SIZE == 0:
                    time.sleep(THROTTLE_SLEEP_SECONDS)
                if progress_cb and idx % 10 == 0:
                    progress_cb(scanned, indexed, str(fpath))
        finally:
            try:
                executor_box[0].shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass

    def _finalize() -> None:
        conn.execute(
            "UPDATE roots SET last_scan_at = ?, online = 1 WHERE id = ?",
            (time.time(), root_id),
        )
        conn.commit()
        try:
            conn.execute("PRAGMA optimize;")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        except sqlite3.Error:
            pass

    if lock:
        with lock:
            _finalize()
    else:
        _finalize()

    return {
        "root_id": root_id,
        "online": True,
        "scanned": scanned,
        "indexed": indexed,
        "removed": removed,
        "battery_throttled": throttled,
    }


def _build_fts_query(q: str) -> str:
    tokens = tokenize_query(q).split()
    cleaned = [t.replace('"', '""') for t in tokens if t.strip()]
    if not cleaned:
        return ""
    return " AND ".join(f'"{t}"' for t in cleaned)


def _source_weight(root_kind: str, online: int) -> float:
    if not online:
        return -5.0
    if root_kind == "work":
        return 15.0
    if root_kind == "source":
        return 10.0
    return 5.0


def _recency_bonus(mtime: float, now: float) -> float:
    age_days = max(0.0, (now - mtime) / 86400.0)
    if age_days >= 30.0:
        return 0.0
    return (30.0 - age_days) / 30.0 * 10.0


def _attach_duplicates(
    conn: sqlite3.Connection,
    results: list[dict[str, Any]],
    collapse: bool,
    limit: int,
) -> list[dict[str, Any]]:
    if not results:
        return []
    hashes = list({r["hash"] for r in results if r.get("hash")})
    dup_map: dict[str, list[dict[str, Any]]] = {}
    if hashes:
        placeholders = ",".join("?" for _ in hashes)
        rows = conn.execute(
            f"""
            SELECT f.id, f.name, f.path, f.hash, f.source_app, r.online, r.label AS root_label
              FROM files f
              JOIN roots r ON r.id = f.root_id
             WHERE f.hash IN ({placeholders})
            """,
            hashes,
        ).fetchall()
        for row in rows:
            dup_map.setdefault(row["hash"], []).append(dict(row))

    if not collapse:
        for r in results:
            all_copies = dup_map.get(r.get("hash") or "", [])
            others = [c for c in all_copies if c["id"] != r["id"]]
            r["duplicate_count"] = len(others)
            r["duplicates"] = others
        return results[:limit]

    seen_hashes: set[str] = set()
    collapsed: list[dict[str, Any]] = []
    for r in results:
        h = r.get("hash")
        if h:
            if h in seen_hashes:
                continue
            seen_hashes.add(h)
            all_copies = dup_map.get(h, [])
            others = [c for c in all_copies if c["id"] != r["id"]]
            r["duplicate_count"] = len(others)
            r["duplicates"] = others
        else:
            r["duplicate_count"] = 0
            r["duplicates"] = []
        collapsed.append(r)
        if len(collapsed) >= limit:
            break
    return collapsed


def search_files(
    conn: sqlite3.Connection,
    *,
    q: str = "",
    ext: str | None = None,
    root_kind: str | None = None,
    source_app: str | None = None,
    include_offline: bool = True,
    only_offline: bool = False,
    days: int | None = None,
    min_size: int | None = None,
    max_size: int | None = None,
    collapse_duplicates: bool = True,
    mode: str = "default",
    limit: int = 50,
) -> list[dict[str, Any]]:
    syntax = parse_query_syntax(q)
    q_stripped = syntax["q"]
    eff_ext = ext or syntax["ext"]
    eff_source = source_app or syntax["source_app"]
    eff_min_size = min_size if min_size is not None else syntax["min_size"]
    eff_max_size = max_size if max_size is not None else syntax["max_size"]
    eff_only_offline = only_offline or syntax["only_offline"]

    now = time.time()
    filters: list[str] = []
    params: list[Any] = []

    if eff_ext:
        norm_ext = eff_ext.lower() if eff_ext.startswith(".") else f".{eff_ext.lower()}"
        filters.append("f.ext = ?")
        params.append(norm_ext)
    if root_kind:
        filters.append("r.kind = ?")
        params.append(root_kind)
    if eff_source:
        filters.append("f.source_app = ?")
        params.append(eff_source)
    if eff_only_offline:
        filters.append("r.online = 0")
    elif not include_offline:
        filters.append("r.online = 1")
    if days is not None and days > 0:
        filters.append("f.mtime >= ?")
        params.append(now - days * 86400.0)
    if eff_min_size is not None:
        filters.append("f.size >= ?")
        params.append(eff_min_size)
    if eff_max_size is not None:
        filters.append("f.size <= ?")
        params.append(eff_max_size)

    where_extra = (" AND " + " AND ".join(filters)) if filters else ""
    fetch_limit = max(limit * 3, 120)

    if not q_stripped:
        order_by = (
            "COALESCE(f.last_opened_at, 0) DESC, f.open_count DESC, f.mtime DESC"
            if mode == "recent"
            else "f.mtime DESC"
        )
        extra_recent = " AND f.open_count > 0" if mode == "recent" else ""
        sql = f"""
            SELECT f.id, f.name, f.path, f.ext, f.size, f.mtime, f.hash,
                   f.source_app, f.where_from, f.parse_status, f.open_count, f.last_opened_at,
                   r.online, r.label AS root_label, r.kind AS root_kind,
                   COALESCE(substr(ft.text, 1, 200), '') AS snippet
              FROM files f
              JOIN roots r ON r.id = f.root_id
              LEFT JOIN file_text ft ON ft.file_id = f.id
             WHERE 1=1 {extra_recent} {where_extra}
             ORDER BY {order_by}
             LIMIT ?
        """
        rows = [dict(row) for row in conn.execute(sql, (*params, fetch_limit)).fetchall()]
        for r in rows:
            r["name_match_indices"] = []
        return _attach_duplicates(conn, rows, collapse_duplicates, limit)

    # Multi-layer recall & scoring
    candidates: dict[int, tuple[float, dict[str, Any]]] = {}

    # Layer 1: Filename / Pinyin abbr / Full pinyin / English abbr / Fuzzy / Subsequence
    meta_sql = f"""
        SELECT f.id, f.name, f.path, f.ext, f.size, f.mtime, f.hash,
               f.source_app, f.where_from, f.parse_status, f.open_count, f.last_opened_at,
               f.name_pinyin_full, f.name_pinyin_abbr, f.name_en_abbr,
               r.online, r.label AS root_label, r.kind AS root_kind,
               COALESCE(substr(ft.text, 1, 200), '') AS snippet
          FROM files f
          JOIN roots r ON r.id = f.root_id
          LEFT JOIN file_text ft ON ft.file_id = f.id
         WHERE 1=1 {where_extra}
    """
    for row in conn.execute(meta_sql, params).fetchall():
        score = fuzzy_score_filename(
            row["name"],
            row["name_pinyin_abbr"] or "",
            row["name_pinyin_full"] or "",
            row["name_en_abbr"] or "",
            q_stripped,
        )
        if score > 0:
            d = dict(row)
            d.pop("name_pinyin_full", None)
            d.pop("name_pinyin_abbr", None)
            d.pop("name_en_abbr", None)
            d["name_match_indices"] = compute_name_match_indices(d["name"], q_stripped)
            candidates[d["id"]] = (score, d)

    # Layer 2: FTS5 body search (jieba BM25)
    fts_expr = _build_fts_query(q_stripped)
    if fts_expr:
        fts_sql = f"""
            SELECT f.id, f.name, f.path, f.ext, f.size, f.mtime, f.hash,
                   f.source_app, f.where_from, f.parse_status, f.open_count, f.last_opened_at,
                   r.online, r.label AS root_label, r.kind AS root_kind,
                   snippet(files_fts, 1, '<mark>', '</mark>', '…', 24) AS raw_snippet,
                   bm25(files_fts, 5.0, 1.0) AS bm25_score
              FROM files_fts
              JOIN files f ON f.id = files_fts.rowid
              JOIN roots r ON r.id = f.root_id
             WHERE files_fts MATCH ? {where_extra}
             ORDER BY bm25_score
             LIMIT ?
        """
        try:
            for row in conn.execute(fts_sql, (fts_expr, *params, fetch_limit)).fetchall():
                fid = row["id"]
                clean_snip = _clean_snippet(row["raw_snippet"] or "")
                if fid in candidates:
                    prev_score, prev_d = candidates[fid]
                    if clean_snip:
                        prev_d["snippet"] = clean_snip
                    candidates[fid] = (prev_score + 18.0, prev_d)
                else:
                    d = dict(row)
                    d["snippet"] = clean_snip
                    d.pop("raw_snippet", None)
                    d.pop("bm25_score", None)
                    d["name_match_indices"] = compute_name_match_indices(d["name"], q_stripped)
                    candidates[fid] = (55.0, d)
        except sqlite3.OperationalError as exc:
            logger.debug("FTS query failed (%s): %s", fts_expr, exc)

    # Layer 3: Trigram substring fallback when query >= 3 chars and recall is low
    if len(q_stripped) >= 3 and len(candidates) < limit:
        safe_q = q_stripped.replace('"', '""')
        tri_sql = f"""
            SELECT f.id, f.name, f.path, f.ext, f.size, f.mtime, f.hash,
                   f.source_app, f.where_from, f.parse_status, f.open_count, f.last_opened_at,
                   r.online, r.label AS root_label, r.kind AS root_kind,
                   COALESCE(substr(ft.text, 1, 200), '') AS snippet
              FROM files_trigram
              JOIN files f ON f.id = files_trigram.rowid
              JOIN roots r ON r.id = f.root_id
              LEFT JOIN file_text ft ON ft.file_id = f.id
             WHERE files_trigram MATCH ? {where_extra}
             LIMIT ?
        """
        try:
            for row in conn.execute(tri_sql, (f'"{safe_q}"', *params, fetch_limit)).fetchall():
                fid = row["id"]
                if fid not in candidates:
                    d = dict(row)
                    d["name_match_indices"] = compute_name_match_indices(d["name"], q_stripped)
                    candidates[fid] = (38.0, d)
        except sqlite3.OperationalError as exc:
            logger.debug("Trigram query failed (%s): %s", q_stripped, exc)

    # Rank with multi-factor bonus
    ranked: list[tuple[float, dict[str, Any]]] = []
    for base_score, d in candidates.values():
        total = (
            base_score
            + _source_weight(d.get("root_kind", "work"), int(d.get("online", 1)))
            + _recency_bonus(float(d.get("mtime", 0)), now)
            + min(float(d.get("open_count", 0)) * 2.0, 12.0)
        )
        ranked.append((total, d))

    ranked.sort(key=lambda item: (-item[0], -float(item[1].get("mtime", 0))))
    ordered = [item[1] for item in ranked]
    return _attach_duplicates(conn, ordered, collapse_duplicates, limit)
