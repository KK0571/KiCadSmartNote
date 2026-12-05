"""Lightweight bilingual (Simplified Chinese / English) localization for KiCad SmartNote.

Features:
- Defaults to `"auto"` (follows the operating system UI language: Chinese -> `zh_CN`,
  all other locales -> `en_US`).
- Supports manual runtime switching (`auto`, `zh_CN`, `en_US`) with persistence in
  `~/.kicad_smartnote_prefs.json`.
- Zero external dependencies and PyInstaller-friendly (pure Python dictionary).
"""

from __future__ import annotations

import ctypes
import json
import locale
import sys
from pathlib import Path
from typing import Any

LANG_AUTO = "auto"
LANG_ZH_CN = "zh_CN"
LANG_EN_US = "en_US"

VALID_LANG_PREFS: tuple[str, ...] = (LANG_AUTO, LANG_ZH_CN, LANG_EN_US)
SUPPORTED_LANGS: tuple[str, ...] = (LANG_ZH_CN, LANG_EN_US)

DEFAULT_PREFS_PATH = Path.home() / ".kicad_smartnote_prefs.json"

_current_pref: str = LANG_AUTO
_prefs_loaded: bool = False


STRINGS: dict[str, dict[str, str]] = {
    LANG_ZH_CN: {
        # Common / Menu bar
        "menu.auto_follow_sch": "自动跟随当前图纸",
        "menu.current_sch": "当前图纸: {label}",
        "menu.add_note": "➕ 添加 SmartNote 到图纸{hk}",
        "menu.edit_selected": "✎ 编辑选中 SmartNote{hk}",
        "menu.update_selected": "↻ 更新选中 SmartNote{hk}",
        "menu.update_all": "⟳ 更新图纸全部 SmartNote{hk}",
        "menu.paste_latest": "📋 粘贴最新卡片到画布 (Ctrl+V)",
        "menu.open_notes_dir": "📝 打开 Markdown 源码目录 (smartnotes)",
        "menu.export_notes": "📤 导出项目汇总笔记 (.md)",
        "menu.select_sch": "📂 手动指定原理图 (.kicad_sch)...",
        "menu.auto_watch": "自动监听保存 (watchdog)",
        "menu.hotkey_settings": "⌨️ 快捷键设置...",
        "menu.help_submenu": "❓ 帮助与模板",
        "menu.help_templates": "📐 常用公式模板选择器...",
        "menu.help_syntax": "📖 语法速查 (Markdown / LaTeX / 表达式)...",
        "menu.help_about": "ℹ️ 版本查询与关于 (v{version})...",
        "menu.help_github": "🔗 GitHub 仓库 (KK0571/KiCadSmartNote)",
        "menu.reset_bar_pos": "重置菜单条到右上角",
        "menu.hide_dock_bar": "隐藏顶部菜单条（保留托盘）",
        "menu.quit": "⏻ 退出 SmartNote",
        # Docked & Editor toolbar quick buttons
        "btn.add": "+ 添加",
        "btn.add_tip": "自动绑定当前图纸并添加 SmartNote 卡片{hk}",
        "btn.edit": "✎ 编辑",
        "btn.edit_tip": "编辑选中的 SmartNote 卡片{hk}",
        "btn.update": "↻ 更新",
        "btn.update_tip": "更新选中的 SmartNote 卡片{hk}；菜单可批量更新全部{hk_all}",
        "btn.paste": "📋 粘贴",
        "btn.paste_tip": "将最近渲染好的 SmartNote 卡片直接粘贴到 KiCad 画布 (Ctrl+V)",
        "btn.help": "❓ 帮助",
        "btn.help_tip": "打开常用公式模板选择器与 Markdown / LaTeX / 表达式语法速查",
        "btn.quit_tip": "退出 SmartNote",
        "dock.grip_tip": "按住拖动可调整 SmartNote 菜单条位置",
        # Editor integrated header bar
        "editor_bar.header_tip": "按住顶部栏空白处可拖动移动 SmartNote 编辑窗",
        "editor_bar.grip_tip": "按住拖动可移动 SmartNote 编辑窗",
        "editor_bar.drag_hint": "拖动可移动窗口",
        "editor_bar.close_tip": "关闭编辑窗（不渲染）",
        # Background mode submenu
        "bg.submenu": "🎨 卡片底纹",
        "bg.translucent": "半透明浅底（默认）",
        "bg.transparent": "全透明底",
        "bg.solid": "纯白 / 纯色底",
        # Language submenu
        "lang.submenu": "🌐 语言 / Language",
        "lang.auto": "跟随系统 (Auto)",
        "lang.zh_CN": "简体中文",
        "lang.en_US": "English",
        # Tray menu
        "tray.unbound": "未绑定原理图（打开 KiCad 后自动识别）",
        "tray.watching": "监听中: {name}",
        "tray.select_sch": "选择原理图 (.kicad_sch)...",
        "tray.add_note": "➕ 添加 SmartNote 卡片{hk}",
        "tray.edit_selected": "✎ 编辑选中 SmartNote{hk}",
        "tray.update_selected": "↻ 更新选中 SmartNote{hk}",
        "tray.update_all": "⟳ 更新图纸全部卡片{hk}",
        "tray.paste_latest": "📋 粘贴最新卡片到画布 (Ctrl+V)",
        "tray.open_notes_dir": "📝 打开 Markdown 源码目录 (smartnotes)",
        "tray.export_notes": "📤 导出项目汇总笔记 (.md)",
        "tray.hotkey_settings": "⌨️ 快捷键设置...",
        "tray.show_dock": "显示 KiCad 顶部吸附菜单条",
        "tray.auto_watch": "自动监听 KiCad 保存 (watchdog)",
        "tray.quit": "退出 SmartNote",
        # Hotkey Settings Dialog
        "hotkey.window_title": "KiCad SmartNote — 快捷键设置",
        "hotkey.hint": "点击输入框后直接按下新的组合键（需包含 Ctrl / Alt / Shift 等修饰键或 F1-F12）；点击 ✕ 可禁用该快捷键：",
        "hotkey.action.new_note": "添加 SmartNote 卡片",
        "hotkey.action.edit_note": "编辑选中 SmartNote",
        "hotkey.action.update_selected": "更新选中 SmartNote",
        "hotkey.action.recalc_all": "更新图纸全部卡片",
        "hotkey.clear_tip": "清空（禁用此快捷键）",
        "hotkey.reset_btn": "恢复默认",
        "hotkey.cancel_btn": "取消",
        "hotkey.save_btn": "保存并生效",
        "hotkey.err_invalid": "快捷键「{combo}」无效，请使用 Ctrl / Alt / Shift 组合键或功能键 F1-F12。",
        "hotkey.err_duplicate": "快捷键「{combo}」重复，请为每个操作设置不同的组合键。",
        "notify.hotkeys_saved_title": "快捷键已更新",
        "notify.hotkeys_saved_msg": "新的快捷键配置已保存并立即生效。",
        "notify.hotkeys_conflict_title": "部分快捷键注册冲突",
        "notify.hotkeys_conflict_msg": "以下快捷键已被系统或其他软件占用：{failed}。可在「快捷键设置」中修改。",
        # Help & Templates Dialog
        "help.window_title": "KiCad SmartNote — 帮助与公式模板",
        "help.tab_templates": "📐 常用公式模板",
        "help.tab_expr": "⚡ SmartNote 表达式",
        "help.tab_markdown": "📝 Markdown 语法",
        "help.tab_latex": "∑ LaTeX 公式",
        "help.tab_about": "ℹ️ 版本与关于",
        "help.templates_hint": "选择常用硬件工程计算模板，一键插入当前编辑器、新建卡片或复制源码：",
        "help.insert_btn": "插入到编辑器",
        "help.new_card_btn": "新建为卡片",
        "help.copy_btn": "复制源码",
        "help.copied_status": "已复制到剪贴板 ✓",
        "help.inserted_status": "已插入到编辑器 ✓",
        "help.syntax_hint": "点击任意示例右侧按钮可快速复制或插入到编辑器：",
        "help.close_btn": "关闭",
        "help.about_tagline": "面向 KiCad 9/10 原理图的参数化工程计算与富文本图注插件（Markdown + LaTeX + 元件实时联动）",
        "help.about_version_label": "当前版本",
        "help.about_python_label": "Python 运行时",
        "help.about_mode_label": "运行方式",
        "help.about_mode_frozen": "独立打包版 (Standalone PCM)",
        "help.about_mode_pip": "Python pip 安装包",
        "help.about_mode_source": "源码开发模式",
        "help.about_repo_label": "开源仓库",
        "help.about_license_label": "开源协议",
        "help.about_check_btn": "🔍 检查最新版本",
        "help.about_checking": "正在向 GitHub 查询最新版本...",
        "help.about_up_to_date": "✓ 当前已是最新版本 (v{current})",
        "help.about_update_available": "⬆ 发现新版本 {latest}（当前 v{current}）",
        "help.about_check_failed": "⚠ 检查更新失败（可能处于离线状态）：{error}",
        "help.about_open_github": "🌐 打开 GitHub 仓库",
        "help.about_open_releases": "📦 查看发布版本 (Releases)",
        "help.about_download_release": "⬇ 前往下载最新版本",
        "help.footer_repo_link": "v{version} · GitHub 仓库",
        # Export notifications
        "notify.export_ok_title": "项目设计笔记已汇总导出",
        "notify.export_ok_msg": "已汇总 {sheets} 张图纸中的 {notes} 条笔记 → {filename}",
        "notify.export_empty_title": "未发现可导出的笔记",
        "notify.export_empty_msg": "已扫描 {sheets} 张图纸，暂未找到 SmartNote 卡片，已生成空白汇总文件：{filename}",
        "notify.export_fail_title": "导出汇总笔记失败",
        # Dialogs
        "dialog.select_sch_title": "选择 KiCad 原理图文件",
        "dialog.select_sch_filter": "KiCad Schematic (*.kicad_sch)",
        "dialog.pick_note_title": "选择要编辑的 SmartNote 卡片",
        "dialog.pick_note_label": "卡片列表:",
        # Notifications
        "notify.wake_title": "SmartNote 已唤起",
        "notify.wake_msg": "悬浮菜单条已显示在 KiCad 原理图编辑器中（{summary}）。",
        "notify.recalc_error_title": "重算出错",
        "notify.bound_title": "已绑定原理图",
        "notify.bound_msg": "当前原理图: {name}",
        "notify.auto_recalc_title": "SmartNote 已自动重算更新",
        "notify.auto_recalc_msg": "已刷新 {count} 张卡片{detail}，耗时 {elapsed:.0f} ms。",
        "notify.open_dir_error_title": "无法打开目录",
        "notify.md_synced_title": "外部 Markdown 已反向同步",
        "notify.md_synced_msg": "{name} 已重算写回图纸（{elapsed:.0f} ms, {status}）。在 KiCad 中可点「↻ 更新」原位刷新或「📋 粘贴」放置最新卡片。",
        "notify.md_rendered_title": "外部 Markdown 已重新渲染",
        "notify.md_rendered_msg": "{name} 已按最新参数渲染（{elapsed:.0f} ms, {status}），请点「📋 粘贴」放置到 KiCad 画布。",
        "notify.tip_title": "提示",
        "notify.no_kicad_recalc_all": "未检测到激活的 KiCad 原理图窗口，已转为重算整张图纸。",
        "notify.no_note_to_update_title": "暂无可更新的 SmartNote 卡片",
        "notify.no_note_to_update_msg": "请先点击「+ 添加」创建卡片，或在 KiCad 中单击选中一张卡片后再点更新。",
        "notify.updated_replaced_title": "SmartNote 选中卡片已原位替换",
        "notify.updated_ready_title": "SmartNote 已按最新参数重算并准备粘贴",
        "notify.updated_msg": "耗时 {elapsed:.0f} ms ({status})，单击画布放置并按 Ctrl+S 保存。",
        "notify.no_paste_title": "暂无待粘贴卡片",
        "notify.no_paste_msg": "请先点击「+ 添加」或「✎ 编辑」生成一张 SmartNote 卡片。",
        "notify.copied_paste_title": "SmartNote 已复制到剪贴板",
        "notify.copied_paste_msg": "请切回 KiCad 原理图画布按 Ctrl+V 粘贴放置卡片。",
        "notify.no_kicad_paste_title": "未检测到 KiCad 窗口",
        "notify.no_kicad_paste_msg": "请先切换到 KiCad 原理图编辑器窗口再点粘贴。",
        "notify.pasted_replaced_title": "SmartNote 已替换到 KiCad 画布",
        "notify.pasted_added_title": "SmartNote 已添加到 KiCad 画布",
        "notify.pasted_msg": "渲染耗时 {elapsed:.0f} ms ({width}×{height} px)。在画布点击定位并按 Ctrl+S 保存。",
        "notify.writeback_title": "SmartNote 渲染已写回图纸文件",
        "notify.writeback_msg": "卡片已更新 ({width}×{height} px, {elapsed:.0f} ms)。",
        "notify.render_failed_title": "SmartNote 渲染失败",
        "notify.render_failed_msg": "详情已写入 smartnote_runtime.log",
        # Editor HTML / JS frontend strings
        "web.name_label": "名称",
        "web.name_field_title": "设置卡片名称（对应项目目录 smartnotes/<名称>.md，留空自动取首行标题）",
        "web.name_placeholder": "如 RC滤波计算（留空取首行标题）",
        "web.shortcut_hint": "@ / {{ 补全 · Ctrl+Enter 渲染",
        "web.bg_toggle_title": "切换卡片底纹：半透明浅底 / 全透明底 / 纯白底",
        "web.bg_translucent": "半透明",
        "web.bg_transparent": "透明底",
        "web.bg_solid": "纯白底",
        "web.theme_dark": "暗色",
        "web.theme_light": "浅色",
        "web.commit_btn": "完成渲染",
        "web.resize_grip_title": "拖动调整编辑窗大小",
        "web.cm_placeholder": "输入 Markdown、$LaTeX$ 公式或 {{ R11 / (R11 + R12) | pct(2) }}...",
        # Default new card template
        "template.default_card": (
            "### 设计参数校验\n\n"
            "> 在此编写说明或公式，输入 `{{` 或 `@` 自动补全当前原理图元件位号。\n\n"
            "| 位号 | 参数值 | 封装 | 备注 |\n"
            "| :--- | ---: | :---: | :--- |\n"
            "| `R1` | {{ R1 }} | {{ R1.pkg }} | 示例行 |\n"
        ),
    },
    LANG_EN_US: {
        # Common / Menu bar
        "menu.auto_follow_sch": "Auto-follow active schematic",
        "menu.current_sch": "Schematic: {label}",
        "menu.add_note": "➕ Add SmartNote to Schematic{hk}",
        "menu.edit_selected": "✎ Edit Selected SmartNote{hk}",
        "menu.update_selected": "↻ Update Selected SmartNote{hk}",
        "menu.update_all": "⟳ Update All SmartNotes on Sheet{hk}",
        "menu.paste_latest": "📋 Paste Latest Card to Canvas (Ctrl+V)",
        "menu.open_notes_dir": "📝 Open Markdown Source Folder (smartnotes)",
        "menu.export_notes": "📤 Export Project Notes Summary (.md)",
        "menu.select_sch": "📂 Select Schematic (.kicad_sch)...",
        "menu.auto_watch": "Auto-watch on Save (watchdog)",
        "menu.hotkey_settings": "⌨️ Hotkey Settings...",
        "menu.help_submenu": "❓ Help & Templates",
        "menu.help_templates": "📐 Formula Template Picker...",
        "menu.help_syntax": "📖 Syntax Reference (Markdown / LaTeX / Expressions)...",
        "menu.help_about": "ℹ️ Version & About (v{version})...",
        "menu.help_github": "🔗 GitHub Repository (KK0571/KiCadSmartNote)",
        "menu.reset_bar_pos": "Reset Toolbar to Top-Right",
        "menu.hide_dock_bar": "Hide Docked Toolbar (Keep Tray)",
        "menu.quit": "⏻ Quit SmartNote",
        # Docked & Editor toolbar quick buttons
        "btn.add": "+ Add",
        "btn.add_tip": "Auto-bind active schematic and add a SmartNote card{hk}",
        "btn.edit": "✎ Edit",
        "btn.edit_tip": "Edit the selected SmartNote card{hk}",
        "btn.update": "↻ Update",
        "btn.update_tip": "Update the selected SmartNote card{hk}; use menu to update all{hk_all}",
        "btn.paste": "📋 Paste",
        "btn.paste_tip": "Paste the most recently rendered SmartNote card onto KiCad canvas (Ctrl+V)",
        "btn.help": "❓ Help",
        "btn.help_tip": "Open Formula Template Picker & Markdown / LaTeX / Expression Syntax Reference",
        "btn.quit_tip": "Quit SmartNote",
        "dock.grip_tip": "Drag to reposition the SmartNote toolbar",
        # Editor integrated header bar
        "editor_bar.header_tip": "Drag empty header area to move the SmartNote editor window",
        "editor_bar.grip_tip": "Drag to move the SmartNote editor window",
        "editor_bar.drag_hint": "Drag to move",
        "editor_bar.close_tip": "Close editor (without rendering)",
        # Background mode submenu
        "bg.submenu": "🎨 Card Background",
        "bg.translucent": "Translucent Light (Default)",
        "bg.transparent": "Fully Transparent",
        "bg.solid": "Solid White / Dark",
        # Language submenu
        "lang.submenu": "🌐 Language / 语言",
        "lang.auto": "Follow System (Auto)",
        "lang.zh_CN": "简体中文",
        "lang.en_US": "English",
        # Tray menu
        "tray.unbound": "No schematic bound (auto-detects active KiCad)",
        "tray.watching": "Watching: {name}",
        "tray.select_sch": "Select Schematic (.kicad_sch)...",
        "tray.add_note": "➕ Add SmartNote Card{hk}",
        "tray.edit_selected": "✎ Edit Selected SmartNote{hk}",
        "tray.update_selected": "↻ Update Selected SmartNote{hk}",
        "tray.update_all": "⟳ Update All Cards on Sheet{hk}",
        "tray.paste_latest": "📋 Paste Latest Card to Canvas (Ctrl+V)",
        "tray.open_notes_dir": "📝 Open Markdown Source Folder (smartnotes)",
        "tray.export_notes": "📤 Export Project Notes Summary (.md)",
        "tray.hotkey_settings": "⌨️ Hotkey Settings...",
        "tray.show_dock": "Show KiCad Docked Toolbar",
        "tray.auto_watch": "Auto-watch KiCad Saves (watchdog)",
        "tray.quit": "Quit SmartNote",
        # Hotkey Settings Dialog
        "hotkey.window_title": "KiCad SmartNote — Hotkey Settings",
        "hotkey.hint": "Click a box and press your desired shortcut (requires Ctrl / Alt / Shift or F1-F12); click ✕ to disable:",
        "hotkey.action.new_note": "Add SmartNote Card",
        "hotkey.action.edit_note": "Edit Selected SmartNote",
        "hotkey.action.update_selected": "Update Selected SmartNote",
        "hotkey.action.recalc_all": "Update All Cards on Sheet",
        "hotkey.clear_tip": "Clear (disable this hotkey)",
        "hotkey.reset_btn": "Reset Defaults",
        "hotkey.cancel_btn": "Cancel",
        "hotkey.save_btn": "Save & Apply",
        "hotkey.err_invalid": "Invalid hotkey '{combo}'. Use a Ctrl / Alt / Shift combination or F1-F12.",
        "hotkey.err_duplicate": "Duplicate hotkey '{combo}'. Assign a unique shortcut to each action.",
        "notify.hotkeys_saved_title": "Hotkeys Updated",
        "notify.hotkeys_saved_msg": "Your custom hotkey bindings have been saved and applied.",
        "notify.hotkeys_conflict_title": "Hotkey Registration Conflict",
        "notify.hotkeys_conflict_msg": "Already in use by another app: {failed}. Change them in Hotkey Settings.",
        # Help & Templates Dialog
        "help.window_title": "KiCad SmartNote — Help & Formula Templates",
        "help.tab_templates": "📐 Formula Templates",
        "help.tab_expr": "⚡ SmartNote Expressions",
        "help.tab_markdown": "📝 Markdown Syntax",
        "help.tab_latex": "∑ LaTeX Math",
        "help.tab_about": "ℹ️ Version & About",
        "help.templates_hint": "Pick a common hardware engineering template to insert into the editor, create a new card, or copy:",
        "help.insert_btn": "Insert into Editor",
        "help.new_card_btn": "New Card",
        "help.copy_btn": "Copy",
        "help.copied_status": "Copied to clipboard ✓",
        "help.inserted_status": "Inserted into editor ✓",
        "help.syntax_hint": "Click a snippet button to copy or insert it directly into the active editor:",
        "help.close_btn": "Close",
        "help.about_tagline": "Parametric engineering calculations & rich-text schematic notes for KiCad 9/10 (Markdown + LaTeX + live component sync)",
        "help.about_version_label": "Current Version",
        "help.about_python_label": "Python Runtime",
        "help.about_mode_label": "Install Mode",
        "help.about_mode_frozen": "Standalone Bundle (PCM)",
        "help.about_mode_pip": "Python pip Package",
        "help.about_mode_source": "Source Checkout",
        "help.about_repo_label": "Repository",
        "help.about_license_label": "License",
        "help.about_check_btn": "🔍 Check for Updates",
        "help.about_checking": "Checking GitHub Releases...",
        "help.about_up_to_date": "✓ You are up to date (v{current})",
        "help.about_update_available": "⬆ Update available: {latest} (current v{current})",
        "help.about_check_failed": "⚠ Update check failed (offline?): {error}",
        "help.about_open_github": "🌐 Open GitHub Repository",
        "help.about_open_releases": "📦 View Releases",
        "help.about_download_release": "⬇ Download Latest Release",
        "help.footer_repo_link": "v{version} · GitHub",
        # Export notifications
        "notify.export_ok_title": "Project Design Notes Exported",
        "notify.export_ok_msg": "Exported {notes} note(s) from {sheets} schematic(s) → {filename}",
        "notify.export_empty_title": "No SmartNote Cards Found",
        "notify.export_empty_msg": "Scanned {sheets} schematic(s); wrote empty summary file: {filename}",
        "notify.export_fail_title": "Failed to Export Project Notes",
        # Dialogs
        "dialog.select_sch_title": "Select KiCad Schematic File",
        "dialog.select_sch_filter": "KiCad Schematic (*.kicad_sch)",
        "dialog.pick_note_title": "Select SmartNote Card to Edit",
        "dialog.pick_note_label": "Cards:",
        # Notifications
        "notify.wake_title": "SmartNote Activated",
        "notify.wake_msg": "Docked toolbar is ready in KiCad Schematic Editor ({summary}).",
        "notify.recalc_error_title": "Recalculation Error",
        "notify.bound_title": "Schematic Bound",
        "notify.bound_msg": "Active schematic: {name}",
        "notify.auto_recalc_title": "SmartNote Auto-Updated",
        "notify.auto_recalc_msg": "Refreshed {count} card(s){detail} in {elapsed:.0f} ms.",
        "notify.open_dir_error_title": "Failed to Open Folder",
        "notify.md_synced_title": "External Markdown Synced",
        "notify.md_synced_msg": "{name} recalculated and saved to schematic ({elapsed:.0f} ms, {status}). Click '↻ Update' or '📋 Paste' in KiCad to refresh live.",
        "notify.md_rendered_title": "External Markdown Re-rendered",
        "notify.md_rendered_msg": "{name} rendered with latest values ({elapsed:.0f} ms, {status}). Click '📋 Paste' to place on KiCad canvas.",
        "notify.tip_title": "Notice",
        "notify.no_kicad_recalc_all": "No active KiCad schematic window detected; recalculated all cards on disk instead.",
        "notify.no_note_to_update_title": "No SmartNote Card to Update",
        "notify.no_note_to_update_msg": "Click '+ Add' to create a card first, or select a card in KiCad before updating.",
        "notify.updated_replaced_title": "SmartNote Card Replaced Live",
        "notify.updated_ready_title": "SmartNote Recalculated & Ready to Paste",
        "notify.updated_msg": "Rendered in {elapsed:.0f} ms ({status}). Click canvas to place and press Ctrl+S to save.",
        "notify.no_paste_title": "No Card Ready to Paste",
        "notify.no_paste_msg": "Click '+ Add' or '✎ Edit' first to render a SmartNote card.",
        "notify.copied_paste_title": "SmartNote Copied to Clipboard",
        "notify.copied_paste_msg": "Switch to KiCad Schematic Editor and press Ctrl+V to place the card.",
        "notify.no_kicad_paste_title": "KiCad Window Not Found",
        "notify.no_kicad_paste_msg": "Switch to the KiCad Schematic Editor window before pasting.",
        "notify.pasted_replaced_title": "SmartNote Replaced on KiCad Canvas",
        "notify.pasted_added_title": "SmartNote Added to KiCad Canvas",
        "notify.pasted_msg": "Rendered in {elapsed:.0f} ms ({width}×{height} px). Click canvas to place and press Ctrl+S to save.",
        "notify.writeback_title": "SmartNote Written to Schematic",
        "notify.writeback_msg": "Card updated ({width}×{height} px, {elapsed:.0f} ms).",
        "notify.render_failed_title": "SmartNote Render Failed",
        "notify.render_failed_msg": "See smartnote_runtime.log for details.",
        # Editor HTML / JS frontend strings
        "web.name_label": "Name",
        "web.name_field_title": "Card name (maps to <project>/smartnotes/<name>.md; leave blank to use first heading)",
        "web.name_placeholder": "e.g. RC Filter Calc (blank = first heading)",
        "web.shortcut_hint": "@ / {{ complete · Ctrl+Enter render",
        "web.bg_toggle_title": "Cycle card background: Translucent / Transparent / Solid",
        "web.bg_translucent": "Translucent",
        "web.bg_transparent": "Transparent",
        "web.bg_solid": "Solid",
        "web.theme_dark": "Dark",
        "web.theme_light": "Light",
        "web.commit_btn": "Finish Render",
        "web.resize_grip_title": "Drag to resize editor window",
        "web.cm_placeholder": "Write Markdown, $LaTeX$ math, or {{ R11 / (R11 + R12) | pct(2) }}...",
        # Default new card template
        "template.default_card": (
            "### Design Calculation\n\n"
            "> Write notes or formulas here. Type `{{` or `@` to autocomplete schematic components.\n\n"
            "| Ref | Value | Package | Notes |\n"
            "| :--- | ---: | :---: | :--- |\n"
            "| `R1` | {{ R1 }} | {{ R1.pkg }} | Example row |\n"
        ),
    },
}


