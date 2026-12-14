import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { CommentPinSvg, SendPromptSvg, CheckSvg } from "./sciauto-icons.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;

const React = react(),
  h = React.createElement;

const MODALITY_LABELS = {
  code_hunk: "代码差异块",
  manuscript_tex: "文稿章节行",
  svg_bbox: "矢量图框选",
  table_cell: "数据表单元",
};

const SEVERITY_BADGES = {
  blocker: { label: "阻断", cls: "border-rose-500/40 bg-rose-500/10 text-rose-400" },
  major: { label: "重要", cls: "border-amber-500/40 bg-amber-500/10 text-amber-400" },
  minor: { label: "常规", cls: "border-sky-500/40 bg-sky-500/10 text-sky-400" },
  nit: { label: "细节", cls: "border-muted-foreground/30 bg-muted/40 text-muted-foreground" },
};

function useScopeLifetime(project, chat) {
  const current = React.useRef(null);
  React.useLayoutEffect(() => {
    const identity = { project, chat };
    current.current = identity;
    return () => { current.current = null; };
  }, [project, chat]);
  return current;
}

export function InlineCommentComposer({
  project,
  chat,
  targetPath = "",
  modality = "code_hunk",
  anchor = {},
  quote = "",
  request,
  onSaved,
  onCancel,
}) {
  const [body, setBody] = React.useState("");
  const [severity, setSeverity] = React.useState("major");
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState("");

  const scope = useScopeLifetime(project, chat);
  async function submit() {
    const origin = scope.current;
    if (!body.trim() || busy) return;
    setBusy(true);
    setError("");
    try {
      const res = await request("lab-resources", {
        project,
        op: "r12-comment-manage",
        args: {
          action: "add",
          chat,
          targetPath,
          modality,
          anchor,
          quote,
          body: body.trim(),
          severity,
        },
      });
      if (scope.current !== origin) return;
      setBody("");
      onSaved?.(res.comment);
    } catch (err) {
      if (scope.current === origin) setError(err.message || "保存批注失败");
    } finally {
      if (scope.current === origin) setBusy(false);
    }
  }

  return h(
    "div",
    {
      "aria-label": "添加行内审阅批注",
      className: "mt-1.5 space-y-2 rounded-xl border border-sky-500/30 bg-card/80 p-2.5 text-xs",
    },
    h(
      "div",
      { className: "flex flex-wrap items-center justify-between gap-2" },
      h(
        "span",
        { className: "font-medium text-foreground" },
        `${MODALITY_LABELS[modality] || modality} · ${targetPath || "当前对象"}`,
      ),
      h(
        StudioSelect,
        {
          "aria-label": "批注级别",
          value: severity,
          onChange: (e) => setSeverity(e.target.value),
          className: "rounded-md border bg-background px-2 py-0.5 text-xs",
        },
        Object.entries(SEVERITY_BADGES).map(([id, meta]) => h("option", { key: id, value: id }, meta.label)),
      ),
    ),
    quote
      ? h("blockquote", { className: "truncate border-l-2 border-sky-400/50 pl-2 text-[11px] text-muted-foreground" }, quote)
      : null,
    h("textarea", {
      "aria-label": "批注修订说明",
      rows: 2,
      value: body,
      onChange: (e) => setBody(e.target.value),
      placeholder: "写明需要修订的统计口径、公式推导、图注字号或代码边界…",
      className: "w-full rounded-lg border bg-background px-2.5 py-1.5 text-xs",
    }),
    error ? h("p", { role: "alert", className: "text-destructive" }, error) : null,
    h(
      "div",
      { className: "flex justify-end gap-1.5" },
      onCancel
        ? h(Button, { type: "button", size: "sm", variant: "ghost", onClick: onCancel, disabled: busy }, "取消")
        : null,
      h(
        Button,
        {
          type: "button",
          size: "sm",
          variant: "secondary",
          onClick: submit,
          disabled: busy || !body.trim(),
          "aria-label": "加入返工篮",
          className: "h-7 gap-1.5 rounded-full px-2.5 text-xs",
        },
        h(CommentPinSvg, { className: "size-3.5" }),
        h("span", null, "加入返工篮"),
      ),
    ),
  );
}

