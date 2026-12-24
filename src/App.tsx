import { useEffect, useState } from "react";
import { listen } from "@tauri-apps/api/event";
import { api } from "./api";
import { clearPreviewCache } from "./components/PreviewPane";
import { InboxPage } from "./pages/InboxPage";
import { SearchPage } from "./pages/SearchPage";
import { SettingsPage } from "./pages/SettingsPage";
import { StoragePage } from "./pages/StoragePage";

type Tab = "search" | "inbox" | "storage" | "settings";

export function App() {
  const [ready, setReady] = useState(false);
  const [tab, setTab] = useState<Tab>("search");
  const [bootError, setBootError] = useState<string | null>(null);

  useEffect(() => {
    let unlisten: (() => void) | undefined;
    listen("filemind://hidden", () => {
      clearPreviewCache();
    })
      .then((fn) => {
        unlisten = fn;
      })
      .catch(() => {
        // non-tauri browser preview fallback
      });
    return () => {
      unlisten?.();
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    let attempts = 0;

    async function poll() {
      while (!cancelled) {
        try {
          await api.health();
          const settings = await api.getSettings();
          if (!cancelled) {
            if (!settings.work_dir) {
              setTab("settings");
            }
            setReady(true);
          }
          return;
        } catch {
          attempts += 1;
          if (attempts > 90 && !cancelled) {
            setBootError("后端服务启动超时，请检查 uv 与 Python 后端日志。");
          }
          await new Promise((r) => setTimeout(r, 400));
        }
      }
    }

    poll();
    return () => {
      cancelled = true;
    };
  }, []);

  if (!ready) {
    return (
      <div className="boot-screen">
        <div style={{ fontSize: 18, fontWeight: 700, color: "#1c2430" }}>
          FileMind
        </div>
        <div>正在启动本地检索服务…</div>
        {bootError && (
          <div className="banner-error" style={{ maxWidth: 420, marginTop: 12 }}>
            {bootError}
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          FileMind
          <small>本地检索 · 归集 · 空间看板</small>
        </div>
        <button
          className={`nav-btn ${tab === "search" ? "active" : ""}`}
          onClick={() => setTab("search")}
        >
          搜索
        </button>
        <button
          className={`nav-btn ${tab === "inbox" ? "active" : ""}`}
          onClick={() => setTab("inbox")}
        >
          收件箱
        </button>
        <button
          className={`nav-btn ${tab === "storage" ? "active" : ""}`}
          onClick={() => setTab("storage")}
        >
          空间
        </button>
        <button
          className={`nav-btn ${tab === "settings" ? "active" : ""}`}
          onClick={() => setTab("settings")}
        >
          设置
        </button>
        <div className="sidebar-footer">快捷键：Alt+Space</div>
      </aside>

      <main className="main-area">
        {tab === "search" && <SearchPage />}
        {tab === "inbox" && <InboxPage />}
        {tab === "storage" && <StoragePage />}
        {tab === "settings" && <SettingsPage />}
      </main>
    </div>
  );
}

export default App;
