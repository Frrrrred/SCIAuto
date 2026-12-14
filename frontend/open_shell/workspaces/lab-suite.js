// Clean-room MIT Laboratory Suite for SCIAuto Open Shell:
// 1. HarnessBoard (12 contract templates + PPTX/Patent export)
// 2. Paper2Agent Workshop (Paper + Code -> Skill & tested stdio MCP)
// 3. Interactive Jupyter Notebook + Reversible Data Cleaning + SPSS .sav Dictionary + Python/R Analysis Records
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { PlaySvg, PlayAllSvg, StopSvg, RestartSvg, SaveSvg, PlusSvg, SparklesSvg, LayersSvg,
  BookSvg, CodeSvg, DatabaseSvg, TrashSvg } from "./sciauto-icons.js";
import { makeIntent, triggerBlobDownload } from "../api/rpc-client.js";
import { AccessibleTabs } from "../components/tabs.js";
import { ErrorBoundary } from "../components/error-boundary.js";
import { EmptyStateGraphic } from "../components/visual-graphics.js";
import { ProjectPathPickerField } from "../components/member-picker-field.js";
import * as _studioPrim from "../../ui/studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;

const React = react(),
  h = React.createElement;

const LazyHarnessBoard = React.lazy(() => import("./sciauto-harness-board.js").then((m) => ({ default: m.HarnessBoard })));
const LazySavDictionary = React.lazy(() => import("./sciauto-sav-dictionary.js").then((m) => ({ default: m.SavDictionary })));
const LazyAnalysisTool = React.lazy(() => import("./sciauto-python-analysis.js").then((m) => ({ default: m.AnalysisTool })));

export function LabHarnessSuitePanel({ project, session, request, writable, onInsertPrompt, onRefreshSession }) {
  if (!project?.id) {
    return h(EmptyStateGraphic, { kind: "files", title: "请先选择项目" });
  }
  return h(
    ErrorBoundary,
    { fallbackTitle: "任务单加载异常" },
    React.Suspense
      ? h(
          React.Suspense,
          { fallback: h("p", { className: "sciauto-rail-card text-xs text-muted-foreground" }, "加载中…") },
          h(LazyHarnessBoard, {
            project,
            session,
            request,
            writable,
            onInsertPrompt,
            onRefresh: onRefreshSession,
          }),
        )
      : null,
  );
}

