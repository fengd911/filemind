import { useEffect, useMemo, useRef, useState } from "react";
import hljs from "highlight.js";
import "highlight.js/styles/github-dark.css";
import * as pdfjsLib from "pdfjs-dist";
import pdfWorkerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { api, PreviewResponse, SearchHit } from "../api";
import { FileGlyph, formatBytes, formatTime, isMac, renderHighlighted, sourceLabel } from "../utils";
import {
  IconCollapse,
  IconCopy,
  IconExpand,
  IconEye,
  IconFolder,
  IconOpen,
} from "./Icons";
import {
  enhanceMarkdownInHtml,
  hasInlineMarkdown,
  looksLikeMarkdown,
  renderInlineMarkdown,
  renderMarkdown,
  sanitize,
  stripMarkdown,
} from "../md";

/** Render a short string, upgrading inline Markdown (bold, code…) when present. */
function MdInline({ text }: { text: string }) {
  if (!hasInlineMarkdown(text)) return <>{text}</>;
  return <span dangerouslySetInnerHTML={{ __html: renderInlineMarkdown(text) }} />;
}

pdfjsLib.GlobalWorkerOptions.workerSrc = pdfWorkerUrl;

const MAX_CACHE = 10;
const previewCache = new Map<string, PreviewResponse>();

export function clearPreviewCache() {
  previewCache.clear();
}

function setCached(key: string, val: PreviewResponse) {
  if (previewCache.has(key)) previewCache.delete(key);
  previewCache.set(key, val);
  if (previewCache.size > MAX_CACHE) {
    const first = previewCache.keys().next().value;
    if (first !== undefined) previewCache.delete(first);
  }
}

// Word HTML is sanitized FIRST (never parse untrusted markup unsanitized), then
// pasted Markdown (## / ** / - / | tables) is upgraded into real formatting.
function renderDocxHtml(rawHtml: string): string {
  return enhanceMarkdownInHtml(sanitize(rawHtml));
}

function PdfViewer({ rawUrl }: { rawUrl: string }) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [pdfDoc, setPdfDoc] = useState<pdfjsLib.PDFDocumentProxy | null>(null);
  const [pageNum, setPageNum] = useState(1);
  const [numPages, setNumPages] = useState(0);
  const [scale, setScale] = useState(1.1);
  const [pdfErr, setPdfErr] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setPdfErr(null);
    setPageNum(1);
    setNumPages(0);
    setPdfDoc(null);

    const task = pdfjsLib.getDocument({ url: api.previewRawUrl(rawUrl) });
    task.promise
      .then((doc) => {
        if (!active) {
          task.destroy();
          return;
        }
        setPdfDoc(doc);
        setNumPages(doc.numPages);
      })
      .catch((e) => {
        if (active) setPdfErr(e instanceof Error ? e.message : "PDF 加载失败");
      });

    return () => {
      active = false;
      task.destroy();
    };
  }, [rawUrl]);

  useEffect(() => {
    if (!pdfDoc || !canvasRef.current) return;
    let cancelled = false;
    let renderTask: pdfjsLib.RenderTask | null = null;

    pdfDoc.getPage(pageNum).then((page) => {
      if (cancelled || !canvasRef.current) return;
      const viewport = page.getViewport({ scale });
      const canvas = canvasRef.current;
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      canvas.width = viewport.width;
      canvas.height = viewport.height;
      renderTask = page.render({ canvasContext: ctx, viewport, canvas });
      renderTask.promise.catch(() => {
        // cancelled render
      });
    });

    return () => {
      cancelled = true;
      renderTask?.cancel();
    };
  }, [pdfDoc, pageNum, scale]);

  if (pdfErr) return <div className="banner-error">{pdfErr}</div>;

  return (
    <div className="pdf-viewer">
      <div className="preview-subbar">
        <button
          className="btn btn-sm"
          disabled={pageNum <= 1}
          onClick={() => setPageNum((p) => Math.max(1, p - 1))}
        >
          上一页
        </button>
        <span className="muted">
          {numPages ? `第 ${pageNum} / ${numPages} 页` : "加载 PDF 中…"}
        </span>
        <button
          className="btn btn-sm"
          disabled={pageNum >= numPages}
          onClick={() => setPageNum((p) => Math.min(numPages, p + 1))}
        >
          下一页
        </button>
        <span style={{ marginLeft: "auto" }} className="row-inline">
          <button
            className="btn btn-sm"
            onClick={() => setScale((s) => Math.max(0.6, Number((s - 0.2).toFixed(2))))}
          >
            −
          </button>
          <span className="muted">{Math.round(scale * 100)}%</span>
          <button
            className="btn btn-sm"
            onClick={() => setScale((s) => Math.min(2.2, Number((s + 0.2).toFixed(2))))}
          >
            +
          </button>
        </span>
      </div>
      <div className="pdf-canvas-wrap">
        <canvas ref={canvasRef} />
      </div>
    </div>
  );
}

