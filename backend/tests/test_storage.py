from __future__ import annotations

from filemind.db import connect, init_db
from filemind.indexer import index_root
from filemind.storage import get_storage_summary


def test_storage_duplicate_groups(tmp_path, isolated_home):
    conn = init_db(connect())
    try:
        work = tmp_path / "work"
        work.mkdir()
        dl = tmp_path / "downloads"
        dl.mkdir()
        (work / "a.txt").write_text("SAME_CONTENT_123456", encoding="utf-8")
        (dl / "b.txt").write_text("SAME_CONTENT_123456", encoding="utf-8")
        (dl / "installer.dmg").write_bytes(b"X" * 1024)

        r_w = conn.execute(
            "INSERT INTO roots (path, kind, label, online) VALUES (?, 'work', '工作', 1)",
            (str(work),),
        ).lastrowid
        r_s = conn.execute(
            "INSERT INTO roots (path, kind, label, source_app, online) VALUES (?, 'source', '浏览器', 'browser', 1)",
            (str(dl),),
        ).lastrowid
        conn.commit()
        index_root(conn, r_w)
        index_root(conn, r_s)

        summary = get_storage_summary(conn)
        assert summary["file_count"] == 3
        assert summary["duplicate_group_count"] == 1
        assert len(summary["duplicates"][0]["files"]) == 2
        assert summary["total_wasted_size"] == len("SAME_CONTENT_123456")
        assert any(f["name"] == "installer.dmg" for f in summary["installer_archives"])
    finally:
        conn.close()
