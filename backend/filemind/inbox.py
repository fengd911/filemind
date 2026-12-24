"""Unified inbox archiving (move/copy/dedupe) with operation log and restore."""

from __future__ import annotations

import logging
import os
import shutil
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from send2trash import send2trash

from .config import Settings
from .indexer import compute_blake3, index_single_file, remove_single_file, should_ignore
from .sources import get_where_from

logger = logging.getLogger(__name__)

INCOMPLETE_EXTS = {".crdownload", ".download", ".part", ".tmp", ".opdownload"}
SOURCE_LABELS = {
    "browser": "浏览器",
    "wechat": "微信",
    "feishu": "飞书",
}


def _target_path(work_dir: Path, source_app: str | None, mtime: float, name: str) -> Path:
    label = SOURCE_LABELS.get(source_app or "", "其他")
    month = datetime.fromtimestamp(mtime).strftime("%Y-%m")
    return work_dir / "00_Inbox" / label / month / name


def _unique_path(dest: Path) -> Path:
    if not dest.exists():
        return dest
    stem = dest.stem
    suffix = dest.suffix
    parent = dest.parent
    idx = 1
    while True:
        candidate = parent / f"{stem} ({idx}){suffix}"
        if not candidate.exists():
            return candidate
        idx += 1


def _is_inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _find_work_duplicate(
    conn: sqlite3.Connection, file_hash: str | None, src: Path, work_dir: Path
) -> str | None:
    if not file_hash:
        return None
    rows = conn.execute(
        """
        SELECT f.path
          FROM files f
          JOIN roots r ON r.id = f.root_id
         WHERE f.hash = ? AND r.kind = 'work'
        """,
        (file_hash,),
    ).fetchall()
    src_resolved = src.resolve()
    for row in rows:
        cand = Path(row["path"])
        try:
            if cand.exists() and cand.resolve() != src_resolved:
                return row["path"]
        except OSError:
            continue
    return None


def _collect_candidates(
    conn: sqlite3.Connection,
    settings: Settings,
    now: float | None = None,
) -> list[dict[str, Any]]:
    if not settings.work_dir:
        return []
    work_dir = Path(settings.work_dir).expanduser()
    current_ts = now if now is not None else time.time()
    min_age = max(0.0, settings.delay_hours) * 3600.0

    roots = conn.execute(
        "SELECT id, path, source_app FROM roots WHERE kind = 'source' AND online = 1"
    ).fetchall()

    candidates: list[dict[str, Any]] = []
    for r in roots:
        root_path = Path(r["path"]).expanduser()
        if not root_path.exists() or not root_path.is_dir():
            continue
        source_app = r["source_app"] or "browser"
        for dirpath, dirnames, filenames in os.walk(root_path):
            dirnames[:] = [
                d for d in dirnames if not should_ignore(d, settings.ignore_patterns)
            ]
            for fname in filenames:
                if fname.startswith(".") or fname.startswith("~$"):
                    continue
                if should_ignore(fname, settings.ignore_patterns):
                    continue
                fpath = Path(dirpath) / fname
                if fpath.suffix.lower() in INCOMPLETE_EXTS:
                    continue
                if _is_inside(fpath, work_dir):
                    continue
                try:
                    st = fpath.stat()
                except OSError:
                    continue
                if not fpath.is_file():
                    continue
                if current_ts - st.st_mtime < min_age:
                    continue
                candidates.append(
                    {
                        "src": fpath,
                        "root_id": r["id"],
                        "source_app": source_app,
                        "size": st.st_size,
                        "mtime": st.st_mtime,
                        "dst": _target_path(work_dir, source_app, st.st_mtime, fname),
                    }
                )
    return candidates


def preview_inbox(
    conn: sqlite3.Connection, settings: Settings, now: float | None = None
) -> list[dict[str, Any]]:
    if not settings.work_dir:
        return []
    work_dir = Path(settings.work_dir).expanduser()
    candidates = _collect_candidates(conn, settings, now=now)
    items: list[dict[str, Any]] = []
    for c in candidates:
        fhash = compute_blake3(c["src"], size=c["size"])
        dup = _find_work_duplicate(conn, fhash, c["src"], work_dir)
        action = "dedupe_trash" if dup else settings.inbox_mode
        items.append(
            {
                "src": str(c["src"]),
                "dst": str(c["dst"]),
                "source_app": c["source_app"],
                "size": c["size"],
                "mtime": c["mtime"],
                "hash": fhash,
                "action": action,
                "duplicate_of": dup,
            }
        )
    return items