export function Paper2AgentWorkshopPanel({ project, request, writable = true, onInsertPrompt }) {
  const [wf, setWf] = React.useState("paper-code-joint");
  const [slug, setSlug] = React.useState("research-solver");
  const [paperPath, setPaperPath] = React.useState("paper.md");
  const [paperPages, setPaperPages] = React.useState("");
  const [codePath, setCodePath] = React.useState("src");
  const [busy, setBusy] = React.useState(false);
  const [product, setProduct] = React.useState(null);
  const [banner, setBanner] = React.useState(null);

  async function runConversion(e) {
    e?.preventDefault?.();
    if (!project?.id || !request || !slug.trim() || busy) return;
    setBusy(true);
    setProduct(null);
    setBanner({ tone: "warn", text: "正在解析论文与工程代码并执行 stdio MCP 协议自测…" });
    try {
      const args = { workflow: wf, name: slug.trim() };
      if (wf !== "repo-to-mcp") {
        args.paper_path = paperPath.trim();
        if (paperPages.trim()) {
          args.paper_pages = paperPages
            .split(",")
            .map((v) => Number(v.trim()))
            .filter((n) => Number.isFinite(n) && n > 0);
        }
      }
      if (wf !== "paper-to-skill") {
        args.code_path = codePath.trim();
      }
      const res = await request("lab-resources", { project: project.id, op: "paper2agent", args });
      if (res?.ok === false) throw new Error(res.error || "Paper2Agent 转换未完成");
      setProduct(res);
      setBanner({
        tone: "ok",
        text: [
          res.skillPath && `已生成技能：${res.skillPath}`,
          res.mcpServerPath && `已生成并自测 MCP 服务：${res.mcpServerPath}`,
          Array.isArray(res.discoveredTools) && res.discoveredTools.length ? `发现 ${res.discoveredTools.length} 项可调工具` : "",
        ]
          .filter(Boolean)
          .join(" · "),
      });
    } catch (err) {
      setBanner({ tone: "error", text: err?.message || "执行 Paper2Agent 转换失败（请确认工程内存在指定论文或代码路径）" });
    } finally {
      setBusy(false);
    }
  }

  async function mountGenerated() {
    if (!project?.id || !product?.mountOffer || busy) return;
    setBusy(true);
    try {
      const data = await request("lab-resources", {
        project: project.id,
        op: "paper2agent-mount",
        args: product.mountOffer,
      });
      setBanner({
        tone: "ok",
        text: `已挂载至当前工程：${[data?.skill, data?.connector?.name].filter(Boolean).join(" · ")}`,
      });
    } catch (err) {
      setBanner({ tone: "error", text: err?.message || "挂载转换产物失败" });
    } finally {
      setBusy(false);
    }
  }

  const WORKFLOW_MODES = [
    ["paper-code-joint", "论文 + 代码", LayersSvg],
    ["paper-to-skill", "论文 → 技能", BookSvg],
    ["repo-to-mcp", "代码 → MCP", CodeSvg],
  ];

  return h(
    "section",
    {
      "data-paper2agent-workshop": "true",
      "aria-label": "论文与代码转工具",
      className: "sciauto-rail-card space-y-3 text-xs",
    },
    h(
      "div",
      { className: "flex flex-wrap items-center justify-between gap-2" },
      h(
        "div",
        { className: "flex items-center gap-2" },
        h("span", { className: "sciauto-icon-badge" }, h(SparklesSvg, { className: "size-3.5" })),
        h("strong", { className: "text-sm font-semibold text-foreground" }, "论文与代码转工具"),
        h("span", { className: "sciauto-chip text-emerald-600" }, "MCP"),
      ),
      h(
        "div",
        { role: "radiogroup", "aria-label": "选择转换模式", className: "sciauto-segmented" },
        WORKFLOW_MODES.map(([id, lbl, IconComp]) =>
          h(
            "button",
            {
              key: id,
              type: "button",
              "aria-pressed": wf === id,
              "data-active": String(wf === id),
              disabled: busy,
              onClick: () => setWf(id),
              className: "sciauto-segmented-btn inline-flex items-center gap-1",
            },
            h(IconComp, { className: "size-3" }),
            lbl,
          ),
        ),
      ),
    ),
    h(
      "form",
      { onSubmit: runConversion, className: "space-y-2.5" },
      h(
        "div",
        { className: "sciauto-form-grid" },
        h(
          "label",
          { className: "sciauto-field" },
          h("span", null, "工具名称"),
          h("input", {
            "aria-label": "转换包名称",
            required: true,
            value: slug,
            disabled: busy || !writable,
            onChange: (e) => setSlug(e.target.value),
            placeholder: "research-solver",
            className: "w-full font-mono text-xs",
          }),
        ),
        wf !== "repo-to-mcp" &&
          h(
            "div",
            { className: "sciauto-field" },
            h("span", null, "论文路径"),
            h(ProjectPathPickerField, {
              project,
              request,
              mode: "academic",
              ariaLabel: "论文路径",
              disabled: busy || !writable,
              value: paperPath,
              onChange: setPaperPath,
              placeholder: "paper.md 或 papers/main.pdf",
            }),
          ),
        wf !== "repo-to-mcp" &&
          h(
            "label",
            { className: "sciauto-field" },
            h("span", null, "页码范围（选填）"),
            h("input", {
              "aria-label": "PDF 页码（留空表示全文）",
              value: paperPages,
              disabled: busy || !writable,
              onChange: (e) => setPaperPages(e.target.value),
              placeholder: "1, 3, 5",
              className: "w-full font-mono text-xs",
            }),
          ),
        wf !== "paper-to-skill" &&
          h(
            "div",
            { className: "sciauto-field" },
            h("span", null, "代码路径"),
            h(ProjectPathPickerField, {
              project,
              request,
              mode: "folder",
              ariaLabel: "代码目录",
              disabled: busy || !writable,
              value: codePath,
              onChange: setCodePath,
              placeholder: "src",
            }),
          ),
      ),
      h(
        "div",
        { className: "flex flex-wrap items-center justify-end gap-1.5" },
        product?.mountOffer &&
          h(
            Button,
            { type: "button", size: "sm", variant: "secondary", disabled: busy || !writable, onClick: mountGenerated, className: "rounded-full" },
            "挂载工程",
          ),
        onInsertPrompt &&
          product?.skillPath &&
          h(
            Button,
            {
              type: "button",
              size: "sm",
              variant: "ghost",
              onClick: () => onInsertPrompt(`请调用刚封装的 @skill:${slug.trim()} 工具链验证基准样例并输出核验回执。`),
              className: "rounded-full",
            },
            "对话实测",
          ),
        h(
          Button,
          { type: "submit", size: "sm", variant: "default", disabled: busy || !writable || !slug.trim(), className: "rounded-full gap-1.5" },
          h(PlaySvg, { className: "size-3" }),
          busy ? "自测中…" : "生成并自测",
        ),
      ),
    ),
    banner &&
      h(
        "p",
        {
          role: banner.tone === "error" ? "alert" : "status",
          className: `rounded-lg px-3 py-1.5 text-xs ${
            banner.tone === "error" ? "sciauto-banner-error" : banner.tone === "warn" ? "sciauto-banner-warn" : "sciauto-banner-ok"
          }`,
        },
        banner.text,
      ),
    product &&
      h(
        "div",
        { className: "space-y-1.5 rounded-xl border bg-background/80 p-3 font-mono text-[11px]" },
        product.skillPath && h("p", null, `SKILL 路径：${product.skillPath}`),
        product.mcpServerPath && h("p", null, `MCP 服务：${product.mcpServerPath} (${product.pythonRuntime || "python"})`),
        Array.isArray(product.discoveredTools) &&
          product.discoveredTools.length > 0 &&
          h("p", { className: "text-emerald-600" }, `已核验工具：${product.discoveredTools.join(", ")}`),
      ),
  );
}

