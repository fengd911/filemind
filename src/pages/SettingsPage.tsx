import { useEffect, useState } from "react";
import { open as openDialog } from "@tauri-apps/plugin-dialog";
import {
  api,
  DetectedSource,
  RootInfo,
  RootKind,
  Settings,
  SourceApp,
  StatusResponse,
} from "../api";
import { formatBytes, formatTime, sourceLabel } from "../utils";

async function pickDirectory(): Promise<string | null> {
  try {
    const selected = await openDialog({ directory: true, multiple: false });
    if (typeof selected === "string") return selected;
    return null;
  } catch {
    return null;
  }
}

export function SettingsPage({ onConfigured }: { onConfigured?: () => void }) {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [status, setStatus] = useState<StatusResponse | null>(null);
  const [detected, setDetected] = useState<DetectedSource[]>([]);
  const [needsFda, setNeedsFda] = useState(false);

  const [newPath, setNewPath] = useState("");
  const [newKind, setNewKind] = useState<RootKind>("source");
  const [newLabel, setNewLabel] = useState("");
  const [newSourceApp, setNewSourceApp] = useState<SourceApp>("browser");
  const [err, setErr] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);

  async function refresh() {
    try {
      const [s, st, det] = await Promise.all([
        api.getSettings(),
        api.status(),
        api.detectSources(),
      ]);
      setSettings(s);
      setStatus(st);
      setDetected(det.sources);
      setNeedsFda(det.needs_full_disk_access);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "加载设置失败");
    }
  }

  useEffect(() => {
    refresh();
  }, []);

  useEffect(() => {
    if (!status?.indexing) return;
    const t = setInterval(async () => {
      try {
        setStatus(await api.status());
      } catch {
        // ignore poll failure
      }
    }, 1000);
    return () => clearInterval(t);
  }, [status?.indexing]);

  async function chooseWorkDir() {
    if (!settings) return;
    const picked = await pickDirectory();
    if (!picked) return;
    setErr(null);
    const saved = await api.updateSettings({ ...settings, work_dir: picked });
    setSettings(saved);
    setMsg(`已设置工作文件夹：${picked}`);
    onConfigured?.();
    await refresh();
  }

  async function handleAddRoot(
    path: string,
    kind: RootKind,
    label?: string,
    source_app?: SourceApp | null
  ) {
    if (!path.trim()) return;
    setErr(null);
    try {
      await api.addRoot({
        path: path.trim(),
        kind,
        label: label?.trim() || undefined,
        source_app: kind === "source" ? source_app ?? "browser" : null,
      });
      setNewPath("");
      setNewLabel("");
      setMsg("已添加目录，可点击「重建索引」开始扫描");
      await refresh();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "添加目录失败");
    }
  }

  async function handleDeleteRoot(root: RootInfo) {
    setErr(null);
    await api.deleteRoot(root.id);
    await refresh();
  }

  async function handleReindex() {
    setErr(null);
    setMsg(null);
    await api.reindex();
    setStatus(await api.status());
  }

  return (
    <div className="page">
      <div className="page-header">
        <h1 data-code="MODULE 04 · CONFIG">设置与目录管理</h1>
        <button
          className="btn btn-primary"
          onClick={handleReindex}
          disabled={Boolean(status?.indexing)}
        >
          {status?.indexing ? "正在重建索引…" : "重建索引"}
        </button>
      </div>

      {err && <div className="banner-error">{err}</div>}
      {msg && <div className="banner-warn">{msg}</div>}

      {needsFda && (
        <div className="banner-warn">
          <strong>需要完全磁盘访问权限：</strong>无法读取部分软件（如微信）的容器目录。
          请前往 <strong>系统设置 → 隐私与安全性 → 完全磁盘访问权限</strong>，勾选本程序（或终端）后刷新。
        </div>
      )}

      {status?.indexing && (
        <div className="banner-warn">
          正在扫描：{status.progress.current_root || "…"} · 已扫描 {status.progress.scanned} 个，已更新{" "}
          {status.progress.indexed} 个
        </div>
      )}

      <div className="card">
        <h2>1. 工作主文件夹</h2>
        <div className="row-inline">
          <input
            type="text"
            style={{ flex: 1 }}
            value={settings?.work_dir || ""}
            placeholder="尚未设置（首次使用请先选择）"
            readOnly
          />
          <button className="btn btn-primary" onClick={chooseWorkDir}>
            选择文件夹
          </button>
        </div>
        <p className="muted" style={{ marginBottom: 0, marginTop: 8 }}>
          对工作主文件夹保持无侵入索引；启用收件箱后，下载文件将归集到其下的 <code>00_Inbox/</code> 子目录。
        </p>
      </div>

      <div className="card">
        <h2>2. 已配置目录（工作 / 备份 / 下载来源）</h2>
        {!status || status.roots.length === 0 ? (
          <div className="muted" style={{ marginBottom: 12 }}>
            暂无已配置目录。
          </div>
        ) : (
          <table style={{ marginBottom: 14 }}>
            <thead>
              <tr>
                <th>名称</th>
                <th>类型</th>
                <th>来源</th>
                <th>状态</th>
                <th>文件数 / 占用</th>
                <th>路径</th>
                <th>最近扫描</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {status.roots.map((r) => (
                <tr key={r.id}>
                  <td>{r.label}</td>
                  <td>
                    <span className="badge">{sourceLabel(r.kind)}</span>
                  </td>
                  <td>{r.source_app ? sourceLabel(r.source_app) : "—"}</td>
                  <td>
                    <span className={`badge ${r.online ? "" : "badge-offline"}`}>
                      {r.online ? "在线" : "离线"}
                    </span>
                  </td>
                  <td style={{ whiteSpace: "nowrap" }}>
                    {r.file_count} / {formatBytes(r.total_size)}
                  </td>
                  <td className="path-cell">{r.path}</td>
                  <td style={{ whiteSpace: "nowrap" }}>{formatTime(r.last_scan_at)}</td>
                  <td>
                    <button
                      className="btn btn-sm btn-danger"
                      onClick={() => handleDeleteRoot(r)}
                    >
                      移除
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}

        <div className="row-inline">
          <select value={newKind} onChange={(e) => setNewKind(e.target.value as RootKind)}>
            <option value="source">下载来源目录</option>
            <option value="backup">备份盘目录（离线保留索引）</option>
            <option value="work">工作目录</option>
          </select>
          {newKind === "source" && (
            <select
              value={newSourceApp}
              onChange={(e) => setNewSourceApp(e.target.value as SourceApp)}
            >
              <option value="browser">浏览器</option>
              <option value="wechat">微信</option>
              <option value="feishu">飞书</option>
            </select>
          )}
          <input
            type="text"
            placeholder="目录标签（可选）"
            style={{ width: 140 }}
            value={newLabel}
            onChange={(e) => setNewLabel(e.target.value)}
          />
          <input
            type="text"
            placeholder="目录绝对路径"
            style={{ flex: 1, minWidth: 200 }}
            value={newPath}
            onChange={(e) => setNewPath(e.target.value)}
          />
          <button
            className="btn"
            onClick={async () => {
              const p = await pickDirectory();
              if (p) setNewPath(p);
            }}
          >
            浏览
          </button>
          <button
            className="btn btn-primary"
            onClick={() => handleAddRoot(newPath, newKind, newLabel, newSourceApp)}
          >
            添加
          </button>
        </div>
      </div>

      <div className="card">
        <h2>3. 自动探测的下载来源（浏览器 / 微信 / 飞书）</h2>
        <table>
          <thead>
            <tr>
              <th>来源</th>
              <th>状态</th>
              <th>文件数 / 占用</th>
              <th>路径与说明</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {detected.map((d, i) => (
              <tr key={i}>
                <td>
                  <strong>{d.label}</strong>
                </td>
                <td>
                  {d.needs_full_disk_access ? (
                    <span className="badge badge-warn">需授权</span>
                  ) : d.exists ? (
                    <span className="badge">已发现</span>
                  ) : (
                    <span className="badge badge-offline">未发现</span>
                  )}
                </td>
                <td style={{ whiteSpace: "nowrap" }}>
                  {d.exists
                    ? `${d.file_count}${d.truncated ? "+" : ""} / ${formatBytes(d.total_size)}`
                    : "—"}
                </td>
                <td className="path-cell">
                  <div>{d.path}</div>
                  <div>{d.note}</div>
                </td>
                <td>
                  {d.exists && (
                    <button
                      className="btn btn-sm"
                      onClick={() =>
                        handleAddRoot(d.path, "source", d.label, d.source_app)
                      }
                    >
                      一键添加
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
