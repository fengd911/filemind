"""Entrypoint for running the FileMind backend with uvicorn."""

from __future__ import annotations

import logging
import multiprocessing
import os
import sys

import uvicorn

from .api import create_app
from .config import get_app_home
from .parser import preload_jieba


def _ensure_stdio() -> None:
    """Guard against sys.stdout/stderr being None under PyInstaller --noconsole on Windows."""
    if sys.stdout is None or sys.stderr is None:
        log_path = get_app_home() / "backend.log"
        try:
            fh = open(log_path, "a", encoding="utf-8", buffering=1)
        except OSError:
            fh = open(os.devnull, "w", encoding="utf-8")
        if sys.stdout is None:
            sys.stdout = fh
        if sys.stderr is None:
            sys.stderr = fh


def main() -> None:
    multiprocessing.freeze_support()
    _ensure_stdio()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        stream=sys.stderr,
        force=True,
    )
    preload_jieba()
    host = os.environ.get("FILEMIND_HOST", "127.0.0.1")
    port = int(os.environ.get("FILEMIND_PORT", "47321"))
    uvicorn.run(
        create_app(),
        host=host,
        port=port,
        log_level="info",
        log_config=None,
    )


if __name__ == "__main__":
    main()
