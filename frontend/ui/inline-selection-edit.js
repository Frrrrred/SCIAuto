// Pure-MIT Antigravity IDE-inspired Ctrl+I Floating Inline Selection Instruction Pod:
// Localized preset & custom transforms backed by real deterministic academic_closures RPC,
// inline red/green preview, Enter-to-apply / Esc-to-discard, undo stack, and 100% zero non-selected byte drift.
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import * as iconsMod from "./sciauto-icons.js";

const React = react(),
  h = React.createElement;

const NullSvg = () => null;
const SparklesSvg = iconsMod.SparklesSvg || NullSvg;
const CheckSvg = iconsMod.CheckSvg || NullSvg;
const UndoSvg = iconsMod.UndoSvg || NullSvg;

export const INLINE_EDIT_PRESETS = [
  ["naturalize", "自然语感精修"],
  ["polish", "学术规范润色"],
  ["verify_citations", "核验公式与引文"],
  ["explain", "解释推导与代码"],
  ["fix_error", "修复语法报错"],
];

export function spliceSelectionRange(fullText = "", startOffset = 0, endOffset = 0, replacementText = "") {
  const src = String(fullText ?? "");
  const s = Math.max(0, Math.min(src.length, Number(startOffset) || 0));
  const e = Math.max(s, Math.min(src.length, Number(endOffset) || s));
  return src.slice(0, s) + String(replacementText ?? "") + src.slice(e);
}

export function extractSurroundingContext(fullText = "", range = { start: 0, end: 0 }, maxLines = 40) {
  const src = String(fullText ?? "");
  const s = Math.max(0, Math.min(src.length, Number(range?.start) || 0));
  const e = Math.max(s, Math.min(src.length, Number(range?.end) || s));
  const preLines = src.slice(0, s).split("\n");
  const sufLines = src.slice(e).split("\n");
  return {
    prefixContext: preLines.slice(-maxLines).join("\n"),
    suffixContext: sufLines.slice(0, maxLines).join("\n"),
  };
}

export function createMonacoInlineBridge() {
  const state = {
    instance: null,
    api: null,
    cachedRange: null,
    openHandler: null,
    disposable: null,
  };

  function readRange(fullText = "") {
    const src = String(fullText ?? "");
    const inst = state.instance;
    const model = inst?.getModel?.();
    const sel = inst?.getSelection?.();
    if (model && sel && typeof model.getOffsetAt === "function") {
      const startPos = typeof sel.getStartPosition === "function" ? sel.getStartPosition() : { lineNumber: sel.startLineNumber, column: sel.startColumn };
      const endPos = typeof sel.getEndPosition === "function" ? sel.getEndPosition() : { lineNumber: sel.endLineNumber, column: sel.endColumn };
      const s = Math.max(0, Math.min(src.length, Number(model.getOffsetAt(startPos)) || 0));
      const e = Math.max(s, Math.min(src.length, Number(model.getOffsetAt(endPos)) || s));
      if (e > s) {
        state.cachedRange = { start: s, end: e };
        return state.cachedRange;
      }
      if (state.cachedRange && state.cachedRange.end > state.cachedRange.start && state.cachedRange.end <= src.length) {
        return state.cachedRange;
      }
      const lineNo = Number(sel.positionLineNumber || sel.startLineNumber) || 1;
      const lineStart = Math.max(0, Math.min(src.length, Number(model.getOffsetAt({ lineNumber: lineNo, column: 1 })) || 0));
      let lineEnd = src.indexOf("\n", lineStart);
      lineEnd = lineEnd < 0 ? src.length : lineEnd;
      if (lineEnd > lineStart) return { start: lineStart, end: lineEnd };
    }
    if (state.cachedRange && state.cachedRange.end > state.cachedRange.start && state.cachedRange.end <= src.length) {
      return state.cachedRange;
    }
    return null;
  }

  function mount(instance, api) {
    state.instance = instance || null;
    state.api = api || null;
    try {
      state.disposable?.dispose?.();
    } catch {}
    if (!instance) return;
    if (typeof instance.onDidChangeCursorSelection === "function") {
      state.disposable = instance.onDidChangeCursorSelection(() => {
        const model = instance.getModel?.();
        const sel = instance.getSelection?.();
        if (model && sel && typeof model.getOffsetAt === "function") {
          const s = Number(model.getOffsetAt(typeof sel.getStartPosition === "function" ? sel.getStartPosition() : { lineNumber: sel.startLineNumber, column: sel.startColumn })) || 0;
          const e = Number(model.getOffsetAt(typeof sel.getEndPosition === "function" ? sel.getEndPosition() : { lineNumber: sel.endLineNumber, column: sel.endColumn })) || 0;
          if (e > s) state.cachedRange = { start: s, end: e };
        }
      });
    }
    if (typeof instance.addAction === "function") {
      const ctrlCmd = api?.KeyMod?.CtrlCmd ?? 2048;
      const keyI = api?.KeyCode?.KeyI ?? 39;
      instance.addAction({
        id: "sciauto.inlineSelectionEdit",
        label: "选区行内精修 (Ctrl+I)",
        keybindings: [ctrlCmd | keyI],
        contextMenuGroupId: "1_modification",
        run: () => state.openHandler?.(),
      });
    }
  }

  function applyEdit(range, replacementText) {
    const inst = state.instance;
    const model = inst?.getModel?.();
    if (!inst || !model || typeof inst.executeEdits !== "function" || typeof model.getPositionAt !== "function") {
      return false;
    }
    const p1 = model.getPositionAt(Math.max(0, Number(range?.start) || 0));
    const p2 = model.getPositionAt(Math.max(0, Number(range?.end) || 0));
    const RangeCls = state.api?.Range;
    const monacoRange = RangeCls
      ? new RangeCls(p1.lineNumber, p1.column, p2.lineNumber, p2.column)
      : { startLineNumber: p1.lineNumber, startColumn: p1.column, endLineNumber: p2.lineNumber, endColumn: p2.column };
    inst.pushUndoStop?.();
    const ok = inst.executeEdits("sciauto-ctrl-i", [
      { range: monacoRange, text: String(replacementText ?? ""), forceMoveMarkers: true },
    ]);
    inst.pushUndoStop?.();
    inst.focus?.();
    state.cachedRange = null;
    return Boolean(ok);
  }

  return {
    mount,
    readRange,
    applyEdit,
    setOpenHandler(fn) {
      state.openHandler = fn;
    },
    triggerOpen() {
      state.openHandler?.();
    },
  };
}

