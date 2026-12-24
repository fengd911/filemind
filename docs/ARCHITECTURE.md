# FileMind 架构设计（V2.0）

FileMind 是一款面向 macOS 的**本地优先（Local-First）文件极速检索、程序内多格式预览、离线备份快照与下载归集工具**，采用 **Tauri 2（Rust 薄壳 + 菜单栏托盘） + React/TS + Python FastAPI Sidecar（PyInstaller `--onedir`）** 架构。

## 1. 整体架构

```text
┌──────────────────────────────────────────────────────────┐
│            Tauri 2 桌面壳 (Rust + TrayIcon)               │
│  • 托管内置 --onedir Python 后端（零解压瞬时启动）         │
│  • 全局快捷键 Alt+Space 唤起 / 关闭隐藏到托盘释放缓存      │
│  • 原生目录选择对话框 (tauri-plugin-dialog)               │
└───────────────────────────┬──────────────────────────────┘
                            │ WebView (React + TS + Vite)
                            │ pdfjs-dist / marked / DOMPurify / hljs
                            │ HTTP http://127.0.0.1:47321
┌───────────────────────────▼──────────────────────────────┐
│             Python Backend (FastAPI + uvicorn)            │
│  config.py  │ db.py       │ parser.py   │ fuzzy.py        │
│  indexer.py │ preview.py  │ watcher.py  │ sources.py      │
│  inbox.py   │ storage.py  │ api.py                        │
└───────────────────────────┬──────────────────────────────┘
                            │
┌───────────────────────────▼──────────────────────────────┐
│  本地存储：~/Library/Application Support/FileMind/        │
│   • filemind.db (SQLite + FTS5 unicode61 + trigram + WAL) │
│   • settings.json                                         │
└──────────────────────────────────────────────────────────┘
```

环境变量 `FILEMIND_HOME` 可覆盖数据目录（测试隔离使用）。

## 2. V2.0 数据库 Schema（兼容 V1.0 自动迁移）

- `roots(id, path UNIQUE, kind, label, source_app, online, last_scan_at)`
- `files(..., name_pinyin_full, name_pinyin_abbr, name_en_abbr, open_count, last_opened_at)`
- `file_text(file_id, text)` — 在线文件存前 `8,000` 字，离线备份盘存前 `20,000` 字（减库体积）。
- `files_fts`（FTS5 `unicode61`）— `jieba` 分词索引，BM25 排序。
- `files_trigram`（FTS5 `trigram`）— ≥ 3 字符子串兜底召回。
- `ops(id, ts, action, src, dst, hash, status, note)` — 归集操作审计与一键还原日志。

SQLite 调优：`WAL`、`cache_size=-16000`、`temp_store=MEMORY`、`mmap_size=67108864`，每轮扫描收尾执行 `PRAGMA optimize` 与 `wal_checkpoint(TRUNCATE)`。

## 3. 核心升级模块

- **轻量解析器（`parser.py`）**：剥离 `markitdown`/`onnxruntime`/`magika`/`pandas`，改用 `pypdf`、`python-docx`、`openpyxl`（`read_only=True` 流式读取，限 2000 行/Sheet）、`python-pptx`。
- **模糊与缩写检索（`fuzzy.py`）**：`pypinyin`（多音字组合上限 8）+ 英文/驼峰缩写 + `rapidfuzz` 编辑距离容错 + 命中字符下标高亮映射 + 内联语法 `ext:` / `from:` / `size:` / `@offline`。
- **双阶段索引与节流（`indexer.py`）**：Phase 1 快速入库元数据与拼音缩写立即可搜；Phase 2 低优先级（`os.nice(5)`）批处理 20 个微休眠 10ms，单文件解析超时 15s；支持 `pmset -g batt` 电池 `< 30%` 自动暂停重解析。
- **程序内预览引擎（`preview.py`）**：校验路径必须位于已登记 `roots` 内（防穿越 403）；PDF/图片走 `/preview/raw` 流式直出；DOCX 经 `mammoth` 转 HTML；XLSX/CSV 500×50 分页；PPTX 提取标题/要点/备注；MD/代码 200KB 分块；ZIP 只读目录树；离线备份降级返回缓存快照；其余格式支持 `POST /quicklook` 调起 macOS `qlmanage -p`。

## 4. 新增 / 升级 API 路由

| 方法 | 路径 | 说明 |
| :--- | :--- | :--- |
| GET | `/preview` | 获取多格式结构化预览（支持 `sheet`, `row_offset`, `text_offset`） |
| GET | `/preview/raw` | 在授权根目录校验下流式返回 PDF / 图片原件 |
| POST | `/quicklook` | 唤起 macOS 原生 Quick Look 预览 |
| GET | `/search` | 支持缩写/模糊/语法糖/`days`/`min_size`/`only_offline`/`collapse_duplicates`/`mode=recent` |
| GET | `/status` | 增加 `battery_throttled` 节流状态 |
| POST | `/open` | 打开文件并累计 `open_count` / `last_opened_at` |

## 5. V2.5+ 路线

- 虚拟专题空间 & 标签/个人批注
- macOS 原生 Vision Framework 零体积 OCR（Apple Silicon NPU 加速）
- 按需专题混合语义检索与带页码溯源 RAG 问答（LanceDB + Ollama `bge-m3`）
- 规则自动分拣（F6.3）与空间看板安全批量清理（F6.5）
