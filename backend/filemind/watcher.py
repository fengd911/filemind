"""Debounced watchdog filesystem watcher for incremental indexing."""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from pathlib import Path

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from .indexer import index_single_file, remove_single_file

logger = logging.getLogger(__name__)


class _DebouncedHandler(FileSystemEventHandler):
    def __init__(
        self,
        root_id: int,
        source_app: str | None,
        pending: dict[str, tuple[float, int, str | None, str]],
        pending_lock: threading.Lock,
    ) -> None:
        super().__init__()
        self.root_id = root_id
        self.source_app = source_app
        self.pending = pending
        self.pending_lock = pending_lock

    def _schedule(self, path: str, event_type: str) -> None:
        with self.pending_lock:
            self.pending[path] = (time.monotonic(), self.root_id, self.source_app, event_type)

    def on_created(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._schedule(str(event.src_path), "upsert")

    def on_modified(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._schedule(str(event.src_path), "upsert")

    def on_deleted(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._schedule(str(event.src_path), "delete")

    def on_moved(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._schedule(str(event.src_path), "delete")
            dest = getattr(event, "dest_path", None)
            if dest:
                self._schedule(str(dest), "upsert")


class WatcherService:
    def __init__(
        self,
        conn: sqlite3.Connection,
        db_lock: threading.Lock,
        debounce_seconds: float = 2.0,
    ) -> None:
        self.conn = conn
        self.db_lock = db_lock
        self.debounce_seconds = debounce_seconds
        self._observer: Observer | None = None
        self._pending: dict[str, tuple[float, int, str | None, str]] = {}
        self._pending_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._flusher: threading.Thread | None = None
        self._ignore_patterns: list[str] | None = None

    def start(self, ignore_patterns: list[str] | None = None) -> None:
        self.stop()
        self._ignore_patterns = ignore_patterns
        self._stop_event.clear()

        observer = Observer()
        with self.db_lock:
            roots = self.conn.execute(
                "SELECT id, path, source_app FROM roots WHERE kind IN ('work', 'source') AND online = 1"
            ).fetchall()

        watched = 0
        for r in roots:
            p = Path(r["path"]).expanduser()
            if not p.exists() or not p.is_dir():
                continue
            try:
                handler = _DebouncedHandler(
                    root_id=r["id"],
                    source_app=r["source_app"],
                    pending=self._pending,
                    pending_lock=self._pending_lock,
                )
                observer.schedule(handler, str(p), recursive=True)
                watched += 1
            except Exception as exc:
                logger.warning("Failed to watch %s: %s", p, exc)

        self._observer = observer
        if watched > 0:
            observer.start()
        self._flusher = threading.Thread(target=self._flush_loop, daemon=True)
        self._flusher.start()

    def _flush_loop(self) -> None:
        while not self._stop_event.wait(0.5):
            now = time.monotonic()
            ready: list[tuple[str, int, str | None, str]] = []
            with self._pending_lock:
                for path, (ts, root_id, source_app, etype) in list(self._pending.items()):
                    if now - ts >= self.debounce_seconds:
                        ready.append((path, root_id, source_app, etype))
                        del self._pending[path]

            for path, root_id, source_app, etype in ready:
                try:
                    if etype == "delete":
                        remove_single_file(self.conn, path, lock=self.db_lock)
                    else:
                        index_single_file(
                            self.conn,
                            root_id=root_id,
                            file_path=Path(path),
                            source_app=source_app,
                            ignore_patterns=self._ignore_patterns,
                            lock=self.db_lock,
                        )
                except Exception as exc:
                    logger.debug("Watcher flush failed for %s: %s", path, exc)

    def stop(self) -> None:
        self._stop_event.set()
        if self._observer is not None:
            try:
                if self._observer.is_alive():
                    self._observer.stop()
                    self._observer.join(timeout=3)
            except Exception:
                pass
            self._observer = None
        if self._flusher is not None and self._flusher.is_alive():
            self._flusher.join(timeout=2)
            self._flusher = None
        with self._pending_lock:
            self._pending.clear()
