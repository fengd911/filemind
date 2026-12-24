export const API_BASE = "http://127.0.0.1:47321";

export type SourceApp = "browser" | "wechat" | "feishu";
export type RootKind = "work" | "backup" | "source";
export type InboxMode = "move" | "copy" | "index_only";

export interface SmartView {
  id: string;
  label: string;
  params: Record<string, string | number>;
}

export interface Settings {
  work_dir: string | null;
  inbox_enabled: boolean;
  inbox_mode: InboxMode;
  delay_hours: number;
  inbox_risk_accepted: boolean;
  stability_wait_seconds: number;
  battery_saver: boolean;
  ignore_patterns: string[];
  smart_views: SmartView[];
}

export interface RootInfo {
  id: number;
  path: string;
  kind: RootKind;
  label: string;
  source_app: SourceApp | null;
  online: number;
  last_scan_at: number | null;
  file_count: number;
  total_size: number;
}

export interface StatusResponse {
  roots: RootInfo[];
  indexing: boolean;
  battery_throttled?: boolean;
  progress: {
    running: boolean;
    current_root: string | null;
    scanned: number;
    indexed: number;
    last_finished_at: number | null;
    battery_throttled?: boolean;
  };
}

export interface DuplicateCopy {
  id: number;
  name: string;
  path: string;
  hash: string;
  source_app: SourceApp | null;
  online: number;
  root_label: string;
}

export interface SearchHit {
  id: number;
  name: string;
  path: string;
  ext: string;
  size: number;
  mtime: number;
  hash: string | null;
  source_app: SourceApp | null;
  where_from: string | null;
  parse_status: string;
  open_count?: number;
  last_opened_at?: number | null;
  online: number;
  root_label: string;
  root_kind: RootKind;
  snippet: string;
  name_match_indices?: number[];
  duplicate_count?: number;
  duplicates?: DuplicateCopy[];
}

export type PreviewResponse =
  | { kind: "pdf"; name: string; path: string; size: number; raw_url: string }
  | { kind: "image"; name: string; path: string; size: number; ext: string; raw_url: string }
  | { kind: "html"; name: string; path: string; size: number; html: string }
  | {
      kind: "table";
      name: string;
      path: string;
      sheets: string[];
      active_sheet: string;
      rows: string[][];
      row_offset: number;
      row_limit: number;
      col_limit: number;
      has_more: boolean;
    }
  | {
      kind: "slides";
      name: string;
      path: string;
      slide_count: number;
      slides: { index: number; title: string; bullets: string[]; notes: string }[];
    }
  | {
      kind: "markdown";
      name: string;
      path: string;
      text: string;
      offset: number;
      next_offset: number;
      total_size: number;
      has_more: boolean;
    }
  | {
      kind: "code";
      name: string;
      path: string;
      language: string;
      text: string;
      offset: number;
      next_offset: number;
      total_size: number;
      has_more: boolean;
    }
  | {
      kind: "archive";
      name: string;
      path: string;
      entries: { name: string; size: number; is_dir: boolean }[];
      total_entries: number;
      truncated: boolean;
    }
  | {
      kind: "offline_snapshot";
      name: string;
      path: string;
      ext: string;
      size: number;
      root_label: string;
      text: string;
    }
  | {
      kind: "unsupported";
      name: string;
      path: string;
      ext: string;
      size: number;
      can_quicklook: boolean;
    };

export interface DetectedSource {
  source_app: SourceApp;
  label: string;
  path: string;
  exists: boolean;
  file_count: number;
  total_size: number;
  truncated?: boolean;
  needs_full_disk_access: boolean;
  note: string;
}

export interface InboxPreviewItem {
  src: string;
  dst: string;
  source_app: SourceApp;
  size: number;
  mtime: number;
  hash: string | null;
  action: "move" | "copy" | "dedupe_trash" | "index_only";
  duplicate_of: string | null;
}

export interface OpRecord {
  id: number;
  ts: number;
  action: string;
  src: string;
  dst: string;
  hash: string | null;
  status: string;
  note: string;
}

export interface StorageFileItem {
  id: number;
  name: string;
  path: string;
  ext?: string;
  size: number;
  mtime: number;
  source_app: SourceApp | null;
  root_kind?: RootKind;
  root_label: string;
  online: number;
}