export function PreviewPane({
  item,
  query,
  expanded,
  onToggleExpand,
  onError,
}: {
  item: SearchHit | null;
  query: string;
  expanded: boolean;
  onToggleExpand: () => void;
  onError: (msg: string) => void;
}) {
  const [data, setData] = useState<PreviewResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [copied, setCopied] = useState(false);
  const [mdRaw, setMdRaw] = useState(false);
  const [prettyJson, setPrettyJson] = useState(true);
  const [imgScale, setImgScale] = useState(1);
  const [imgRotate, setImgRotate] = useState(0);
  const [extraText, setExtraText] = useState("");
  const [extraRows, setExtraRows] = useState<string[][]>([]);
  const [activeSheet, setActiveSheet] = useState<string | undefined>(undefined);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    setMdRaw(false);
    setImgScale(1);
    setImgRotate(0);
    setExtraText("");
    setExtraRows([]);
    setActiveSheet(undefined);

    if (!item) {
      setData(null);
      return;
    }

    const cacheKey = `${item.path}:${item.mtime}:${item.online}`;
    const cached = previewCache.get(cacheKey);
    if (cached) {
      setData(cached);
      setLoading(false);
      return;
    }

    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    const timer = setTimeout(async () => {
      setLoading(true);
      try {
        const res = await api.preview({ path: item.path }, controller.signal);
        if (!controller.signal.aborted) {
          setCached(cacheKey, res);
          setData(res);
        }
      } catch (e) {
        if (controller.signal.aborted) return;
        onError(e instanceof Error ? e.message : "预览加载失败");
        setData(null);
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    }, 100);

    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [item?.id, item?.path, item?.mtime, item?.online]);

  async function switchSheet(sheetName: string) {
    if (!item) return;
    setActiveSheet(sheetName);
    setExtraRows([]);
    setLoading(true);
    try {
      const res = await api.preview({ path: item.path, sheet: sheetName, row_offset: 0 });
      setData(res);
    } catch (e) {
      onError(e instanceof Error ? e.message : "切换工作表失败");
    } finally {
      setLoading(false);
    }
  }

  async function loadMoreRows() {
    if (!item || !data || data.kind !== "table") return;
    const nextOffset = data.row_offset + data.rows.length + extraRows.length;
    try {
      const res = await api.preview({
        path: item.path,
        sheet: activeSheet || data.active_sheet,
        row_offset: nextOffset,
      });
      if (res.kind === "table") {
        setExtraRows((prev) => [...prev, ...res.rows]);
        setData({ ...data, has_more: res.has_more });
      }
    } catch (e) {
      onError(e instanceof Error ? e.message : "加载更多行失败");
    }
  }

  async function loadMoreText() {
    if (!item || !data || (data.kind !== "markdown" && data.kind !== "code")) return;
    try {
      const res = await api.preview({
        path: item.path,
        text_offset: data.next_offset,
      });
      if (res.kind === "markdown" || res.kind === "code") {
        setExtraText((prev) => prev + res.text);
        setData({
          ...data,
          next_offset: res.next_offset,
          has_more: res.has_more,
        });
      }
    } catch (e) {
      onError(e instanceof Error ? e.message : "加载更多内容失败");
    }
  }

  async function handleCopyPath(path: string) {
    try {
      await navigator.clipboard.writeText(path);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // ignore
    }
  }

  const sanitizedDocxHtml = useMemo(() => {
    if (!data || data.kind !== "html") return "";
    return renderDocxHtml(data.html);
  }, [data]);

  // Plain-text files (.txt/.log) that actually contain Markdown get a rich view too
  const textIsMarkdown = useMemo(() => {
    if (!data) return false;
    if (data.kind === "markdown") return true;
    if (data.kind === "code" && data.language === "plaintext") return looksLikeMarkdown(data.text);
    return false;
  }, [data]);

  const renderedMdHtml = useMemo(() => {
    if (!data || !textIsMarkdown || (data.kind !== "markdown" && data.kind !== "code")) return "";
    return renderMarkdown(data.text + extraText);
  }, [data, extraText, textIsMarkdown]);

  const offlineMdHtml = useMemo(() => {
    if (!data || data.kind !== "offline_snapshot" || !data.text) return "";
    return looksLikeMarkdown(data.text) ? renderMarkdown(data.text) : "";
  }, [data]);

  const highlightedCode = useMemo(() => {
    if (!data || data.kind !== "code" || textIsMarkdown) return "";
    let full = data.text + extraText;
    if (data.language === "json" && prettyJson && !data.has_more) {
      try {
        full = JSON.stringify(JSON.parse(full), null, 2);
      } catch {
        // invalid json, keep raw
      }
    }
    try {
      if (data.language && data.language !== "plaintext" && hljs.getLanguage(data.language)) {
        return hljs.highlight(full, { language: data.language }).value;
      }
      return hljs.highlightAuto(full).value;
    } catch {
      return "";
    }
  }, [data, extraText, prettyJson, textIsMarkdown]);

  if (!item) {
    return (
      <div className="preview-pane">
        <div className="empty empty-hud">
          <div className="empty-reticle" />
          <div>选择左侧文件查看预览</div>
          <div className="muted">↑↓ 切换 · Space 快速预览 · Enter 打开</div>
        </div>
      </div>
    );
  }

  return (
    <div className={`preview-pane ${expanded ? "preview-expanded" : ""}`}>
      <div className="preview-header">
        <div className="preview-title-row">
          <FileGlyph name={item.name} size="lg" />
          <div style={{ minWidth: 0 }}>
            <div className="preview-title">{item.name}</div>
            <div className="preview-meta">
              <span>{formatBytes(item.size)}</span>
              <span>{formatTime(item.mtime)}</span>
              {!item.online && (
                <span className="badge badge-offline">离线 · {item.root_label}</span>
              )}
              {item.source_app && (
                <span className="badge">来自：{sourceLabel(item.source_app)}</span>
              )}
            </div>
          </div>
        </div>
        <div className="preview-actions">
          <button
            className="btn btn-primary btn-sm"
            disabled={!item.online}
            onClick={() => api.openFile(item.path).catch((e) => onError(e.message))}
          >
            <IconOpen size={14} /> 打开
          </button>
          <button
            className="btn btn-sm"
            disabled={!item.online}
            onClick={() => api.revealFile(item.path).catch((e) => onError(e.message))}
          >
            <IconFolder size={14} /> {isMac ? "Finder 定位" : "打开所在文件夹"}
          </button>
          <button
            className="btn btn-sm"
            disabled={!item.online}
            onClick={() => api.quicklook(item.path).catch((e) => onError(e.message))}
          >
            <IconEye size={14} /> {isMac ? "Quick Look" : "系统预览"}
          </button>
          <button className="btn btn-sm" onClick={() => handleCopyPath(item.path)}>
            <IconCopy size={14} /> {copied ? "已复制" : "复制路径"}
          </button>
          <button className="btn btn-sm btn-ghost" onClick={onToggleExpand}>
            {expanded ? <IconCollapse size={14} /> : <IconExpand size={14} />}
            {expanded ? "收起" : "宽屏"}
          </button>
        </div>
        <div className="preview-path">{item.path}</div>
      </div>

      <div className="preview-body">
        {loading && (
          <div className="loading-hud">
            <span className="scan-bar static" /> 正在解析文档…
          </div>
        )}

        {!loading && data?.kind === "pdf" && <PdfViewer rawUrl={data.raw_url} />}

        {!loading && data?.kind === "image" && (
          <div>
            <div className="preview-subbar">
              <button
                className="btn btn-sm"
                onClick={() => setImgScale((s) => Math.max(0.25, s - 0.25))}
              >
                缩小
              </button>
              <span className="muted">{Math.round(imgScale * 100)}%</span>
              <button
                className="btn btn-sm"
                onClick={() => setImgScale((s) => Math.min(3, s + 0.25))}
              >
                放大
              </button>
              <button
                className="btn btn-sm"
                onClick={() => setImgRotate((r) => (r + 90) % 360)}
              >
                旋转 90°
              </button>
              <button
                className="btn btn-sm"
                onClick={() => {
                  setImgScale(1);
                  setImgRotate(0);
                }}
              >
                重置
              </button>
            </div>
            <div className="img-preview-wrap">
              <img
                src={api.previewRawUrl(data.raw_url)}
                alt={data.name}
                style={{
                  transform: `scale(${imgScale}) rotate(${imgRotate}deg)`,
                  maxWidth: "100%",
                  transformOrigin: "center center",
                }}
              />
            </div>
          </div>
        )}

        {!loading && data?.kind === "html" && (
          <div
            className="doc-html-view"
            dangerouslySetInnerHTML={{ __html: sanitizedDocxHtml }}
          />
        )}

        {!loading && data?.kind === "table" && (
          <div>
            {data.sheets.length > 1 && (
              <div className="preview-subbar">
                {data.sheets.map((s) => (
                  <button
                    key={s}
                    className={`btn btn-sm ${
                      (activeSheet || data.active_sheet) === s ? "btn-primary" : ""
                    }`}
                    onClick={() => switchSheet(s)}
                  >
                    {s}
                  </button>
                ))}
              </div>
            )}
            <div className="table-scroll-wrap">
              <table className="data-table">
                <tbody>
                  {[...data.rows, ...extraRows].map((row, ri) => (
                    <tr key={ri} className={ri === 0 ? "table-head-row" : ""}>
                      <td className="row-num">{ri + 1}</td>
                      {row.map((cell, ci) => (
                        <td key={ci} title={cell.length > 40 ? cell : undefined}>
                          <MdInline text={cell} />
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {data.has_more && (
              <div style={{ paddingTop: 10 }}>
                <button className="btn btn-sm" onClick={loadMoreRows}>
                  加载更多行（当前已显示 {data.rows.length + extraRows.length} 行）
                </button>
              </div>
            )}
          </div>
        )}

        {!loading && data?.kind === "slides" && (
          <div className="slides-wrap">
            {data.slides.map((s) => (
              <div key={s.index} className="slide-card">
                <div className="slide-title">
                  <span className="badge">P{s.index}</span> <MdInline text={s.title} />
                </div>
                {s.bullets.length > 0 && (
                  <ul>
                    {s.bullets.map((b, i) => (
                      <li key={i}>
                        <MdInline text={b.replace(/^\s*[-*+•]\s+/, "")} />
                      </li>
                    ))}
                  </ul>
                )}
                {s.notes && (
                  <div className="slide-notes">
                    备注：<MdInline text={s.notes} />
                  </div>
                )}
              </div>
            ))}
          </div>
        )}

        {!loading && (data?.kind === "markdown" || (data?.kind === "code" && textIsMarkdown)) && (
          <div>
            <div className="preview-subbar">
              <div className="seg">
                <button className={`seg-btn ${!mdRaw ? "active" : ""}`} onClick={() => setMdRaw(false)}>
                  排版视图
                </button>
                <button className={`seg-btn ${mdRaw ? "active" : ""}`} onClick={() => setMdRaw(true)}>
                  源文本
                </button>
              </div>
              {data.kind === "code" && <span className="muted">已自动识别为 Markdown 格式</span>}
              {data.has_more && (
                <button className="btn btn-sm" onClick={loadMoreText}>
                  加载更多
                </button>
              )}
            </div>
            {mdRaw ? (
              <pre className="code-preview code-wrap">{data.text + extraText}</pre>
            ) : (
              <div
                className="doc-html-view md-view"
                dangerouslySetInnerHTML={{ __html: renderedMdHtml }}
              />
            )}
          </div>
        )}

        {!loading && data?.kind === "code" && !textIsMarkdown && (
          <div>
            <div className="preview-subbar">
              <span className="badge">{data.language}</span>
              <span className="muted">
                已读取 {formatBytes(data.next_offset)} / {formatBytes(data.total_size)}
              </span>
              {data.language === "json" && !data.has_more && (
                <button
                  className="btn btn-sm"
                  onClick={() => setPrettyJson((v) => !v)}
                >
                  {prettyJson ? "原始文本" : "JSON 格式化"}
                </button>
              )}
              {data.has_more && (
                <button className="btn btn-sm" onClick={loadMoreText}>
                  加载更多 (200KB)
                </button>
              )}
            </div>
            <pre className="code-preview hljs">
              {highlightedCode ? (
                <code dangerouslySetInnerHTML={{ __html: highlightedCode }} />
              ) : (
                data.text + extraText
              )}
            </pre>
          </div>
        )}

        {!loading && data?.kind === "archive" && (
          <div>
            <div className="muted" style={{ marginBottom: 8 }}>
              压缩包共 {data.total_entries} 项{data.truncated ? "（仅展示前 500 项）" : ""}
            </div>
            <table className="data-table">
              <thead>
                <tr>
                  <th>路径</th>
                  <th>大小</th>
                </tr>
              </thead>
              <tbody>
                {data.entries.map((en, i) => (
                  <tr key={i}>
                    <td>{en.name}</td>
                    <td style={{ whiteSpace: "nowrap" }}>
                      {en.is_dir ? "目录" : formatBytes(en.size)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {!loading && data?.kind === "offline_snapshot" && (
          <div>
            <div className="banner-warn">
              当前为离线文本快照（来自 <strong>{data.root_label}</strong>），插盘后可查看完整排版。
            </div>
            {offlineMdHtml ? (
              <div className="doc-html-view md-view" dangerouslySetInnerHTML={{ __html: offlineMdHtml }} />
            ) : (
              <div className="preview-snippet">
                {data.text
                  ? data.text
                  : item.snippet
                    ? renderHighlighted(stripMarkdown(item.snippet))
                    : "（无缓存文本快照）"}
              </div>
            )}
          </div>
        )}

        {!loading && data?.kind === "unsupported" && (
          <div className="empty">
            <div>暂不支持程序内直接预览 {data.ext || "此"} 格式。</div>
            <div style={{ marginTop: 12 }}>
              <button
                className="btn btn-primary"
                onClick={() => api.quicklook(data.path).catch((e) => onError(e.message))}
              >
                {isMac ? "用 macOS Quick Look 预览 (Space)" : "用系统默认程序预览 (Space)"}
              </button>
            </div>
          </div>
        )}

        {!loading && !data && item.snippet && (
          <div className="preview-snippet">
            {query ? renderHighlighted(stripMarkdown(item.snippet)) : stripMarkdown(item.snippet)}
          </div>
        )}
      </div>
    </div>
  );
}
