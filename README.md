# FileMind（v0.3.0 · macOS & Windows）

本地优先（Local-First）的个人文件极速检索、程序内多格式预览、离线备份盘快照、下载统一归集（微信 / 浏览器 / 飞书）与空间看板桌面应用。

文档：[架构设计](docs/ARCHITECTURE.md) ｜ [PRD V1](docs/PRD_V1.md) ｜ [PRD V2](docs/PRD_V2.md)

---

## 下载与安装（推荐普通用户）

前往 **[GitHub Releases 下载页面](https://github.com/fengd911/filemind/releases)** 下载对应系统的**完全独立安装包**（无需安装 Python / Node.js / uv）：

| 平台 | 安装包 | 说明 |
| :--- | :--- | :--- |
| **macOS**（Apple Silicon） | `FileMind_0.3.0_aarch64_standalone.dmg` | M1/M2/M3/M4，内嵌完整后端与 ad-hoc 签名 |
| **Windows**（64 位） | `FileMind_0.3.0_x64-setup.exe`（推荐）或 `.msi` | 内嵌无黑框后端，自动适配 Windows 微信/下载目录 |

### macOS 安装步骤
1. 双击打开 `.dmg`，将 **`FileMind.app`** 拖进 **「应用程序（Applications）」** 文件夹。
2. 首次启动如提示“无法验证开发者 / 未公证”，请前往 **系统设置 → 隐私与安全性** 底部点击 **「仍要打开」**（如误触发隔离提示损坏，可在终端执行 `sudo xattr -cr /Applications/FileMind.app`）。
3. 如需索引/归集微信接收的文件，前往 **系统设置 → 隐私与安全性 → 完全磁盘访问权限**，勾选 **`FileMind.app`**。
4. 独立版启动日志位于：`~/Library/Logs/FileMind/backend.log`；数据目录：`~/Library/Application Support/FileMind/`。

### Windows 安装步骤
1. 双击运行 **`FileMind_0.3.0_x64-setup.exe`**（或 `.msi`）按向导完成安装。
2. 若出现 **Windows Defender SmartScreen「Windows 已保护你的电脑」** 提示（因开源项目未购买商业代码签名证书），点击 **「更多信息」→「仍要运行」** 即可。
3. 首次运行会自动探测浏览器 `Downloads` 目录及微信文件目录（含注册表自定义 `FileSavePath`、`WeChat Files`、`xwechat_files`），并通过 NTFS `Zone.Identifier` 读取下载来源 URL。
4. 独立版启动日志位于：`%LOCALAPPDATA%\FileMind\logs\backend.log`；数据目录：`%LOCALAPPDATA%\FileMind\`。

### 首次使用指南
1. 启动后自动跳转至「设置」页，先选择你的**工作主文件夹**。
2. 在「设置」中添加下载来源（浏览器 / 微信 / 飞书）或离线备份盘目录，点击 **「重建索引」**。
3. 「收件箱」默认关闭自动移动归集，建议先看「待归集预览」确认清单，再按需启用或点击「立即归集」（所有移动记录日志且支持一键还原）。

---

## v0.3.0 核心能力

- **Deep Space HUD 科幻界面与全新 Logo**：深空暗色画布 + 静态星云渐变与微弱 HUD 网格、磨砂玻璃侧栏、青→紫高光描边卡片、HUD 四角准星与扩展名着色文档徽标；全新六边形霓虹 `F` + 轨道知识节点 Logo 及全平台应用图标。
- **Markdown 星号与多格式内嵌格式修复**：支持中文标点紧邻的 `*` / `**` / `***` / `~~` 解析（同时保留 `2 * 3 * 4`、`file__name__test` 等字面量）；`.txt`/`.log` 及离线快照自动识别 Markdown 并提供排版/源文本切换；`.docx`、`.pptx`、`.xlsx` 中粘贴的 Markdown 标记也可自动渲染；搜索摘要去除星号同时保留命中高亮。

- **程序内多格式预览**：PDF（按页懒加载）、Word（`.docx` 结构化 HTML + 安全清洗）、Excel/CSV（多 Sheet 分页 500×50）、PPT（分页卡片流 + 备注）、Markdown（富文本/源码切换）、代码/大文本（语法高亮 + JSON 格式化 + 200KB 分块）、图片（缩放/旋转）、ZIP 包内清单；其余格式按 `Space` 或 `⌘Y`/`Ctrl+Y` 调用系统预览（macOS 原生 Quick Look / Windows 默认程序）；离线备份盘自动降级显示本地文本快照。
- **模糊与字母缩写检索**：中文拼音首字母（支持多音字，如 `bjtk` → 报价条款，`cqxm`/`zqxm` → 重庆项目）、全拼、英文/驼峰缩写（如 `q4sr`/`qsr` → `Q4_Sales_Report`）、子序列与编辑距离容错、正文 FTS5 `trigram` 兜底，并高亮命中的对应汉字/字母。
- **性能优化与低资源治理**：已剥离 `markitdown` / `onnxruntime` / `magika` / `pandas` 等重依赖；双阶段扫描（元数据秒级可搜 + 低优先级节流正文队列 + 单文件 15s 超时保护）；电池 < 30% 自动暂停重解析（macOS `pmset` / Windows `GetSystemPowerStatus`）；独立打包采用 `--onedir`，消除启动解压延迟。
- **菜单栏/系统托盘与全键盘流**：点击关闭隐藏至托盘并释放预览缓存；支持 `Alt+Space` 全局唤起、`↑↓` 切换、`Enter` 打开、`⌘Enter`/`Ctrl+Enter` 定位、`⌘Y`/`Ctrl+Y`/`Space` 快速预览、`Esc` 收起；顶部内置智能视图与重复副本一键折叠展开。

---

## 本地开发与打包（开发者）

```bash
# 开发模式（热重载）
npm run tauri dev

# 后端单元测试（tmp_path 隔离，不触碰真实文件）
cd backend && uv run pytest -q

# macOS 独立打包（产出 .app 与 .dmg）
./scripts/build-standalone.sh

# Windows 独立打包（在 Windows PowerShell 中执行，产出 .exe 与 .msi）
.\scripts\build-windows.ps1
```

推送形如 `v0.3.0` 的标签会自动触发 `.github/workflows/release.yml`，在云端并行构建 **Windows（`.exe`/`.msi`）** 与 **macOS（`.dmg`）** 安装包并发布到 GitHub Releases。