function formatCellOutputs(cell) {
  const outputs = Array.isArray(cell?.outputs) ? cell.outputs : [];
  const textParts = [];
  const pngList = [];
  for (const row of outputs) {
    if (row.output_type === "error") {
      textParts.push(`${row.ename || "Error"}: ${row.evalue || ""}\n${(row.traceback || []).join("\n")}`);
    } else {
      if (row.data?.["image/png"]) pngList.push(row.data["image/png"]);
      const txt = row.text ?? row.data?.["text/plain"] ?? "";
      if (txt) textParts.push(Array.isArray(txt) ? txt.join("") : String(txt));
    }
  }
  return { text: textParts.join(""), pngList };
}

const CLEAN_ACTION_LABELS = {
  recode: "缺失码转为空值",
  exclude: "排除缺失观测行",
  impute: "以固定值插补",
  restore: "还原至指定历史版本",
};

export async function requestDataFile(request, action, scope, item) {
  const payload = {...scope, item};
  const metadata = await request("data-fields", payload);
  if (!item.path || metadata?.path !== item.path || !/^[0-9a-f]{64}$/i.test(metadata.sha256 || "")) {
    throw Error("无法核对源文件，请重新选择。");
  }
  return request(action, {...payload, checksum:metadata.sha256});
}

export function cleanRule(data, {action, field, reason, target, value, code}) {
  const rule = {action, reason:reason.trim()};
  if (!rule.reason) throw Error("请填写清洗理由");
  if (action === "restore") {
    const version = data.versions.find(v => v.n < data.version && String(v.n) === target);
    if (!version) throw Error("请选择要还原的历史版本");
    return {...rule, target:version.n};
  }
  const spec = data.fields.find(f => f.name === field);
  if (!spec) throw Error("请重新选择字段");
  function parse(raw) {
    if (spec.storage === "string") return raw;
    if (!raw.trim() || !Number.isFinite(Number(raw))) throw Error("请填写有限数值");
    return Number(raw);
  }
  rule.field = field;
  if (code !== "") rule.code = parse(code);
  else if (action === "recode" && !spec.missing?.length) throw Error("该字段未声明缺失码，请填写原始缺失码");
  if (action === "impute") {
    if (!value.trim()) throw Error("请填写插补值");
    rule.value = parse(value);
  }
  return rule;
}

export async function runNotebookCells(call, book, cells, setRunning, issue = makeIntent, stopped = () => false) {
  let current = book;
  try {
    for (const cell of cells) {
      if (stopped()) break;
      const intent = issue();
      setRunning(intent);
      current = await call("run", {revision:current.revision, cell:cell.id, intent});
      if (current.events?.find(event => event.id === intent)?.result?.status !== "ok") break;
    }
    return current;
  } finally {
    setRunning("");
  }
}

// The workspace keys this component by project and chat. Fence each RPC step,
// including follow-up writes after earlier requests completed on an old screen.
function useLabActions(request) {
  const live = React.useRef(true);
  const locked = React.useRef(false);
  const [busy, setBusy] = React.useState(false);
  const [banner, notify] = React.useState(null);
  React.useLayoutEffect(() => {
    live.current = true;
    return () => { live.current = false; };
  }, []);
  const send = React.useCallback(async (op, payload) => {
    if (!live.current) throw Error("工作区已关闭");
    return request(op, payload);
  }, [request]);

  async function perform(fallback, task) {
    if (locked.current || !live.current) return;
    locked.current = true;
    setBusy(true);
    notify(null);
    try {
      await task();
    } catch (err) {
      notify({tone:"error", text:err?.message || fallback});
    } finally {
      locked.current = false;
      setBusy(false);
    }
  }
  return {busy, banner, notify, perform, send};
}

function useNotebookReader(pid, send, visible, setBook) {
  const reads = React.useRef(0);
  const [problem, setProblem] = React.useState("");
  const call = React.useCallback((op, args = {}) => send("notebook", {project:pid, op, args}), [send, pid]);

  const load = React.useCallback(async () => {
    const token = ++reads.current;
    setProblem("");
    try {
      const state = await call("open");
      if (!Array.isArray(state?.cells)) throw Error("未收到完整的笔记本内容");
      if (token === reads.current) setBook(state);
    } catch (err) {
      if (token === reads.current) setProblem(err?.message || "读取笔记本失败");
    }
  }, [call]);

  React.useEffect(() => {
    if (visible && pid) load();
    return () => { ++reads.current; };
  }, [visible, pid, load]);
  return {reads, call, load, problem};
}

function discardDraft(drafts, id) {
  const next = {...drafts};
  delete next[id];
  return next;
}

function notebookConflicts(book, drafts) {
  const conflicts = new Set(Object.keys(drafts));
  for (const cell of book?.cells || []) {
    const draft = drafts[cell.id];
    if (draft && draft.base === cell.source) conflicts.delete(cell.id);
  }
  return conflicts;
}

function recoveryMatches(book, draft) {
  if (!draft.beforeRestore) return [];
  return book.cells.flatMap((cell, i) =>
    !draft.beforeRestore.has(cell.id) && cell.source === draft.code ? ["#" + (i + 1)] : []);
}

