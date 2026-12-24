from __future__ import annotations

import zipfile

from docx import Document
from fastapi.testclient import TestClient
from openpyxl import Workbook
from pptx import Presentation

from filemind.api import create_app
from filemind.indexer import index_root


def test_preview_formats_pagination_offline_and_traversal(tmp_path, isolated_home):
    work = tmp_path / "work"
    work.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("do not leak", encoding="utf-8")

    # DOCX
    docx_path = work / "sample.docx"
    doc = Document()
    doc.add_heading("合同标题", level=1)
    doc.add_paragraph("首付款 30%")
    doc.save(str(docx_path))

    # XLSX (600 rows to verify 500-row cap)
    xlsx_path = work / "data.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "Sales"
    for i in range(600):
        ws.append([f"row-{i}", i * 10])
    wb.save(str(xlsx_path))
    wb.close()

    # PPTX
    pptx_path = work / "deck.pptx"
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[0])
    slide.shapes.title.text = "项目汇报"
    slide.notes_slide.notes_text_frame.text = "备注内容"
    prs.save(str(pptx_path))

    # ZIP
    zip_path = work / "pack.zip"
    with zipfile.ZipFile(str(zip_path), "w") as zf:
        zf.writestr("a/hello.txt", "hi")

    # Markdown & JSON
    md_path = work / "readme.md"
    md_path.write_text("# 标题\n正文内容", encoding="utf-8")
    json_path = work / "cfg.json"
    json_path.write_text('{"a": 1}', encoding="utf-8")

    app = create_app(start_workers=False)
    with TestClient(app) as client:
        ar = client.post("/roots", json={"path": str(work), "kind": "work", "label": "工作"})
        assert ar.status_code == 200
        state = app.state.filemind
        index_root(state.conn, ar.json()["id"], lock=state.db_lock)

        # Traversal blocked (403)
        r403 = client.get("/preview", params={"path": str(outside)})
        assert r403.status_code == 403

        # DOCX HTML
        r_docx = client.get("/preview", params={"path": str(docx_path)})
        assert r_docx.status_code == 200
        assert r_docx.json()["kind"] == "html"
        assert "合同标题" in r_docx.json()["html"]

        # XLSX pagination cap at 500
        r_xlsx = client.get("/preview", params={"path": str(xlsx_path)})
        assert r_xlsx.status_code == 200
        data_x = r_xlsx.json()
        assert data_x["kind"] == "table"
        assert len(data_x["rows"]) == 500
        assert data_x["has_more"] is True

        # Page 2
        r_xlsx2 = client.get("/preview", params={"path": str(xlsx_path), "row_offset": 500})
        assert len(r_xlsx2.json()["rows"]) == 100
        assert r_xlsx2.json()["has_more"] is False

        # PPTX slides
        r_pptx = client.get("/preview", params={"path": str(pptx_path)})
        assert r_pptx.status_code == 200
        assert r_pptx.json()["kind"] == "slides"
        assert r_pptx.json()["slides"][0]["title"] == "项目汇报"
        assert r_pptx.json()["slides"][0]["notes"] == "备注内容"

        # ZIP archive listing
        r_zip = client.get("/preview", params={"path": str(zip_path)})
        assert r_zip.status_code == 200
        assert r_zip.json()["kind"] == "archive"
        assert r_zip.json()["entries"][0]["name"] == "a/hello.txt"

        # Markdown & JSON
        assert client.get("/preview", params={"path": str(md_path)}).json()["kind"] == "markdown"
        assert client.get("/preview", params={"path": str(json_path)}).json()["language"] == "json"

        # Offline snapshot fallback
        md_path.unlink()
        r_off = client.get("/preview", params={"path": str(md_path)})
        assert r_off.status_code == 200
        assert r_off.json()["kind"] == "offline_snapshot"
        assert "正文内容" in r_off.json()["text"]