def _ensure_work_root_id(conn: sqlite3.Connection, work_dir: Path) -> int:
    work_str = str(work_dir)
    row = conn.execute("SELECT id FROM roots WHERE path = ?", (work_str,)).fetchone()
    if row is not None:
        return row["id"]
    cur = conn.execute(
        "INSERT INTO roots (path, kind, label, source_app, online) VALUES (?, 'work', ?, NULL, 1)",
        (work_str, work_dir.name or "工作文件夹"),
    )
    conn.commit()
    return cur.lastrowid


def run_inbox(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    lock: threading.Lock | None = None,
    stability_wait: float | None = None,
    now: float | None = None,
    force: bool = False,
) -> dict[str, Any]:
    if not settings.work_dir:
        return {"ok": False, "error": "未设置工作文件夹", "items": []}
    if settings.inbox_mode == "index_only" and not force:
        return {"ok": True, "skipped": True, "reason": "当前为仅索引模式", "items": []}

    wait_sec = (
        settings.stability_wait_seconds if stability_wait is None else stability_wait
    )
    work_dir = Path(settings.work_dir).expanduser()

    def _get_cands():
        return _collect_candidates(conn, settings, now=now)

    candidates = _get_cands()
    if not candidates:
        return {"ok": True, "moved": 0, "copied": 0, "deduped": 0, "errors": 0, "items": []}

    # Wait once across the batch to verify sizes are stable
    if wait_sec > 0:
        initial_sizes = {str(c["src"]): c["size"] for c in candidates}
        time.sleep(wait_sec)
        stable: list[dict[str, Any]] = []
        for c in candidates:
            try:
                st = c["src"].stat()
                if st.st_size == initial_sizes[str(c["src"])]:
                    c["size"] = st.st_size
                    c["mtime"] = st.st_mtime
                    stable.append(c)
            except OSError:
                continue
        candidates = stable

    if lock:
        with lock:
            work_root_id = _ensure_work_root_id(conn, work_dir)
    else:
        work_root_id = _ensure_work_root_id(conn, work_dir)

    moved = copied = deduped = errors = 0
    results: list[dict[str, Any]] = []

    for c in candidates:
        src: Path = c["src"]
        source_app: str = c["source_app"]
        try:
            if not src.exists():
                continue
            where_from = get_where_from(src) if source_app == "browser" else None
            fhash = compute_blake3(src, size=c["size"])

            if lock:
                with lock:
                    dup = _find_work_duplicate(conn, fhash, src, work_dir)
            else:
                dup = _find_work_duplicate(conn, fhash, src, work_dir)

            if dup:
                send2trash(str(src))
                remove_single_file(conn, src, lock=lock)
                note = f"已去重，工作文件夹已有相同内容：{dup}"
                ts = time.time()
                if lock:
                    with lock:
                        conn.execute(
                            "INSERT INTO ops (ts, action, src, dst, hash, status, note) VALUES (?, 'dedupe_trash', ?, ?, ?, 'ok', ?)",
                            (ts, str(src), dup, fhash, note),
                        )
                        conn.commit()
                else:
                    conn.execute(
                        "INSERT INTO ops (ts, action, src, dst, hash, status, note) VALUES (?, 'dedupe_trash', ?, ?, ?, 'ok', ?)",
                        (ts, str(src), dup, fhash, note),
                    )
                    conn.commit()
                deduped += 1
                results.append({"src": str(src), "dst": dup, "action": "dedupe_trash", "status": "ok"})
                continue

            dest = _unique_path(c["dst"])
            dest.parent.mkdir(parents=True, exist_ok=True)
            mode = settings.inbox_mode if settings.inbox_mode in ("move", "copy") else "move"

            if mode == "copy":
                shutil.copy2(str(src), str(dest))
                action = "copy"
                copied += 1
            else:
                shutil.move(str(src), str(dest))
                remove_single_file(conn, src, lock=lock)
                action = "move"
                moved += 1

            index_single_file(
                conn,
                root_id=work_root_id,
                file_path=dest,
                source_app=source_app,
                ignore_patterns=settings.ignore_patterns,
                force=True,
                lock=lock,
            )
            if where_from:
                if lock:
                    with lock:
                        conn.execute(
                            "UPDATE files SET where_from = ? WHERE path = ?",
                            (where_from, str(dest)),
                        )
                        conn.commit()
                else:
                    conn.execute(
                        "UPDATE files SET where_from = ? WHERE path = ?",
                        (where_from, str(dest)),
                    )
                    conn.commit()

            ts = time.time()
            note = f"来源：{SOURCE_LABELS.get(source_app, source_app)}"
            if lock:
                with lock:
                    conn.execute(
                        "INSERT INTO ops (ts, action, src, dst, hash, status, note) VALUES (?, ?, ?, ?, ?, 'ok', ?)",
                        (ts, action, str(src), str(dest), fhash, note),
                    )
                    conn.commit()
            else:
                conn.execute(
                    "INSERT INTO ops (ts, action, src, dst, hash, status, note) VALUES (?, ?, ?, ?, ?, 'ok', ?)",
                    (ts, action, str(src), str(dest), fhash, note),
                )
                conn.commit()
            results.append({"src": str(src), "dst": str(dest), "action": action, "status": "ok"})
        except Exception as exc:
            logger.warning("Inbox operation failed for %s: %s", src, exc)
            errors += 1
            results.append({"src": str(src), "dst": str(c["dst"]), "action": "error", "status": "error", "note": str(exc)})

    return {
        "ok": True,
        "moved": moved,
        "copied": copied,
        "deduped": deduped,
        "errors": errors,
        "items": results,
    }