def normalize_lang_pref(value: str | None) -> str:
    """Normalize a language preference into `'auto'`, `'zh_CN'`, or `'en_US'`."""
    if not value:
        return LANG_AUTO
    cleaned = str(value).strip().replace("-", "_")
    lower = cleaned.lower()
    if lower in ("auto", "system", "default"):
        return LANG_AUTO
    if lower.startswith("zh"):
        return LANG_ZH_CN
    if lower.startswith("en"):
        return LANG_EN_US
    return LANG_AUTO


def detect_system_language() -> str:
    """Detect the OS UI language and map it to `'zh_CN'` or `'en_US'`."""
    # 1. On Windows, GetUserDefaultUILanguage() reflects the actual Windows UI language
    if sys.platform == "win32":
        try:
            lang_id = int(ctypes.windll.kernel32.GetUserDefaultUILanguage())
            primary_lang = lang_id & 0x3FF
            if primary_lang == 0x04:  # LANG_CHINESE
                return LANG_ZH_CN
            return LANG_EN_US
        except Exception:
            pass

    # 2. Fallback to Qt QLocale if available
    try:
        from PySide6.QtCore import QLocale

        qt_name = str(QLocale.system().name() or "").lower()
        if qt_name.startswith("zh"):
            return LANG_ZH_CN
        if qt_name:
            return LANG_EN_US
    except Exception:
        pass

    # 3. Standard library locale fallback
    try:
        loc = locale.getlocale()[0] or ""
        if str(loc).lower().startswith("zh"):
            return LANG_ZH_CN
    except Exception:
        pass
    return LANG_EN_US


