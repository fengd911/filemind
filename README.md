# FileMind（V2.0）

本地优先（Local-First）的个人文件极速检索、程序内多格式预览、离线备份盘快照、下载统一归集（微信 / 浏览器 / 飞书）与空间看板桌面应用。

文档：[架构设计](docs/ARCHITECTURE.md) ｜ [PRD V1](docs/PRD_V1.md) ｜ [PRD V2](docs/PRD_V2.md)

## V2.0 核心能力

- **程序内多格式预览**：PDF（按页懒加载）、Word（`.docx` 结构化 HTML + 安全清洗）、Excel/CSV（多 Sheet 分页 500×50）、PPT（分页卡片流 + 备注）、Markdown（富文本/源码切换）、代码/大文本（语法高亮 + JSON 格式化 + 200KB 分块）、图片（缩放/旋转）、ZIP 包内清单；其余格式按 `Space` 或 `⌘Y` 调用 macOS 原生 **Quick Look**；离线备份盘自动降级显示本地文本快照。
- **模糊与字母缩写检索**：中文拼音首字母（支持多音字，如 `bjtk` → 报价条款，`cqxm`/`zqxm` → 重庆项目）、全拼、英文/驼峰缩写（如 `q4sr`/`qsr` → `Q4_Sales_Report`）、子序列与编辑距离容错、正文 FTS5 `trigram` 兜底，并高亮命中的对应汉字/字母。
- **性能优化与低资源治理**：已剥离 `markitdown` / `onnxruntime` / `magika` / `pandas` 等重依赖；双阶段扫描（元数据秒级可搜 + 低优先级节流正文队列 + 单文件 15s 超时保护）；电池 < 30% 自动暂停重解析；独立打包由 `--onefile` 升级为 `--onedir`，消除启动解压延迟。
- **菜单栏托盘与全键盘流**：点击关闭隐藏至托盘并释放预览缓存；支持 `Alt+Space` 全局唤起、`↑↓` 切换、`Enter` 打开、`⌘Enter` Finder 定位、`⌘Y` / `Space` Quick Look、`Esc` 收起；顶部内置智能视图与重复副本一键折叠展开。

## 启动与测试

```bash
# 开发模式（热重载，直连 backend/.venv）
cd /Users/zzw/知识库/filemind
npm run tauri dev

# 后端单元测试（tmp_path 隔离，不触碰真实文件）
cd /Users/zzw/知识库/filemind/backend
uv run pytest -q
```

## 独立打包（方式二：`--onedir` 零依赖 + 自动 ad-hoc 签名）

```bash
cd /Users/zzw/知识库/filemind
./scripts/build-standalone.sh
```

产物位于：
- 应用包：`src-tauri/target/release/bundle/macos/FileMind.app`
- 安装包：`src-tauri/target/release/bundle/dmg/FileMind_0.2.0_aarch64_standalone.dmg`

首次安装后请前往 **系统设置 → 隐私与安全性 → 完全磁盘访问权限** 勾选 `FileMind.app`；运行日志位于 `~/Library/Logs/FileMind/backend.log`。
