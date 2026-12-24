"""Safe, paginated in-app document preview engine."""

from __future__ import annotations

import csv
import mimetypes
import sqlite3
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .config import load_settings

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".bmp"}
MARKDOWN_EXTS = {".md", ".markdown"}
CODE_LANG_MAP = {
    ".txt": "plaintext",
    ".log": "plaintext",
    ".json": "json",
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".java": "java",
    ".go": "go",
    ".rs": "rust",
    ".c": "c",
    ".cpp": "cpp",
    ".h": "c",
    ".html": "xml",
    ".htm": "xml",
    ".xml": "xml",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "ini",
    ".ini": "ini",
    ".conf": "ini",
    ".sh": "bash",
    ".sql": "sql",
    ".css": "css",
}


def _is_inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def assert_path_in_roots(conn: sqlite3.Connection, raw_path: str) -> Path:
    """Ensure requested path resides inside a registered root or work_dir (prevents traversal)."""
    if not raw_path or not raw_path.strip():
        raise PermissionError("路径不能为空")
    target = Path(raw_path).expanduser().resolve()

    allowed_roots: list[Path] = []
    for row in conn.execute("SELECT path FROM roots").fetchall():
        allowed_roots.append(Path(row["path"]).expanduser())

    settings = load_settings()
    if settings.work_dir:
        allowed_roots.append(Path(settings.work_dir).expanduser())

    if not allowed_roots:
        raise PermissionError("尚未配置任何授权目录")

    for root in allowed_roots:
        if _is_inside(target, root):
            return target

    raise PermissionError("无权预览未登记目录中的文件")


