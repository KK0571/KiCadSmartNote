/* ==========================================================================
   KiCad SmartNote — Offline Markdown + KaTeX Renderer & CodeMirror 6 Bridge
   ========================================================================== */

(function () {
  "use strict";

  let cmView = null;
  let componentCatalog = [];
  let onChangeCallback = null;
  let onCommitCallback = null;
  let pyBridge = null;
  let currentTheme = "light";
  let currentBgMode = "translucent";
  let currentNoteName = "";
  let previewDebounceTimer = null;

  const BG_MODE_CYCLE = ["translucent", "transparent", "solid"];
  let currentLocale = {
    lang: "zh-CN",
    nameLabel: "名称",
    nameFieldTitle: "设置卡片名称（对应项目目录 smartnotes/<名称>.md，留空自动取首行标题）",
    namePlaceholder: "如 RC滤波计算（留空取首行标题）",
    shortcutHint: "@ / {{ 补全 · Ctrl+Enter 渲染",
    bgToggleTitle: "切换卡片底纹：半透明浅底 / 全透明底 / 纯白底",
    bgLabels: {
      translucent: "半透明",
      transparent: "透明底",
      solid: "纯白底",
    },
    themeDark: "暗色",
    themeLight: "浅色",
    commitBtn: "完成渲染",
    resizeGripTitle: "拖动调整编辑窗大小",
    cmPlaceholder: "输入 Markdown、$LaTeX$ 公式或 {{ R11 / (R11 + R12) | pct(2) }}...",
  };

  function applyLocale(localeDict) {
    if (!localeDict || typeof localeDict !== "object") return;
    currentLocale = {
      ...currentLocale,
      ...localeDict,
      bgLabels: {
        ...currentLocale.bgLabels,
        ...(localeDict.bgLabels || {}),
      },
    };
    if (currentLocale.lang) {
      document.documentElement.lang = currentLocale.lang;
    }
    const nameField = document.querySelector(".sn-name-field");
    if (nameField && currentLocale.nameFieldTitle) {
      nameField.title = currentLocale.nameFieldTitle;
    }
    const nameLabel = document.querySelector(".sn-name-label");
    if (nameLabel && currentLocale.nameLabel) {
      nameLabel.textContent = currentLocale.nameLabel;
    }
    const nameInput = document.getElementById("sn-note-name");
    if (nameInput && currentLocale.namePlaceholder) {
      nameInput.placeholder = currentLocale.namePlaceholder;
    }
    const hint = document.querySelector(".sn-shortcut-hint");
    if (hint && currentLocale.shortcutHint) {
      hint.textContent = currentLocale.shortcutHint;
    }
    const bgBtn = document.getElementById("sn-bg-toggle");
    if (bgBtn) {
      if (currentLocale.bgToggleTitle) bgBtn.title = currentLocale.bgToggleTitle;
      bgBtn.textContent = currentLocale.bgLabels[currentBgMode] || currentLocale.bgLabels.translucent;
    }
    const themeBtn = document.getElementById("sn-theme-toggle");
    if (themeBtn) {
      themeBtn.textContent = currentTheme === "dark" ? currentLocale.themeLight : currentLocale.themeDark;
    }
    const commitBtn = document.getElementById("sn-commit-btn");
    if (commitBtn && currentLocale.commitBtn) {
      commitBtn.textContent = currentLocale.commitBtn;
    }
    const resizeGrip = document.getElementById("sn-resize-grip");
    if (resizeGrip && currentLocale.resizeGripTitle) {
      resizeGrip.title = currentLocale.resizeGripTitle;
    }
    const cmPlaceholderEl = document.querySelector("#sn-cm-container .cm-placeholder");
    if (cmPlaceholderEl && currentLocale.cmPlaceholder) {
      cmPlaceholderEl.textContent = currentLocale.cmPlaceholder;
    }
  }

  function normalizeBgMode(bgMode, transparentBg) {
    if (typeof bgMode === "string") {
      const m = bgMode.trim().toLowerCase();
      if (BG_MODE_CYCLE.includes(m)) return m;
    }
    if (transparentBg === true) return "transparent";
    if (transparentBg === false) return "solid";
    return "translucent";
  }

  /**
   * Escape HTML special characters for safe badge/error insertion.
   */
  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  /**
   * Render Markdown + GFM Tables + KaTeX ($...$ and $$...$$) without allowing
   * Marked to mangle LaTeX underscores or backslashes.
   */
  function renderMarkdownWithKatex(rawMarkdown) {
    const text = String(rawMarkdown || "");
    const codeTokens = [];
    const mathTokens = [];

    // 1. Protect fenced code blocks and inline code spans from math extraction
    let work = text.replace(/```[\s\S]*?```/g, (match) => {
      const idx = codeTokens.length;
      codeTokens.push(match);
      return `@@SN_CODE_${idx}@@`;
    });

    work = work.replace(/`[^`\n]+`/g, (match) => {
      const idx = codeTokens.length;
      codeTokens.push(match);
      return `@@SN_CODE_${idx}@@`;
    });

    // 2. Extract block math $$ ... $$
    work = work.replace(/\$\$([\s\S]+?)\$\$/g, (_, expr) => {
      const idx = mathTokens.length;
      let rendered = "";
      if (window.katex) {
        rendered = window.katex.renderToString(expr.trim(), {
          displayMode: true,
          throwOnError: false,
          strict: false,
        });
      } else {
        rendered = `<code>${escapeHtml(expr.trim())}</code>`;
      }
      mathTokens.push(`<div class="sn-math-block">${rendered}</div>`);
      return `\n\n@@SN_MATH_${idx}@@\n\n`;
    });

    // 3. Extract inline math $ ... $ (supports optional inner whitespace for math expressions
    // while still ignoring currency prose like "$5 and $10" and escaped \$)
    work = work.replace(/(^|[^\\])\$([^$\n]+?)\$/g, (match, prefix, expr) => {
      const trimmed = expr.trim();
      if (!trimmed) return match;
      const hasOuterSpace = expr !== trimmed;
      const looksLikeMath = /[\\_^=+\-*/{}()<>|]/.test(trimmed);
      if (hasOuterSpace && !looksLikeMath) {
        return match;
      }
      const idx = mathTokens.length;
      let rendered = "";
      if (window.katex) {
        rendered = window.katex.renderToString(trimmed, {
          displayMode: false,
          throwOnError: false,
          strict: false,
        });
      } else {
        rendered = `<code>${escapeHtml(trimmed)}</code>`;
      }
      mathTokens.push(rendered);
      return `${prefix}@@SN_MATH_${idx}@@`;
    });

    // Unescape literal \$
    work = work.replace(/\\\$/g, "$");

    // 4. Restore code blocks before Marked parses them properly
    work = work.replace(/@@SN_CODE_(\d+)@@/g, (_, idx) => codeTokens[Number(idx)]);

    // 5. Parse GFM Markdown via local Marked
    let html = "";
    if (window.marked && typeof window.marked.parse === "function") {
      html = window.marked.parse(work, {
        gfm: true,
        breaks: false,
      });
    } else {
      html = `<pre>${escapeHtml(work)}</pre>`;
    }

    // 6. Restore KaTeX HTML (strip <p> wrapper around standalone block math divs)
    html = html.replace(/<p>\s*@@SN_MATH_(\d+)@@\s*<\/p>/g, (_, idx) => {
      const content = mathTokens[Number(idx)];
      return content.startsWith("<div ") ? content : `<p>${content}</p>`;
    });
    html = html.replace(/@@SN_MATH_(\d+)@@/g, (_, idx) => mathTokens[Number(idx)]);

    // 7. Highlight inline evaluator errors (e.g. ERR: R11 NOT FOUND)
    html = html.replace(
      /\b(ERR:\s+[A-Za-z0-9_.\- ]+?NOT FOUND)\b/g,
      '<span class="sn-inline-error">$1</span>'
    );

    return html;
  }

  /**
   * Populate a target card DOM structure and return its tight CSS bounding box.
   */
  function applyCardToElements(elements, payload) {
    const {
      markdown = "",
      theme = "light",
      bgMode,
      transparentBg,
      statusType = "synced",
      statusText = "",
      errorBadge = "",
      maxWidthPx = 680,
    } = payload || {};

    setTheme(theme);

    const resolvedBg = normalizeBgMode(bgMode, transparentBg);
    const { cardEl, bodyEl, footerEl, errorEl } = elements;
    cardEl.dataset.bg = resolvedBg;
    cardEl.style.maxWidth = `${Number(maxWidthPx) || 680}px`;

    bodyEl.innerHTML = renderMarkdownWithKatex(markdown);

    if (errorBadge) {
      errorEl.textContent = errorBadge;
      errorEl.style.display = "block";
      cardEl.classList.add("has-error-badge");
    } else {
      errorEl.textContent = "";
      errorEl.style.display = "none";
      cardEl.classList.remove("has-error-badge");
    }

    if (statusText) {
      const cls = ["synced", "stale", "error"].includes(statusType) ? statusType : "synced";
      footerEl.innerHTML = `<span class="sn-badge-status ${cls}">${escapeHtml(statusText)}</span>`;
    } else {
      footerEl.innerHTML = "";
    }

    const rect = cardEl.getBoundingClientRect();
    return {
      width: Math.ceil(rect.width),
      height: Math.ceil(rect.height),
    };
  }

  function setTheme(theme) {
    const normalized = theme === "dark" ? "dark" : "light";
    currentTheme = normalized;
    document.documentElement.dataset.theme = normalized;
    document.body.dataset.theme = normalized;
    const toggleBtn = document.getElementById("sn-theme-toggle");
    if (toggleBtn) {
      toggleBtn.textContent = normalized === "dark" ? currentLocale.themeLight : currentLocale.themeDark;
    }
  }

  function setBgMode(mode) {
    currentBgMode = normalizeBgMode(mode, undefined);
    const bgBtn = document.getElementById("sn-bg-toggle");
    if (bgBtn) {
      bgBtn.textContent = currentLocale.bgLabels[currentBgMode] || currentLocale.bgLabels.translucent;
    }
    const previewCard = document.getElementById("sn-preview-card");
    if (previewCard) {
      previewCard.dataset.bg = currentBgMode;
    }
  }

  function setTransparentBg(enabled) {
    setBgMode(Boolean(enabled) ? "transparent" : "solid");
  }

  function setMode(mode) {
    const normalized = mode === "editor" ? "editor" : "render";
    document.body.dataset.mode = normalized;
    if (normalized === "editor" && !cmView) {
      initCodeMirror();
    }
  }

  /**
   * CodeMirror 6 completion source triggered by `{{`, `@`, or `<Ref>.` for KiCad components.
   */
  function componentCompletionSource(context) {
    // 1. Attribute completion after `<Ref>.` (e.g. `R11.` -> val, pkg, mpn, custom fields)
    const attrMatch = context.matchBefore(/([A-Za-z][A-Za-z0-9_]*)\.([A-Za-z0-9_]*)$/);
    if (attrMatch) {
      const dotIdx = attrMatch.text.indexOf(".");
      const refName = attrMatch.text.slice(0, dotIdx);
      const attrQuery = attrMatch.text.slice(dotIdx + 1).toLowerCase();
      const comp = componentCatalog.find((c) => c.ref === refName);
      if (comp) {
        const attrs = [
          { name: "val", detail: comp.value || "" },
          { name: "pkg", detail: comp.pkg || comp.footprint || "" },
        ];
        if (comp.fields && typeof comp.fields === "object") {
          for (const [k, v] of Object.entries(comp.fields)) {
            attrs.push({ name: k, detail: String(v) });
          }
        }
        const options = attrs
          .filter((a) => !attrQuery || a.name.toLowerCase().startsWith(attrQuery))
          .map((a) => ({
            label: a.name,
            type: "property",
            detail: a.detail,
          }));
        if (options.length > 0) {
          return {
            from: attrMatch.from + dotIdx + 1,
            options,
            validFor: /^[A-Za-z0-9_]*$/,
          };
        }
      }
    }

    // 2. Reference designator completion triggered by `{{` or `@`
    const match = context.matchBefore(/(?:\{\{\s*|@)[A-Za-z0-9_]*$/);
    if (!match) return null;

    const raw = match.text;
    const isAtTrigger = raw.startsWith("@");
    const query = raw.replace(/^(?:\{\{\s*|@)/, "");
    const from = match.from + (isAtTrigger ? 0 : raw.length - query.length);

    const options = [];
    for (const comp of componentCatalog) {
      const ref = comp.ref || "";
      const val = comp.value || "";
      const pkg = comp.pkg || "";
      if (query && !ref.toLowerCase().startsWith(query.toLowerCase())) {
        continue;
      }
      options.push({
        label: isAtTrigger ? `{{ ${ref} }}` : ref,
        displayLabel: ref,
        type: "variable",
        detail: [val, pkg].filter(Boolean).join(" · "),
        apply: isAtTrigger ? `{{ ${ref} }}` : ref,
      });
    }

    if (options.length === 0) return null;
    return { from, options, validFor: /^[A-Za-z0-9_]*$/ };
  }

  function triggerLivePreview(text) {
    if (previewDebounceTimer) {
      clearTimeout(previewDebounceTimer);
    }
    previewDebounceTimer = setTimeout(() => {
      if (pyBridge && typeof pyBridge.requestPreview === "function") {
        pyBridge.requestPreview(String(text || ""), currentTheme, currentBgMode);
      } else {
        window.SmartNoteApp.renderPreview({
          markdown: text,
          theme: currentTheme,
          bgMode: currentBgMode,
          statusType: "synced",
          statusText: "",
        });
      }
    }, 50);
  }

  function setNoteName(name) {
    currentNoteName = String(name || "").trim();
    const input = document.getElementById("sn-note-name");
    if (input && input.value !== currentNoteName) {
      input.value = currentNoteName;
    }
  }

  function getNoteName() {
    const input = document.getElementById("sn-note-name");
    return String(input ? input.value : currentNoteName).trim();
  }

  function emitCommit() {
    const val = getEditorValue();
    const noteName = getNoteName();
    if (typeof onCommitCallback === "function") {
      onCommitCallback(val);
    }
    if (pyBridge && typeof pyBridge.commit === "function") {
      pyBridge.commit(val, currentTheme, currentBgMode, noteName);
    }
  }

  function initCodeMirror(initialDoc = "") {
    const container = document.getElementById("sn-cm-container");
    if (!container || !window.CM6) return;
    if (cmView) {
      cmView.destroy();
      cmView = null;
    }

    const {
      EditorState,
      EditorView,
      keymap,
      placeholder,
      highlightActiveLine,
      drawSelection,
      defaultKeymap,
      history,
      historyKeymap,
      indentWithTab,
      defaultHighlightStyle,
      syntaxHighlighting,
      bracketMatching,
      markdown,
      autocompletion,
      completionKeymap,
      closeBrackets,
      closeBracketsKeymap,
    } = window.CM6;

    const commitKeymap = keymap.of([
      {
        key: "Mod-Enter",
        run: () => {
          emitCommit();
          return true;
        },
      },
      {
        key: "Escape",
        run: () => {
          emitCommit();
          return true;
        },
      },
    ]);

    const state = EditorState.create({
      doc: initialDoc,
      extensions: [
        commitKeymap,
        history(),
        drawSelection(),
        highlightActiveLine(),
        bracketMatching(),
        closeBrackets(),
        EditorView.lineWrapping,
        markdown(),
        syntaxHighlighting(defaultHighlightStyle, { fallback: true }),
        autocompletion({ override: [componentCompletionSource] }),
        placeholder(currentLocale.cmPlaceholder),
        keymap.of([
          ...closeBracketsKeymap,
          ...completionKeymap,
          ...defaultKeymap,
          ...historyKeymap,
          indentWithTab,
        ]),
        EditorView.updateListener.of((update) => {
          if (update.docChanged) {
            const val = update.state.doc.toString();
            if (typeof onChangeCallback === "function") {
              onChangeCallback(val);
            }
            triggerLivePreview(val);
          }
        }),
      ],
    });

    cmView = new EditorView({ state, parent: container });
  }

  function setEditorValue(text) {
    if (!cmView) {
      initCodeMirror(text);
    } else {
      cmView.dispatch({
        changes: { from: 0, to: cmView.state.doc.length, insert: String(text || "") },
      });
    }
    triggerLivePreview(text);
  }

  function focusEditor() {
    if (cmView) {
      cmView.focus();
    }
  }

  function getEditorValue() {
    return cmView ? cmView.state.doc.toString() : "";
  }

  function insertEditorText(text) {
    const snippet = String(text || "");
    if (!snippet) return;
    if (!cmView) {
      initCodeMirror(snippet);
      triggerLivePreview(snippet);
      return;
    }
    const sel = cmView.state.selection.main;
    cmView.dispatch({
      changes: { from: sel.from, to: sel.to, insert: snippet },
      selection: { anchor: sel.from + snippet.length },
    });
    cmView.focus();
    triggerLivePreview(getEditorValue());
  }

  // Wire toolbar buttons & QWebChannel bridge in editor mode
  document.addEventListener("DOMContentLoaded", () => {
    const toggleBtn = document.getElementById("sn-theme-toggle");
    if (toggleBtn) {
      toggleBtn.addEventListener("click", () => {
        const next = currentTheme === "dark" ? "light" : "dark";
        setTheme(next);
        triggerLivePreview(getEditorValue());
      });
    }
    const bgBtn = document.getElementById("sn-bg-toggle");
    if (bgBtn) {
      bgBtn.addEventListener("click", () => {
        const idx = BG_MODE_CYCLE.indexOf(currentBgMode);
        const nextMode = BG_MODE_CYCLE[(idx + 1) % BG_MODE_CYCLE.length];
        setBgMode(nextMode);
        triggerLivePreview(getEditorValue());
      });
    }
    const commitBtn = document.getElementById("sn-commit-btn");
    if (commitBtn) {
      commitBtn.addEventListener("click", () => emitCommit());
    }
    const nameInput = document.getElementById("sn-note-name");
    if (nameInput) {
      nameInput.addEventListener("input", () => {
        currentNoteName = nameInput.value.trim();
      });
      nameInput.addEventListener("keydown", (e) => {
        if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
          e.preventDefault();
          emitCommit();
        } else if (e.key === "Escape") {
          e.preventDefault();
          emitCommit();
        } else if (e.key === "Enter") {
          e.preventDefault();
          focusEditor();
        }
      });
    }

    const toolbar = document.querySelector(".sn-toolbar");
    if (toolbar) {
      toolbar.addEventListener("mousedown", (e) => {
        if (e.button !== 0) return;
        if (e.target && e.target.closest("button, input, label, a, select, textarea")) {
          return;
        }
        if (pyBridge && typeof pyBridge.startWindowDrag === "function") {
          pyBridge.startWindowDrag();
        }
      });
    }

    const resizeGrip = document.getElementById("sn-resize-grip");
    if (resizeGrip) {
      resizeGrip.addEventListener("mousedown", (e) => {
        if (e.button !== 0) return;
        e.preventDefault();
        if (pyBridge && typeof pyBridge.startWindowResize === "function") {
          pyBridge.startWindowResize("bottom-right");
        }
      });
    }

    if (typeof window.QWebChannel === "function" && window.qt && window.qt.webChannelTransport) {
      new window.QWebChannel(window.qt.webChannelTransport, (channel) => {
        pyBridge = channel.objects.pyBridge || null;
      });
    }
  });

  // Public API invoked by Python QWebEngineView bridge (Phase 2 & Phase 3)
  window.SmartNoteApp = {
    applyLocale,
    setMode,
    setTheme,
    setBgMode,
    setTransparentBg,
    setNoteName,
    getNoteName,
    setComponents(list) {
      componentCatalog = Array.isArray(list) ? list : [];
    },
    setEditorValue,
    getEditorValue,
    insertEditorText,
    getEditorState() {
      return {
        name: getNoteName(),
        source: getEditorValue(),
        theme: currentTheme,
        bgMode: currentBgMode,
        transparentBg: currentBgMode === "transparent",
      };
    },
    focusEditor,
    onChange(fn) {
      onChangeCallback = fn;
    },
    onCommit(fn) {
      onCommitCallback = fn;
    },
    renderMarkdownWithKatex,
    renderCard(payload) {
      const elements = {
        cardEl: document.getElementById("sn-card-root"),
        bodyEl: document.getElementById("sn-card-body"),
        footerEl: document.getElementById("sn-card-footer"),
        errorEl: document.getElementById("sn-error-corner"),
      };
      applyCardToElements(elements, payload);
      const stage = document.getElementById("sn-render-stage");
      const rect = stage.getBoundingClientRect();
      return {
        width: Math.ceil(rect.width),
        height: Math.ceil(rect.height),
        hasContent: Boolean(elements.bodyEl && elements.bodyEl.innerHTML.trim().length > 0),
      };
    },
    renderPreview(payload) {
      const elements = {
        cardEl: document.getElementById("sn-preview-card"),
        bodyEl: document.getElementById("sn-preview-body"),
        footerEl: document.getElementById("sn-preview-footer"),
        errorEl: document.getElementById("sn-preview-error-corner"),
      };
      return applyCardToElements(elements, payload);
    },
    measureCard() {
      const stage = document.getElementById("sn-render-stage");
      const bodyEl = document.getElementById("sn-card-body");
      const rect = stage.getBoundingClientRect();
      return {
        width: Math.ceil(rect.width),
        height: Math.ceil(rect.height),
        hasContent: Boolean(bodyEl && bodyEl.innerHTML.trim().length > 0),
        fontsLoaded: !document.fonts || document.fonts.status === "loaded",
        hasKatex: typeof window.katex !== "undefined",
        hasMarked: typeof window.marked !== "undefined",
        hasCM6: typeof window.CM6 !== "undefined",
      };
    },
    triggerLivePreview() {
      triggerLivePreview(getEditorValue());
    },
  };
})();
