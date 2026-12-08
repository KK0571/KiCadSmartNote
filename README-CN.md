<p align="center">
  <img src="https://raw.githubusercontent.com/KK0571/KiCadSmartNote/main/src/kicad_smartnote/ui/assets/icon.png" width="96" height="96" alt="KiCad SmartNote Logo" />
</p>

<h1 align="center">KiCad SmartNote</h1>

<p align="center">
  <a href="README.md">English</a> | <strong>简体中文</strong> | <a href="CHANGELOG.md">更新日志 (Changelog)</a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/License-MIT-green" alt="License: MIT" />
  <img src="https://img.shields.io/badge/KiCad-9%20%2F%2010-1e3a8a" alt="KiCad 9/10" />
  <img src="https://img.shields.io/badge/Co--created%20by-Human%20HW%20Engineer%20%2B%20Gemini%204%20Neon-6366f1" alt="Co-created by Human HW Engineer + Gemini 4 Neon" />
</p>

面向 **KiCad 9 / 10** 的参数化工程计算与富文本图注插件系统。  
在原理图中直接编写 **Markdown + GFM 工程表格 + LaTeX 公式（KaTeX 离线渲染）+ 带物理量纲的元件参数实时计算**，将渲染结果与源码无损内嵌在 **4x（384 DPI）PNG 的 `tEXt` 元数据块**中——**零外部强制依赖、100% 离线运行、原生兼容 KiCad 保存 / 撤销 / Git 版本管理与 ERC 检查**。

---

## 目录