async function saveDrafts(call, book, drafts) {
  let current = book;
  for (const c of book.cells || []) {
    const code = drafts[c.id]?.code;
    if (code !== undefined && code !== c.source) {
      current = await call("edit", {revision:current.revision, cell:c.id, code});
    }
  }
  return current;
}

async function stopNotebook(stopped, call, running, book, load, notify) {
  stopped.current = true;
  try {
    await call("stop", {intent:running || book.active});
    if (!running) await load();
  } catch (err) {
    notify({tone:"error", text:err?.message || "未能停止运行"});
  }
}

function useNotebook({pid, writable, send, notify, perform, busy, notebookDrafts}, visible) {
  const [book, setBook] = React.useState(null);
  const [drafts, setDrafts] = React.useState(() => notebookDrafts?.current || {});
  React.useLayoutEffect(() => {
    if (notebookDrafts) notebookDrafts.current = drafts;
  }, [notebookDrafts, drafts]);
  const [running, setRunning] = React.useState("");
  const stopped = React.useRef(false);
  function receive(state) {
    setBook(state);
    // A lost edit receipt may already be reflected in the reopened book.
    setDrafts(prev => {
      const next = {...prev};
      for (const cell of state.cells) {
        if (next[cell.id]?.code === cell.source) delete next[cell.id];
      }
      return next;
    });
  }
  const {reads, call, load, problem} = useNotebookReader(pid, send, visible, receive);
  const conflicts = notebookConflicts(book, drafts);
  const readOnly = busy || !writable || !!problem;
  const disabled = readOnly || conflicts.size > 0;

  function updateBook(command, after) {
    return perform("执行 Notebook 操作失败", async () => {
      ++reads.current;
      stopped.current = false;
      try {
        const next = await command();
        if (!Array.isArray(next?.cells)) throw Error("未收到完整的笔记本内容");
        ++reads.current;
        setBook(next);
        after(next);
      } catch (error) {
        await load();
        throw error;
      }
    });
  }

  function change(op, cell) {
    if (disabled || !book) return;
    return updateBook(async () => {
      const current = await saveDrafts(call, book, drafts);
      return notebookCommand(call, current, op, cell, setRunning, stopped);
    }, next => {
      setDrafts({});
      if (op === "save" && next.file) notify({tone:"ok", text:"已保存：" + next.file});
    });
  }

  const stop = () => stopNotebook(stopped, call, running, book, load, notify);
  function edit({id, source}, code, rebase = false) {
    setDrafts(prev => code === source ? discardDraft(prev, id)
      : {...prev, [id]:{base:rebase ? source : prev[id]?.base ?? source, code}});
  }
  const discard = id => setDrafts(prev => discardDraft(prev, id));
  function restore(id) {
    const draft = drafts[id];
    if (readOnly || recoveryMatches(book, draft).length) return;
    return updateBook(() => {
      // Keep the pre-write IDs even if the notebook unmounts before the reply.
      const beforeRestore = new Set(book.cells.map(cell => cell.id));
      const pending = {...drafts, [id]:{...draft, beforeRestore}};
      if (notebookDrafts) notebookDrafts.current = pending;
      setDrafts(pending);
      return call("add", {revision:book.revision, code:draft.code});
    }, () => discard(id));
  }
  return {book, drafts, conflicts, readOnly, disabled, writable, running, stop, change, edit, discard, restore, problem, load};
}

function notebookCommand(call, book, op, cell, setRunning, stopped) {
  if (op === "run") {
    return runNotebookCells(call, book, cell ? [cell] : book.cells, setRunning, makeIntent, () => stopped.current);
  }
  const args = {revision:book.revision};
  if (op === "add") args.code = "";
  if (cell) args.cell = cell.id;
  return call(op, args);
}

function iconButton(Icon, label, title, disabled, onClick, style = "") {
  return h("button", {type:"button", "aria-label":label, title, disabled, onClick,
    className:"sciauto-icon-action" + style}, h(Icon, {className:"size-3.5"}));
}

function notebookTools({book, disabled, change, stop, running, writable}) {
  if (!book) return null;
  const count = book.cells?.length || 0;
  return h("div", {className:"flex items-center gap-1"},
    h("span", {className:"sciauto-chip font-mono mr-1"},
      h("span", {className:"sciauto-led " + (book.executing ? "sciauto-led-warn" : "sciauto-led-ok")}),
      "Py3 · #" + count),
    count > 0 && h(Button, {size:"sm", variant:"secondary", "aria-label":"新增代码单元", title:"新增 Notebook 代码单元",
      disabled, onClick:() => change("add"), className:"rounded-full gap-1"},
      h(PlusSvg, {className:"size-3"}), "单元"),
    iconButton(PlayAllSvg, "全部运行", "顺序运行全部代码单元", disabled || !count, () => change("run"), " text-emerald-600"),
    writable && (running || book.active) &&
      iconButton(StopSvg, "中断执行", "中断当前内核计算", false, stop, " sciauto-icon-action-danger"),
    iconButton(RestartSvg, "重启内核", "重启 Python 内核", disabled, () => change("restart")),
    iconButton(SaveSvg, "保存 .ipynb", "导出保存至工程 .ipynb 文件", disabled, () => change("save")));
}