def load_language_pref(prefs_path: Path | None = None) -> str:
    """Load persisted language preference from JSON (defaults to `'auto'`)."""
    path = prefs_path or DEFAULT_PREFS_PATH
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and "language" in data:
                return normalize_lang_pref(str(data["language"]))
    except Exception:
        pass
    return LANG_AUTO


def save_language_pref(pref: str, prefs_path: Path | None = None) -> None:
    """Persist language preference (`'auto'`, `'zh_CN'`, or `'en_US'`) to JSON."""
    path = prefs_path or DEFAULT_PREFS_PATH
    normalized = normalize_lang_pref(pref)
    data: dict[str, Any] = {}
    try:
        if path.is_file():
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
    except Exception:
        data = {}
    data["language"] = normalized
    try:
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def init_language(prefs_path: Path | None = None) -> str:
    """Load persisted language preference once and return the resolved active language."""
    global _current_pref, _prefs_loaded
    _current_pref = load_language_pref(prefs_path)
    _prefs_loaded = True
    return get_language()


def get_language_pref() -> str:
    """Return the current language preference (`'auto'`, `'zh_CN'`, or `'en_US'`)."""
    global _current_pref, _prefs_loaded
    if not _prefs_loaded:
        _current_pref = load_language_pref()
        _prefs_loaded = True
    return _current_pref


