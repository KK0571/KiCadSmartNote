# KiCad 智能参数化计算与富文本图注控件（KiCad SmartNote）PRD 与开发路线图

## 1. 产品概述与核心问题定义

### 1.1 背景与痛点

KiCad 9/10 原理图编辑器（`eeschema`）原生文本框仅支持纯文本与基础上下标，无法渲染 Markdown 排版与 LaTeX 数学公式；原生表格在边框样式、单元格对齐及混合排版上表现较差。工程师在原理图中标注分压比、采样增益、RC 截止频率等设计推导时，依赖手算静态文本，器件参数变更后极易出现“图纸算式与实际 BOM 参数不一致”的工程隐患。

### 1.2 产品定位

构建一个面向 KiCad 9/10 的**参数化计算与富文本图注控件系统（KiCad SmartNote）**。它在原理图画布上表现为高清矢量感图注卡片，支持**双击/热键原位激活编辑**、**实时引用原理图元件位号与参数值进行带单位工程计算**，并在**失去焦点（Blur）时自动渲染为高清透明图元回写至 `.kicad_sch**`。

### 1.3 架构约束与底层实现边界

* **KiCad 9/10 扩展边界**：KiCad 9 与 10 的 IPC API 仅支持在 PCB 编辑器中注册内置菜单插件，原理图编辑器插件入口需到 KiCad 11 才开放；但外部独立进程可通过 KiCad IPC API 与运行中的 KiCad 实例通信，并可无损读写 UTF-8 编码的 `.kicad_sch` S-expression 文件。
* **无损存储机制**：不产生散落的外部附属文件。卡片的原始 Markdown/LaTeX 源码、计算公式与关联元数据序列化为 JSON 后，直接嵌入 `.kicad_sch` 对应 `(image ...)` 节点旁或专用隐藏属性字段中，保证图纸拷贝、Git 版本管理与归档的完整性。

---

## 2. 功能需求规格（PRD）

### 2.1 交互状态机（双态切换）

| 状态 | 触发条件 | 界面表现与行为 |
| --- | --- | --- |
| **渲染展示态（默认）** | 启动加载、编辑框失去焦点（`onBlur`）、按下 `Ctrl+Enter` 或 `Esc` | 隐藏编辑器窗口；后台完成表达式求值与富文本排版，光栅化为 300/600 DPI 透明背景 PNG，更新至 `.kicad_sch` 对应坐标；卡片右下角显示校验状态微标（如 `✓ Synced` 或 `⚠ R11 Changed`）。 |
| **源码编辑态** | 在 KiCad 画布中双击目标卡片区域（或选中卡片后按全局热键 `Alt+E`） | 在鼠标光标/卡片原位弹出无边框置顶浮动编辑器（内嵌 CodeMirror 6 编辑器）；加载当前卡片源码；输入 `@` 或 `{{` 时触发当前原理图元件位号与属性自动补全。 |

### 2.2 表达式与引用引擎（DSL 规范）

#### 1. 元件属性引用语法

支持跨层级原理图（Hierarchical Sheets）检索元件，基本语法为 `{{ <Ref>.<Attr> }}`（简写 `{{ <Ref> }}` 默认取数值）：

* `{{ R11 }}` / `{{ R11.val }}`：提取 `R11` 的 `Value` 字段并解析为带量纲数值（如 `10k` $\rightarrow 10000\,\Omega$）。
* `{{ R11.pkg }}`：提取封装名称（如 `0603`）。
* `{{ R11.mpn }}` / `{{ R11.<CustomField> }}`：提取自定义属性字段（如料号、耐压、温漂）。

#### 2. 工程单位词法与运算