function conflictChoices({book, drafts, edit, discard, restore, load}, id, cell) {
  const code = drafts[id].code;
  if (cell) return {
    message:"此单元已在别处修改。请核对下方最新内容，再选择要保留的版本。", preview:cell.source,
    primary:["保留本地草稿", () => edit(cell, code, true)], secondary:["使用最新内容", () => discard(id)],
  };
  const matches = recoveryMatches(book, drafts[id]);
  if (matches.length) return {
    message:"新单元 " + matches.join("、") + " 与草稿内容相同，可能已恢复。请核对后确认。", preview:code,
    primary:["使用已有单元", () => discard(id)], secondary:["重新核对", load],
  };
  return {
    message:"此单元已在别处删除。以下是未保存的草稿。", preview:code,
    primary:["恢复为新单元", () => restore(id)], secondary:["放弃草稿", () => discard(id)],
  };
}

function conflictNotice(model, id, cell) {
  const {message, preview, primary, secondary} = conflictChoices(model, id, cell);
  return h("div", {key:id, role:"alert", className:"sciauto-banner-error space-y-2 rounded-lg px-3 py-2"},
    message, h("pre", {className:"sciauto-code-block max-h-56 overflow-auto whitespace-pre-wrap"}, preview),
    h("div", {className:"flex flex-wrap gap-2"},
      h(Button, {size:"sm", variant:"secondary", disabled:model.readOnly, onClick:primary[1]}, primary[0]),
      h(Button, {size:"sm", variant:"ghost", disabled:model.readOnly, onClick:secondary[1]}, secondary[0])));
}

function notebookCell(model, cell, idx) {
  const {drafts, conflicts, disabled, readOnly, change, edit} = model;
  const dirty = !!drafts[cell.id];
  const val = drafts[cell.id]?.code ?? cell.source ?? "";
  const {text, pngList} = formatCellOutputs(cell);
  const n = idx + 1;
  return h("article", {key:cell.id, "data-notebook-cell":cell.id, className:"sciauto-rail-card space-y-2"},
    h("div", {className:"flex items-center justify-between gap-2"},
      h("code", {className:"font-mono text-[11px] text-muted-foreground"}, `[${dirty ? "*" : cell.execution_count ?? " "}] #${n}`),
      h("div", {className:"sciauto-icon-strip"},
        iconButton(PlaySvg, "运行单元 " + n, "运行单元 #" + n, disabled, () => change("run", cell), " text-emerald-600"),
        iconButton(TrashSvg, "删除单元 " + n, "删除单元 #" + n, disabled, () => change("delete", cell), " sciauto-icon-action-danger"))),
    h("textarea", {"aria-label":`Notebook 单元 ${n} 代码`, rows:Math.min(10, Math.max(3, val.split("\n").length)),
      value:val, disabled:readOnly, onChange:e => edit(cell, e.target.value),
      placeholder:"import numpy as np\nimport pandas as pd\n# 输入可复现分析代码…",
      className:"w-full font-mono text-xs leading-relaxed"}),
    conflicts.has(cell.id) && conflictNotice(model, cell.id, cell),
    text && h("pre", {className:"sciauto-code-block max-h-56 whitespace-pre-wrap"}, text),
    pngList.length > 0 && h("div", {className:"flex flex-wrap gap-2 pt-1"},
      pngList.map((b64, i) => h("div", {key:i, className:"space-y-1 rounded-xl border bg-background p-2"},
        h("img", {src:"data:image/png;base64," + b64, alt:`单元 ${n} 输出图 ${i+1}`, className:"max-h-56 max-w-full rounded"}),
        h("div", {className:"flex justify-end"}, h(Button, {size:"sm", variant:"ghost",
          onClick:() => triggerBlobDownload(`cell-${n}-fig-${i+1}.png`, b64, "image/png")}, "下载 PNG"))))));
}

function notebookCells(model) {
  if (model.problem) return h("div",{role:"alert",className:"sciauto-banner-error flex flex-wrap items-center justify-between gap-2 px-3 py-1.5"},
    model.problem,h(Button,{size:"sm",variant:"ghost",onClick:model.load},"重新打开笔记本"));
  if (!model.book) return h("p", {role:"status",className:"sciauto-rail-card text-muted-foreground"}, "正在读取笔记本…");
  const cells = model.book.cells || [];
  const removed = [...model.conflicts].filter(id => !cells.some(c => c.id === id));
  return h("div", {className:"space-y-2.5"}, removed.map(id => conflictNotice(model, id)), cells.length
    ? cells.map((cell, i) => notebookCell(model, cell, i))
    : h("div",{className:"sciauto-rail-card flex flex-wrap items-center justify-between gap-2"},
        h("span",{className:"text-muted-foreground"},"暂无代码单元"),
        model.writable && h(Button,{size:"sm",variant:"secondary",disabled:model.disabled,onClick:()=>model.change("add")},"添加首个单元")));
}

function cleanRows(list) {
  const rows = Array.isArray(list) ? list : list?.items;
  if (!Array.isArray(rows)) throw Error("未能读取清洗记录");
  return rows;
}

