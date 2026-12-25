from __future__ import annotations

import sys

from filemind import config, indexer, sources


def test_get_app_home_windows_uses_localappdata(tmp_path, monkeypatch):
    monkeypatch.delenv("FILEMIND_HOME", raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LocalAppData"))
    home = config.get_app_home()
    assert home == tmp_path / "LocalAppData" / "FileMind"
    assert home.exists()


def test_detect_sources_windows_no_fda(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sources.Path, "home", classmethod(lambda cls: tmp_path))
    dl = tmp_path / "Downloads"
    dl.mkdir()
    wx = tmp_path / "Documents" / "WeChat Files" / "wxid_demo" / "FileStorage" / "File"
    wx.mkdir(parents=True)
    (wx / "test.pdf").write_bytes(b"hello")

    res = sources.detect_sources()
    assert res["needs_full_disk_access"] is False
    apps = {s["source_app"] for s in res["sources"]}
    assert {"browser", "wechat", "feishu"} <= apps
    wx_entries = [s for s in res["sources"] if s["source_app"] == "wechat"]
    assert any(e["exists"] and e["file_count"] == 1 for e in wx_entries)


def test_battery_throttle_windows_does_not_crash(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(indexer, "_battery_cache", (0.0, False))
    assert indexer.should_throttle_for_battery(True) is False