* **常见简写自动识别**：支持 `10k`、`4R7`、`100n`、`4.7u`、`2.2p`、`3V3` 等工程师习惯写法，自动映射到国际单位制（SI）量纲。
* **数学函数与常量**：内置 `pi`、`e`、`sqrt()`、`log10()`、`db20()`（电压增益转 dB）、`par(R1, R2)`（电阻并联计算 $R_1 \parallel R_2$）。
* **格式化管道（Filters）**：
* `{{ 1 / (2 * pi * R12 * C8) | unit('kHz', 2) }}` $\rightarrow$ 输出 `15.92 kHz`
* `{{ R11 / (R11 + R12) | pct(2) }}` $\rightarrow$ 输出 `33.33%`
* `{{ 3.3V * R11 / (R11 + R12) | tol(0.01, 'V', 3) }}` $\rightarrow$ 输出 `1.100 V (±1.0%)`



### 2.3 富文本与排版渲染规范

* **Markdown 扩展**：支持标题（`###`）、无序/有序列表、加粗、行内代码、引用块及 GFM 表格。
* **LaTeX 公式**：支持行内公式 `$ ... $` 与块级公式 `$$ ... $$`（基于 KaTeX 本地离线渲染，零网络延迟）。
* **CAD 专用样式主题**：
* 提供**浅色图纸主题**（白底/透明底、深灰正文、藏青色公式高亮、细线表格边框）与**暗色主题**。
* 表格强制等宽数字对齐（`tabular-nums`），表头浅底色填充，彻底解决原生表格字体不齐与压线问题。



### 2.4 变更感知与一致性校验

* 后台监听当前工程 `.kicad_sch` 文件修改时间（`mtime`）或通过 KiCad IPC 轮询原理图元件变更。
* 当被引用的元件（如 `R11`）阻值在 KiCad 中被修改并保存后，SmartNote 自动重新计算关联卡片并刷新图像；若存在引用位号被删除，卡片右上角渲染醒目红色角标 `ERR: R11 NOT FOUND`。

---

## 3. 系统架构与技术选型（适配 Windows 11 本地环境）

```
+-------------------------------------------------------------------+
| KiCad 9/10 Schematic Editor (eeschema)                            |
|  - 渲染承载：(.kicad_sch 中的 (image ...) 节点，Base64 PNG 数据)      |
|  - 源码持久化：嵌入节点的自定义标识与 Base64 JSON 元数据               |
+-------------------------------------------------------------------+
         ▲                                          │
         │ 3. 无损修改 S-Expr 并触发重载              │ 1. 全局鼠标双击/热键钩子
         │                                          ▼
+-------------------------------------------------------------------+
| SmartNote Desktop Companion (Windows 后台托盘进程)                 |
|  - Core Backend (Python 3.11+):                                   |
|      * sexpdata / 自定义 AST 解析器：读写 .kicad_sch 节点与元件表    |
|      * pint + sympy：带物理量纲的工程公式求值引擎                    |
|      * pywin32 / pynput：监听 KiCad 窗口双击坐标并映射图纸坐标系      |
|  - Floating UI & Renderer (PySide6 + QWebEngineView):             |
|      * 编辑器层：CodeMirror 6 (Markdown + LaTeX + @位号补全)       |
|      * 排版层：Marked + KaTeX + 自定义 CAD CSS                      |
|      * 导出层：Offscreen WebEngine 截取高 DPI 透明 PNG              |
+-------------------------------------------------------------------+

```

### 建议目录结构（可直接交由 Antigravity 初始化）

```text
kicad-smartnote/
├── pyproject.toml                 # 依赖管理 (uv / pip): pyside6, pint, sexpdata, watchdog, pywin32
├── src/
│   ├── main.py                    # 系统托盘入口、全局热键与双击事件分发
│   ├── kicad_bridge/
│   │   ├── sexpr_parser.py        # .kicad_sch 解析器：提取全层级元件表 & 读写 SmartNote 图像节点
│   │   ├── coord_mapper.py        # 屏幕像素坐标 <-> KiCad 原理图毫米坐标映射
│   │   └── file_watcher.py        # 基于 watchdog 的图纸保存监听与自动重算触发器
│   ├── engine/
│   │   ├── unit_lexer.py          # 工程简写预处理 (10k, 4R7, 100n, par() 函数展开)
│   │   └── evaluator.py           # 基于 pint 的安全表达式求值与格式化管道
│   └── ui/
│       ├── floating_editor.py     # 无边框置顶浮窗、失焦(focusOut)事件绑定
│       └── web_assets/
│           ├── editor.html        # CodeMirror 6 + KaTeX + Marked 单页前端
│           ├── cad_theme.css      # 工程表格与公式卡高对比度样式表
│           └── renderer.js        # 失焦渲染、DOM 转高清透明 PNG Base64 逻辑
└── tests/
    ├── fixtures/sample.kicad_sch  # 测试用 KiCad 10 原理图样例
    ├── test_evaluator.py          # 单位换算与公式求值单元测试
    └── test_sexpr_roundtrip.py    # 原理图无损读写与 ERC 兼容性测试

```

