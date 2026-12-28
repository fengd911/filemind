/**
 * Markdown helpers shared by the preview pane and search list.
 *
 * Fixes three sources of "literal asterisks" in previews:
 * 1. CommonMark flanking rules reject `**标题：**正文` (closing `**` preceded by CJK
 *    punctuation and followed by a CJK char) → we add a lenient strong tokenizer.
 * 2. `.txt` / `.log` files that actually contain Markdown were shown as plain text.
 * 3. Word / PPT / spreadsheet content pasted from AI chats keeps raw `**` / `#` markers.
 */
import DOMPurify from "dompurify";
import { marked, type Tokens } from "marked";

// ---------------------------------------------------------------------------
// marked configuration (global, executed once on import)
// ---------------------------------------------------------------------------

const BOLD_ITALIC_RE = /^(\*\*\*|___)(?![\s*_])([^\n]*?[^\s*_])\1(?![*_])/;
const STRONG_RE = /^(\*\*|__)(?![\s*_])([^\n]*?[^\s*_])\1(?![*_])/;
const EM_RE = /^\*(?![\s*])([^\n*]*?[^\s*])\*(?!\*)/;
const DEL_RE = /^~~(?!\s)([^\n]*?\S)~~/;

marked.use({
  gfm: true,
  breaks: true,
  extensions: [
    {
      name: "cjkBoldItalic",
      level: "inline",
      start(src: string) {
        const a = src.indexOf("***");
        const b = src.indexOf("___");
        const c = [a, b].filter((i) => i >= 0);
        return c.length ? Math.min(...c) : undefined;
      },
      tokenizer(src: string) {
        const m = BOLD_ITALIC_RE.exec(src);
        if (!m) return undefined;
        if (m[1] === "___" && /[A-Za-z0-9]$/.test(m[2]) && /^[A-Za-z0-9]/.test(src.slice(m[0].length))) {
          return undefined;
        }
        return {
          type: "cjkBoldItalic",
          raw: m[0],
          tokens: this.lexer.inlineTokens(m[2]),
        };
      },
      renderer(token) {
        return `<strong><em>${this.parser.parseInline((token as Tokens.Generic).tokens ?? [])}</em></strong>`;
      },
    },
    {
      name: "cjkStrong",
      level: "inline",
      start(src: string) {
        const a = src.indexOf("**");
        const b = src.indexOf("__");
        const c = [a, b].filter((i) => i >= 0);
        return c.length ? Math.min(...c) : undefined;
      },
      tokenizer(src: string) {
        const m = STRONG_RE.exec(src);
        if (!m) return undefined;
        // `__` only counts when not glued to word chars (file__name stays literal)
        if (m[1] === "__" && /[A-Za-z0-9]$/.test(m[2]) && /^[A-Za-z0-9]/.test(src.slice(m[0].length))) {
          return undefined;
        }
        return {
          type: "cjkStrong",
          raw: m[0],
          tokens: this.lexer.inlineTokens(m[2]),
        };
      },
      renderer(token) {
        return `<strong>${this.parser.parseInline((token as Tokens.Generic).tokens ?? [])}</strong>`;
      },
    },
    {
      name: "cjkEm",
      level: "inline",
      start(src: string) {
        const i = src.indexOf("*");
        return i >= 0 ? i : undefined;
      },
      tokenizer(src: string) {
        const m = EM_RE.exec(src);
        if (!m) return undefined;
        return {
          type: "cjkEm",
          raw: m[0],
          tokens: this.lexer.inlineTokens(m[1]),
        };
      },
      renderer(token) {
        return `<em>${this.parser.parseInline((token as Tokens.Generic).tokens ?? [])}</em>`;
      },
    },
    {
      name: "cjkDel",
      level: "inline",
      start(src: string) {
        const i = src.indexOf("~~");
        return i >= 0 ? i : undefined;
      },
      tokenizer(src: string) {
        const m = DEL_RE.exec(src);
        if (!m) return undefined;
        return { type: "cjkDel", raw: m[0], tokens: this.lexer.inlineTokens(m[1]) };
      },
      renderer(token) {
        return `<del>${this.parser.parseInline((token as Tokens.Generic).tokens ?? [])}</del>`;
      },
    },
  ],
});

// ---------------------------------------------------------------------------
// Detection
// ---------------------------------------------------------------------------

