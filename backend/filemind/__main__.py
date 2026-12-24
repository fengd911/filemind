"""Entrypoint for running the FileMind backend with uvicorn."""

from __future__ import annotations

import logging
import os

import uvicorn

from .api import create_app
from .parser import preload_jieba


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    preload_jieba()
    host = os.environ.get("FILEMIND_HOST", "127.0.0.1")
    port = int(os.environ.get("FILEMIND_PORT", "47321"))
    uvicorn.run(create_app(), host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