export interface StorageSummary {
  file_count: number;
  total_size: number;
  total_wasted_size: number;
  duplicate_group_count: number;
  by_source: { source: string; file_count: number; total_size: number }[];
  by_ext: { ext: string; file_count: number; total_size: number }[];
  duplicates: {
    hash: string;
    count: number;
    file_size: number;
    wasted_size: number;
    files: StorageFileItem[];
  }[];
  large_files: StorageFileItem[];
  old_downloads: StorageFileItem[];
  installer_archives: StorageFileItem[];
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) {
    let message = `请求失败 (${res.status})`;
    try {
      const data = await res.json();
      if (data?.detail) message = String(data.detail);
    } catch {
      // ignore json parse failure
    }
    throw new Error(message);
  }
  return res.json();
}

export const api = {
  health: () => req<{ status: string; version?: string }>("/health"),
  status: () => req<StatusResponse>("/status"),
  search: (params: {
    q: string;
    ext?: string;
    root_kind?: string;
    source_app?: string;
    include_offline?: boolean;
    only_offline?: boolean;
    days?: number;
    min_size?: number;
    max_size?: number;
    collapse_duplicates?: boolean;
    mode?: string;
    limit?: number;
  }) => {
    const qs = new URLSearchParams();
    qs.set("q", params.q);
    if (params.ext) qs.set("ext", params.ext);
    if (params.root_kind) qs.set("root_kind", params.root_kind);
    if (params.source_app) qs.set("source_app", params.source_app);
    qs.set("include_offline", params.include_offline === false ? "0" : "1");
    if (params.only_offline) qs.set("only_offline", "1");
    if (params.days) qs.set("days", String(params.days));
    if (params.min_size != null) qs.set("min_size", String(params.min_size));
    if (params.max_size != null) qs.set("max_size", String(params.max_size));
    qs.set("collapse_duplicates", params.collapse_duplicates === false ? "0" : "1");
    if (params.mode) qs.set("mode", params.mode);
    qs.set("limit", String(params.limit ?? 60));
    return req<SearchHit[]>(`/search?${qs.toString()}`);
  },
  preview: (
    params: {
      path: string;
      sheet?: string;
      row_offset?: number;
      row_limit?: number;
      text_offset?: number;
      text_limit?: number;
    },
    signal?: AbortSignal
  ) => {
    const qs = new URLSearchParams();
    qs.set("path", params.path);
    if (params.sheet) qs.set("sheet", params.sheet);
    if (params.row_offset != null) qs.set("row_offset", String(params.row_offset));
    if (params.row_limit != null) qs.set("row_limit", String(params.row_limit));
    if (params.text_offset != null) qs.set("text_offset", String(params.text_offset));
    if (params.text_limit != null) qs.set("text_limit", String(params.text_limit));
    return req<PreviewResponse>(`/preview?${qs.toString()}`, { signal });
  },
  previewRawUrl: (rawUrl: string) =>
    rawUrl.startsWith("http") ? rawUrl : `${API_BASE}${rawUrl}`,
  quicklook: (path: string) =>
    req<{ ok: boolean }>("/quicklook", {
      method: "POST",
      body: JSON.stringify({ path }),
    }),
  getSettings: () => req<Settings>("/settings"),
  updateSettings: (settings: Settings) =>
    req<Settings>("/settings", {
      method: "PUT",
      body: JSON.stringify(settings),
    }),
  addRoot: (payload: {
    path: string;
    kind: RootKind;
    label?: string;
    source_app?: SourceApp | null;
  }) =>
    req<RootInfo>("/roots", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteRoot: (id: number) =>
    req<{ ok: boolean }>(`/roots/${id}`, { method: "DELETE" }),
  reindex: () => req<{ ok: boolean; started: boolean }>("/reindex", { method: "POST" }),
  detectSources: () =>
    req<{ sources: DetectedSource[]; needs_full_disk_access: boolean }>(
      "/sources/detect"
    ),
  inboxPreview: () =>
    req<{ items: InboxPreviewItem[]; count: number; mode: InboxMode }>(
      "/inbox/preview"
    ),
  inboxRun: () =>
    req<{
      ok: boolean;
      moved?: number;
      copied?: number;
      deduped?: number;
      errors?: number;
      skipped?: boolean;
      reason?: string;
    }>("/inbox/run", { method: "POST" }),
  ops: () => req<OpRecord[]>("/ops"),
  restoreOp: (id: number) =>
    req<{ ok: boolean; restored_to: string }>(`/ops/${id}/restore`, {
      method: "POST",
    }),
  storageSummary: () => req<StorageSummary>("/storage/summary"),
  openFile: (path: string) =>
    req<{ ok: boolean }>("/open", {
      method: "POST",
      body: JSON.stringify({ path }),
    }),
  revealFile: (path: string) =>
    req<{ ok: boolean }>("/reveal", {
      method: "POST",
      body: JSON.stringify({ path }),
    }),
};