const BLOCK_PATTERNS: RegExp[] = [
  /^#{1,6}\s+\S/m, // headings
  /^\s*[-*+]\s+\S/m, // bullet list
  /^\s*\d+[.)、]\s+\S/m, // ordered list
  /^\s*>\s?\S/m, // blockquote
  /^\s*```/m, // code fence
  /^\s*\|.+\|\s*$/m, // table row
  /^\s*\|?\s*:?-{3,}:?\s*\|/m, // table separator
];

const INLINE_PATTERNS: RegExp[] = [
  /\*\*[^*\n]+\*\*/,
  /(^|[^\w])__[^_\n]+__(?!\w)/,
  /(^|[^*\w])\*(?![\s*])[^\n*]*?[^\s*]\*(?!\*)/,
  /`[^`\n]+`/,
  /\[[^\]\n]+\]\([^)\s]+\)/,
  /~~[^~\n]+~~/,
];

/** Heuristic: does this plain text look like Markdown worth rendering? */
export function looksLikeMarkdown(text: string): boolean {
  if (!text) return false;
  const sample = text.length > 30000 ? text.slice(0, 30000) : text;
  let score = 0;
  for (const p of BLOCK_PATTERNS) if (p.test(sample)) score += 1;
  for (const p of INLINE_PATTERNS) if (p.test(sample)) score += 1;
  if (/\*\*[^\s*](?:[^*\n]*?[^\s*])?\*\*/.test(sample)) score += 2;
  const boldCount = (sample.match(/\*\*[^*\n]+\*\*/g) || []).length;
  if (boldCount >= 2) score += 1;
  const headingCount = (sample.match(/^#{1,6}\s+\S/gm) || []).length;
  if (headingCount >= 2) score += 1;
  return score >= 2;
}

const QUICK_MARKER_RE = /[*_`~#[|>]/;

/** Cheap test whether a short string (cell / bullet / title) has inline Markdown markers. */
export function hasInlineMarkdown(text: string): boolean {
  if (!text || !QUICK_MARKER_RE.test(text)) return false;
  return INLINE_PATTERNS.some((p) => p.test(text)) || /^#{1,6}\s+\S/.test(text.trim());
}

// ---------------------------------------------------------------------------
// Rendering
// ---------------------------------------------------------------------------

const PURIFY_CFG = {
  FORBID_TAGS: ["script", "iframe", "object", "embed", "form", "style"],
  FORBID_ATTR: ["onerror", "onload", "onclick", "onmouseover", "style"],
};

export function escapeHtml(s: string): string {
  return s
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/** Post-process sanitized HTML: block remote images, open links externally. */
export function hardenHtml(clean: string): string {
  const wrapper = document.createElement("div");
  wrapper.innerHTML = clean;
  wrapper.querySelectorAll("img").forEach((img) => {
    const src = img.getAttribute("src") || "";
    if (/^https?:\/\//i.test(src)) {
      img.removeAttribute("src");
      img.setAttribute("alt", img.getAttribute("alt") || "（已拦截外部图片）");
    }
  });
  wrapper.querySelectorAll("a").forEach((a) => {
    a.setAttribute("target", "_blank");
    a.setAttribute("rel", "noreferrer noopener");
  });
  return wrapper.innerHTML;
}

export function sanitize(rawHtml: string): string {
  return hardenHtml(DOMPurify.sanitize(rawHtml, PURIFY_CFG) as string);
}

/** Full Markdown document → sanitized HTML. */
export function renderMarkdown(text: string): string {
  const html = marked.parse(text, { async: false }) as string;
  return sanitize(html);
}

/** Single line Markdown (title, bullet, cell) → sanitized inline HTML. Raw HTML is escaped. */
export function renderInlineMarkdown(text: string): string {
  const trimmed = text.replace(/^\s*#{1,6}\s+/, "");
  const html = marked.parseInline(escapeHtml(trimmed), { async: false }) as string;
  return DOMPurify.sanitize(html, PURIFY_CFG) as string;
}

/** Strip Markdown markers for compact plain text (search snippets). Keeps <mark> tags. */
export function stripMarkdown(text: string): string {
  if (!text || !QUICK_MARKER_RE.test(text)) return text;
  return text
    .replace(/```[a-zA-Z0-9]*/g, "")
    .replace(/\*\*/g, "")
    .replace(/~~/g, "")
    .replace(/(^|[^\w])__([^\n_]+?)__(?!\w)/g, "$1$2")
    .replace(/(^|[\s>（(])#{1,6}\s+/g, "$1")
    .replace(/(^|\n)[ \t]*[*+]\s+/g, "$1• ")
    .replace(/(^|\s)>\s+/g, "$1")
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/(^|[^*\w])\*(?!\s)([^*\n]+?)\*(?!\w)/g, "$1$2")
    .replace(/\s*\|\s*:?-{3,}:?\s*/g, " ")
    .replace(/\s{2,}/g, " ");
}

// ---------------------------------------------------------------------------
// Word (mammoth) HTML enhancement: render Markdown that was pasted into .docx
// ---------------------------------------------------------------------------

const TABLE_ROW_RE = /^\s*\|.*\|\s*$/;
const TABLE_SEP_RE = /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/;
const BULLET_RE = /^\s*([-*+•])\s+/;
const ORDERED_RE = /^\s*(\d+)[.)、]\s+/;
const HEADING_RE = /^\s*(#{1,6})\s+/;
const HR_RE = /^\s*([-*_])(\s*\1){2,}\s*$/;

function renderInlineInto(el: Element) {
  const onlyText = Array.from(el.childNodes).every((n) => n.nodeType === Node.TEXT_NODE);
  if (onlyText) {
    const txt = el.textContent || "";
    if (hasInlineMarkdown(txt)) el.innerHTML = renderInlineMarkdown(txt);
    return;
  }
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  const targets: Text[] = [];
  let n: Node | null;
  while ((n = walker.nextNode())) {
    if (hasInlineMarkdown((n as Text).data)) targets.push(n as Text);
  }
  for (const t of targets) {
    const span = document.createElement("span");
    span.innerHTML = renderInlineMarkdown(t.data);
    t.replaceWith(...Array.from(span.childNodes));
  }
}

/** Upgrade Markdown syntax found inside Word-generated HTML (headings, lists, tables, bold). */
export function enhanceMarkdownInHtml(html: string): string {
  const wrapper = document.createElement("div");
  wrapper.innerHTML = html;
  const blocks = Array.from(wrapper.querySelectorAll("p, li, td, th, h1, h2, h3, h4, h5, h6"));
  const joined = blocks.map((b) => b.textContent || "").join("\n");
  if (!looksLikeMarkdown(joined) && !/\*\*[^*\n]+\*\*/.test(joined)) return html;

  // 1) Group consecutive paragraph tables / lists at top level
  const children = Array.from(wrapper.children);
  let i = 0;
  while (i < children.length) {
    const el = children[i];
    const txt = el.tagName === "P" ? (el.textContent || "").trim() : "";

    if (txt && TABLE_ROW_RE.test(txt)) {
      const run: Element[] = [];
      let j = i;
      while (j < children.length && children[j].tagName === "P" && TABLE_ROW_RE.test((children[j].textContent || "").trim())) {
        run.push(children[j]);
        j++;
      }
      const lines = run.map((r) => (r.textContent || "").trim());
      if (lines.length >= 2 && TABLE_SEP_RE.test(lines[1])) {
        const holder = document.createElement("div");
        holder.innerHTML = renderMarkdown(lines.join("\n"));
        run[0].replaceWith(...Array.from(holder.childNodes));
        run.slice(1).forEach((r) => r.remove());
      }
      i = j;
      continue;
    }

    const bullet = txt && BULLET_RE.test(txt);
    const ordered = txt && ORDERED_RE.test(txt);
    if (bullet || ordered) {
      const listTag = bullet ? "ul" : "ol";
      const re = bullet ? BULLET_RE : ORDERED_RE;
      const list = document.createElement(listTag);
      let j = i;
      while (j < children.length && children[j].tagName === "P" && re.test((children[j].textContent || "").trim())) {
        const li = document.createElement("li");
        li.innerHTML = renderInlineMarkdown((children[j].textContent || "").trim().replace(re, ""));
        list.appendChild(li);
        j++;
      }
      el.replaceWith(list);
      children.slice(i + 1, j).forEach((r) => r.remove());
      i = j;
      continue;
    }

    if (txt && HR_RE.test(txt)) {
      el.replaceWith(document.createElement("hr"));
      i++;
      continue;
    }

    const hm = txt ? HEADING_RE.exec(txt) : null;
    if (hm) {
      const h = document.createElement(`h${Math.min(6, hm[1].length)}`);
      h.innerHTML = renderInlineMarkdown(txt);
      el.replaceWith(h);
      i++;
      continue;
    }
    i++;
  }

  // 2) Inline markers anywhere else (bold / code / links / strikethrough)
  wrapper.querySelectorAll("p, li, td, th, h1, h2, h3, h4, h5, h6").forEach((el) => renderInlineInto(el));
  return wrapper.innerHTML;
}
