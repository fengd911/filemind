"""FastAPI application and background workers for FileMind V2.0."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .config import Settings, load_settings, save_settings
from .db import connect, init_db
from .inbox import list_ops, preview_inbox, restore_op, run_inbox
from .indexer import (
    backfill_v2_name_keys,
    index_root,
    record_file_open,
    search_files,
    should_throttle_for_battery,
)
from .parser import preload_jieba
from .preview import assert_path_in_roots, build_preview, guess_media_type
from .sources import detect_sources
from .storage import get_storage_summary
from .watcher import WatcherService

logger = logging.getLogger(__name__)


class AppState:
    def __init__(self) -> None:
        self.db_lock = threading.Lock()
        self.conn = init_db(connect())
        self.watcher = WatcherService(self.conn, self.db_lock)
        self.indexing = False
        self.index_progress: dict[str, Any] = {
            "running": False,
            "current_root": None,
            "scanned": 0,
            "indexed": 0,
            "last_finished_at": None,
            "battery_throttled": False,
        }
        self._stop_scheduler = threading.Event()
        self._scheduler_thread: threading.Thread | None = None
        self._reindex_lock = threading.Lock()

    def start_background(self) -> None:
        settings = load_settings()
        threading.Thread(target=preload_jieba, daemon=True).start()
        threading.Thread(
            target=lambda: backfill_v2_name_keys(self.conn, lock=self.db_lock),
            daemon=True,
        ).start()
        self.watcher.start(settings.ignore_patterns)
        self._stop_scheduler.clear()
        self._scheduler_thread = threading.Thread(target=self._inbox_loop, daemon=True)
        self._scheduler_thread.start()

    def stop_background(self) -> None:
        self._stop_scheduler.set()
        self.watcher.stop()
        if self._scheduler_thread and self._scheduler_thread.is_alive():
            self._scheduler_thread.join(timeout=2)

    def _inbox_loop(self) -> None:
        while not self._stop_scheduler.wait(1800):
            try:
                settings = load_settings()
                if settings.inbox_enabled and settings.work_dir:
                    run_inbox(self.conn, settings, lock=self.db_lock)
            except Exception as exc:
                logger.warning("Scheduled inbox run failed: %s", exc)

    def trigger_reindex(self) -> bool:
        if not self._reindex_lock.acquire(blocking=False):
            return False

        def _run() -> None:
            try:
                if hasattr(os, "nice"):
                    try:
                        os.nice(5)
                    except OSError:
                        pass
                settings = load_settings()
                self.indexing = True
                throttled = should_throttle_for_battery(settings.battery_saver)
                self.index_progress = {
                    "running": True,
                    "current_root": None,
                    "scanned": 0,
                    "indexed": 0,
                    "last_finished_at": self.index_progress.get("last_finished_at"),
                    "battery_throttled": throttled,
                }
                with self.db_lock:
                    roots = self.conn.execute("SELECT id, label, path FROM roots").fetchall()
                total_scanned = 0
                total_indexed = 0
                for r in roots:
                    self.index_progress["current_root"] = r["label"] or r["path"]

                    def _cb(s: int, i: int, _p: str) -> None:
                        self.index_progress["scanned"] = total_scanned + s
                        self.index_progress["indexed"] = total_indexed + i

                    res = index_root(
                        self.conn,
                        root_id=r["id"],
                        ignore_patterns=settings.ignore_patterns,
                        lock=self.db_lock,
                        progress_cb=_cb,
                        battery_saver=settings.battery_saver,
                    )
                    total_scanned += res.get("scanned", 0)
                    total_indexed += res.get("indexed", 0)
                    self.index_progress["scanned"] = total_scanned
                    self.index_progress["indexed"] = total_indexed
                    self.index_progress["battery_throttled"] = bool(
                        res.get("battery_throttled", throttled)
                    )

                self.index_progress["running"] = False
                self.index_progress["current_root"] = None
                self.index_progress["last_finished_at"] = time.time()
                self.watcher.start(settings.ignore_patterns)
            except Exception as exc:
                logger.exception("Reindex failed: %s", exc)
                self.index_progress["running"] = False
            finally:
                self.indexing = False
                self._reindex_lock.release()

        threading.Thread(target=_run, daemon=True).start()
        return True


class RootCreate(BaseModel):
    path: str
    kind: Literal["work", "backup", "source"]
    label: str | None = None
    source_app: Literal["browser", "wechat", "feishu"] | None = None


class PathRequest(BaseModel):
    path: str


def create_app(start_workers: bool = True) -> FastAPI:
    state = AppState()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if start_workers:
            state.start_background()
        yield
        if start_workers:
            state.stop_background()
        state.conn.close()

    app = FastAPI(title="FileMind Backend", version="0.2.0", lifespan=lifespan)
    app.state.filemind = state

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:1420",
            "http://127.0.0.1:1420",
            "tauri://localhost",
            "http://tauri.localhost",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": "0.2.0"}

    @app.get("/status")
    def status() -> dict[str, Any]:
        settings = load_settings()
        with state.db_lock:
            roots = [
                dict(r)
                for r in state.conn.execute(
                    """
                    SELECT r.id, r.path, r.kind, r.label, r.source_app, r.online, r.last_scan_at,
                           COUNT(f.id) AS file_count,
                           COALESCE(SUM(f.size), 0) AS total_size
                      FROM roots r
                      LEFT JOIN files f ON f.root_id = r.id
                     GROUP BY r.id
                     ORDER BY r.kind = 'work' DESC, r.id ASC
                    """
                ).fetchall()
            ]
        return {
            "roots": roots,
            "indexing": state.indexing,
            "progress": state.index_progress,
            "battery_throttled": should_throttle_for_battery(settings.battery_saver),
        }

    @app.get("/search")
    def search(
        q: str = Query(default=""),
        ext: str | None = Query(default=None),
        root_kind: str | None = Query(default=None),
        source_app: str | None = Query(default=None),
        include_offline: int = Query(default=1),
        only_offline: int = Query(default=0),
        days: int | None = Query(default=None),
        min_size: int | None = Query(default=None),
        max_size: int | None = Query(default=None),
        collapse_duplicates: int = Query(default=1),
        mode: str = Query(default="default"),
        limit: int = Query(default=50, ge=1, le=200),
    ) -> list[dict[str, Any]]:
        with state.db_lock:
            return search_files(
                state.conn,
                q=q,
                ext=ext or None,
                root_kind=root_kind or None,
                source_app=source_app or None,
                include_offline=bool(include_offline),
                only_offline=bool(only_offline),
                days=days,
                min_size=min_size,
                max_size=max_size,
                collapse_duplicates=bool(collapse_duplicates),
                mode=mode,
                limit=limit,
            )

    @app.get("/preview")
    def preview(
        path: str = Query(...),
        sheet: str | None = Query(default=None),
        row_offset: int = Query(default=0, ge=0),
        row_limit: int = Query(default=500, ge=1, le=2000),
        col_limit: int = Query(default=50, ge=1, le=100),
        text_offset: int = Query(default=0, ge=0),
        text_limit: int = Query(default=204800, ge=1, le=1048576),
    ) -> dict[str, Any]:
        try:
            with state.db_lock:
                return build_preview(
                    state.conn,
                    path,
                    sheet=sheet,
                    row_offset=row_offset,
                    row_limit=row_limit,
                    col_limit=col_limit,
                    text_offset=text_offset,
                    text_limit=text_limit,
                )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except Exception as exc:
            logger.warning("Preview failed for %s: %s", path, exc)
            raise HTTPException(status_code=500, detail=f"预览失败：{exc}") from exc

    @app.get("/preview/raw")
    def preview_raw(path: str = Query(...)):
        try:
            with state.db_lock:
                target = assert_path_in_roots(state.conn, path)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        if not target.exists() or not target.is_file():
            raise HTTPException(status_code=404, detail="文件不存在（可能位于离线备份盘）")
        return FileResponse(
            path=str(target),
            media_type=guess_media_type(target),
            headers={"Content-Disposition": "inline"},
        )

    @app.post("/quicklook")
    def quicklook(payload: PathRequest) -> dict[str, bool]:
        try:
            with state.db_lock:
                target = assert_path_in_roots(state.conn, payload.path)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        if not target.exists():
            raise HTTPException(status_code=404, detail="文件不存在（可能位于离线备份盘）")
        if sys.platform == "darwin":
            subprocess.Popen(
                ["qlmanage", "-p", str(target)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        elif sys.platform == "win32":
            os.startfile(str(target))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(
                ["xdg-open", str(target)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        return {"ok": True}

    @app.get("/settings")
    def get_settings() -> dict[str, Any]:
        return load_settings().model_dump()

    @app.put("/settings")
    def update_settings(payload: Settings) -> dict[str, Any]:
        prev = load_settings()
        saved = save_settings(payload)
        if saved.work_dir and saved.work_dir != prev.work_dir:
            work_path = str(Path(saved.work_dir).expanduser())
            label = Path(work_path).name or "工作文件夹"
            with state.db_lock:
                existing = state.conn.execute(
                    "SELECT id FROM roots WHERE path = ?", (work_path,)
                ).fetchone()
                if existing is None:
                    state.conn.execute(
                        "INSERT INTO roots (path, kind, label, source_app, online) VALUES (?, 'work', ?, NULL, 1)",
                        (work_path, label),
                    )
                else:
                    state.conn.execute(
                        "UPDATE roots SET kind = 'work' WHERE id = ?",
                        (existing["id"],),
                    )
                state.conn.commit()
            if start_workers:
                state.watcher.start(saved.ignore_patterns)
        return saved.model_dump()

    @app.post("/roots")
    def add_root(payload: RootCreate) -> dict[str, Any]:
        norm_path = str(Path(payload.path).expanduser())
        label = payload.label or Path(norm_path).name or norm_path
        online = 1 if Path(norm_path).is_dir() else 0
        with state.db_lock:
            existing = state.conn.execute(
                "SELECT id FROM roots WHERE path = ?", (norm_path,)
            ).fetchone()
            if existing is not None:
                state.conn.execute(
                    "UPDATE roots SET kind = ?, label = ?, source_app = ?, online = ? WHERE id = ?",
                    (payload.kind, label, payload.source_app, online, existing["id"]),
                )
                root_id = existing["id"]
            else:
                cur = state.conn.execute(
                    "INSERT INTO roots (path, kind, label, source_app, online) VALUES (?, ?, ?, ?, ?)",
                    (norm_path, payload.kind, label, payload.source_app, online),
                )
                root_id = cur.lastrowid
            state.conn.commit()
            row = dict(
                state.conn.execute("SELECT * FROM roots WHERE id = ?", (root_id,)).fetchone()
            )
        if start_workers:
            state.watcher.start(load_settings().ignore_patterns)
        return row

    @app.delete("/roots/{root_id}")
    def delete_root(root_id: int) -> dict[str, Any]:
        with state.db_lock:
            file_ids = [
                r["id"]
                for r in state.conn.execute(
                    "SELECT id FROM files WHERE root_id = ?", (root_id,)
                ).fetchall()
            ]
            for fid in file_ids:
                state.conn.execute("DELETE FROM files_fts WHERE rowid = ?", (fid,))
                state.conn.execute("DELETE FROM files_trigram WHERE rowid = ?", (fid,))
            state.conn.execute("DELETE FROM roots WHERE id = ?", (root_id,))
            state.conn.commit()
        if start_workers:
            state.watcher.start(load_settings().ignore_patterns)
        return {"ok": True, "deleted_root_id": root_id}

    @app.post("/reindex")
    def reindex() -> dict[str, Any]:
        started = state.trigger_reindex()
        return {"ok": True, "started": started}

    @app.get("/sources/detect")
    def sources_detect() -> dict[str, Any]:
        return detect_sources()

    @app.get("/inbox/preview")
    def inbox_preview() -> dict[str, Any]:
        settings = load_settings()
        with state.db_lock:
            items = preview_inbox(state.conn, settings)
        return {"items": items, "count": len(items), "mode": settings.inbox_mode}

    @app.post("/inbox/run")
    def inbox_run() -> dict[str, Any]:
        settings = load_settings()
        if not settings.inbox_risk_accepted and settings.inbox_mode == "move":
            raise HTTPException(
                status_code=400,
                detail="请先在收件箱页面确认移动归档风险提示",
            )
        return run_inbox(state.conn, settings, lock=state.db_lock)

    @app.get("/ops")
    def ops(limit: int = Query(default=200, ge=1, le=500)) -> list[dict[str, Any]]:
        with state.db_lock:
            return list_ops(state.conn, limit=limit)

    @app.post("/ops/{op_id}/restore")
    def ops_restore(op_id: int) -> dict[str, Any]:
        settings = load_settings()
        result = restore_op(
            state.conn,
            op_id,
            ignore_patterns=settings.ignore_patterns,
            lock=state.db_lock,
        )
        if not result.get("ok"):
            raise HTTPException(status_code=400, detail=result.get("error", "还原失败"))
        return result

    @app.get("/storage/summary")
    def storage_summary() -> dict[str, Any]:
        with state.db_lock:
            return get_storage_summary(state.conn)

    @app.post("/open")
    def open_file(payload: PathRequest) -> dict[str, bool]:
        p = Path(payload.path).expanduser()
        if not p.exists():
            raise HTTPException(status_code=404, detail="文件不存在（可能位于离线备份盘）")
        if sys.platform == "win32":
            os.startfile(str(p))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.run(["open", str(p)], check=False)
        else:
            subprocess.run(["xdg-open", str(p)], check=False)
        record_file_open(state.conn, p, lock=state.db_lock)
        return {"ok": True}

    @app.post("/reveal")
    def reveal_file(payload: PathRequest) -> dict[str, bool]:
        p = Path(payload.path).expanduser()
        if not p.exists():
            raise HTTPException(status_code=404, detail="文件不存在（可能位于离线备份盘）")
        if sys.platform == "win32":
            subprocess.Popen(["explorer", f"/select,{os.path.normpath(str(p))}"])
        elif sys.platform == "darwin":
            subprocess.run(["open", "-R", str(p)], check=False)
        else:
            subprocess.run(["xdg-open", str(p.parent)], check=False)
        return {"ok": True}

    return app


def get_app() -> FastAPI:
    return create_app()