function verifyReplay(data, result) {
  const version = data.versions.find(v => v.n === data.version);
  if (!version || result?.version !== version.n || !/^[0-9a-f]{64}$/i.test(result.digest) ||
      result.digest !== version.digest || result.size !== version.size) {
    throw Error("复算结果与所选版本记录不一致，请刷新后重试");
  }
}

function incompleteRule({reason, action, target, value}) {
  return !reason.trim() || (action === "restore" && !target) || (action === "impute" && !value.trim());
}

function cleanForm({cleanData, editing, update, applyCleanRule, replay, disabled, nbBusy}) {
  const {action:cleanAction, reason:cleanReason, code:cleanCode, field:cleanField,
    target:cleanTarget, value:cleanValue} = editing;
  return h(
    "form",
    { onSubmit: applyCleanRule, className: "space-y-2 rounded-xl border bg-background/80 p-2.5" },
    h(
      "div",
      { className: "flex flex-wrap items-center justify-between gap-2" },
      h("strong", null, `${cleanData.path} · 当前版本 v${cleanData.version} · 原始 SHA ${String(cleanData.sha || "").slice(0, 10)}`),
      h(
        Button,
        {
          type: "button",
          size: "sm",
          variant: "outline",
          disabled:nbBusy, onClick:replay,
        },
        "逐步复算校验",
      ),
    ),
    h(
      "fieldset",
      { disabled, className: "sciauto-form-grid" },
      h(
        "label",
        { className: "sciauto-field" },
        h("span", null, "清洗操作"),
        h(
          StudioSelect,
          { value: cleanAction, onChange: (e) => update({action:e.target.value}), className: "w-full text-xs" },
          Object.entries(CLEAN_ACTION_LABELS).map(([k, lbl]) => h("option", { key: k, value: k }, lbl)),
        ),
      ),
      cleanAction === "restore" ?
        h("label", {className:"sciauto-field"},
          h("span", null, "还原至历史版本"),
          h(StudioSelect, {value:cleanTarget, onChange:e => update({target:e.target.value}), className:"w-full text-xs"},
            h("option", {value:""}, cleanData.version ? "请选择历史版本" : "尚无历史版本"),
            cleanData.versions.filter(v => v.n < cleanData.version).map(v =>
              h("option", {key:v.n,value:String(v.n)}, `v${v.n} · ${v.rule.reason}`)))) :
        h("label", {className:"sciauto-field"},
          h("span", null, "目标字段"),
          h(StudioSelect, {value:cleanField, onChange:e => {
            update({field:e.target.value, code:"", value:""});
          }, className:"w-full text-xs"},
            cleanData.fields.map(f => h("option", {key:f.name,value:f.name}, `${f.name} (${f.storage})`)))),
      cleanAction !== "restore" &&
        h("label", {className:"sciauto-field"}, h("span", null, "原始缺失码"),
          h("input", {value:cleanCode, onChange:e => update({code:e.target.value}), placeholder:"留空使用字段声明", className:"w-full font-mono text-xs"})),
      cleanAction === "impute" &&
        h(
          "label",
          { className: "sciauto-field" },
          h("span", null, "插补值"),
          h("input", { value: cleanValue, onChange: (e) => update({value:e.target.value}), className: "w-full font-mono text-xs" }),
        ),
      h(
        "label",
        { className: "sciauto-field" },
        h("span", null, "方法学清洗理由（必填留痕）"),
        h("input", { "aria-label":"清洗原因", required: true, value: cleanReason, onChange: (e) => update({reason:e.target.value}), placeholder: "如：剔除传感器断连产生的 -999 哨兵码", className: "w-full text-xs" }),
      ),
    ),
    h("div", { className: "flex justify-end" }, h(Button, { type: "submit", size: "sm", variant: "default", disabled:disabled || incompleteRule(editing) }, "生成新清洗版本")),
  );
}

function dataFileButtons(dataFiles, cid, writable, nbBusy, startCleanFromMember, setPickedSavItem) {
  return dataFiles.length > 0
    ? h(
        "div",
        { className: "flex flex-wrap items-center gap-1.5" },
        dataFiles.map((df) =>
          h(
            "div",
            { key: df.name, className: "inline-flex items-center gap-1 rounded-full border bg-background px-2.5 py-1" },
            h("code", { className: "font-mono text-[11px]" }, df.name),
            cid &&
              writable &&
              h(
                Button,
                { size: "sm", variant: "ghost", disabled: nbBusy, onClick: () => startCleanFromMember(df), className: "h-5 px-1.5 text-[10px]" },
                "清洗",
              ),
            /\.sav$/i.test(df.name) &&
              cid &&
              h(
                Button,
                { size: "sm", variant: "ghost", onClick: () => setPickedSavItem(df), className: "h-5 px-1.5 text-[10px] text-sky-500" },
                "字典",
              ),
          ),
        ),
      )
    : h("p", { className: "text-[11px] text-muted-foreground" }, "项目根目录暂无可清洗的 CSV 或 SAV 文件。");
}

