# GitHub Issue #1 — v0.4.3 打包测试失败：5 处测试与实现/环境不一致

- **来源**：https://github.com/KK0571/KiCadSmartNote/issues/1
- **提交者**：[@taotieren](https://github.com/taotieren)
- **创建时间**：2026-12-05T03:19:57Z（更新于 2026-12-05T03:43:43Z）
- **状态**：open
- **报告版本**：v0.4.3（Arch Linux 干净 chroot 打包环境）

---

## 原文内容

在 Arch Linux 干净 chroot 环境中为 v0.4.3 打包并运行 `pytest` 时，发现 5 个测试失败。经分析均为**测试自身缺陷、断言过时或环境相关误报**，与核心功能无关，报告如下。

### 1. Linux 完整路径解析测试失败

**失败用例**：`tests/test_plugin_workflows.py:136` — `TestSchematicTitleDiscovery::test_resolve_from_kicad_common_history_english_and_chinese`

#### 现象

测试传入 Linux 绝对路径构造的标题：

```python
r3 = resolve_schematic_from_kicad_title(f"{sch_file} - Schematic Editor")
assert r3 == sch_file.resolve()   # 实际返回 None
```

#### 原因

`src/kicad_bridge/coord_mapper.py:264` 的「标题内直接路径」正则只匹配 Windows 盘符路径：

```python
direct = re.search(r"([A-Za-z]:\\[^*?\"<>|]+?\.kicad_sch)", title)
```

Linux/macOS 的 `/tmp/.../rectifier.kicad_sch` 不匹配，后续按 `sheet_stem` 查找又依赖 `kicad_config_dirs`（该断言未传），干净环境下返回 `None`。

#### 建议修复

正则扩展为同时匹配 POSIX 路径：

```python
direct = re.search(r"((?:[A-Za-z]:\\|/)[^*?\"<>|]+?\.kicad_sch)", title)
```

### 2. PCM 图标尺寸测试断言过时

**失败用例**：`tests/test_plugin_workflows.py:237` — `TestDockedMenuBarAndInstaller::test_pcm_zip_package_matches_kicad9_schema`

#### 现象

```python
assert struct.unpack(">II", ihdr[:8]) == (64, 64)   # 实际 (128, 128)
```

#### 原因

`kicad_plugin/build_pcm_zip.py:64` 已改为渲染 128：

```python
icon_pcm = _render_icon_png(128)
```

但测试断言和同文件第 7 行的文档注释仍写 64×64，未同步。

#### 建议修复

将测试断言和文档注释更新为 128×128（或若确实要 64×64，则改回实现）。

### 3. Win32 保存测试在 Linux 上必然失败

**失败用例**：`tests/test_plugin_workflows.py:300` — `TestUpdateAndPasteSync::test_trigger_kicad_save_skips_clean_window_and_waits_for_mtime_on_dirty`

#### 现象

测试 mock 了 `HAS_WIN32_CLIPBOARD=True` 和 `win32gui`，期望「干净标题跳过 Ctrl+S」，但实际发送了 Ctrl+S（`sent_keys == [83]`）。

#### 原因

`src/kicad_bridge/clipboard_bridge.py:436` 的跳过判断包含平台检查：

```python
if sys.platform == "win32" and HAS_WIN32_CLIPBOARD and kicad_hwnd:
    title = win32gui.GetWindowText(kicad_hwnd)
    has_unsaved = "*" in title
```

测试没有 mock `sys.platform`，在 Linux 上该分支不执行，`has_unsaved` 保持默认 `True`，必然发送 Ctrl+S。测试仅 mock 了 win32 相关对象却漏了平台标记，导致跨平台运行失败。

#### 建议修复

测试中同时 mock `sys.platform`：

```python
monkeypatch.setattr(cb.sys, "platform", "win32")
```

或给测试加 `@pytest.mark.skipif(sys.platform != "win32", ...)`。

### 4. shutdown 幂等测试用 `__new__` 绕过初始化但漏设属性

**失败用例**：`tests/test_plugin_workflows.py:450` — `TestUpdateAndPasteSync::test_ipc_wake_and_idempotent_shutdown`

#### 现象

```text
AttributeError: 'SmartNoteCompanion' object has no attribute '_help_dialog'
src/main.py:1759
```

#### 原因

测试用 `SmartNoteCompanion.__new__(SmartNoteCompanion)` 绕过 `__init__` 并手动设置属性，但只设置了 `_editor`、`_renderer` 等，漏设了 `_help_dialog` 和 `_hotkey_dialog`；而 `shutdown()`（main.py:1759）会访问这两个属性：

```python
if self._help_dialog is not None:
    self._help_dialog.close()
```

这是测试构造对象的缺陷，不是实现 bug。

#### 建议修复

测试中补上：

```python
comp._help_dialog = None
comp._hotkey_dialog = None
```

### 5. 性能基准测试在无头环境下误报

**失败用例**：`tests/test_renderer.py:133` — `TestCardRenderer::test_complex_formula_and_5col_table_renders_under_150ms_at_4x`

#### 现象

```text
AssertionError: Render took 174.5 ms (budget: < 150 ms)
```

#### 原因

该用例断言复杂公式 + 5 列表格在 4x DPR 下渲染耗时 < 150ms。功能断言（尺寸、DPI、公式结果、表格内容）全部通过，仅耗时超标。测试日志显示：

```text
WARNING  kicad_smartnote:card_renderer.py:527 CardRenderer grabbed incomplete frame (2344x1200 bg=solid); retrying compositor sync
```

无头 chroot 使用 `QT_QPA_PLATFORM=offscreen` 软件渲染，没有 GPU 合成器，抓帧重试带来额外开销，导致计时超过预算。这是**环境相关的性能基准误报**，不是渲染功能或性能回归。

#### 建议修复

将该性能断言改为可选（如通过环境变量或 marker 控制），或在 CI/无头环境下放宽阈值／跳过，避免软件渲染环境导致误报。

### 备注

- 测试在无显示环境下需设置 `QT_QPA_PLATFORM=offscreen`，否则 Qt 相关测试会 `Aborted (core dumped)`；这是测试环境配置问题，非代码 bug。
- 上述 5 个问题在开发者本机可能不会暴露（本机有 KiCad 历史记录、或截图/图标缓存不同、或直接在 Windows 上跑、或有 GPU 合成器），干净 CI/Linux 环境才会触发。
- 另外 `pyside6` 的 WebEngine 绑定依赖 `qt6-webengine`（Arch 上是 pyside6 的可选依赖）；在纯净环境运行测试需显式安装该包，否则 `from PySide6.QtWebEngineCore import ...` 会报 `ImportError: libQt6WebEngineCore.so.6: cannot open shared object file`。

---

## 核查与修复记录（对照 `v0.5.0` → 待发 `v0.5.1`）

| 编号 | 问题摘要 | `v0.5.0` 状态 | 修复方案与涉及文件 |
| :---: | :--- | :---: | :--- |
| **#1** | Linux POSIX 绝对路径标题解析失败 | ❌ 未修 | 在 `src/kicad_smartnote/kicad_bridge/coord_mapper.py` 提取 `_extract_direct_schematic_path()`，正则扩展为 `((?:[A-Za-z]:[\\/]|/)[^*?\"<>|]+?\.kicad_sch)` 同时支持 Windows/POSIX 路径；在 `tests/test_plugin_workflows.py` 补充 Windows + POSIX 跨平台单测。 |
| **#2** | PCM 图标尺寸测试断言与文档注释过时（64×64 vs 128×128） | ⚠️ 仅修了测试断言 | `v0.5.0` 已将测试断言更新为 `(128, 128)`；本次补齐 `kicad_plugin/build_pcm_zip.py` 顶部文档注释（128×128 / 32×32），并在 `tests/test_plugin_workflows.py` 同步校验工具栏图标 `(32, 32)`。 |
| **#3** | Win32 保存测试在 Linux 上未 mock `sys.platform` 导致必败 | ❌ 未修 | 在 `tests/test_plugin_workflows.py` 的 `test_trigger_kicad_save_skips_clean_window_and_waits_for_mtime_on_dirty` 中补充 `monkeypatch.setattr(cb.sys, "platform", "win32")`，确保跨平台执行均能验证该逻辑。 |
| **#4** | `shutdown()` 幂等测试漏设 `_help_dialog` / `_hotkey_dialog` | ✅ 已在 `v0.5.0` 修复 | `v0.5.0` 已在测试中补齐属性；本次进一步在 `src/kicad_smartnote/main.py` 的 `shutdown()` 中改用防御性 `getattr(self, ..., None)`，避免半初始化退出崩溃。 |
| **#5** | 无头软件渲染下 `< 150ms` 性能基准误报 | ❌ 未修 | 在 `tests/test_renderer.py` 新增 `_resolve_render_budget_ms()`：默认单元测试使用 `< 1500ms` 防卡死上限（彻底消除无头软件渲染与桌面负载抖动误报），严格 `< 150ms` PRD 性能基准改为通过 `SMARTNOTE_STRICT_PERF=1` 显式开启，同时支持 `SMARTNOTE_RENDER_BUDGET_MS` 自定义阈值与 `SMARTNOTE_SKIP_PERF_BUDGET=1` 跳过计时；所有功能/像素/元数据断言保持强制通过。 |
| **备注 1** | 无显示环境需手动设置 `QT_QPA_PLATFORM=offscreen` | ❌ 未处理 | 新增 `tests/conftest.py`，在 Linux 无 `DISPLAY`/`WAYLAND_DISPLAY` 且未显式指定 `QT_QPA_PLATFORM` 时自动设置 `QT_QPA_PLATFORM=offscreen`，直接运行 `pytest` 即可通过。 |
| **备注 3** | Arch Linux 需额外安装 `qt6-webengine` 可选依赖 | ❌ 未提示 | 在 `src/kicad_smartnote/cli.py`（`--doctor`）以及 `README.md` / `README-CN.md` 中补充 `sudo pacman -S pyside6 qt6-webengine` 安装提示。 |

