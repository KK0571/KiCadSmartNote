# KiCad 智能参数化计算与富文本图注控件（KiCad SmartNote）PRD 与开发路线图

> **当前版本**：`v0.4.0`（2026-12） · **开源协议**：MIT · **支持平台**：Windows 10/11（64 位）+ KiCad 9 / 10

## 1. 产品概述与核心问题定义

### 1.1 背景与痛点

KiCad 9/10 原理图编辑器（`eeschema`）原生文本框仅支持纯文本与基础上下标，无法渲染 Markdown 排版与 LaTeX 数学公式；原生表格在边框样式、单元格对齐及混合排版上表现较差。工程师在原理图中标注分压比、采样增益、RC 截止频率、DC-DC 输出电压与 UVLO 等设计推导时，依赖手算静态文本，器件参数变更后极易出现“图纸算式与实际 BOM 参数不一致”的工程隐患。

### 1.2 产品定位

构建一个面向 KiCad 9/10 的**参数化计算与富文本图注控件系统（KiCad SmartNote）**。它在原理图画布上表现为高清 4x（384 DPI）矢量感图注卡片，支持**原理图顶部吸附菜单条与自定义全局热键唤起**、**实时引用原理图元件位号与参数值进行带物理量纲工程计算**、**将源码无损内嵌在 PNG `tEXt` 数据块中**，并配套**双向 Markdown 同步、项目笔记一键汇总导出、内置公式模板与中英文双语界面**。

### 1.3 架构约束与底层实现边界

* **KiCad 9/10 扩展边界**：KiCad 9 与 10 的原生 ActionPlugin 菜单仅开放至 PCB 编辑器，原理图编辑器插件入口需到 KiCad 11 才开放；因此 SmartNote 采用 **KiCad PCM 插件入口 + Windows 常驻伴侣进程（单实例 IPC 唤起）+ 原理图可拖动吸附菜单条** 方案，并通过 Win32 剪贴板 S-Expression 与 `.kicad_sch` 无损读写实现实时交互。
* **无损存储机制**：零强制外部附属文件。卡片的原始 Markdown/LaTeX 源码、底纹样式、主题与依赖快照序列化为 JSON，直接嵌入 384 DPI PNG 的 `tEXt` 数据块（关键字 `KiCadSmartNote`）并随 `.kicad_sch` 的 `(image ...)` 节点一起保存，100% 兼容 KiCad 原生保存、撤销栈、Git 版本管理与 ERC 零警告。

---

## 2. 功能需求规格（PRD）

### 2.1 交互状态机与原理图集成

| 交互状态 / 入口 | 触发条件 | 界面表现与行为 |
| --- | --- | --- |
| **原理图吸附菜单条** | 打开 KiCad 9/10 原理图编辑器自动浮现 | 贴附窗口右上角（支持 `⋮⋮` 拖动并持久化相对位置），提供 `+ 添加`、`✎ 编辑`、`↻ 更新`、`📋 粘贴` 与下拉菜单；自动从 `eeschema.json` / `kicad.json` / `kicad_common.json` 识别并绑定当前激活图纸及层级子页。 |
| **源码编辑态** | `Ctrl+Alt+N`（新建）、`Ctrl+Alt+E`（编辑选中）、双击卡片或点击菜单按钮 | 弹出可拖动、八向缩放、带集成顶部菜单栏的无边框置顶编辑器（左侧 CodeMirror 6，右侧实时预览）；输入 `{{` / `@` 自动补全元件位号，输入 `R1.` 自动补全属性字段。默认**关闭失焦自动提交**，方便切换查阅数据手册。 |
| **渲染提交态** | 点击「完成渲染」、按 `Ctrl+Enter` 或 `Esc` | 离屏 QtWebEngine 以 4x（384 DPI）渲染 PNG 并校验非空像素，嵌入 `tEXt` 元数据，同步镜像写入 `<project>/smartnotes/<卡片名>.md`，并通过剪贴板 S-Expression 实时贴入 KiCad 画布（支持 `Ctrl+Z` 撤销）。 |
| **自定义全局快捷键** | 菜单「⌨️ 快捷键设置...」 | 默认 `Ctrl+Alt+N / E / U / R`（避开 KiCad 菜单助记键 `Alt+E` 与显卡驱动 `Alt+R`），支持自由录制、单项禁用、冲突检测与恢复默认，保存后即时生效。 |

### 2.2 表达式与引用引擎（DSL 规范）

#### 1. 元件属性引用语法

支持跨层级原理图（Hierarchical Sheets）检索元件，基本语法为 `{{ <Ref>.<Attr> }}`（简写 `{{ <Ref> }}` 默认取数值）：

* `{{ R11 }}` / `{{ R11.val }}`：提取 `R11` 的 `Value` 字段并解析为带量纲数值（如 `10k` $\rightarrow 10000\,\Omega$）。
* `{{ R11.pkg }}`：提取封装简称（如 `0603`）。
* `{{ R11.mpn }}` / `{{ R11.<CustomField> }}`：提取自定义属性字段（大小写不敏感，如料号、耐压、公差）。

