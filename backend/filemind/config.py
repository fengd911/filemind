"""Configuration and settings persistence for FileMind."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

DEFAULT_IGNORE_PATTERNS = [
    ".git",
    "node_modules",
    "__pycache__",
    ".DS_Store",
    ".Trash",
    ".venv",
    "venv",
    "~$*",
]

DEFAULT_SMART_VIEWS: list[dict[str, Any]] = [
    {"id": "all", "label": "全部", "params": {}},
    {"id": "recent", "label": "最近使用", "params": {"mode": "recent"}},
    {"id": "week_wechat", "label": "本周微信", "params": {"source_app": "wechat", "days": 7}},
    {"id": "week_feishu", "label": "本周飞书", "params": {"source_app": "feishu", "days": 7}},
    {"id": "pdf", "label": "PDF 文档", "params": {"ext": ".pdf"}},
    {"id": "large", "label": "大文件 (>20MB)", "params": {"min_size": 20971520}},
    {"id": "offline", "label": "离线备份", "params": {"only_offline": 1}},
]


class Settings(BaseModel):
    work_dir: str | None = None
    inbox_enabled: bool = False
    inbox_mode: Literal["move", "copy", "index_only"] = "move"
    delay_hours: float = 24.0
    inbox_risk_accepted: bool = False
    stability_wait_seconds: float = 10.0
    battery_saver: bool = True
    ignore_patterns: list[str] = Field(
        default_factory=lambda: list(DEFAULT_IGNORE_PATTERNS)
    )
    smart_views: list[dict[str, Any]] = Field(
        default_factory=lambda: [dict(v) for v in DEFAULT_SMART_VIEWS]
    )


def get_app_home() -> Path:
    env_home = os.environ.get("FILEMIND_HOME")
    if env_home:
        home = Path(env_home).expanduser()
    elif sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        home = Path(base) / "FileMind"
    elif sys.platform == "darwin":
        home = Path.home() / "Library" / "Application Support" / "FileMind"
    else:
        home = Path.home() / ".local" / "share" / "FileMind"
    home.mkdir(parents=True, exist_ok=True)
    return home


def get_db_path() -> Path:
    return get_app_home() / "filemind.db"


def get_settings_path() -> Path:
    return get_app_home() / "settings.json"


def load_settings() -> Settings:
    path = get_settings_path()
    if not path.exists():
        return Settings()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return Settings.model_validate(raw)
    except Exception:
        return Settings()


def save_settings(settings: Settings) -> Settings:
    path = get_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(settings.model_dump(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp.replace(path)
    return settings