function sourceChoice(cleanItems, pickedCleanId, setPickedCleanId, nbBusy) {
  return cleanItems.length > 0 &&
    h(
      StudioSelect,
      {
        "aria-label": "选择可逆清洗数据源",
        value: pickedCleanId, disabled: nbBusy,
        onChange: (e) => setPickedCleanId(e.target.value),
        className: "w-full text-xs",
      },
      cleanItems.map((it) => h("option", { key: it.id || it.source, value: it.id || it.source }, [it.path || it.id, it.sha?.slice(0, 10)].filter(Boolean).join(" · "))),
    );
}

function useProjectFiles({pid, send}, active) {
  const [state,set] = React.useState({});
  const [revision,bump] = React.useState(0);
  React.useEffect(() => {
    if (!active || !pid) return;
    let live = true;
    set({});
    send("members",{project:pid,path:""}).then(result => {
      if (live) set({files:result.items.filter(isDataFile)});
    }).catch(error => {
      if (live) set({error:error?.message || "无法读取项目根目录"});
    });
    return () => { live = false; };
  }, [active, pid, send, revision]);
  return {...state, refresh:()=>bump(n=>n+1)};
}

function useDataFiles({pid, cid, send:request, notify}, active) {
  const serial = React.useRef(0);
  const [cleanItems, setCleanItems] = React.useState([]);
  const [pickedCleanId, setPickedCleanId] = React.useState("");
  React.useEffect(() => {
    if (!active || !pid) return;
    const listing = ++serial.current;
    let live = true;
    const fail = err => { if (live) notify({tone:"error", text:err.message}); };
    if (cid) request("clean-list", {project:pid, chat:cid}).then(list => {
      if (listing !== serial.current) return;
      const rows = cleanRows(list);
      setCleanItems(rows);
      setPickedCleanId(prev => selectedSource(rows, prev));
    }).catch(fail);
    return () => { ++serial.current; live = false; };
  }, [active, pid, cid, request, notify]);

  function selectNew(rows, id) {
    if (!id || !rows.some(row => row.id === id)) throw Error("未找到新增的清洗记录，请重新加载");
    ++serial.current;
    setCleanItems(rows);
    setPickedCleanId(id);
  }
  return {cleanItems, pickedCleanId, setPickedCleanId, selectNew};
}

function selectedSource(rows, prev) {
  return rows.some(row => row.id === prev) ? prev : rows[0]?.id || "";
}

function isDataFile(item) {
  return !item.directory && /\.(csv|sav)$/i.test(item.name);
}

function initialRule(data, source) {
  if (data?.id !== source) throw Error("读取的数据源与当前选择不符");
  return {action:"recode", field:data.fields[0]?.name || "", reason:"", code:"", value:"", target:""};
}

function useCleanView({pid, cid, send, notify}, source, active) {
  const [cleanData, setCleanData] = React.useState(null);
  const [editing, setEditing] = React.useState({});
  React.useEffect(() => {
    if (!active || !source) return;
    let live = true;
    setCleanData(null);
    send("clean-view", {project:pid, chat:cid, source, version:null, page:0}).then(data => {
      if (!live) return;
      setEditing(initialRule(data, source));
      setCleanData(data);
    }).catch(err => { if (live) notify({tone:"error", text:err?.message || "读取清洗数据视图失败"}); });
    return () => { live = false; };
  }, [active, pid, cid, source, send, notify]);
  const update = patch => setEditing(prev => ({...prev, ...patch}));
  return {cleanData, setCleanData, editing, update};
}

async function submitRule(request, pid, cid, pickedCleanId, cleanData, cleanRetry, rule) {
  const scope = {project:pid, chat:cid, source:pickedCleanId};
  const base = cleanData.version, key = JSON.stringify([scope,base,rule]);
  if (cleanRetry.current?.key !== key) cleanRetry.current = {key, intent:makeIntent()};
  const {version} = await request("clean-apply", {...scope, base, intent:cleanRetry.current.intent, rule});
  if (version !== base + 1) throw Error("服务未确认新的清洗版本");
  const nextView = await request("clean-view", {...scope, version, page:0});
  if (nextView?.id !== pickedCleanId || nextView.version !== version) throw Error("清洗版本核对失败，请刷新后再操作");
  return nextView;
}

function useCleaning(context, active) {
  const {pid, cid, writable, send:request, perform, busy:nbBusy, notify:setNbBanner} = context;
  const dataFiles = useProjectFiles(context, active);
  const {cleanItems, pickedCleanId, setPickedCleanId, selectNew} = useDataFiles(context, active);
  const {cleanData, setCleanData, editing, update} = useCleanView(context, pickedCleanId, active);
  const cleanRetry = React.useRef(null);
  const [pickedSavItem, setPickedSavItem] = React.useState(null);
  function startCleanFromMember(item) {
    if (!writable) return;
    return perform("启动可逆数据清洗失败", async () => {
      const scope = {project:pid, chat:cid};
      const {id} = await requestDataFile(request, "clean-start", scope, item);
      selectNew(cleanRows(await request("clean-list", scope)), id);
      setNbBanner({tone:"ok", text:`已打开 ${item.name} 的清洗记录`});
    });
  }

  function applyCleanRule(e) {
    e.preventDefault();
    if (!writable) return;
    return perform("应用数据清洗规则失败", async () => {
      const rule = cleanRule(cleanData, editing);
      const next = await submitRule(request, pid, cid, pickedCleanId, cleanData, cleanRetry, rule);
      setCleanData(next);
      cleanRetry.current = null;
      update({reason:""});
      setNbBanner({tone:"ok", text:`已保存 v${next.version}，影响 ${next.changed.length} 行`});
    });
  }

  function replay() {
    return perform("逐步复算校验失败", async () => {
      const result = await request("clean-replay", {project:pid, chat:cid, source:pickedCleanId, version:cleanData.version});
      verifyReplay(cleanData, result);
      setNbBanner({tone:"ok", text:`逐步复算核验一致 · v${result.version} · 摘要 ${result.digest.slice(0,12)}`});
    });
  }

  return cleaningPanel({pid, cid, writable, request, nbBusy, cleanItems, dataFiles,
    pickedCleanId, setPickedCleanId, pickedSavItem, setPickedSavItem, startCleanFromMember,
    cleanData, editing, update, applyCleanRule, replay}, active);
}

