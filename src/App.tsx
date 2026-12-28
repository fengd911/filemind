import { useEffect, useState } from "react";
import { listen } from "@tauri-apps/api/event";
import { api } from "./api";
import logoUrl from "./assets/logo.svg";
import { IconInbox, IconSearch, IconSettings, IconStorage } from "./components/Icons";
import { clearPreviewCache } from "./components/PreviewPane";
import { InboxPage } from "./pages/InboxPage";
import { SearchPage } from "./pages/SearchPage";
import { SettingsPage } from "./pages/SettingsPage";
import { StoragePage } from "./pages/StoragePage";
import { isMac } from "./utils";

type Tab = "search" | "inbox" | "storage" | "settings";

const NAV: { id: Tab; label: string; code: string; Icon: typeof IconSearch }[] = [
  { id: "search", label: "检索", code: "01", Icon: IconSearch },
  { id: "inbox", label: "收件箱", code: "02", Icon: IconInbox },
  { id: "storage", label: "空间", code: "03", Icon: IconStorage },
  { id: "settings", label: "设置", code: "04", Icon: IconSettings },
];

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
        <div className="boot-orb">
          <span className="boot-ring r1" />
          <span className="boot-ring r2" />
          <img src={logoUrl} alt="FileMind" className="boot-logo" />
        </div>
        <div className="boot-title">FileMind</div>
        <div className="boot-sub">
          <span className="pulse-dot" /> 正在启动本地检索引擎…
        </div>
        {bootError && (
          <div className="banner-error" style={{ maxWidth: 440, marginTop: 12 }}>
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
          <img src={logoUrl} alt="" className="brand-logo" />
          <div>
            <div className="brand-name">FileMind</div>
            <div className="brand-tag">LOCAL · KNOWLEDGE · OS</div>
          </div>
        </div>

        <nav className="nav">
          {NAV.map(({ id, label, code, Icon }) => (
            <button
              key={id}
              className={`nav-btn ${tab === id ? "active" : ""}`}
              onClick={() => setTab(id)}
            >
              <Icon size={18} />
              <span className="nav-label">{label}</span>
              <span className="nav-code">{code}</span>
            </button>
          ))}
        </nav>

        <div className="sidebar-footer">
          <div className="sys-row">
            <span className="pulse-dot" />
            <span>引擎在线</span>
            <span className="sys-ver">v0.3.0</span>
          </div>
          <div className="sys-row muted-row">
            全局唤起 <kbd>{isMac ? "⌥" : "Alt"}</kbd>
            <kbd>Space</kbd>
          </div>
        </div>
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
