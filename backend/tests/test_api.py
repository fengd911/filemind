from __future__ import annotations

from fastapi.testclient import TestClient

from filemind.api import create_app


def test_api_health_and_search(tmp_path, isolated_home):
    app = create_app(start_workers=False)
    with TestClient(app) as client:
        r = client.get("/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"

        work = tmp_path / "work"
        work.mkdir()
        (work / "架构复盘.md").write_text("分布式检索与本地知识库选型", encoding="utf-8")

        # Add root
        ar = client.post(
            "/roots",
            json={"path": str(work), "kind": "work", "label": "工作目录"},
        )
        assert ar.status_code == 200

        # Index directly through app state for deterministic test
        from filemind.indexer import index_root

        state = app.state.filemind
        index_root(state.conn, ar.json()["id"], lock=state.db_lock)

        sr = client.get("/search", params={"q": "本地知识库"})
        assert sr.status_code == 200
        items = sr.json()
        assert len(items) == 1
        assert items[0]["name"] == "架构复盘.md"

        st = client.get("/storage/summary")
        assert st.status_code == 200
        assert st.json()["file_count"] == 1