export function ReviewCommentsTray({ project, chat, request, writable = true, onInsertPrompt, refreshToken = 0, compactWhenEmpty = false }) {
  const scope = useScopeLifetime(project, chat);
  const [loaded, setLoaded] = React.useState(null);
  const items = loaded?.project === project && loaded?.chat === chat ? loaded.items : [];
  const [showResolved, setShowResolved] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const [notice, setNotice] = React.useState("");
  const [error, setError] = React.useState("");
  const [rev, bump] = React.useReducer((n) => n + 1, 0);

  React.useEffect(() => {
    setError("");
    setNotice("");
  }, [project, chat]);

  React.useEffect(() => {
    if (!project || !chat || !request) {
      setLoaded(null);
      return;
    }
    let active = true;
    setLoaded(null);setError("");
    request("lab-resources", {
      project,
      op: "r12-comment-manage",
      args: { action: "list", chat },
    })
      .then((res) => {
        if (active) setLoaded({ project, chat, items: res.items });
      })
      .catch((err) => {
        if (active) { setLoaded(null); setError(err.message || "读取批注失败"); }
      });
    return () => {
      active = false;
    };
  }, [project, chat, request, rev, refreshToken]);

  const activeItems = items.filter((c) => c.status !== "resolved");
  const openItems = items.filter((c) => c.status === "open");

  async function bundleRework() {
    const origin = scope.current;
    if (busy || !activeItems.length) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const res = await request("lab-resources", {
        project,
        op: "r12-comment-manage",
        args: { action: "bundle", chat, includeBundled: openItems.length === 0 },
      });
      if (scope.current !== origin) return;
      if (res?.prompt) {
        if (onInsertPrompt) {
          onInsertPrompt(res.prompt);
          setNotice(`已打包 ${res.count} 条审阅批注至对话输入框`);
        } else if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
          await navigator.clipboard.writeText(res.prompt);
          setNotice(`已复制 ${res.count} 条返工指令到剪贴板`);
        } else {
          setNotice(`已生成 ${res.count} 条返工指令：${res.prompt.slice(0, 120)}…`);
        }
      }
      if (scope.current === origin) bump();
    } catch (err) {
      if (scope.current === origin) setError(err.message || "打包返工指令失败");
    } finally {
      if (scope.current === origin) setBusy(false);
    }
  }

  async function changeStatus(commentId, action) {
    const origin = scope.current;
    if (busy) return;
    setBusy(true);
    try {
      await request("lab-resources", {
        project,
        op: "r12-comment-manage",
        args: { action, chat, commentId, resolutionNote: "人工核验通过" },
      });
      if (scope.current === origin) bump();
    } catch (err) {
      if (scope.current === origin) setError(err.message || "更新批注状态失败");
    } finally {
      if (scope.current === origin) setBusy(false);
    }
  }

  if(!project||!chat)return null;
  if(!loaded || loaded.project!==project || loaded.chat!==chat){
    return h("section",{"aria-label":"跨模态审阅返工篮","data-review-comments-tray":"true",role:error?"alert":"status"},
      error||"正在读取本会话批注…",error&&h("button",{onClick:bump},"重试"));
  }
  if (compactWhenEmpty && !items.length && !notice && !error) {
    return h(
      "div",
      {
        "aria-label": "跨模态审阅返工篮",
        "data-review-comments-tray": "true",
        "data-tray-compact": "true",
        className: "flex items-center gap-1.5 rounded-xl border border-dashed bg-card/25 px-3 py-2 text-xs text-muted-foreground",
      },
      h(CommentPinSvg, { className: "size-3.5 shrink-0 text-sky-400/80" }),
      h("span", null, "在文件差异块、文稿章节或矢量图上添加批注后，可在此一键打包发送返工。"),
    );
  }

  return h(
    "section",
    {
      "aria-label": "跨模态审阅返工篮",
      "data-review-comments-tray": "true",
      className: "space-y-2 rounded-2xl border bg-card/50 p-3 text-xs",
    },
    h(
      "header",
      { className: "flex flex-wrap items-center justify-between gap-2" },
      h(
        "div",
        { className: "flex items-center gap-1.5 font-medium text-foreground" },
        h(CommentPinSvg, { className: "size-3.5 text-sky-400" }),
        h("span", null, "审阅批注篮"),
        h(
          "span",
          { className: "rounded-full bg-muted px-1.5 py-0.2 font-mono text-[11px] tabular-nums" },
          String(activeItems.length),
        ),
      ),
      writable && activeItems.length > 0
        ? h(
            Button,
            {
              type: "button",
              size: "sm",
              variant: "secondary",
              disabled: busy,
              onClick: bundleRework,
              "aria-label": "打包返工",
              title: "将全部待处理批注打包为带锚点返工指令",
              className: "h-7 gap-1.5 rounded-full px-2.5 text-xs font-medium",
            },
            h(SendPromptSvg, { className: "size-3.5" }),
            h("span", null, openItems.length > 0 ? "打包返工" : "重发返工"),
          )
        : null,
    ),
    notice ? h("p", { role: "status", className: "text-emerald-400" }, notice) : null,
    error ? h("p", { role: "alert", className: "text-destructive" }, error) : null,
    items.some(c => c.status === "resolved") && h(Button, {
      type: "button", onClick: () => setShowResolved(!showResolved),
      "aria-expanded": showResolved, "aria-label": "已解决批注",
    }, "已解决批注"),
    !(showResolved ? items : activeItems).length
      ? h("p", { className: "text-muted-foreground" }, "在文件差异块、文稿章节或矢量图上添加批注后，可在此一键打包发送返工。")
      : h(
          "ul",
          { className: "max-h-48 space-y-1.5 overflow-y-auto pr-1" },
          (showResolved ? items : activeItems).map((c) => {
            const badge = SEVERITY_BADGES[c.severity] || SEVERITY_BADGES.major;
            return h(
              "li",
              {
                key: c.id,
                "data-comment-id": c.id,
                className: "flex items-start justify-between gap-2 rounded-xl border bg-background/70 p-2",
              },
              h(
                "div",
                { className: "min-w-0 flex-1 space-y-0.5" },
                h(
                  "div",
                  { className: "flex flex-wrap items-center gap-1.5" },
                  h("span", { className: `rounded-full border px-1.5 py-0.1 text-[10px] ${badge.cls}` }, badge.label),
                  h("code", { className: "truncate font-mono text-[11px]" }, c.targetPath),
                  h("span", { className: "text-[11px] text-muted-foreground" }, MODALITY_LABELS[c.modality] || c.modality),
                ),
                h("p", { className: "text-foreground/90" }, c.body),
              ),
              writable
                ? h(
                    Button,
                    {
                      type: "button",
                      size: "icon-sm",
                      variant: "ghost",
                      disabled: busy,
                      "aria-label": c.status === "resolved" ? "重新打开批注" : "标记已解决",
                      title: c.status === "resolved" ? "重新打开批注" : "标记已解决",
                      className: "size-6 shrink-0 rounded-full p-0",
                      onClick: () => changeStatus(c.id, c.status === "resolved" ? "reopen" : "resolve"),
                    },
                    h(CheckSvg, { className: "size-3.5" }),
                  )
                : null,
            );
          }),
        ),
  );
}
