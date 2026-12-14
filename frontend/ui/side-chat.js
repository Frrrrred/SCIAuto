import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import * as iconsMod from "./sciauto-icons.js";

const React = react(),
  h = React.createElement;
const SparklesSvg = iconsMod.SparklesSvg || (() => null);

export function SideChatDrawer({
  open,
  initialQuestion = "",
  contextFile = "",
  selection = "",
  turnId = "",
  project,
  session,
  request,
  onClose,
  onClearContextFile,
  onInsertToMain,
}) {
  const scope = JSON.stringify([project?.id || "", session?.id || ""]);
  const [sessions, setSessions] = React.useState({});
  const { items = [], question = "", busy = false, error = "" } = sessions[scope] || {};
  function update(field, value) {
    setSessions((all) => {
      const chat = all[scope] || {};
      return { ...all, [scope]: { ...chat, [field]: typeof value === "function" ? value(chat[field]) : value } };
    });
  }
  const setItems = (value) => update("items", value);
  const setQuestion = (value) => update("question", value);
  const setError = (value) => update("error", value);
  const setBusy = (value) => update("busy", value);
  React.useEffect(() => {
    if (open && initialQuestion.trim()) setQuestion(initialQuestion.trim());
  }, [open, scope, initialQuestion]);

  if (!open) return null;

  async function ask(e) {
    e?.preventDefault?.();
    const q = question.trim();
    if (!q || busy || !request) return;
    setBusy(true);
    setError("");
    try {
      const res = await request("lab-resources", {
        project: project?.id || "",
        op: "r16-side-chat",
        args: {
          chat: session?.id || "",
          model: session?.model || "",
          question: q,
          contextFile,
          selection,
          turnId,
        },
      });
      if (res?.available === false) {
        setError(res?.answer || "当前没有可用模型执行旁路快问");
        return;
      }
      setItems((prev = []) => [
        ...prev,
        {
          id: `${Date.now()}-${prev.length}`,
          question: q,
          contextFile,
          answer: res?.answer || "",
          elapsedMs: Number(res?.elapsedMs) || 0,
          kvCachePreserved: res?.kvCachePreserved === undefined ? null : Boolean(res.kvCachePreserved),
        },
      ]);
      setQuestion("");
    } catch (err) {
      setError(err?.message || "旁路快问请求失败");
    } finally {
      setBusy(false);
    }
  }

  const latestItem = items.at(-1);
  const headerBadgeLabel =
    latestItem?.kvCachePreserved === false ? "已独立调用" : latestItem?.kvCachePreserved === true ? "缓存未扰动" : "旁路只读";

  return h(
    "aside",
    {
      "data-side-chat-drawer": "true",
      "aria-label": "旁路快问抽屉 (/btw)",
      className:
        "sciauto-side-chat fixed right-4 z-50 flex flex-col overflow-hidden rounded-2xl border bg-popover text-xs text-popover-foreground shadow-2xl",
    },
    h(
      "header",
      { className: "flex items-center justify-between gap-2 border-b bg-muted/30 px-3 py-2" },
      h(
        "div",
        { className: "flex min-w-0 items-center gap-1.5" },
        h(SparklesSvg, { className: "size-3.5 shrink-0 text-muted-foreground" }),
        h("strong", { className: "truncate font-semibold text-foreground" }, "旁路提问"),
        h(
          "span",
          { className: `sciauto-chip ${latestItem?.kvCachePreserved === false ? "text-amber-500" : "text-emerald-600"}` },
          headerBadgeLabel,
        ),
      ),
      h(
        "div",
        { className: "flex items-center gap-1" },
        items.length > 0 &&
          h(
            "button",
            {
              type: "button",
              onClick: () => setItems([]),
              className: "rounded-full px-2 py-0.5 text-[11px] text-muted-foreground hover:bg-muted hover:text-foreground cursor-pointer",
              style: { border: "none" },
            },
            "清空",
          ),
        h(
          "button",
          {
            type: "button",
            "aria-label": "关闭旁路快问",
            onClick: onClose,
            className: "inline-flex size-6 items-center justify-center rounded-full text-muted-foreground hover:bg-muted hover:text-foreground cursor-pointer",
            style: { border: "none" },
          },
          "×",
        ),
      ),
    ),
    contextFile &&
      h(
        "div",
        { className: "flex items-center justify-between gap-1.5 border-b bg-muted/15 px-3 py-1 font-mono text-[11px] text-muted-foreground" },
        h("span", { className: "truncate" }, `只读挂载：${contextFile}`),
        onClearContextFile &&
          h(
            "button",
            {
              type: "button",
              "aria-label": "解除挂载文件",
              onClick: onClearContextFile,
              className: "shrink-0 rounded px-1.5 py-0.5 text-[10px] hover:bg-muted hover:text-foreground cursor-pointer",
              style: { border: "none" },
            },
            "解除",
          ),
      ),
    h(
      "div",
      { className: "min-h-28 flex-1 space-y-2 overflow-y-auto p-3" },
      items.length === 0
        ? h(
            "div",
            { className: "sciauto-empty-graphic" },
            h(SparklesSvg, { className: "size-5 text-muted-foreground" }),
            h("span", { className: "text-[11px] text-muted-foreground" }, "临时提问不写入当前对话"),
          )
        : items.map((row) => {
            const cacheStatusText =
              row.kvCachePreserved === true
                ? "主线缓存未变动"
                : row.kvCachePreserved === false
                  ? "旁路独立推理（主线历史未改写）"
                  : "旁路只读返回";
            return h(
              "div",
              { key: row.id, className: "space-y-1.5 rounded-xl border bg-background/70 p-2.5" },
              row.contextFile && h("code", { className: "block truncate text-[10px] text-sky-500" }, `@file:${row.contextFile}`),
              h("p", { className: "font-medium text-foreground" }, `问：${row.question}`),
              h("p", { className: "whitespace-pre-wrap leading-relaxed text-muted-foreground" }, row.answer),
              h(
                "div",
                { className: "flex items-center justify-between pt-0.5 text-[10px] text-muted-foreground" },
                h("span", { className: "font-mono tabular-nums" }, `${row.elapsedMs} ms · ${cacheStatusText}`),
                onInsertToMain &&
                  h(
                    "button",
                    {
                      type: "button",
                      onClick: () => onInsertToMain(row.answer, project?.id, session?.id),
                      className: "underline hover:text-foreground cursor-pointer",
                      style: { border: "none" },
                    },
                    "引用至主草稿",
                  ),
              ),
            );
          }),
      error && h("p", { role: "alert", className: "sciauto-banner-error rounded-lg px-2.5 py-1.5" }, error),
    ),
    h(
      "form",
      { onSubmit: ask, className: "flex items-center gap-1.5 border-t bg-background/60 p-2.5" },
      h("input", {
        "aria-label": "旁路快问输入",
        value: question,
        disabled: busy,
        placeholder: contextFile ? `围绕 ${contextFile} 追问细节…` : "输入临时追问（支持 @file: 引用）…",
        onChange: (e) => setQuestion(e.target.value),
        className: "min-w-0 flex-1 rounded-xl border bg-background px-2.5 py-1.5 text-xs",
      }),
      h(
        Button,
        { type: "submit", size: "sm", disabled: busy || !question.trim(), className: "h-7 shrink-0 rounded-full px-3 text-xs" },
        busy ? "发送中…" : "发送",
      ),
    ),
  );
}