function cleaningPanel({pid, cid, writable, request, nbBusy, cleanItems, dataFiles,
  pickedCleanId, setPickedCleanId, pickedSavItem, setPickedSavItem, startCleanFromMember,
  cleanData, editing, update, applyCleanRule, replay}, active) {
  if (!active) return null;
  return h(
    "div",
    { className: "space-y-3" },
    h(
      "div",
      { className: "sciauto-rail-card space-y-2.5" },
      h(
        "div",
        { className: "flex flex-wrap items-center gap-2" },
        h("span", { className: "sciauto-icon-badge" }, h(DatabaseSvg, { className: "size-3.5" })),
        h("strong", { className: "text-foreground flex-1" }, "数据清洗与变量字典"),
        h(Button,{size:"sm",variant:"ghost",disabled:nbBusy || !(dataFiles.files || dataFiles.error),
          onClick:()=>{setPickedSavItem(null); dataFiles.refresh();}},"刷新文件"),
      ),
      !cid && h("p", { className: "text-[11px] text-amber-500" }, "请先选择对话。"),
      dataFiles.files
        ? dataFileButtons(dataFiles.files, cid, writable, nbBusy, startCleanFromMember, setPickedSavItem)
        : dataFiles.error ? statusBanner({tone:"error",text:dataFiles.error})
          : h("p",{role:"status",className:"text-muted-foreground"},"正在读取项目文件…"),
      sourceChoice(cleanItems, pickedCleanId, setPickedCleanId, nbBusy),
      cleanData && cleanData.id === pickedCleanId &&
        cleanForm({cleanData, editing, update, applyCleanRule, replay, disabled:nbBusy || !writable, nbBusy}),
    ),
    pickedSavItem &&
      cid &&
      React.Suspense &&
      h(
        React.Suspense,
        { fallback: null },
        h(
          "div",
          { className: "sciauto-rail-card" },
          h(LazySavDictionary, {
            key: pickedSavItem.ticket, load: () => requestDataFile(request, "data-dictionary", {project:pid,chat:cid}, pickedSavItem),
          }),
        ),
      ),
  );
}

function analysisView({pid, cid, send:request, writable}) {
  if (!cid || !React.Suspense) return h("p", {className:"sciauto-rail-card text-muted-foreground"},
    "请先打开一条研究会话以查看或复跑绑定的 Python / R 统计分析脚本台账。");
  return h(React.Suspense, {fallback:h("p", {className:"sciauto-rail-card text-muted-foreground"}, "正在加载统计分析记录…")},
    h("div", {className:"sciauto-surface-grid"},
      [["python","Python 可复现统计执行台账"], ["r","R 语言统计建模执行台账"]].map(([lang,title]) =>
        h("div", {key:lang,className:"sciauto-rail-card space-y-2"},
          h("strong",null,title), h(LazyAnalysisTool, {lang,scope:{project:pid,chat:cid}, request,writable})))));
}

function statusBanner({tone, text}) {
  const error = tone === "error";
  return h("p", {role:error ? "alert" : "status",
    className:"rounded-lg px-3 py-1.5 text-xs " + (error ? "sciauto-banner-error" : "sciauto-banner-ok")}, text);
}

export function InteractiveNotebookAndCleanSuite({project, session, request, writable = true, notebookDrafts}) {
  const [tab, select] = React.useState("notebook");
  const context = {...useLabActions(request), pid:project?.id, cid:session?.id, writable, notebookDrafts};
  const notebook = tab === "notebook";
  const model = useNotebook(context, notebook);
  const clean = useCleaning(context, tab === "clean");
  if (!context.pid) return h(EmptyStateGraphic, {kind:"files", title:"请先选择项目"});
  return h("section", {"data-lab-notebook-suite":"true", className:"space-y-3 text-xs"},
    h("div", {className:"sciauto-rail-card flex flex-wrap items-center justify-between gap-2"},
      h(AccessibleTabs, {label:"计算笔记本与数据治理视图", segmented:true, activeId:tab,
        onSelect:select, items:[["notebook","笔记本"],["clean","数据清洗"],["analysis","分析记录"]]}),
      notebook && notebookTools(model)),
    context.banner && statusBanner(context.banner),
    notebook && notebookCells(model),
    clean,
    tab === "analysis" && analysisView(context));
}