export function useMonacoInlineEditBridge() {
  const ref = React.useRef(null);
  if (!ref.current) ref.current = createMonacoInlineBridge();
  return ref.current;
}

export function resolveSelectionRange(fullText = "", textareaEl = null, fallbackRange = null, monacoBridge = null) {
  const src = String(fullText ?? "");
  if (monacoBridge && typeof monacoBridge.readRange === "function") {
    const mRange = monacoBridge.readRange(src);
    if (mRange && Number(mRange.end) > Number(mRange.start)) {
      return {
        start: Math.max(0, Math.min(src.length, Number(mRange.start))),
        end: Math.max(0, Math.min(src.length, Number(mRange.end))),
      };
    }
  }
  if (
    textareaEl &&
    typeof textareaEl.selectionStart === "number" &&
    typeof textareaEl.selectionEnd === "number" &&
    textareaEl.selectionEnd > textareaEl.selectionStart
  ) {
    return {
      start: Math.max(0, Math.min(src.length, textareaEl.selectionStart)),
      end: Math.max(0, Math.min(src.length, textareaEl.selectionEnd)),
    };
  }
  if (typeof globalThis.getSelection === "function") {
    const domSel = String(globalThis.getSelection()?.toString?.() || "").trim();
    if (domSel.length >= 2) {
      const idx = src.indexOf(domSel);
      if (idx >= 0) {
        return { start: idx, end: idx + domSel.length };
      }
    }
  }
  if (fallbackRange && Number(fallbackRange.end) > Number(fallbackRange.start)) {
    return {
      start: Math.max(0, Math.min(src.length, Number(fallbackRange.start))),
      end: Math.max(0, Math.min(src.length, Number(fallbackRange.end))),
    };
  }
  if (!src) return { start: 0, end: 0 };
  const cursor =
    textareaEl && typeof textareaEl.selectionStart === "number"
      ? Math.max(0, Math.min(src.length, textareaEl.selectionStart))
      : 0;
  let lineStart = src.lastIndexOf("\n", Math.max(0, cursor - 1));
  lineStart = lineStart < 0 ? 0 : lineStart + 1;
  let lineEnd = src.indexOf("\n", cursor);
  lineEnd = lineEnd < 0 ? src.length : lineEnd;
  if (lineEnd > lineStart) return { start: lineStart, end: lineEnd };
  return { start: 0, end: Math.min(src.length, 240) };
}