---

## 4. 分阶段开发路线图（Antigravity 执行计划）

### Phase 1：表达式求值内核与 `.kicad_sch` 无损读写器（Milestone 1）

* **任务目标**：脱离 GUI，在 CLI 下跑通“读取原理图元件 $\rightarrow$ 计算表达式 $\rightarrow$ 写回图像节点”的闭环。
* **核心任务**：
1. 实现 `sexpr_parser.py`：解析 `.kicad_sch` 中所有 `(symbol ...)` 节点，构建 `{Ref: {val, pkg, fields}}` 字典；实现 `(image ...)` 节点的增删改，并在节点内注入 `(smartnote_meta "<base64_json>")` 自定义字段（需验证 KiCad 10 打开该文件时不报错且保存时不丢失该字段；若 KiCad 自动清理未知 S-expr token，则降级为在 PNG 图片的 `tEXt` PNG Chunk 中嵌入 JSON 源码，确保 100% 随图保留）。
2. 实现 `unit_lexer.py` 与 `evaluator.py`：支持 SI 工程单位换算、`par()` 并联运算及管道格式化。


* **验收标准（DoD）**：`pytest` 全部通过；修改测试 `.kicad_sch` 后，用 KiCad 10 正常打开且 ERC 检查 0 新增警告。

### Phase 2：Web 富文本排版与高 DPI 图像渲染器（Milestone 2）

* **任务目标**：实现高质量的 Markdown + LaTeX + 表格离线渲染管线。
* **核心任务**：
1. 构建离线 `editor.html` 与 `cad_theme.css`，集成 CodeMirror 6、Marked、KaTeX（全部本地化打包，不依赖外部 CDN）。
2. 实现实时预览与高清截图输出：利用 `html-to-image` 或 `QWebEngineView` 离屏抓取，以 4x 像素比（等效 ~384 DPI）导出透明背景 PNG，精确计算物理尺寸（mm）使字体大小与 KiCad 默认 1.27mm（50 mil）标注字号视觉协调。


* **验收标准（DoD）**：包含复杂分式公式与 5 列参数表的卡片渲染耗时 $< 150\text{ ms}$，在 KiCad 中缩放至 400% 边缘锐利无锯齿。

### Phase 3：浮窗编辑器、失焦重绘与全局交互钩子（Milestone 3）

* **任务目标**：实现“双击卡片激活编辑 $\rightarrow$ 失焦即渲染回写”的完整桌面交互体验。
* **核心任务**：
1. 使用 `PySide6` 构建无边框悬浮编辑器窗口，绑定 `QEvent.WindowDeactivate`（失去焦点）事件自动触发渲染管线并隐藏窗口。
2. 实现自动补全（Autocomplete）：输入 `{{` 或 `@` 时，动态读取当前打开工程的元件位号列表供选择。
3. 接入 Windows 全局快捷键（如 `Alt+N` 新建卡片、`Alt+E` 编辑选中卡片）与鼠标双击钩子；同时结合 `watchdog` 实现“在 KiCad 中改完电阻阻值并按 `Ctrl+S` 后，关联公式卡片 1 秒内自动重算更新”。


* **验收标准（DoD）**：从双击唤醒编辑框、修改公式到点击画布空白处失焦完成图像替换，全流程流畅无卡顿，不破坏原有撤销栈与连线拓扑。

---

