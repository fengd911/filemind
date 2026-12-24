from __future__ import annotations

from filemind.parser import extract_text


def test_parse_txt_and_md_and_csv(tmp_path):
    txt = tmp_path / "note.txt"
    txt.write_text("客户报价条款：首付 30%，尾款 70%。", encoding="utf-8")
    text, status = extract_text(txt)
    assert status == "ok"
    assert "报价条款" in text

    md = tmp_path / "plan.md"
    md.write_text("# 项目方案\n降低服务器成本复盘", encoding="utf-8")
    text, status = extract_text(md)
    assert status == "ok"
    assert "降低服务器成本" in text

    csv = tmp_path / "data.csv"
    csv.write_text("name,price\nplanA,100\n", encoding="utf-8")
    text, status = extract_text(csv)
    assert status == "ok"
    assert "planA" in text


def test_parse_gb18030_txt(tmp_path):
    f = tmp_path / "legacy.txt"
    f.write_bytes("历史合同摘要".encode("gb18030"))
    text, status = extract_text(f)
    assert status == "ok"
    assert "历史合同摘要" in text


def test_parse_invalid_pdf_does_not_crash(tmp_path):
    pdf = tmp_path / "broken.pdf"
    pdf.write_bytes(b"not a real pdf")
    text, status = extract_text(pdf)
    assert status in ("error", "skipped", "ok")
    assert isinstance(text, str)


def test_parse_unknown_ext_skipped(tmp_path):
    bin_file = tmp_path / "archive.bin"
    bin_file.write_bytes(b"\x00\x01\x02")
    text, status = extract_text(bin_file)
    assert status == "skipped"
    assert text == ""
