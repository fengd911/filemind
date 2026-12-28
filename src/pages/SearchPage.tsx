import { useEffect, useRef, useState } from "react";
import { api, SearchHit, SmartView } from "../api";
import { PreviewPane } from "../components/PreviewPane";
import { IconSearch } from "../components/Icons";
import { stripMarkdown } from "../md";
import {
  FileGlyph,
  formatBytes,
  formatTime,
  isMac,
  renderHighlighted,
  renderNameWithIndices,
  sourceLabel,
} from "../utils";

const DEFAULT_VIEWS: SmartView[] = [
  { id: "all", label: "全部", params: {} },
  { id: "recent", label: "最近使用", params: { mode: "recent" } },
  { id: "week_wechat", label: "本周微信", params: { source_app: "wechat", days: 7 } },
  { id: "week_feishu", label: "本周飞书", params: { source_app: "feishu", days: 7 } },
  { id: "pdf", label: "PDF 文档", params: { ext: ".pdf" } },
  { id: "large", label: "大文件 (>20MB)", params: { min_size: 20971520 } },
  { id: "offline", label: "离线备份", params: { only_offline: 1 } },
];

export function SearchPage() {
  const [q, setQ] = useState("");
  const [ext, setExt] = useState("");
  const [sourceApp, setSourceApp] = useState("");
  const [includeOffline, setIncludeOffline] = useState(true);
  const [collapseDuplicates, setCollapseDuplicates] = useState(true);
  const [smartViews, setSmartViews] = useState<SmartView[]>(DEFAULT_VIEWS);
  const [activeView, setActiveView] = useState<string>("all");

  const [hits, setHits] = useState<SearchHit[]>([]);
  const [selected, setSelected] = useState<SearchHit | null>(null);
  const [expandedDupIds, setExpandedDupIds] = useState<Set<number>>(new Set());
  const [previewExpanded, setPreviewExpanded] = useState(false);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const inputRef = useRef<HTMLInputElement | null>(null);
  const itemRefs = useRef<Map<number, HTMLDivElement>>(new Map());

  useEffect(() => {
    api
      .getSettings()
      .then((s) => {
        if (s.smart_views && s.smart_views.length > 0) {
          setSmartViews(s.smart_views);
        }
      })
      .catch(() => {
        // keep defaults
      });
  }, []);

  useEffect(() => {
    const view = smartViews.find((v) => v.id === activeView);
    const vp = view?.params ?? {};

    const timer = setTimeout(async () => {
      setLoading(true);
      setErr(null);
      try {
        const res = await api.search({
          q,
          ext: ext || (typeof vp.ext === "string" ? vp.ext : undefined),
          source_app:
            sourceApp || (typeof vp.source_app === "string" ? vp.source_app : undefined),
          include_offline: includeOffline,
          only_offline: Boolean(vp.only_offline),
          days: typeof vp.days === "number" ? vp.days : undefined,
          min_size: typeof vp.min_size === "number" ? vp.min_size : undefined,
          collapse_duplicates: collapseDuplicates,
          mode: typeof vp.mode === "string" ? vp.mode : "default",
          limit: 60,
        });
        setHits(res);
        setSelected((prev) =>
          prev ? res.find((r) => r.id === prev.id) ?? res[0] ?? null : res[0] ?? null
        );
      } catch (e) {
        setErr(e instanceof Error ? e.message : "检索失败");
      } finally {
        setLoading(false);
      }
    }, 150);
    return () => clearTimeout(timer);
  }, [q, ext, sourceApp, includeOffline, collapseDuplicates, activeView, smartViews]);

  // Full keyboard navigation workflow
  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      const target = e.target as HTMLElement | null;
      const isInputFocused =
        target?.tagName === "INPUT" ||
        target?.tagName === "TEXTAREA" ||
        target?.tagName === "SELECT";

      if (e.key === "Escape") {
        if (previewExpanded) {
          setPreviewExpanded(false);
        } else if (q) {
          setQ("");
        }
        return;
      }

      if (hits.length === 0) return;

      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        const curIdx = selected ? hits.findIndex((h) => h.id === selected.id) : -1;
        const nextIdx =
          e.key === "ArrowDown"
            ? Math.min(hits.length - 1, curIdx + 1)
            : Math.max(0, curIdx <= 0 ? 0 : curIdx - 1);
        const next = hits[nextIdx];
        if (next) {
          setSelected(next);
          itemRefs.current.get(next.id)?.scrollIntoView({ block: "nearest" });
        }
        return;
      }

      if (e.key === "Enter" && selected && selected.online) {
        if (e.metaKey || e.ctrlKey) {
          e.preventDefault();
          api.revealFile(selected.path).catch((err) => setErr(err.message));
        } else if (target === inputRef.current || !isInputFocused) {
          e.preventDefault();
          api.openFile(selected.path).catch((err) => setErr(err.message));
        }
        return;
      }

      if (
        selected &&
        selected.online &&
        (((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "y") ||
          (e.key === " " && !isInputFocused))
      ) {
        e.preventDefault();
        api.quicklook(selected.path).catch((err) => setErr(err.message));
      }
    }

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [hits, selected, previewExpanded, q]);

  function toggleDup(id: number, e: React.MouseEvent) {
    e.stopPropagation();
    setExpandedDupIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  return (
    <div className="search-page">
      <div className="search-top">
        <div className="smart-views-row">
          {smartViews.map((v) => (
            <button
              key={v.id}
              className={`chip-btn ${activeView === v.id ? "active" : ""}`}
              onClick={() => setActiveView(v.id)}
            >
              {v.label}
            </button>
          ))}
        </div>

        <div className="search-input-wrap">
          <IconSearch size={20} className="search-icon" />
          <input
            ref={inputRef}
            type="text"
            className="search-input"
            placeholder="搜索文件名、拼音缩写（bjtk）、英文缩写（qsr）或正文…  ext:pdf  from:wechat  size:>10m  @offline"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            autoFocus
          />
          {loading && <span className="scan-bar" />}
        </div>

        <div className="filter-row">
          <select value={ext} onChange={(e) => setExt(e.target.value)}>
            <option value="">全部类型</option>
            <option value=".pdf">PDF</option>
            <option value=".docx">Word (.docx)</option>
            <option value=".xlsx">Excel (.xlsx)</option>
            <option value=".pptx">PPT (.pptx)</option>
            <option value=".md">Markdown (.md)</option>
            <option value=".txt">文本 (.txt)</option>
            <option value=".csv">CSV</option>
            <option value=".png">图片 (.png)</option>
            <option value=".jpg">图片 (.jpg)</option>
            <option value=".zip">压缩包 (.zip)</option>
          </select>

          <select value={sourceApp} onChange={(e) => setSourceApp(e.target.value)}>
            <option value="">全部来源</option>
            <option value="wechat">微信</option>
            <option value="browser">浏览器</option>
            <option value="feishu">飞书</option>
          </select>

          <label className="row-inline" style={{ cursor: "pointer", gap: 6 }}>
            <input
              type="checkbox"
              checked={includeOffline}
              onChange={(e) => setIncludeOffline(e.target.checked)}
            />
            含离线备份
          </label>

          <label className="row-inline" style={{ cursor: "pointer", gap: 6 }}>
            <input
              type="checkbox"
              checked={collapseDuplicates}
              onChange={(e) => setCollapseDuplicates(e.target.checked)}
            />
            折叠重复副本
          </label>

          <span className="hud-stat">
            {loading ? (
              "SCANNING…"
            ) : (
              <>
                <b>{hits.length}</b> 条结果 <kbd>↑↓</kbd> 切换 <kbd>↵</kbd> 打开{" "}
                <kbd>{isMac ? "⌘Y" : "Ctrl+Y"}</kbd> 预览
              </>
            )}
          </span>
        </div>
      </div>

      {err && <div className="banner-error">{err}</div>}

      <div className={`search-split ${previewExpanded ? "preview-only" : ""}`}>
        {!previewExpanded && (
          <div className="result-list">
            {hits.length === 0 ? (
              <div className="empty">
                {q ? "未找到匹配文件，可尝试放宽筛选或使用拼音缩写" : "暂无匹配文件，请先在「设置」中添加目录并重建索引"}
              </div>
            ) : (
              hits.map((item) => {
                const dupCount = item.duplicate_count ?? 0;
                const dupOpen = expandedDupIds.has(item.id);
                return (
                  <div
                    key={item.id}
                    ref={(el) => {
                      if (el) itemRefs.current.set(item.id, el);
                      else itemRefs.current.delete(item.id);
                    }}
                    className={`result-item ${selected?.id === item.id ? "selected" : ""} ${
                      item.online ? "" : "offline"
                    }`}
                    onClick={() => setSelected(item)}
                    onDoubleClick={() => setPreviewExpanded(true)}
                  >
                    <FileGlyph name={item.name} />
                    <div className="result-body">
                    <div className="result-title">
                      <span className="result-name">{renderNameWithIndices(item.name, item.name_match_indices)}</span>
                      {item.source_app && (
                        <span className="badge">来源：{sourceLabel(item.source_app)}</span>
                      )}
                      {!item.online && (
                        <span className="badge badge-offline">
                          离线 · {item.root_label}
                        </span>
                      )}
                      {dupCount > 0 && (
                        <button
                          className="dup-chip"
                          onClick={(e) => toggleDup(item.id, e)}
                        >
                          +{dupCount} 份相同副本 {dupOpen ? "▴" : "▾"}
                        </button>
                      )}
                    </div>
                    <div className="result-meta">
                      {formatBytes(item.size)} · {formatTime(item.mtime)} · {item.path}
                    </div>
                    {item.snippet && (
                      <div className="result-snippet">
                        {renderHighlighted(stripMarkdown(item.snippet))}
                      </div>
                    )}
                    {dupOpen && item.duplicates && (
                      <div className="dup-list">
                        {item.duplicates.map((d) => (
                          <div key={d.id} className="dup-row">
                            <span className={`badge ${d.online ? "" : "badge-offline"}`}>
                              {d.online ? d.root_label : `离线 · ${d.root_label}`}
                            </span>
                            <span className="path-cell">{d.path}</span>
                          </div>
                        ))}
                      </div>
                    )}
                    </div>
                  </div>
                );
              })
            )}
          </div>
        )}

        <PreviewPane
          item={selected}
          query={q}
          expanded={previewExpanded}
          onToggleExpand={() => setPreviewExpanded((v) => !v)}
          onError={(m) => setErr(m)}
        />
      </div>
    </div>
  );
}