- [效果预览](#效果预览)
- [核心特性](#核心特性)
- [快速开始](#快速开始)
  - [方式一：直接使用独立 PCM 安装包（Windows & Linux，推荐普通用户）](#方式一直接使用独立-pcm-安装包windows--linux推荐普通用户)
  - [方式二：通过 `pip` / `pipx` / `uv` 安装（Windows / Linux / macOS）](#方式二通过-pip--pipx--uv-安装windows--linux--macos)
  - [方式三：通过 AUR 安装（Arch Linux）](#方式三通过-aur-安装arch-linux)
  - [方式四：源码运行（开发者）](#方式四源码运行开发者)
- [原理图操作与快捷键](#原理图操作与快捷键)
- [公式与模板语法速查](#公式与模板语法速查)
- [开发、测试与打包](#开发测试与打包)
  - [运行测试](#运行测试)
  - [安装开发版 KiCad 插件](#安装开发版-kicad-插件)
  - [构建 KiCad PCM 安装包](#构建-kicad-pcm-安装包)
- [项目结构](#项目结构)
- [日志与排障](#日志与排障)
- [开发说明](#开发说明)
- [License](#license)

---

## 效果预览

### KiCad 原理图顶部吸附菜单条与半透明参数化卡片
![KiCad 原理图吸附菜单条与渲染后的 SmartNote 卡片](Screenshots/SmartNote%20card%20.png)

### 悬浮双栏编辑器（Markdown + KaTeX 公式 + 实时预览）
![SmartNote 悬浮编辑器窗口与实时预览](Screenshots/ScreenShot2-editor%20window.png)

---

## 核心特性

- **物理量纲参数化计算（Pint + AST 安全求值）**
  - 直接引用当前原理图元件位号与属性：`{{ R1 }}`、`{{ R1.pkg }}`、`{{ R1.mpn }}`、`{{ R1.<CustomField> }}`。
  - 自动识别电子工程简写：`10k`、`4R7`、`0R`、`100n`、`4.7u`、`2.2p`、`10uH`、`3V3`、`1A5`、`16MHz` 等。
  - 内置工程函数与格式化管道：`par()`、`db20()`、`db10()`、`sqrt()`、`log10()`、`ln()` 以及 `| unit(...)`、`| pct(...)`、`| tol(...)`、`| round(...)`、`| eng(...)`。
  - 当引用的元件被删除时，卡片自动显示醒目红色错误提示 `ERR: <Ref> NOT FOUND`。
- **悬浮富文本编辑器 & 实时预览**
  - 内置离线 **CodeMirror 6 + Marked + KaTeX**，输入 `{{` 或 `@` 自动补全元件位号，输入 `R1.` 自动补全属性字段。
  - 支持自由拖动、八向缩放与集成菜单栏；默认**关闭失焦自动提交**，方便切换查阅数据手册，通过「完成渲染」/ `Ctrl+Enter` / `Esc` 明确提交。
  - 支持三种卡片底纹模式：**半透明浅底（默认 `translucent`）**、**全透明底（`transparent`）**、**纯白 / 纯色底（`solid`）**。
  - **中英文双语界面**：默认自动跟随系统语言，可随时通过菜单 **🌐 语言 / Language** 实时切换简体中文 / English（无需重启）。
- **KiCad 原理图深度集成**
  - **可拖动吸附菜单条**：自动贴附在 KiCad 9/10 原理图编辑器窗口右上角（记忆相对位置），自动识别并绑定当前激活的 `.kicad_sch` 及层级子页。
  - **选中即改 / 即更**：支持 `Ctrl+Alt+N`（新建）、`Ctrl+Alt+E`（编辑选中卡片）、`Ctrl+Alt+U`（仅更新选中卡片）、`Ctrl+Alt+R`（批量重算整页）、`Ctrl+V`（粘贴最新卡片），均可通过 **⌨️ 快捷键设置...** 自定义修改或禁用。
  - **保存自动重算**：后台 `watchdog` 监听 `.kicad_sch` 保存事件，在 KiCad 按 `Ctrl+S` 后自动重算变更元件关联的卡片。
  - **单实例 IPC 唤起**：重复点击 KiCad 工具栏 `SN` 图标时自动唤醒已有实例，不重复拉起进程。
- **双向 Markdown 源码同步（`smartnotes/`）与项目汇总导出**
  - 自动在工程目录下生成 `<工程目录>/smartnotes/<卡片名称>.md`（带轻量 YAML Frontmatter），便于 Git Diff 与外部编辑器（VS Code / Obsidian 等）直接编辑。
  - 修改 `.md` 并保存后，后台自动反向重算并回写到对应 `.kicad_sch` 卡片。
  - **一键导出项目汇总笔记**：自动扫描整个 KiCad 工程的多张原理图与 `smartnotes/` 目录，按最新元件参数求值后汇总输出到项目根目录的 `<项目名>_DesignNotes.md`（含目录与引用元件摘要）。
- **内置帮助菜单、常用公式模板与语法速查**
  - 非模态置顶 **帮助与模板** 窗口，内置 7 套常用硬件工程计算模板（RC 滤波、DC-DC 输出/UVLO、电阻分压与公差、运放增益、并联采样功耗、LED 限流电阻、关键元件 BOM 表）以及 Markdown / LaTeX / SmartNote 表达式与 KiCad S-Expression 语法示例，支持一键插入编辑器、新建卡片或复制。

---

## 快速开始

### 方式一：直接使用独立 PCM 安装包（Windows & Linux，推荐普通用户）

无需安装 Python、uv 或联网，从 [Releases](https://github.com/KK0571/KiCadSmartNote/releases) 下载对应平台的 `kicad-smartnote-<version>-win64-pcm.zip`（Windows 64 位）或 `kicad-smartnote-<version>-linux64-pcm.zip`（Linux x86_64），在 KiCad 9 主界面打开 **扩展内容管理器（Plugin and Content Manager）→ 从文件安装...** 即可完成安装。

> **Linux 说明**：Linux（X11 / Wayland）下顶部菜单条以可拖动置顶悬浮条形式显示；点击「完成渲染」后卡片会自动复制到系统剪贴板，切回 KiCad 原理图按 `Ctrl+V` 即可放置，`Ctrl+S` 后台自动重算完整支持。

详细图文步骤与快捷键说明见 [INSTALL.md](INSTALL.md)。

### 方式二：通过 `pip` / `pipx` / `uv` 安装（Windows / Linux / macOS）

```bash
# 推荐：独立沙箱安装（自动避开 Ubuntu 24.04/macOS 的 PEP 668 限制与全局 Qt 冲突）
uv tool install kicad-smartnote
# 或使用 pipx：
pipx install kicad-smartnote
# 或标准 pip（在虚拟环境或 Windows Python 3.11+ 下）：
python -m pip install kicad-smartnote

# 一键将工具栏图标注册到 KiCad 的 scripting/plugins 目录
kicad-smartnote --install-plugin
# （即使 Scripts 不在 PATH 中也能用模块方式运行：）
python -m kicad_smartnote --install-plugin

# 运行环境、依赖与 KiCad 插件注册一键自检
kicad-smartnote --doctor

# 直接从命令行启动伴侣进程
kicad-smartnote
# 如需卸载已注册的插件：
kicad-smartnote --uninstall-plugin
```

> **提示**：由于 Python 包安装规范不会在 `pip install` 阶段写入 KiCad 扩展目录，通过 `pip` 安装后**不会出现在 KiCad 插件管理器（PCM）的「已安装」列表中**。执行一次 `kicad-smartnote --install-plugin` 即可将图标注册到 KiCad 的 `scripting/plugins/` 目录（自动适配 Windows 重定向「我的文档」、Linux 原生与 Flatpak 及 macOS）；如果希望在 KiCad 插件管理器中统一管理，请使用**方式一（PCM `.zip` 安装包）**。

### 方式三：通过 AUR 安装（Arch Linux）

已由社区维护者（感谢 [taotieren](https://aur.archlinux.org/account/taotieren)）打包提交至 Arch User Repository，包名为 [`python-kicadsmartnote`](https://aur.archlinux.org/packages/python-kicadsmartnote)：

```bash
# 使用 yay（或 paru）直接安装
yay -Syu python-kicadsmartnote

# 一键将工具栏图标注册到 KiCad 的 scripting/plugins 目录
kicad-smartnote --install-plugin
```

> **Arch Linux / 发行版打包提示**：在 Arch Linux 中 `qt6-webengine` 是 `pyside6` 的可选依赖，请确保同时安装（`sudo pacman -S pyside6 qt6-webengine`）。在无头 chroot / CI 环境直接运行 `pytest` 时，`tests/conftest.py` 会在无显示会话下自动启用 `QT_QPA_PLATFORM=offscreen`。

### 方式四：源码运行（开发者）

#### 1. 环境要求
- **操作系统**：Windows 10 / 11（64 位）或 Linux（x86_64）
- **KiCad**：KiCad 9.0 及以上（兼容中/英文界面）
- **Python**：Python 3.11+（推荐使用 [uv](https://docs.astral.sh/uv/) 管理依赖）

#### 2. 安装依赖

```powershell
# 拉齐核心依赖、PySide6 UI、pytest 测试与 PyInstaller 打包依赖
uv sync --all-extras --all-groups
```

#### 3. 启动伴侣进程

```powershell
# 启动完整模式（原理图吸附菜单条 + 系统托盘 + 全局快捷键 + 自动监听）
uv run kicad-smartnote

# 指定初始绑定的原理图
uv run kicad-smartnote --sch path/to/project.kicad_sch

# 仅使用系统托盘与快捷键（不显示顶部吸附菜单条）
uv run kicad-smartnote --no-dock
```

#### 4. CLI 命令行模式

```powershell
# 运行环境与 KiCad 插件状态自检
uv run kicad-smartnote --doctor

# 单次重算指定原理图中的 SmartNote 卡片并退出
uv run kicad-smartnote --recalc path/to/project.kicad_sch

# 强制重算全部卡片（即使元件参数未变化）
uv run kicad-smartnote --recalc path/to/project.kicad_sch --force

# 无头后台监听模式（仅监听 Ctrl+S 自动重算，无托盘/菜单条）
uv run kicad-smartnote --watch-only path/to/project.kicad_sch

# 一键汇总整个工程的 SmartNote 到项目根目录 <项目名>_DesignNotes.md 并退出
uv run kicad-smartnote --export-notes path/to/project.kicad_sch
```

---

## 原理图操作与快捷键

打开 KiCad 9/10 原理图编辑器后，右上角会出现可拖动的吸附菜单条：

```text
⋮⋮ [ SmartNote ▾ ]  + 添加  ✎ 编辑  ↻ 更新  📋 粘贴
```

| 功能 | 菜单 / 按钮 | 快捷键 | 说明 |
| --- | --- | --- | --- |
| **添加新卡片** | `+ 添加` | `Ctrl+Alt+N` | 打开悬浮编辑器；确认后渲染 4x 高清 PNG 并贴入画布，左键放置 |
| **编辑选中卡片** | `✎ 编辑` | `Ctrl+Alt+E` | 在 KiCad 单击选中卡片后按 `Ctrl+Alt+E`，读取内嵌源码重新编辑并替换 |
| **更新选中卡片** | `↻ 更新` | `Ctrl+Alt+U` | 修改元件参数后，选中卡片按 `Ctrl+Alt+U` 触发保存并仅刷新该卡片 |
| **批量更新整页** | `SmartNote ▾ → 更新图纸全部` | `Ctrl+Alt+R` | 批量重算更新当前原理图内所有 SmartNote 卡片 |
| **粘贴最新卡片** | `📋 粘贴` | `Ctrl+V` | 将最近一次渲染的卡片再次粘贴到画布 |
| **自动监听保存** | 托盘 / 菜单勾选「自动监听保存」 | `Ctrl+S` | 默认开启；保存原理图后自动刷新受影响的卡片 |
| **打开源码目录** | `SmartNote ▾ → 打开 Markdown 源码目录` | — | 在资源管理器中打开 `<工程目录>/smartnotes/` |
| **导出项目汇总笔记** | `SmartNote ▾ → 导出项目汇总笔记 (.md)` | — | 将整个工程分散在各图纸中的 SmartNote 汇总导出到项目根目录 `<项目名>_DesignNotes.md` |
| **自定义快捷键** | `SmartNote ▾ → ⌨️ 快捷键设置...` | — | 自由修改或禁用全局快捷键（保存后立即生效） |
| **帮助与公式模板** | `❓ 帮助` / `SmartNote ▾ → 帮助与模板` | — | 打开常用公式模板选择器与 Markdown / LaTeX / 表达式语法速查窗口 |

---

## 公式与模板语法速查

| 语法示例 | 说明 | 输出示例 |
| --- | --- | --- |
| `{{ R1 }}` / `{{ R1.val }}` | 读取 `R1` 阻值并自动附带单位 | `10.00 kΩ` |
| `{{ R1.pkg }}` | 提取封装简称 | `0603` |
| `{{ R1.mpn }}` / `{{ R1.Tolerance }}` | 读取自定义属性字段（大小写不敏感） | `RC0603FR-0710KL` |
| `{{ 1 / (2 * pi * R1 * C1) \| unit('kHz', 2) }}` | RC 截止频率并指定单位与小数位 | `15.92 kHz` |
| `{{ R1 / (R1 + R2) \| pct(2) }}` | 百分比格式化 | `33.33%` |
| `{{ 3.3V * R1 / (R1 + R2) \| tol(0.01, 'V', 3) }}` | 带公差标注的输出电压 | `1.100 V (±1.0%)` |
| `{{ par(R1, R2) \| unit('kΩ', 2) }}` | 多电阻并联计算（支持 `0R`） | `6.67 kΩ` |
| `{{ db20(R2 / R1) \| unit('dB', 2) }}` | 电压增益转分贝 $20\log_{10}(A_v)$ | `6.02 dB` |
| `{{ 12345 \| eng(2) }}` / `{{ 3.14159 \| round(2) }}` | 工程计数法 / 固定小数位 | `12.35 k` / `3.14` |

支持标准 Markdown（标题、列表、引用块、代码块、GFM 对齐表格）以及 LaTeX 行内公式 `$...$`、块级公式 `$$...$$`。

---

## 开发、测试与打包

### 运行测试

```powershell
uv run pytest
```

### 安装开发版 KiCad 插件

将本地 `.venv` 绑定并安装到 KiCad 9 `scripting/plugins` 目录，同时生成静默启动脚本 `Start_KiCad_SmartNote.bat`：

```powershell
uv run python kicad_plugin/install_plugin.py --kicad-version 9.0
```

### 构建 KiCad PCM 安装包

```powershell
# 1. 构建轻量本地开发版 PCM 包（依赖本机 .venv）
uv run python kicad_plugin/build_pcm_zip.py

# 2. 构建 Windows 64 位独立完整版 PCM 包（PyInstaller 打包，目标机零依赖）
uv run python kicad_plugin/build_standalone_pcm.py
```

独立版构建产物位于 `dist/`：
- `dist/KiCadSmartNote/KiCadSmartNote.exe`
- `dist/kicad-smartnote-<version>-win64-pcm.zip`
- `dist/安装说明.md`

---

## 项目结构

```text
KiCadSmartNote/
├── src/kicad_smartnote/
│   ├── __main__.py                  # `python -m kicad_smartnote` 模块入口
│   ├── cli.py                       # 纯标准库 CLI（`--doctor` / `--install-plugin` 等）
│   ├── main.py                      # 伴侣主程序（吸附菜单条 / 托盘 / 快捷键 / CLI / IPC）
│   ├── i18n.py                      # 中英文双语国际化模块（默认跟随系统语言）
│   ├── hotkeys.py                   # 可自定义全局快捷键持久化与解析
│   ├── engine/
│   │   ├── unit_lexer.py            # 电子工程数值词法分析与单位归一化
│   │   └── evaluator.py             # 基于 Pint 的安全 AST 表达式求值与过滤器管道
│   ├── kicad_bridge/
│   │   ├── sexpr_parser.py          # .kicad_sch S-Expression 无损解析与 PNG tEXt 读写
│   │   ├── clipboard_bridge.py      # Windows 剪贴板 S-Expression 实时读写与粘贴桥接
│   │   ├── coord_mapper.py          # KiCad 窗口识别、标题解析与图纸自动绑定
│   │   ├── file_watcher.py          # watchdog 保存监听与增量重算调度
│   │   ├── markdown_sync.py         # <project>/smartnotes/*.md 双向同步
│   │   └── plugin_installer.py      # 跨平台 KiCad ActionPlugin 注册器
│   └── ui/
│       ├── card_renderer.py         # QtWebEngine 4x (384 DPI) 离线高清卡片渲染器
│       ├── floating_editor.py       # 可拖动/缩放的无边框悬浮编辑器
│       ├── docked_menubar.py        # KiCad 原理图顶部吸附菜单条与品牌 Logo
│       ├── help_dialog.py           # 公式模板、语法速查与版本检查/关于窗口
│       ├── hotkey_dialog.py         # 全局快捷键设置对话框
│       ├── assets/                  # 内置品牌 Logo 与预渲染 PNG 图标
│       └── web_assets/              # 离线前端资源（CodeMirror 6 / KaTeX / Marked）
├── kicad_plugin/
│   ├── metadata.json                # KiCad PCM v1 插件元数据
│   ├── plugins/smartnote_action.py  # KiCad ActionPlugin 入口
│   ├── install_plugin.py            # 开发版一键安装脚本
│   ├── build_pcm_zip.py             # 轻量 PCM zip 打包脚本
│   └── build_standalone_pcm.py      # Windows 独立完整版 PyInstaller + PCM 打包脚本
├── tests/                           # 单元测试与集成测试（含示例原理图夹具）
├── INSTALL.md                       # 面向终端用户的 Windows 独立版安装说明
└── pyproject.toml                   # 项目依赖与 pytest 配置
```

---

## 日志与排障

- **源码运行日志**：项目根目录下的 `smartnote_runtime.log`
- **独立版运行日志**：`%USERPROFILE%\.kicad_smartnote.log`

---

## 开发说明

本项目由人类硬件工程师提供概念设计、工程需求与实测验证 — **Co-created by Human HW Engineer + Gemini 4 Neon**。

---

## License

MIT
