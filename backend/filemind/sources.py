"""Download source discovery (browser, WeChat, Feishu) for macOS."""

from __future__ import annotations

import glob
import os
import plistlib
import subprocess
from pathlib import Path
from typing import Any


def get_where_from(path: Path) -> str | None:
    """Read macOS kMDItemWhereFroms extended attribute via xattr."""
    try:
        proc = subprocess.run(
            ["xattr", "-p", "com.apple.metadata:kMDItemWhereFroms", str(path)],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        hex_str = "".join(proc.stdout.split())
        raw = bytes.fromhex(hex_str)
        data = plistlib.loads(raw)
        if isinstance(data, list) and data:
            urls = [str(item) for item in data if item]
            return urls[0] if urls else None
    except Exception:
        return None
    return None


def _dir_stats(path: Path, max_entries: int = 50_000) -> dict[str, Any]:
    file_count = 0
    total_size = 0
    truncated = False
    needs_fda = False

    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    if file_count >= max_entries:
                        truncated = True
                        break
                    try:
                        if entry.name.startswith("."):
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            st = entry.stat(follow_symlinks=False)
                            file_count += 1
                            total_size += st.st_size
                    except PermissionError:
                        needs_fda = True
                    except OSError:
                        continue
        except PermissionError:
            needs_fda = True
        except OSError:
            continue
        if truncated:
            break

    return {
        "file_count": file_count,
        "total_size": total_size,
        "truncated": truncated,
        "needs_full_disk_access": needs_fda,
    }


def detect_sources() -> dict[str, Any]:
    """Probe common macOS locations for browser, WeChat, and Feishu downloads."""
    home = Path.home()
    sources: list[dict[str, Any]] = []
    any_needs_fda = False

    # 1. Browser (~/Downloads)
    downloads = home / "Downloads"
    browser_entry: dict[str, Any] = {
        "source_app": "browser",
        "label": "浏览器下载",
        "path": str(downloads),
        "exists": False,
        "file_count": 0,
        "total_size": 0,
        "needs_full_disk_access": False,
        "note": "Chrome / Safari / Edge 默认下载目录，可通过 kMDItemWhereFroms 区分来源 URL。",
    }
    try:
        if downloads.exists():
            browser_entry["exists"] = True
            browser_entry.update(_dir_stats(downloads))
    except PermissionError:
        browser_entry["needs_full_disk_access"] = True
    any_needs_fda = any_needs_fda or browser_entry["needs_full_disk_access"]
    sources.append(browser_entry)

    # 2. WeChat (4.x and legacy)
    wechat_patterns = [
        str(
            home
            / "Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files/*/msg/file"
        ),
        str(
            home
            / "Library/Containers/com.tencent.xinWeChat/Data/Library/Application Support/com.tencent.xinWeChat/*/*/Message/MessageTemp/*/File"
        ),
    ]
    wechat_found: list[str] = []
    wechat_fda = False
    for pattern in wechat_patterns:
        try:
            for match in glob.glob(pattern):
                if match not in wechat_found:
                    wechat_found.append(match)
        except PermissionError:
            wechat_fda = True

    if wechat_found:
        for p_str in wechat_found:
            p = Path(p_str)
            stats = _dir_stats(p)
            is_v4 = "xwechat_files" in p_str
            entry = {
                "source_app": "wechat",
                "label": "微信文件（4.x）" if is_v4 else "微信文件（旧版）",
                "path": p_str,
                "exists": True,
                **stats,
                "note": "微信接收的文档目录；移出后聊天记录内点开将提示文件不存在。",
            }
            any_needs_fda = any_needs_fda or entry["needs_full_disk_access"]
            sources.append(entry)
    else:
        # Check if parent Container exists to give a helpful FDA hint
        container = home / "Library/Containers/com.tencent.xinWeChat"
        try:
            if container.exists():
                try:
                    list(os.scandir(container))
                except PermissionError:
                    wechat_fda = True
        except PermissionError:
            wechat_fda = True
        any_needs_fda = any_needs_fda or wechat_fda
        sources.append(
            {
                "source_app": "wechat",
                "label": "微信文件",
                "path": str(container),
                "exists": False,
                "file_count": 0,
                "total_size": 0,
                "needs_full_disk_access": wechat_fda,
                "note": (
                    "无权访问微信目录，请在系统设置 → 隐私与安全性 → 完全磁盘访问权限中授权。"
                    if wechat_fda
                    else "未自动探测到微信文件目录，可在设置中手动添加。"
                ),
            }
        )

    # 3. Feishu (informational hint — user may have customized path)
    sources.append(
        {
            "source_app": "feishu",
            "label": "飞书下载",
            "path": str(downloads),
            "exists": False,
            "file_count": 0,
            "total_size": 0,
            "needs_full_disk_access": False,
            "note": "飞书默认下载到 ~/Downloads，如修改过请在设置里手动添加并指定来源为「飞书」。",
        }
    )

    return {
        "sources": sources,
        "needs_full_disk_access": any_needs_fda,
    }