def _offline_snapshot(conn: sqlite3.Connection, raw_path: str) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT f.name, f.path, f.ext, f.size, r.label AS root_label,
               COALESCE(ft.text, '') AS text
          FROM files f
          JOIN roots r ON r.id = f.root_id
          LEFT JOIN file_text ft ON ft.file_id = f.id
         WHERE f.path = ?
        """,
        (raw_path,),
    ).fetchone()
    if row is not None:
        return {
            "kind": "offline_snapshot",
            "name": row["name"],
            "path": row["path"],
            "ext": row["ext"],
            "size": row["size"],
            "root_label": row["root_label"],
            "text": row["text"],
        }
    return {
        "kind": "offline_snapshot",
        "name": Path(raw_path).name,
        "path": raw_path,
        "ext": Path(raw_path).suffix.lower(),
        "size": 0,
        "root_label": "离线存储",
        "text": "",
    }


def _read_text_chunk(path: Path, offset: int, limit: int) -> dict[str, Any]:
    total = path.stat().st_size
    safe_offset = max(0, min(offset, total))
    with path.open("rb") as fh:
        fh.seek(safe_offset)
        raw = fh.read(limit)
    text = None
    for enc in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw.decode("utf-8", errors="ignore")
    next_offset = safe_offset + len(raw)
    return {
        "text": text,
        "offset": safe_offset,
        "next_offset": next_offset,
        "total_size": total,
        "has_more": next_offset < total,
    }


def _preview_xlsx(
    path: Path, sheet: str | None, row_offset: int, row_limit: int, col_limit: int
) -> dict[str, Any]:
    from openpyxl import load_workbook

    wb = load_workbook(filename=str(path), read_only=True, data_only=True)
    try:
        sheets = list(wb.sheetnames)
        active_sheet = sheet if (sheet and sheet in sheets) else (sheets[0] if sheets else "")
        rows: list[list[str]] = []
        has_more = False
        if active_sheet:
            ws = wb[active_sheet]
            start = max(0, row_offset)
            end = start + row_limit
            for r_idx, row in enumerate(
                ws.iter_rows(max_row=end + 1, max_col=col_limit, values_only=True)
            ):
                if r_idx < start:
                    continue
                if r_idx >= end:
                    has_more = True
                    break
                rows.append(["" if c is None else str(c) for c in row])
        return {
            "kind": "table",
            "name": path.name,
            "path": str(path),
            "sheets": sheets,
            "active_sheet": active_sheet,
            "rows": rows,
            "row_offset": max(0, row_offset),
            "row_limit": row_limit,
            "col_limit": col_limit,
            "has_more": has_more,
        }
    finally:
        wb.close()


def _preview_csv(
    path: Path, row_offset: int, row_limit: int, col_limit: int
) -> dict[str, Any]:
    delim = "\t" if path.suffix.lower() == ".tsv" else ","
    start = max(0, row_offset)
    end = start + row_limit
    rows: list[list[str]] = []
    has_more = False

    def _read_with(enc: str) -> None:
        nonlocal rows, has_more
        rows = []
        has_more = False
        with path.open("r", encoding=enc, newline="") as fh:
            reader = csv.reader(fh, delimiter=delim)
            for r_idx, row in enumerate(reader):
                if r_idx < start:
                    continue
                if r_idx >= end:
                    has_more = True
                    break
                rows.append(row[:col_limit])

    try:
        _read_with("utf-8-sig")
    except UnicodeDecodeError:
        _read_with("gb18030")

    return {
        "kind": "table",
        "name": path.name,
        "path": str(path),
        "sheets": [path.name],
        "active_sheet": path.name,
        "rows": rows,
        "row_offset": start,
        "row_limit": row_limit,
        "col_limit": col_limit,
        "has_more": has_more,
    }


def _preview_pptx(path: Path) -> dict[str, Any]:
    from pptx import Presentation

    prs = Presentation(str(path))
    slides: list[dict[str, Any]] = []
    for idx, slide in enumerate(prs.slides, start=1):
        title = ""
        bullets: list[str] = []
        if slide.shapes.title is not None:
            try:
                title = (slide.shapes.title.text or "").strip()
            except Exception:
                title = ""
        for shape in slide.shapes:
            if shape == slide.shapes.title:
                continue
            if getattr(shape, "has_text_frame", False):
                for p in shape.text_frame.paragraphs:
                    t = (p.text or "").strip()
                    if t:
                        bullets.append(t)
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    line = " | ".join(c.text.strip() for c in row.cells if c.text.strip())
                    if line:
                        bullets.append(line)
        notes = ""
        if getattr(slide, "has_notes_slide", False):
            try:
                notes = (slide.notes_slide.notes_text_frame.text or "").strip()
            except Exception:
                notes = ""
        slides.append(
            {
                "index": idx,
                "title": title or f"第 {idx} 页",
                "bullets": bullets,
                "notes": notes,
            }
        )
    return {
        "kind": "slides",
        "name": path.name,
        "path": str(path),
        "slide_count": len(slides),
        "slides": slides,
    }


def _preview_zip(path: Path, max_entries: int = 500) -> dict[str, Any]:
    with zipfile.ZipFile(str(path), "r") as zf:
        infos = zf.infolist()
        entries = [
            {
                "name": info.filename,
                "size": info.file_size,
                "is_dir": info.is_dir(),
            }
            for info in infos[:max_entries]
        ]
        return {
            "kind": "archive",
            "name": path.name,
            "path": str(path),
            "entries": entries,
            "total_entries": len(infos),
            "truncated": len(infos) > max_entries,
        }


def guess_media_type(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".pdf":
        return "application/pdf"
    if ext == ".svg":
        return "image/svg+xml"
    mime, _ = mimetypes.guess_type(str(path))
    return mime or "application/octet-stream"


def build_preview(
    conn: sqlite3.Connection,
    raw_path: str,
    *,
    sheet: str | None = None,
    row_offset: int = 0,
    row_limit: int = 500,
    col_limit: int = 50,
    text_offset: int = 0,
    text_limit: int = 204_800,
) -> dict[str, Any]:
    target = assert_path_in_roots(conn, raw_path)

    if not target.exists() or not target.is_file():
        return _offline_snapshot(conn, raw_path)

    ext = target.suffix.lower()
    size = target.stat().st_size
    encoded = quote(str(target), safe="")

    if ext == ".pdf":
        return {
            "kind": "pdf",
            "name": target.name,
            "path": str(target),
            "size": size,
            "raw_url": f"/preview/raw?path={encoded}",
        }

    if ext == ".docx":
        import mammoth

        with target.open("rb") as fh:
            res = mammoth.convert_to_html(fh)
        return {
            "kind": "html",
            "name": target.name,
            "path": str(target),
            "size": size,
            "html": res.value or "",
        }

    if ext == ".xlsx":
        return _preview_xlsx(target, sheet, row_offset, row_limit, col_limit)

    if ext in (".csv", ".tsv"):
        return _preview_csv(target, row_offset, row_limit, col_limit)

    if ext == ".pptx":
        return _preview_pptx(target)

    if ext in MARKDOWN_EXTS:
        chunk = _read_text_chunk(target, text_offset, text_limit)
        return {
            "kind": "markdown",
            "name": target.name,
            "path": str(target),
            **chunk,
        }

    if ext in CODE_LANG_MAP:
        chunk = _read_text_chunk(target, text_offset, text_limit)
        return {
            "kind": "code",
            "name": target.name,
            "path": str(target),
            "language": CODE_LANG_MAP[ext],
            **chunk,
        }

    if ext in IMAGE_EXTS:
        return {
            "kind": "image",
            "name": target.name,
            "path": str(target),
            "size": size,
            "ext": ext,
            "raw_url": f"/preview/raw?path={encoded}",
        }

    if ext == ".zip":
        return _preview_zip(target)

    return {
        "kind": "unsupported",
        "name": target.name,
        "path": str(target),
        "ext": ext,
        "size": size,
        "can_quicklook": True,
    }
