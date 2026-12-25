"""Download source discovery (browser, WeChat, Feishu) for macOS and Windows."""

from __future__ import annotations

import glob
import os
import plistlib
import subprocess
import sys
from pathlib import Path
from typing import Any


def _get_where_from_windows(path: Path) -> str | None:
    """Read NTFS Zone.Identifier alternate data stream for download HostUrl/ReferrerUrl."""
    ads_path = f"{path}:Zone.Identifier"
    try:
        with open(ads_path, "r", encoding="utf-8", errors="ignore") as fh:
            host_url = None
            ref_url = None
            for line in fh:
                stripped = line.strip()
                if stripped.startswith("HostUrl="):
                    host_url = stripped[8:].strip()
                elif stripped.startswith("ReferrerUrl="):
                    ref_url = stripped[12:].strip()
            return host_url or ref_url
    except Exception:
        return None


def get_where_from(path: Path) -> str | None:
    """Read download origin metadata (macOS kMDItemWhereFroms / Windows Zone.Identifier)."""
    if sys.platform == "win32":
        return _get_where_from_windows(path)
    if sys.platform != "darwin":
        return None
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
        "needs_full_disk_access": needs_fda if sys.platform == "darwin" else False,
    }


def _find_windows_wechat_dirs(home: Path) -> list[tuple[str, bool]]:
    """Return list of (path_str, is_v4) for Windows WeChat file storage directories."""
    base_candidates: list[Path] = []
    # Check registry for customized FileSavePath
    try:
        import winreg  # type: ignore[import-not-found]

        for reg_path in (
            r"Software\Tencent\WeChat",
            r"Software\Tencent\WXWork",
        ):
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path) as key:
                    val, _ = winreg.QueryValueEx(key, "FileSavePath")
                    if val and isinstance(val, str) and val != "MyDocument:":
                        p = Path(val)
                        if p.exists():
                            base_candidates.append(p)
            except OSError:
                continue
    except Exception:
        pass

    docs = home / "Documents"
    base_candidates.append(docs)

    found: list[tuple[str, bool]] = []
    seen: set[str] = set()
    for base in base_candidates:
        patterns = [
            (str(base / "xwechat_files" / "*" / "msg" / "file"), True),
            (str(base / "WeChat Files" / "*" / "FileStorage" / "File"), False),
        ]
        for pattern, is_v4 in patterns:
            try:
                for match in glob.glob(pattern):
                    norm = os.path.normpath(match)
                    if norm not in seen:
                        seen.add(norm)
                        found.append((norm, is_v4))
            except OSError:
                continue
    return found


def detect_sources() -> dict[str, Any]:
    """Probe common locations for browser, WeChat, and Feishu downloads."""
    home = Path.home()
    sources: list[dict[str, Any]] = []
    any_needs_fda = False

    is_win = sys.platform == "win32"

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
        "note": (
            "Chrome / Edge / Firefox 默认下载目录，可通过 NTFS Zone.Identifier 区分来源 URL。"
            if is_win
            else "Chrome / Safari / Edge 默认下载目录，可通过 kMDItemWhereFroms 区分来源 URL。"
        ),
    }
    try:
        if downloads.exists():
            browser_entry["exists"] = True
            browser_entry.update(_dir_stats(downloads))
    except PermissionError:
        browser_entry["needs_full_disk_access"] = not is_win
    any_needs_fda = any_needs_fda or bool(browser_entry["needs_full_disk_access"])
    sources.append(browser_entry)

    # 2. WeChat
    if is_win:
        wx_dirs = _find_windows_wechat_dirs(home)
        if wx_dirs:
            for p_str, is_v4 in wx_dirs:
                stats = _dir_stats(Path(p_str))
                sources.append(
                    {
                        "source_app": "wechat",
                        "label": "微信文件（4.x）" if is_v4 else "微信文件（经典版）",
                        "path": p_str,
                        "exists": True,
                        **stats,
                        "needs_full_disk_access": False,
                        "note": "微信接收的文档目录；移出后聊天记录内点开将提示文件不存在。",
                    }
                )
        else:
            sources.append(
                {
                    "source_app": "wechat",
                    "label": "微信文件",
                    "path": str(home / "Documents" / "WeChat Files"),
                    "exists": False,
                    "file_count": 0,
                    "total_size": 0,
                    "needs_full_disk_access": False,
                    "note": "未自动探测到微信文件目录（若修改过保存位置，请在设置中手动添加）。",
                }
            )
    else:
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
                any_needs_fda = any_needs_fda or bool(entry["needs_full_disk_access"])
                sources.append(entry)
        else:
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
            "note": (
                "飞书默认下载到「下载」文件夹（Downloads），如修改过请在设置里手动添加并指定来源为「飞书」。"
                if is_win
                else "飞书默认下载到 ~/Downloads，如修改过请在设置里手动添加并指定来源为「飞书」。"
            ),
        }
    )

    return {
        "sources": sources,
        "needs_full_disk_access": False if is_win else any_needs_fda,
    }
