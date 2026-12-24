from __future__ import annotations

import shutil

from filemind.db import connect, init_db
from filemind.indexer import index_root, search_files


def test_chinese_search_delete_and_offline_root(tmp_path, isolated_home):
    conn = init_db(connect())
    try:
        work = tmp_path / "work"
        work.mkdir()
        f1 = work / "客户方案.md"
        f1.write_text("本方案包含详细的报价条款与交付周期。", encoding="utf-8")
        f2 = work / "temp.txt"
        f2.write_text("临时备忘录内容", encoding="utf-8")

        backup = tmp_path / "backup_disk"
        backup.mkdir()
        fb = backup / "2024归档合同.txt"
        fb.write_text("旧年度客户报价条款备份文档", encoding="utf-8")

        r_work = conn.execute(
            "INSERT INTO roots (path, kind, label, online) VALUES (?, 'work', '工作盘', 1)",
            (str(work),),
        ).lastrowid
        r_backup = conn.execute(
            "INSERT INTO roots (path, kind, label, online) VALUES (?, 'backup', '2024备份盘', 1)",
            (str(backup),),
        ).lastrowid
        conn.commit()

        index_root(conn, r_work)
        index_root(conn, r_backup)

        # Chinese compound and individual terms
        res_all = search_files(conn, q="报价条款")
        names = {r["name"] for r in res_all}
        assert "客户方案.md" in names
        assert "2024归档合同.txt" in names

        res_part1 = search_files(conn, q="报价")
        assert {r["name"] for r in res_part1} >= {"客户方案.md", "2024归档合同.txt"}

        res_part2 = search_files(conn, q="条款")
        assert {r["name"] for r in res_part2} >= {"客户方案.md", "2024归档合同.txt"}

        # Deleting a file removes it on reindex
        f2.unlink()
        index_root(conn, r_work)
        assert search_files(conn, q="临时备忘录") == []

        # Removing backup root directory marks online=0 but preserves index
        shutil.rmtree(backup)
        res = index_root(conn, r_backup)
        assert res["online"] is False

        with_offline = search_files(conn, q="报价条款", include_offline=True)
        offline_hit = [r for r in with_offline if r["name"] == "2024归档合同.txt"]
        assert len(offline_hit) == 1
        assert offline_hit[0]["online"] == 0
        assert offline_hit[0]["root_label"] == "2024备份盘"

        without_offline = search_files(conn, q="报价条款", include_offline=False)
        assert all(r["name"] != "2024归档合同.txt" for r in without_offline)
    finally:
        conn.close()
