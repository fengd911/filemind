import React from "react";

export const isMac =
  typeof navigator !== "undefined" &&
  /mac/i.test(navigator.platform || navigator.userAgent);

export function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let val = bytes;
  let idx = 0;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx += 1;
  }
  return `${val < 10 && idx > 0 ? val.toFixed(1) : Math.round(val)} ${units[idx]}`;
}

export function formatTime(ts: number | null | undefined): string {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(
    d.getHours()
  )}:${pad(d.getMinutes())}`;
}

export function sourceLabel(src: string | null | undefined): string {
  switch (src) {
    case "browser":
      return "浏览器";
    case "wechat":
      return "微信";
    case "feishu":
      return "飞书";
    case "work":
      return "工作盘";
    case "backup":
      return "备份盘";
    case "source":
      return "下载来源";
    default:
      return src || "其他";
  }
}

const EXT_GROUPS: Record<string, string[]> = {
  pdf: [".pdf"],
  doc: [".doc", ".docx", ".rtf", ".pages", ".wps"],
  xls: [".xls", ".xlsx", ".csv", ".tsv", ".numbers", ".et"],
  ppt: [".ppt", ".pptx", ".key", ".dps"],
  md: [".md", ".markdown", ".txt", ".log"],
  img: [".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".heic"],
  zip: [".zip", ".rar", ".7z", ".tar", ".gz", ".dmg"],
  media: [".mp4", ".mov", ".mp3", ".wav", ".m4a", ".avi", ".mkv"],
};

/** Short extension label + color group for the file-type glyph. */
export function extInfo(name: string): { label: string; group: string } {
  const dot = name.lastIndexOf(".");
  const ext = dot >= 0 ? name.slice(dot).toLowerCase() : "";
  let group = "code";
  for (const [g, list] of Object.entries(EXT_GROUPS)) {
    if (list.includes(ext)) {
      group = g;
      break;
    }
  }
  if (!ext) group = "none";
  const label = ext ? ext.slice(1, 5).toUpperCase() : "FILE";
  return { label, group };
}

export function FileGlyph({ name, size = "md" }: { name: string; size?: "md" | "lg" }) {
  const { label, group } = extInfo(name);
  return (
    <span className={`file-glyph fg-${group} fg-${size}`} aria-hidden="true">
      {label}
    </span>
  );
}

export function renderHighlighted(snippet: string): React.ReactNode {
  if (!snippet) return null;
  const parts = snippet.split(/(<mark>.*?<\/mark>)/g);
  return parts.map((part, i) => {
    if (part.startsWith("<mark>") && part.endsWith("</mark>")) {
      return <mark key={i}>{part.slice(6, -7)}</mark>;
    }
    return <React.Fragment key={i}>{part}</React.Fragment>;
  });
}

export function renderNameWithIndices(
  name: string,
  indices?: number[]
): React.ReactNode {
  if (!indices || indices.length === 0) return name;
  const set = new Set(indices);
  const nodes: React.ReactNode[] = [];
  let buf = "";
  let inMark = false;

  for (let i = 0; i < name.length; i++) {
    const marked = set.has(i);
    if (marked !== inMark && buf) {
      nodes.push(
        inMark ? (
          <mark key={`m-${i}`}>{buf}</mark>
        ) : (
          <React.Fragment key={`t-${i}`}>{buf}</React.Fragment>
        )
      );
      buf = "";
    }
    inMark = marked;
    buf += name[i];
  }
  if (buf) {
    nodes.push(
      inMark ? (
        <mark key="m-end">{buf}</mark>
      ) : (
        <React.Fragment key="t-end">{buf}</React.Fragment>
      )
    );
  }
  return nodes;
}
