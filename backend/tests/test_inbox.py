from __future__ import annotations

import os
import time
from datetime import datetime

from filemind import inbox
from filemind.config import Settings
from filemind.db import connect, init_db
from filemind.indexer import index_root


def _set_old_mtime(path, hours_ago: float) -> float:
    ts = time.time() - hours_ago * 3600
    os.utime(path, (ts, ts))
    return ts


def test_inbox_rules_move_collision_dedupe_and_restore(tmp_path, isolated_home, monkeypatch):
    trashed: list[str] = []
    monkeypatch.setattr(inbox, "send2trash", lambda p: trashed.append(str(p)))

    work = tmp_path / "work"
    work.mkdir()
    wechat = tmp_path / "wechat_files"
    wechat.mkdir()

    # Existing file in work dir for dedupe test
    existing_same = work / "already_saved.txt"
    existing_same.write_text("DUPLICATE_CONTENT_ABC", encoding="utf-8")

    # 1. Incomplete download -> skip
    incomplete = wechat / "video.crdownload"
    incomplete.write_text("partial", encoding="utf-8")
    _set_old_mtime(incomplete, 48)

    # 2. Too recent (<24h) -> skip
    recent = wechat / "recent.txt"
    recent.write_text("just arrived", encoding="utf-8")
    _set_old_mtime(recent, 2)

    # 3. Normal eligible file -> move
    normal = wechat / "合同.txt"
    normal.write_text("正式合同内容", encoding="utf-8")
    normal_mtime = _set_old_mtime(normal, 48)
    expected_month = datetime.fromtimestamp(normal_mtime).strftime("%Y-%m")

    # Pre-create same name in destination to verify collision numbering
    dest_dir = work / "00_Inbox" / "微信" / expected_month
    dest_dir.mkdir(parents=True)
    collision = dest_dir / "合同.txt"
    collision.write_text("不同内容避免覆盖", encoding="utf-8")

    # 4. Duplicate hash of existing_same -> send2trash
    dup_src = wechat / "dup_copy.txt"
    dup_src.write_text("DUPLICATE_CONTENT_ABC", encoding="utf-8")
    _set_old_mtime(dup_src, 48)

    conn = init_db(connect())
    try:
        r_work = conn.execute(
            "INSERT INTO roots (path, kind, label, online) VALUES (?, 'work', '工作', 1)",
            (str(work),),
        ).lastrowid
        r_wx = conn.execute(
            "INSERT INTO roots (path, kind, label, source_app, online) VALUES (?, 'source', '微信', 'wechat', 1)",
            (str(wechat),),
        ).lastrowid
        conn.commit()
        index_root(conn, r_work)
        index_root(conn, r_wx)

        settings = Settings(
            work_dir=str(work),
            inbox_enabled=True,
            inbox_mode="move",
            delay_hours=24.0,
            inbox_risk_accepted=True,
            stability_wait_seconds=0.0,
        )

        # Run inbox (no real wait in test)
        result = inbox.run_inbox(conn, settings, stability_wait=0.0)
        assert result["ok"] is True
        assert result["moved"] == 1
        assert result["deduped"] == 1
        assert result["errors"] == 0

        # Incomplete and recent remain untouched
        assert incomplete.exists()
        assert recent.exists()

        # Moved file renamed with (1) due to collision
        moved_target = dest_dir / "合同 (1).txt"
        assert moved_target.exists()
        assert not normal.exists()
        assert collision.read_text(encoding="utf-8") == "不同内容避免覆盖"

        # Duplicate sent to monkeypatched trash
        assert str(dup_src) in trashed

        # Verify ops and restore the moved file
        ops = inbox.list_ops(conn)
        move_ops = [o for o in ops if o["action"] == "move"]
        assert len(move_ops) == 1
        restore_res = inbox.restore_op(conn, move_ops[0]["id"])
        assert restore_res["ok"] is True
        assert normal.exists()
        assert not moved_target.exists()
        assert normal.read_text(encoding="utf-8") == "正式合同内容"
    finally:
        conn.close()