#### 2. 工程单位词法与安全 AST 运算

* **工程简写自动识别**：支持 `10k`、`4R7`、`0R`、`100n`、`4.7u`、`2.2p`、`10uH`、`3V3`、`1A5`、`16MHz` 等工程师习惯写法，自动映射到 SI 国际单位制量纲。
* **数学函数与常量**：基于安全 AST 求值（禁用 `eval()`），内置 `pi`、`e`、`sqrt()`、`log10()`、`ln()`、`abs()`、`min()`、`max()`、`round()`、`db20()`、`db10()`、`par(R1, R2, ...)`（支持多参数与 `0R`）。
* **格式化管道（Filters）**：
  * `{{ 1 / (2 * pi * R12 * C8) | unit('kHz', 2) }}` $\rightarrow$ `15.92 kHz`
  * `{{ R11 / (R11 + R12) | pct(2) }}` $\rightarrow$ `33.33%`
  * `{{ 3.3V * R11 / (R11 + R12) | tol(0.01, 'V', 3) }}` $\rightarrow$ `1.100 V (±1.0%)`
  * `{{ 12345 | eng(2) }}` / `{{ 3.14159 | round(2) }}`

### 2.3 富文本排版与卡片样式

* **Markdown + LaTeX 离线渲染**：支持标题、列表、加粗、行内代码、引用块、GFM 对齐表格以及行内 `$...$` / 块级 `$$...$$` LaTeX 公式（内置本地 Marked + KaTeX + 20 个 woff2 字体，100% 离线）。
* **主题与三种卡片底纹**：支持浅色 / 暗色主题，以及**半透明浅底（默认 `translucent`）**、**全透明底（`transparent`）**、**纯白 / 纯色底（`solid`）** 三种底纹实时切换。
* **物理尺寸对齐**：按 4x DPR（384 DPI）与 KiCad 原生 1.27 mm（50 mil）字高精确换算 `(scale ...)`，缩放至 400% 依然锐利无锯齿。

### 2.4 变更感知与一致性校验

* 后台 `watchdog` 监听当前 `.kicad_sch` 保存事件（`Ctrl+S`），自动增量重算受变更元件影响的卡片并防自写死循环。
* 若引用的元件位号被删除，卡片右上角渲染醒目红色角标 `ERR: <Ref> NOT FOUND`。

### 2.5 双向 Markdown 同步与项目汇总导出

* **单卡片双向同步**：自动在 `<工程目录>/smartnotes/<卡片名称>.md` 生成带轻量 YAML Frontmatter 的纯文本源码，支持在 VS Code / Obsidian 中编辑保存后自动反向重算并写回 `.kicad_sch`。
* **项目级笔记汇总导出**：提供菜单「📤 导出项目汇总笔记 (.md)」与 CLI `--export-notes <SCH_PATH>`，自动定位 `*.kicad_pro` 项目根目录，扫描全部 `.kicad_sch` 图纸与 `smartnotes/` 目录，按最新元件参数求值后生成带目录和引用元件摘要的 `<项目名>_DesignNotes.md`。

### 2.6 中英文双语国际化（i18n）

* 纯 Python 轻量词典（`src/i18n.py`），默认 `auto` 自动跟随操作系统 UI 语言（中文系统显示简体中文，其他系统显示英文）。
* 托盘、吸附条与编辑器菜单均提供「🌐 语言 / Language」子菜单，支持实时切换 `跟随系统 (Auto)` / `简体中文` / `English` 并持久化至 `~/.kicad_smartnote_prefs.json`。

### 2.7 帮助菜单、常用公式模板与语法速查

* 提供非模态置顶窗口（`src/ui/help_dialog.py`），内置 4 个页签：
  * **📐 常用公式模板**：RC 滤波、DC-DC 输出电压与 UVLO、电阻分压与公差、运放增益与 dB、并联采样电阻功耗、LED 限流电阻、关键元件 BOM 表，支持一键插入编辑器、新建卡片或复制。
  * **⚡ SmartNote 表达式 / 📝 Markdown / ∑ LaTeX**：附带 KiCad S-Expression 属性映射说明与一键插入/复制。

---

## 3. 系统架构与当前目录结构