function lineSpanLabel(fullText = "", range = { start: 0, end: 0 }) {
  const src = String(fullText ?? "");
  const beforeStart = src.slice(0, range.start);
  const selected = src.slice(range.start, range.end);
  const startLine = beforeStart.split("\n").length;
  const endLine = startLine + Math.max(0, selected.split("\n").length - 1);
  return startLine === endLine ? `第 ${startLine} 行` : `第 ${startLine}–${endLine} 行`;
}

export function InlineSelectionEditBar({
  projectId = "",
  chatId = "",
  modelId = "",
  filePath = "",
  value = "",
  textareaRef = null,
  monacoBridge = null,
  initialRange = null,
  defaultOpen = false,
  diagnostic = "",
  writable = true,
  request = null,
  onChangeValue,
}) {
  const [open, setOpen] = React.useState(Boolean(defaultOpen));
  const [range, setRange] = React.useState(() => resolveSelectionRange(value, textareaRef?.current, initialRange, monacoBridge));
  const [instruction, setInstruction] = React.useState("");
  const [preview, setPreview] = React.useState(null);
  const [undoStack, setUndoStack] = React.useState([]);
  const [busy, setBusy] = React.useState(false);
  const [errMsg, setErrMsg] = React.useState("");

  const openFromEditor = () => {
    const nextRange = resolveSelectionRange(value, textareaRef?.current, initialRange, monacoBridge);
    setRange(nextRange);
    setPreview(null);
    setErrMsg("");
    setOpen(true);
  };

  if (monacoBridge && typeof monacoBridge.setOpenHandler === "function") {
    monacoBridge.setOpenHandler(openFromEditor);
  }

  React.useEffect(() => {
    const el = textareaRef?.current;
    if (!el || typeof el.addEventListener !== "function") return;
    const onKeyDown = (ev) => {
      if ((ev.ctrlKey || ev.metaKey) && String(ev.key || "").toLowerCase() === "i") {
        ev.preventDefault?.();
        openFromEditor();
      }
    };
    el.addEventListener("keydown", onKeyDown);
    return () => el.removeEventListener("keydown", onKeyDown);
  }, [textareaRef?.current, value]);

  if (!writable) return null;

  const selectedText = String(value ?? "").slice(range.start, range.end);

  async function runTransform(action = "naturalize", customInst = instruction) {
    if (!request || busy) return;
    const activeRange =
      selectedText.trim().length > 0 ? range : resolveSelectionRange(value, textareaRef?.current, initialRange, monacoBridge);
    const slice = String(value ?? "").slice(activeRange.start, activeRange.end);
    if (!slice.trim()) {
      setErrMsg("请先在编辑器中输入或选中需要精修的段落或代码行");
      return;
    }
    setRange(activeRange);
    setPreview(null);
    setBusy(true);
    setErrMsg("");
    const { prefixContext, suffixContext } = extractSurroundingContext(value, activeRange, 40);
    const args = {
      selectedText: slice,
      action,
      instruction: action === "custom" ? customInst.trim() : "",
      filePath,
      diagnostic,
      prefixContext,
      suffixContext,
      ...(chatId ? { chat: chatId } : {}),
      ...(modelId ? { model: modelId } : {}),
    };
    try {
      let res;
      try {
        res = await request("inline-edit", { project: projectId, args });
      } catch (err) {
        // A missing project also returns 404. Retry only a known legacy endpoint miss.
        if (err?.status !== 404 || err.message !== "无此本地接口") throw err;
        res = await request("lab-resources", { project: projectId, op: "v9-inline-edit", args });
      }
      if (!res?.ok) throw new Error(res?.error || "选区转换未返回有效结果");
      if (res.executionMode === "authorized_model" && res.selectedModel && modelId && res.selectedModel !== modelId) {
        throw new Error("返回模型与所选模型不一致，请重新生成预览。");
      }
      setPreview({
        modelId, selectedModel: res.selectedModel,
        range: activeRange,
        source: value,
        projectId, chatId, filePath,
        originalText: slice,
        transformedText: String(res.transformedText ?? slice),
        changed: res.transformedText !== slice,
        explanation: res.explanation || "已完成局部选区转换",
        executionMode: res.executionMode || "offline_deterministic",
        requiresModel: Boolean(res.requiresModel),
        invariantPassed: res.invariantPassed === true,
        reviewed: false,
        invariantWarnings: Array.isArray(res.invariantWarnings) ? res.invariantWarnings : [],
      });
    } catch (err) {
      setErrMsg(err?.message || "局部选区转换失败");
    } finally {
      setBusy(false);
    }
  }

  const sameDocument = (entry) => entry?.projectId === projectId && entry.chatId === chatId && entry.filePath === filePath;
  const lastEdit = undoStack.at(-1);
  const canUndo = !busy && sameDocument(lastEdit) && lastEdit.after === value;
  const needsReview = preview && (!preview.invariantPassed || preview.invariantWarnings.length > 0);
  const canApply = preview && !busy && !preview.requiresModel && preview.changed && (!needsReview || preview.reviewed);

  function applyPreview() {
    if (!canApply) return;
    if (preview.executionMode === "authorized_model" && preview.modelId !== modelId) {
      setPreview(null);
      setErrMsg("所选模型已变化，请重新生成预览。");
      return;
    }
    if (!sameDocument(preview) || preview.source !== value) {
      setPreview(null);
      setErrMsg("文稿或编辑位置已变化，请重新选择并生成预览。");
      return;
    }
    const nextDoc = spliceSelectionRange(value, preview.range.start, preview.range.end, preview.transformedText);
    const edit = { projectId, chatId, filePath, before: value, after: nextDoc, range: preview.range };
    setUndoStack((prev) => [...(canUndo ? prev.slice(-9) : []), edit]);
    monacoBridge?.applyEdit?.(preview.range, preview.transformedText);
    onChangeValue?.(nextDoc);
    const nextEnd = preview.range.start + preview.transformedText.length;
    setRange({ start: preview.range.start, end: nextEnd });
    setPreview(null);
    setInstruction("");
    if (textareaRef?.current) {
      textareaRef.current.focus?.();
      textareaRef.current.setSelectionRange?.(preview.range.start, nextEnd);
    }
  }

  function undoLastApply() {
    if (!canUndo) return;
    setUndoStack((st) => st.slice(0, -1));
    setRange(lastEdit.range);
    onChangeValue?.(lastEdit.before);
    setPreview(null);
  }

  if (!open) {
    return h(
      "div",
      { className: "sciauto-ctrli-launcher" },
      h(
        "button",
        {
          type: "button",
          "data-ctrl-i-trigger": "true",
          "data-ctrl-i-open": "true",
          "aria-label": "选中文本或按 Ctrl+I 启动行内指令精修",
          "data-sciauto-tip": "选中文本或按 Ctrl+I 启动行内指令精修",
          onClick: openFromEditor,
          className: "sciauto-ctrli-trigger-pill",
        },
        h(SparklesSvg, { className: "size-3" }),
        h("span", null, "行内精修"),
        h("kbd", { className: "sciauto-ctrli-kbd" }, "Ctrl+I"),
      ),
      canUndo &&
        h(
          "button",
          {
            type: "button",
            "data-ctrl-i-undo": "true",
            onClick: undoLastApply,
            className: "sciauto-ctrli-trigger-pill",
          },
          h(UndoSvg, { className: "size-3" }),
          "撤销替换",
        ),
    );
  }

  const origLines = String(preview?.originalText ?? "").split(/\r?\n/);
  const nextLines = String(preview?.transformedText ?? "").split(/\r?\n/);

  return h(
    "div",
    {
      "data-ctrl-i-bar": "true",
      onKeyDown: (ev) => {
        if (ev.key === "Escape") {
          ev.preventDefault?.();
          if (preview) setPreview(null);
          else setOpen(false);
        } else if (ev.key === "Enter" && preview && !["INPUT", "BUTTON"].includes(ev.target?.tagName)) {
          ev.preventDefault?.();
          applyPreview();
        }
      },
      className: "sciauto-ctrli-pod",
    },
    h(
      "div",
      { className: "sciauto-ctrli-head" },
      h(
        "div",
        { className: "sciauto-ctrli-meta" },
        h(SparklesSvg, { className: "size-3.5 shrink-0" }),
        h("strong", null, "选区行内精修"),
        h("code", { className: "sciauto-ctrli-range-tag" }, `${filePath || "当前文稿"} · ${lineSpanLabel(value, range)}`),
      ),
      h(
        "div",
        { className: "sciauto-ctrli-actions" },
        canUndo &&
          h(
            "button",
            {
              type: "button",
              "data-ctrl-i-undo": "true",
              onClick: undoLastApply,
              className: "sciauto-ctrli-chip",
            },
            h(UndoSvg, { className: "size-3" }),
            "撤销",
          ),
        h(
          "button",
          {
            type: "button",
            "aria-label": "关闭选区精修条",
            onClick: () => {
              setPreview(null);
              setOpen(false);
            },
            className: "sciauto-ctrli-chip",
          },
          "关闭 (Esc)",
        ),
      ),
    ),
    h(
      "div",
      { className: "sciauto-ctrli-presets" },
      INLINE_EDIT_PRESETS.map(([id, label]) =>
        h(
          "button",
          {
            key: id,
            type: "button",
            "data-ctrl-i-preset": id,
            disabled: busy,
            onClick: () => runTransform(id),
            className: "sciauto-ctrli-preset-btn",
          },
          label,
        ),
      ),
    ),
    h(
      "form",
      {
        onSubmit: (ev) => {
          ev.preventDefault?.();
          if (preview && !instruction.trim()) {
            applyPreview();
            return;
          }
          runTransform("custom", instruction);
        },
        className: "sciauto-ctrli-form",
      },
      h("input", {
        "data-ctrl-i-input": "true",
        "aria-label": "输入选区行内修改指令",
        value: instruction,
        disabled: busy,
        onChange: (e) => setInstruction(e.target.value),
        placeholder: "输入局部指令（如：将 1e-3 改为 5e-4、精简首句、转为注释）…",
        className: "sciauto-ctrli-input",
      }),
      h(
        Button,
        {
          type: "submit",
          size: "sm",
          variant: "secondary",
          "data-ctrl-i-run": "true",
          disabled: busy || (!instruction.trim() && !preview),
          onClick: (ev) => {
            ev?.preventDefault?.();
            if (preview && !instruction.trim()) applyPreview();
            else runTransform("custom", instruction);
          },
        },
        busy ? "转换中…" : "执行",
      ),
    ),
    errMsg && h("p", { role: "alert", className: "sciauto-ctrli-err" }, errMsg),
    preview &&
      h(
        "div",
        { "data-ctrl-i-diff-preview": "true", className: "sciauto-ctrli-preview" },
        h(
          "div",
          { className: "sciauto-ctrli-note flex flex-wrap items-center justify-between gap-2" },
          h("span", null, preview.explanation),
          h(
            "span",
            {
              "data-ctrl-i-mode-badge": preview.executionMode || "offline_deterministic",
              className: "sciauto-ctrli-range-tag",
            },
            preview.executionMode === "authorized_model" ? (preview.selectedModel || "授权模型重构") : "离线确定性规则",
          ),
        ),
        preview.requiresModel &&
          h(
            "div",
            {
              role: "status",
              "data-ctrl-i-requires-model": "true",
              className: "my-1.5 rounded-lg border border-amber-500/40 bg-amber-500/10 px-2.5 py-1.5 text-xs text-amber-500",
            },
            preview.explanation,
          ),
        needsReview && !preview.requiresModel && preview.changed &&
          h(
            "div",
            {
              role: "alert",
              "data-ctrl-i-invariant-warning": "true",
              className: "my-1.5 rounded-lg border border-rose-500/40 bg-rose-500/10 px-2.5 py-1.5 text-xs text-rose-500",
            },
            preview.invariantWarnings.length
              ? preview.invariantWarnings.map((w, wi) => h("div", { key: wi }, w))
              : "未能确认数值和引文一致，请对照原文核查。",
            h("label", null, h("input", {
              type: "checkbox",
              "data-ctrl-i-review": "true",
              checked: preview.reviewed,
              onChange: (ev) => setPreview({ ...preview, reviewed: ev.target.checked }),
            }), " 我已核对本次修改"),
          ),
        !preview.requiresModel &&
          h(
            "div",
            { className: "sciauto-ctrli-diff-lines" },
            origLines.map((ln, idx) =>
              h("div", { key: `d-${idx}`, className: "sciauto-ctrli-del" }, `- ${ln}`),
            ),
            nextLines.map((ln, idx) =>
              h("div", { key: `a-${idx}`, className: "sciauto-ctrli-add" }, `+ ${ln}`),
            ),
          ),
        h(
          "div",
          { className: "sciauto-ctrli-foot" },
          h(
            Button,
            {
              type: "button",
              size: "sm",
              variant: "ghost",
              "data-ctrl-i-discard": "true",
              onClick: () => setPreview(null),
            },
            "放弃 (Esc)",
          ),
          !preview.requiresModel &&
            h(
              Button,
              {
                type: "button",
                size: "sm",
                variant: "default",
                "data-ctrl-i-apply": "true",
                disabled: !canApply,
                onClick: applyPreview,
              },
              h(CheckSvg, { className: "size-3.5" }),
              "应用替换 (Enter)",
            ),
        ),
      ),
  );
}