def get_language() -> str:
    """Return the resolved active language (`'zh_CN'` or `'en_US'`)."""
    pref = get_language_pref()
    if pref == LANG_AUTO:
        return detect_system_language()
    return pref


def set_language(
    pref: str,
    *,
    persist: bool = False,
    prefs_path: Path | None = None,
) -> str:
    """Set the language preference (`'auto'`, `'zh_CN'`, or `'en_US'`) and return resolved language."""
    global _current_pref, _prefs_loaded
    _current_pref = normalize_lang_pref(pref)
    _prefs_loaded = True
    if persist:
        save_language_pref(_current_pref, prefs_path=prefs_path)
    return get_language()


def tr(key: str, *, lang: str | None = None, **kwargs: Any) -> str:
    """Translate `key` into the active (or specified) language with optional `.format()` args."""
    resolved = normalize_lang_pref(lang) if lang is not None else get_language()
    if resolved == LANG_AUTO:
        resolved = detect_system_language()
    table = STRINGS.get(resolved, STRINGS[LANG_EN_US])
    template = table.get(key)
    if template is None:
        template = STRINGS[LANG_EN_US].get(key, key)
    if kwargs:
        try:
            return template.format(**kwargs)
        except Exception:
            return template
    return template


def get_default_new_card_template(lang: str | None = None) -> str:
    """Return the localized starter Markdown template for newly created cards."""
    return tr("template.default_card", lang=lang)


