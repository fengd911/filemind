import { useEffect, useState } from "react";
import { api, InboxMode, InboxPreviewItem, OpRecord, Settings } from "../api";
import { formatBytes, formatTime, sourceLabel } from "../utils";

const ACTION_LABEL: Record<string, string> = {
  move: "移动归档",
  copy: "复制归档",
  dedupe_trash: "去重移入废纸篓",
  restore: "已还原",
  index_only: "仅索引",
};

export function InboxPage() {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [preview, setPreview] = useState<InboxPreviewItem[]>([]);
  const [ops, setOps] = useState<OpRecord[]>([]);
  const [showRiskModal, setShowRiskModal] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  async function refresh() {
    try {
      const [s, p, o] = await Promise.all([
        api.getSettings(),
        api.inboxPreview(),
        api.ops(),
      ]);
      setSettings(s);
      setPreview(p.items);
      setOps(o);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "加载收件箱失败");
    }
  }

  useEffect(() => {
    refresh();
  }, []);

  async function save(next: Settings) {
    setErr(null);
    const saved = await api.updateSettings(next);
    setSettings(saved);
    const p = await api.inboxPreview();
    setPreview(p.items);
  }

  async function handleToggle(checked: boolean) {
    if (!settings) return;
    if (checked && !settings.inbox_risk_accepted && settings.inbox_mode === "move") {
      setShowRiskModal(true);
      return;
    }
    await save({ ...settings, inbox_enabled: checked });
  }

  async function confirmRiskAndEnable() {
    if (!settings) return;
    setShowRiskModal(false);
    await save({
      ...settings,
      inbox_risk_accepted: true,
      inbox_enabled: true,
    });
  }

  async function handleRunNow() {
    if (!settings) return;
    if (!settings.inbox_risk_accepted && settings.inbox_mode === "move") {
      setShowRiskModal(true);
      return;
    }
    setBusy(true);
    setMsg(null);
    setErr(null);
    try {
      const res = await api.inboxRun();
      if (res.skipped) {
        setMsg(res.reason || "已跳过");
      } else {
        setMsg(
          `归集完成：移动 ${res.moved ?? 0} 个，复制 ${res.copied ?? 0} 个，去重移入废纸篓 ${
            res.deduped ?? 0
          } 个，失败 ${res.errors ?? 0} 个`
        );
      }
      await refresh();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "执行归集失败");
    } finally {
      setBusy(false);
    }
  }

  async function handleRestore(id: number) {
    setErr(null);
    setMsg(null);
    try {
      const res = await api.restoreOp(id);
      setMsg(`已还原至：${res.restored_to}`);
      await refresh();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "还原失败");
    }
  }

  return (
    <div className="page">
      <div className="page-header">
        <h1 data-code="MODULE 02 · INBOX">统一收件箱（下载归集）</h1>
        <div className="row-inline">
          <button className="btn" onClick={refresh} disabled={busy}>
            刷新预览
          </button>
          <button
            className="btn btn-primary"
            onClick={handleRunNow}
            disabled={busy || !settings?.work_dir}
          >
            {busy ? "归集中（等待文件稳定）…" : "立即归集"}
          </button>
        </div>
      </div>

      {err && <div className="banner-error">{err}</div>}
      {msg && <div className="banner-warn">{msg}</div>}

      {settings && !settings.work_dir && (
        <div className="banner-warn">
          尚未设置工作文件夹，请先前往「设置」选择工作文件夹后再启用统一收件箱。
        </div>
      )}

      {settings && (
        <div className="card">
          <h2>归集策略</h2>
          <div className="row-inline" style={{ gap: 20 }}>
            <label className="row-inline" style={{ cursor: "pointer", gap: 6 }}>
              <input
                type="checkbox"
                checked={settings.inbox_enabled}
                onChange={(e) => handleToggle(e.target.checked)}
              />
              启用定时自动归集（每 30 分钟检查一次）
            </label>

            <label className="row-inline" style={{ gap: 6 }}>
              <span className="muted">模式：</span>
              <select
                value={settings.inbox_mode}
                onChange={(e) =>
                  save({ ...settings, inbox_mode: e.target.value as InboxMode })
                }
              >
                <option value="move">移动归档（默认，释放原目录空间）</option>
                <option value="copy">复制归档（保留原文件）</option>
                <option value="index_only">仅索引不动文件</option>
              </select>
            </label>

            <label className="row-inline" style={{ gap: 6 }}>
              <span className="muted">延迟归集（小时）：</span>
              <input
                type="number"
                min={0}
                step={1}
                style={{ width: 80 }}
                value={settings.delay_hours}
                onChange={(e) =>
                  save({ ...settings, delay_hours: Math.max(0, Number(e.target.value)) })
                }
              />
            </label>
          </div>
          <p className="muted" style={{ marginBottom: 0, marginTop: 10 }}>
            归集目录：<code>{settings.work_dir || "<工作文件夹>"}/00_Inbox/来源/年-月/</code>
            ；自动跳过 <code>.crdownload/.download/.part/.tmp</code> 等未完成文件，并在确认文件大小稳定 10 秒后移动。
          </p>
        </div>
      )}

      <div className="card">
        <h2>待归集预览（{preview.length} 个符合条件的文件）</h2>
        {preview.length === 0 ? (
          <div className="muted">当前没有满足延迟与完整性条件的待归集文件。</div>
        ) : (
          <table>
            <thead>
              <tr>
                <th>来源</th>
                <th>动作</th>
                <th>大小</th>
                <th>原路径</th>
                <th>目标路径 / 重复说明</th>
              </tr>
            </thead>
            <tbody>
              {preview.map((item, idx) => (
                <tr key={idx}>
                  <td>
                    <span className="badge">{sourceLabel(item.source_app)}</span>
                  </td>
                  <td>
                    <span
                      className={`badge ${
                        item.action === "dedupe_trash" ? "badge-warn" : ""
                      }`}
                    >
                      {ACTION_LABEL[item.action] || item.action}
                    </span>
                  </td>
                  <td>{formatBytes(item.size)}</td>
                  <td className="path-cell">{item.src}</td>
                  <td className="path-cell">
                    {item.duplicate_of ? `重复副本：${item.duplicate_of}` : item.dst}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <div className="card">
        <h2>操作日志（支持一键还原）</h2>
        {ops.length === 0 ? (
          <div className="muted">暂无归集操作记录。</div>
        ) : (
          <table>
            <thead>
              <tr>
                <th>时间</th>
                <th>动作</th>
                <th>原路径</th>
                <th>目标路径</th>
                <th>状态</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {ops.map((op) => (
                <tr key={op.id}>
                  <td style={{ whiteSpace: "nowrap" }}>{formatTime(op.ts)}</td>
                  <td>{ACTION_LABEL[op.action] || op.action}</td>
                  <td className="path-cell">{op.src}</td>
                  <td className="path-cell">{op.dst}</td>
                  <td>
                    <span className="badge">
                      {op.status === "restored" ? "已还原" : op.status}
                    </span>
                  </td>
                  <td>
                    {op.action === "move" && op.status === "ok" ? (
                      <button
                        className="btn btn-sm"
                        onClick={() => handleRestore(op.id)}
                      >
                        还原
                      </button>
                    ) : op.action === "dedupe_trash" ? (
                      <span className="muted">请去废纸篓</span>
                    ) : (
                      <span className="muted">—</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {showRiskModal && (
        <div className="modal-backdrop">
          <div className="modal">
            <h3>移动归档风险提示</h3>
            <p>
              开启「移动归档」后，来自<strong>微信、飞书、浏览器</strong>且超过延迟时间的文件将被直接移动到工作文件夹的
              <code> 00_Inbox/</code> 中以释放原目录空间。
            </p>
            <p>
              <strong>注意：</strong>移出微信/飞书目录后，在对应 App
              聊天记录中再次点击该文件会提示“文件不存在/已过期”，后续请在本程序或工作文件夹中打开。所有移动均会记录日志并支持一键还原。
            </p>
            <div className="modal-actions">
              <button className="btn" onClick={() => setShowRiskModal(false)}>
                取消
              </button>
              <button className="btn btn-primary" onClick={confirmRiskAndEnable}>
                我已知晓并启用
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