def list_ops(conn: sqlite3.Connection, limit: int = 200) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, ts, action, src, dst, hash, status, note FROM ops ORDER BY ts DESC, id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]


def restore_op(
    conn: sqlite3.Connection,
    op_id: int,
    *,
    ignore_patterns: list[str] | None = None,
    lock: threading.Lock | None = None,
) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM ops WHERE id = ?", (op_id,)).fetchone()
    if row is None:
        return {"ok": False, "error": "操作记录不存在"}

    if row["action"] == "dedupe_trash":
        return {"ok": False, "error": "该文件已移入系统废纸篓，请前往废纸篓手动恢复"}
    if row["action"] != "move":
        return {"ok": False, "error": f"当前操作类型（{row['action']}）不支持还原"}
    if row["status"] == "restored":
        return {"ok": False, "error": "该操作已还原过"}

    src = Path(row["src"])
    dst = Path(row["dst"])
    if not dst.exists():
        return {"ok": False, "error": f"目标文件不存在：{dst}"}

    src.parent.mkdir(parents=True, exist_ok=True)
    restore_target = _unique_path(src)
    shutil.move(str(dst), str(restore_target))
    remove_single_file(conn, dst, lock=lock)

    # Re-index into matching source root if present
    def _finish():
        conn.execute("UPDATE ops SET status = 'restored' WHERE id = ?", (op_id,))
        conn.execute(
            "INSERT INTO ops (ts, action, src, dst, hash, status, note) VALUES (?, 'restore', ?, ?, ?, 'ok', ?)",
            (time.time(), str(dst), str(restore_target), row["hash"], f"还原自操作 #{op_id}"),
        )
        conn.commit()
        roots = conn.execute("SELECT id, path, source_app FROM roots").fetchall()
        for r in roots:
            if _is_inside(restore_target, Path(r["path"]).expanduser()):
                return r["id"], r["source_app"]
        return None, None

    if lock:
        with lock:
            root_id, source_app = _finish()
    else:
        root_id, source_app = _finish()

    if root_id is not None:
        index_single_file(
            conn,
            root_id=root_id,
            file_path=restore_target,
            source_app=source_app,
            ignore_patterns=ignore_patterns,
            force=True,
            lock=lock,
        )

    return {"ok": True, "restored_to": str(restore_target)}