```text
KiCadSmartNote/
├── .github/workflows/
│   ├── ci.yml                     # Push/PR 自动运行核心单元测试 (windows-latest)
│   └── release.yml                # 推 v* Tag 自动裁剪打包并发布 GitHub Release
├── pyproject.toml                 # 项目元数据 (v0.4.0, MIT)、依赖与 pytest 配置
├── LICENSE                        # MIT License
├── README.md / README-CN.md       # 英文 / 中文项目文档（含效果图）
├── INSTALL.md                     # 面向终端用户的 Windows 独立版安装说明
├── src/
│   ├── main.py                    # 入口（吸附条 / 托盘 / 热键 / CLI / 单实例 IPC）
│   ├── i18n.py                    # 中英文双语国际化模块（默认跟随系统）
│   ├── hotkeys.py                 # 可配置 Win32 热键解析与持久化
│   ├── engine/
│   │   ├── unit_lexer.py          # 电子工程数值词法分析与 SI 单位归一化
│   │   └── evaluator.py           # 基于 Pint 的安全 AST 求值与格式化管道
│   ├── kicad_bridge/
│   │   ├── sexpr_parser.py        # .kicad_sch S-Expr 无损解析与 PNG tEXt 编解码
│   │   ├── clipboard_bridge.py    # Win32 剪贴板 S-Expr 实时读取与粘贴桥接
│   │   ├── coord_mapper.py        # KiCad 窗口跟踪与多配置文件图纸自动绑定
│   │   ├── file_watcher.py        # watchdog 保存监听与增量重算调度
│   │   └── markdown_sync.py       # smartnotes/*.md 双向同步 & 项目汇总笔记导出
│   └── ui/
│       ├── card_renderer.py       # QtWebEngine 4x (384 DPI) 离屏渲染与防白板校验
│       ├── floating_editor.py     # 可拖动/八向缩放无边框悬浮编辑器
│       ├── docked_menubar.py      # KiCad 原理图顶部吸附菜单条与编辑器集成顶栏
│       ├── help_dialog.py         # 常用公式模板选择器与 Markdown/LaTeX/表达式速查
│       ├── hotkey_dialog.py       # 图形化快捷键录制与自定义设置弹窗
│       └── web_assets/            # 离线前端资源（CodeMirror 6 / KaTeX / Marked）
├── kicad_plugin/
│   ├── metadata.json              # KiCad PCM v1 元数据 (v0.4.0)
│   ├── plugins/smartnote_action.py# KiCad ActionPlugin 启动入口
│   ├── install_plugin.py          # 本地开发版一键安装脚本
│   ├── build_pcm_zip.py           # 轻量本地开发版 PCM 打包脚本
│   └── build_standalone_pcm.py    # Windows 独立版 PyInstaller + 资源瘦身 + PCM 打包
└── tests/                         # 单元测试与集成测试（90+ 测试用例）
```

---

## 4. 分阶段开发路线图与里程碑状态

### Phase 1：表达式求值内核与 `.kicad_sch` 无损读写器 — ✅ 已完成
* 实现 `unit_lexer.py`、`evaluator.py` 与 `sexpr_parser.py`，采用 PNG `tEXt` 数据块无损嵌入 JSON 元数据，100% 兼容 KiCad 9/10 与 ERC 检查。

### Phase 2：Web 富文本排版与 4x 高 DPI 离线渲染器 — ✅ 已完成
* 完成全离线 `editor.html` + `cad_theme.css` + `renderer.js`（CodeMirror 6 + Marked + KaTeX + 本地字体），实现 4x（384 DPI）渲染、三种底纹模式与防空白帧检测兜底。

### Phase 3：浮窗编辑器、吸附菜单条与实时联动闭环 — ✅ 已完成
* 完成可拖动/八向缩放悬浮编辑器、原理图顶部吸附菜单条、单实例 IPC 唤起、`watchdog` 保存自动重算、`smartnotes/*.md` 双向同步及 `Ctrl+V` UUID 兼容。

### Phase 4（v0.3.0 – v0.4.0）：易用性跃升、包体瘦身与 CI 自动发版 — ✅ 已完成
* **用户体验**：中英文双语界面（默认跟随系统、实时切换）、内置帮助菜单与 7 套硬件公式模板、一键导出项目汇总 Markdown 笔记、可自定义全局快捷键（默认 `Ctrl+Alt+N/E/U/R`）、修复 KiCad 9 `eeschema.json` 自动关联。
* **包体瘦身**：`build_standalone_pcm.py` 自动裁剪 PySide6/Chromium 冗余 DevTools 调试包、非中英翻译包与未用 QML 目录，显著减小独立版 ZIP 体积并减少数千个碎文件。
* **CI/CD 自动化**：接入 GitHub Actions（`ci.yml` 自动回归测试 + `release.yml` 推 `v*` tag 自动编译瘦身版 Windows PCM 包并发布 GitHub Release）。

### Phase 5（规划中）：PyPI 分发、跨平台支持与更轻量渲染探索
1. **标准 `pip` / PyPI 发布**：将 `pyproject.toml` 升级为标准可安装 Python 包，支持 `pip install kicad-smartnote` / `uvx kicad-smartnote`（~0.6 MB wheel 包）并在 GitHub Actions 中自动发布 PyPI。
2. **Linux / macOS 跨平台适配**：解耦 Win32 专属钩子，优先实现 Linux / macOS 下的优雅降级（CLI、托盘、悬浮编辑器、自动保存监听与笔记汇总导出），视社区需求补齐平台窗口集成。
3. **更轻量桌面渲染探索**：评估 Windows 原生 Edge WebView2 或其他轻量化渲染方案，进一步将独立安装包体积从 ~160 MB 级压降至 ~20–30 MB 级。