def get_editor_locale_dict(lang: str | None = None) -> dict[str, Any]:
    """Return the JSON-serializable locale bundle consumed by `editor.html` and `renderer.js`."""
    resolved = normalize_lang_pref(lang) if lang is not None else get_language()
    if resolved == LANG_AUTO:
        resolved = detect_system_language()
    return {
        "lang": "zh-CN" if resolved == LANG_ZH_CN else "en-US",
        "nameLabel": tr("web.name_label", lang=resolved),
        "nameFieldTitle": tr("web.name_field_title", lang=resolved),
        "namePlaceholder": tr("web.name_placeholder", lang=resolved),
        "shortcutHint": tr("web.shortcut_hint", lang=resolved),
        "bgToggleTitle": tr("web.bg_toggle_title", lang=resolved),
        "bgLabels": {
            "translucent": tr("web.bg_translucent", lang=resolved),
            "transparent": tr("web.bg_transparent", lang=resolved),
            "solid": tr("web.bg_solid", lang=resolved),
        },
        "themeDark": tr("web.theme_dark", lang=resolved),
        "themeLight": tr("web.theme_light", lang=resolved),
        "commitBtn": tr("web.commit_btn", lang=resolved),
        "resizeGripTitle": tr("web.resize_grip_title", lang=resolved),
        "cmPlaceholder": tr("web.cm_placeholder", lang=resolved),
    }
