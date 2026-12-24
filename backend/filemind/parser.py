"""Lightweight document text extraction and Chinese tokenization utilities."""

from __future__ import annotations

import logging
import re
from pathlib import Path

import jieba

logger = logging.getLogger(__name__)

MAX_PARSE_BYTES = 50 * 1024 * 1024  # 50 MB
MAX_PREVIEW_CHARS_ONLINE = 8_000
MAX_PREVIEW_CHARS_OFFLINE = 20_000
MAX_PREVIEW_CHARS = MAX_PREVIEW_CHARS_OFFLINE  # backward compatibility
MAX_CONTENT_CHARS = 500_000
MAX_XLSX_ROWS_PER_SHEET = 2_000
MAX_XLSX_COLS_PER_SHEET = 100

TEXT_EXTS = {
    ".txt",
    ".md",
    ".markdown",
    ".csv",
    ".tsv",
    ".json",
    ".py",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".java",
    ".go",
    ".rs",
    ".c",
    ".cpp",
    ".h",
    ".html",
    ".htm",
    ".xml",
    ".yaml",
    ".yml",
    ".toml",
    ".log",
    ".sh",
    ".sql",
    ".ini",
    ".conf",
    ".css",
}

OFFICE_EXTS = {".docx", ".xlsx", ".pptx", ".pdf"}

_jieba_loaded = False

_CJK_SPACE_RE = re.compile(
    r"(?<=[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef])\s+(?=[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef])"
)
_MULTI_SPACE_RE = re.compile(r"\s+")


def preload_jieba() -> None:
    global _jieba_loaded
    if not _jieba_loaded:
        jieba.setLogLevel(logging.WARNING)
        jieba.initialize()
        _jieba_loaded = True


def tokenize(text: str) -> str:
    """Tokenize mixed Chinese/English text for SQLite FTS5 indexing."""
    if not text:
        return ""
    preload_jieba()
    tokens = [tok.strip().lower() for tok in jieba.cut_for_search(text)]
    return " ".join(t for t in tokens if t and not t.isspace())


def tokenize_query(text: str) -> str:
    """Tokenize search query using accurate segmentation for better recall."""
    if not text:
        return ""
    preload_jieba()
    tokens = [tok.strip().lower() for tok in jieba.cut(text, cut_all=False)]
    return " ".join(t for t in tokens if t and not t.isspace())


def compact_snippet(text: str) -> str:
    """Collapse extra spaces inserted between CJK characters during tokenization."""
    if not text:
        return ""
    text = _MULTI_SPACE_RE.sub(" ", text).strip()
    prev = None
    while prev != text:
        prev = text
        text = _CJK_SPACE_RE.sub("", text)
    return text


def _read_plain_text(path: Path) -> str:
    data = path.read_bytes()
    for enc in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="ignore")


def _extract_pdf(path: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception:
            return ""
    chunks: list[str] = []
    total = 0
    for page in reader.pages:
        try:
            t = page.extract_text() or ""
        except Exception:
            t = ""
        if t:
            chunks.append(t)
            total += len(t)
            if total >= MAX_CONTENT_CHARS:
                break
    return "\n".join(chunks)[:MAX_CONTENT_CHARS]


def _extract_docx(path: Path) -> str:
    from docx import Document

    doc = Document(str(path))
    parts: list[str] = []
    total = 0
    for p in doc.paragraphs:
        t = p.text.strip()
        if t:
            parts.append(t)
            total += len(t)
            if total >= MAX_CONTENT_CHARS:
                return "\n".join(parts)[:MAX_CONTENT_CHARS]
    for table in doc.tables:
        for row in table.rows:
            line = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
            if line:
                parts.append(line)
                total += len(line)
                if total >= MAX_CONTENT_CHARS:
                    return "\n".join(parts)[:MAX_CONTENT_CHARS]
    return "\n".join(parts)[:MAX_CONTENT_CHARS]


def _extract_xlsx(path: Path) -> str:
    from openpyxl import load_workbook

    wb = load_workbook(filename=str(path), read_only=True, data_only=True)
    parts: list[str] = []
    total = 0
    try:
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            parts.append(f"[Sheet: {sheet_name}]")
            row_count = 0
            for row in ws.iter_rows(
                max_row=MAX_XLSX_ROWS_PER_SHEET,
                max_col=MAX_XLSX_COLS_PER_SHEET,
                values_only=True,
            ):
                cells = [str(c).strip() for c in row if c is not None and str(c).strip()]
                if cells:
                    line = " | ".join(cells)
                    parts.append(line)
                    total += len(line)
                    if total >= MAX_CONTENT_CHARS:
                        return "\n".join(parts)[:MAX_CONTENT_CHARS]
                row_count += 1
                if row_count >= MAX_XLSX_ROWS_PER_SHEET:
                    break
    finally:
        wb.close()
    return "\n".join(parts)[:MAX_CONTENT_CHARS]


def _extract_pptx(path: Path) -> str:
    from pptx import Presentation

    prs = Presentation(str(path))
    parts: list[str] = []
    total = 0
    for idx, slide in enumerate(prs.slides, start=1):
        slide_lines: list[str] = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False):
                txt = (shape.text_frame.text or "").strip()
                if txt:
                    slide_lines.append(txt)
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    line = " | ".join(c.text.strip() for c in row.cells if c.text.strip())
                    if line:
                        slide_lines.append(line)
        if getattr(slide, "has_notes_slide", False):
            try:
                notes_text = (slide.notes_slide.notes_text_frame.text or "").strip()
                if notes_text:
                    slide_lines.append(notes_text)
            except Exception:
                pass
        if slide_lines:
            block = f"[Slide {idx}]\n" + "\n".join(slide_lines)
            parts.append(block)
            total += len(block)
            if total >= MAX_CONTENT_CHARS:
                break
    return "\n".join(parts)[:MAX_CONTENT_CHARS]


def extract_text(path: Path, size: int | None = None) -> tuple[str, str]:
    """Return (text, parse_status) where parse_status is ok | skipped | error."""
    try:
        file_size = size if size is not None else path.stat().st_size
    except OSError:
        return "", "error"

    ext = path.suffix.lower()
    if file_size > MAX_PARSE_BYTES:
        return "", "skipped"

    if ext in TEXT_EXTS:
        try:
            text = _read_plain_text(path)
            return text[:MAX_CONTENT_CHARS], "ok"
        except Exception as exc:
            logger.debug("Plain text parse failed for %s: %s", path, exc)
            return "", "error"

    if ext in OFFICE_EXTS:
        try:
            if ext == ".pdf":
                return _extract_pdf(path), "ok"
            if ext == ".docx":
                return _extract_docx(path), "ok"
            if ext == ".xlsx":
                return _extract_xlsx(path), "ok"
            if ext == ".pptx":
                return _extract_pptx(path), "ok"
        except Exception as exc:
            logger.debug("Office/PDF parse failed for %s: %s", path, exc)
            return "", "error"

    return "", "skipped"
