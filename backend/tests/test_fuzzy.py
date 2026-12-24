from __future__ import annotations

from filemind.db import connect, init_db
from filemind.fuzzy import (
    build_name_keys,
    compute_name_match_indices,
    parse_query_syntax,
)
from filemind.indexer import index_root, record_file_open, search_files


def test_pinyin_polyphone_and_english_keys():
    full, abbr, _ = build_name_keys("报价条款.docx")
    assert "baojiatiaokuan" in full
    assert "bjtk" in abbr.split()

    _, cq_abbr, _ = build_name_keys("重庆项目.pdf")
    tokens = cq_abbr.split()
    assert "cqxm" in tokens
    assert "zqxm" in tokens

    _, _, en_abbr = build_name_keys("Q4_Sales_Report.xlsx")
    en_tokens = en_abbr.split()
    assert "q4sr" in en_tokens
    assert "qsr" in en_tokens


def test_match_indices_highlight():
    assert compute_name_match_indices("2025客户报价条款.docx", "bjtk") == [6, 7, 8, 9]
    assert compute_name_match_indices("Q4_Sales_Report.xlsx", "qsr") == [0, 3, 9]
    assert compute_name_match_indices("客户合同_2025.pdf", "kht25") == [0, 1, 3, 5, 8]
    assert compute_name_match_indices("客户合同_2025.pdf", "khht25") == [0, 1, 2, 3, 5, 8]


def test_parse_query_syntax():
    parsed = parse_query_syntax("ext:pdf from:wechat size:>1m 报价")
    assert parsed["ext"] == ".pdf"
    assert parsed["source_app"] == "wechat"
    assert parsed["min_size"] == 1024 * 1024
    assert parsed["q"] == "报价"

    off = parse_query_syntax("@offline 合同")
    assert off["only_offline"] is True
    assert off["q"] == "合同"


def test_fuzzy_search_ranking_duplicates_and_open_boost(tmp_path, isolated_home):
    conn = init_db(connect())
    try:
        work = tmp_path / "work"
        work.mkdir()
        backup = tmp_path / "backup"
        backup.mkdir()

        f_quote = work / "2025客户报价条款.txt"
        f_quote.write_text("报价细节", encoding="utf-8")

        f_cq = work / "重庆项目计划.txt"
        f_cq.write_text("里程碑", encoding="utf-8")

        f_en = work / "Q4_Sales_Report.txt"
        f_en.write_text("sales numbers", encoding="utf-8")

        f_dup_bak = backup / "2025客户报价条款_备份.txt"
        f_dup_bak.write_text("报价细节", encoding="utf-8")

        f_typo = work / "report_summary.txt"
        f_typo.write_text("annual review", encoding="utf-8")

        r_w = conn.execute(
            "INSERT INTO roots (path, kind, label, online) VALUES (?, 'work', '工作盘', 1)",
            (str(work),),
        ).lastrowid
        r_b = conn.execute(
            "INSERT INTO roots (path, kind, label, online) VALUES (?, 'backup', '备份盘', 1)",
            (str(backup),),
        ).lastrowid
        conn.commit()
        index_root(conn, r_w)
        index_root(conn, r_b)

        # Pinyin abbreviation
        res_bj = search_files(conn, q="bjtk", collapse_duplicates=True)
        assert res_bj
        assert res_bj[0]["name"] == "2025客户报价条款.txt"
        assert res_bj[0]["duplicate_count"] == 1
        assert res_bj[0]["name_match_indices"] == [6, 7, 8, 9]

        # Polyphone
        assert {r["name"] for r in search_files(conn, q="cqxm")} >= {"重庆项目计划.txt"}
        assert {r["name"] for r in search_files(conn, q="zqxm")} >= {"重庆项目计划.txt"}

        # English abbreviation
        assert search_files(conn, q="q4sr")[0]["name"] == "Q4_Sales_Report.txt"
        assert search_files(conn, q="qsr")[0]["name"] == "Q4_Sales_Report.txt"

        # Typo tolerance
        assert any(r["name"] == "report_summary.txt" for r in search_files(conn, q="repot"))

        # Record open boosts recent list
        record_file_open(conn, f_en)
        recent = search_files(conn, q="", mode="recent")
        assert recent[0]["name"] == "Q4_Sales_Report.txt"
    finally:
        conn.close()
