import {QuotaObservation} from "./sciauto-quota-observation.js";
import { SubagentSwimlanesPanel } from "./sciauto-subagents.js";
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { t as Tabs, r as TabsList, i as TabsTrigger, n as TabsContent } from "./tabs-Dv22XLgw.js";
import { t as Icon } from "./HugeiconsIcon-DCG0XTol.js";
import { t as CancelIcon } from "./Cancel01Icon-BeNMMUFU.js";
import { t as BackIcon } from "./ArrowLeft01Icon-BJdQ1Oac.js";
import { t as FileIcon } from "./CheckListIcon-BvuMuQeM.js";
import { t as ChartIcon } from "./ChartLineData01Icon-Dnwmy8fr.js";
import { t as LayersIcon } from "./Layers01Icon-DFfx8VMx.js";
import { t as StudioIcon } from "./DashboardSquare01Icon-CG6hFTdg.js";
import { FileTabs } from "./sciauto-file-tabs.js";
import { FileChangeCard } from "./sciauto-file-changes.js";
import { Reply } from "./sciauto-conversation.js";
import { useRead } from "./sciauto-use-read.js";
import * as reviewCommentsMod from "./sciauto-review-comments.js";
import * as contextMeterMod from "./sciauto-context-meter.js";
import * as scienceViewersMod from "./sciauto-science-viewers.js";
import * as iconsMod from "./sciauto-icons.js";
import * as contextRailMod from "./sciauto-context-rail.js";
import * as eventStreamMod from "./sciauto-event-stream.js";
import * as genArtMod from "./sciauto-generative-artifacts.js";

const React = react(),
  h = React.createElement;
const safeLazy = (loader) => (typeof React.lazy === "function" ? React.lazy(loader) : () => null);
const renderLazy = (node, fallback = null) => (React.Suspense ? h(React.Suspense, { fallback }, node) : node);
const ResearchDesk = safeLazy(() => import("./sciauto-research.js").then((m) => ({ default: m.ResearchDesk })));
const NotebookPanel = safeLazy(() => import("./sciauto-notebook.js").then((m) => ({ default: m.NotebookPanel })));
const DataFigures = safeLazy(() => import("./sciauto-data-figures.js").then((m) => ({ default: m.DataFigures })));
const AnalysisTool = safeLazy(() => import("./sciauto-python-analysis.js").then((m) => ({ default: m.AnalysisTool })));
const CleanHistory = safeLazy(() => import("./sciauto-data-clean.js").then((m) => ({ default: m.CleanHistory })));
const CleanStart = safeLazy(() => import("./sciauto-data-clean.js").then((m) => ({ default: m.CleanStart })));
const EditRounds = safeLazy(() => import("./sciauto-edit-rounds.js").then((m) => ({ default: m.EditRounds })));
const Replay = safeLazy(() => import("./sciauto-replay.js").then((m) => ({ default: m.Replay })));
const GitPanel = safeLazy(() => import("./sciauto-git-view.js").then((m) => ({ default: m.GitPanel })));
const HarnessBoard = safeLazy(() => import("./sciauto-harness-board.js").then((m) => ({ default: m.HarnessBoard })));
const LazySavDictionary = safeLazy(() =>
  import("./sciauto-sav-dictionary.js").then((m) => ({ default: m.SavDictionary })),
);
const LazyMemberPicker = safeLazy(() =>
  import("./sciauto-member-picker.js").then((m) => ({ default: m.MemberPicker })),
);
const ContextRail = contextRailMod.ContextRail || (() => null);
const ClaudeArtifactStudio = genArtMod.ClaudeArtifactStudio || null;
const extractTurnArtifacts = genArtMod.extractTurnArtifacts || (() => []);
const subscribeEvents = eventStreamMod.subscribeEvents || (() => () => {});
const ScientificFileViewer = scienceViewersMod.ScientificFileViewer || (() => null);
const isScientificPreviewFile = scienceViewersMod.isScientificPreviewFile || (() => false);
const ReviewCommentsTray = reviewCommentsMod.ReviewCommentsTray || (() => null);
const ContextAnatomyRing = contextMeterMod.ContextAnatomyRing || (() => null);
const SemanticCompactPreview = contextMeterMod.SemanticCompactPreview || (() => null);
const GitBranchSvg = iconsMod.GitBranchSvg || (() => null);
const DiffSvg = iconsMod.DiffSvg || (() => null);
const EyeSvg = iconsMod.EyeSvg || (() => null);
const HistorySvg = iconsMod.HistorySvg || (() => null);
const EditPenSvg = iconsMod.EditPenSvg || (() => null);
const TerminalSvg = iconsMod.TerminalSvg || (() => null);
const CodeSvg = iconsMod.CodeSvg || (() => null);
const SlidersSvg = iconsMod.SlidersSvg || (() => null);
const ShieldCheckSvg = iconsMod.ShieldCheckSvg || (() => null);
const GaugeMeterSvg = iconsMod.GaugeMeterSvg || (() => null);

export function normalizeCompactPreview(raw) {
  if (!raw?.diffReport) return raw;
  const dr = raw.diffReport;
  let kept = [];
  if (Array.isArray(dr.kept)) {
    kept = dr.kept.map((item) => String(item));
  } else if (dr.kept && typeof dr.kept === "object") {
    if (dr.kept.objective) kept.push(`目标：${dr.kept.objective}`);
    const pinnedList = Array.isArray(raw?.state?.pinnedNegativeFindings) ? raw.state.pinnedNegativeFindings : [];
    if (pinnedList.length > 0) {
      for (const neg of pinnedList) kept.push(`阴性结论：${neg}`);
    } else if (Number(dr.kept.pinnedNegativeCount || 0) > 0) {
      kept.push(`钉住阴性结论：${dr.kept.pinnedNegativeCount} 条`);
    }
    if (Array.isArray(dr.kept.datasets) && dr.kept.datasets.length > 0) {
      kept.push(`数据集：${dr.kept.datasets.join(", ")}`);
    }
    for(const ds of raw?.state?.activeDatasets||[]){
      kept.push([ds.path, ds.sha256||"摘要未知", ds.status, ds.sourceTurn, ds.history?.length ? "前版 "+ds.history.map(v=>v.sha256||"未知").join(", ") : ""].filter(Boolean).join(" · "));
    }
    for(const k of raw?.state?.keyNumbers||[]){
      if(!k.verified||k.needsSourceReview) kept.push("待核："+(k.metric||k.observedMetric||"")+" "+k.value+" "+(k.unit||"")+" "+k.sourceTurn);
    }
    if (Array.isArray(dr.kept.verifiedKeyNumbers) && dr.kept.verifiedKeyNumbers.length > 0) {
      kept.push(`核验指标：${dr.kept.verifiedKeyNumbers.join(", ")}`);
    }
  }
  const foldedTurns = Array.isArray(dr.foldedTurns)
    ? dr.foldedTurns.map((t) =>
        typeof t === "object" && t !== null ? `${t.turn || ""}${t.preview ? " · " + t.preview : ""}`.trim() : String(t),
      )
    : [];
  const memoryCandidates = Array.isArray(dr.memoryCandidates) ? dr.memoryCandidates : [];
  return {
    ...raw,
    diffReport: {
      ...dr,
      kept,
      foldedTurns,
      memoryCandidates,
    },
  };
}

function SupervisionOverviewSubpanel({ project, session, request, writable, onInsertPrompt, onRefresh }) {
  const [compacting, setCompacting] = React.useState(false);
  const [compactError,setCompactError]=React.useState("");
  const [sampleRevision,refreshSample]=React.useReducer(n=>n+1,0);
  React.useEffect(()=>{
    if(!session?.id)return;
    return subscribeEvents(
      {topics:["supervision","turn","rail","subagents"],project:project?.id,chat:session?.id},
      refreshSample,
    );
  },[project?.id,session?.id]);
  const anatState = useRead(
    request,
    "lab-resources",
    project?.id
      ? {
          project: project.id,
          op: "r12-context-anatomy",
          args: { chat: session?.id,model: session?.model },
        }
      : null, sampleRevision,
  );
  const supState = useRead(
    request,
    "lab-resources",
    project?.id
      ? {
          project: project.id,
          op: "r12-supervision-state",
          args: { chat: session?.id },
        }
      : null, sampleRevision,
  );

  async function runSemanticCompact() {
    if (compacting || !writable) return;
    setCompacting(true);setCompactError("");
    try {
      await request("compact-chat", { project: project.id, chat: session.id });
      onRefresh?.();refreshSample();
    } catch(e){setCompactError(e.message);}
    finally {
      setCompacting(false);
    }
  }

  const sup = supState.data;
  return h(
    "div",
    { "aria-label": "全景监督与上下文解剖", className: "space-y-3" },
    h(SubagentSwimlanesPanel,{project:project?.id,chat:session?.id,request,writable,compactWhenIdle:true}),
    h("button",{type:"button",onClick:refreshSample,"aria-label":"刷新监督账本"},"刷新账本"),
    sup
      ? h(
          "div",
          { className: "flex flex-wrap items-center gap-1.5 rounded-2xl border bg-card/40 px-3 py-2 text-xs" },
          h(
            "span",
            { className: "rounded-full border bg-background px-2 py-0.5 font-mono text-[11px]" },
            `检查点 ${sup.checkpointsCount} · 分叉 ${sup.forksCount}`,
          ),
          h(
            "span",
            { className: "rounded-full border bg-background px-2 py-0.5 font-mono text-[11px]" },
            `待审记忆 ${sup.pendingMemoryProposals} · 失效预警 ${sup.staleMemoriesCount}`,
          ),
          h(QuotaObservation,{record:sup.quota}),
        )
      : h(QuotaObservation,{record:null,failed:Boolean(supState.error)}),
    (anatState.data||anatState.error)
      ? h(ContextAnatomyRing, {
          anatomy: anatState.error?{unavailable:true}:anatState.data.anatomy,
          onCompact: writable ? runSemanticCompact : null,
          compacting,
        })
      : null,
    compactError&&h("p",{role:"alert"},compactError),
    anatState.data?.compactPreview
      ? h(SemanticCompactPreview, { preview: normalizeCompactPreview(anatState.data.compactPreview), collapseWhenEmpty: true })
      : null,
    h(ReviewCommentsTray, {
              key: JSON.stringify([project.id, session.id, project.generation, project.role]),
      project: project.id,
      chat: session.id,
      request,
      writable,
      onInsertPrompt,
    }),
  );
}

export const STUDIO_TABS = [
  { id: "manuscript", label: "文稿与文献", shortLabel: "文稿", icon: LayersIcon },
  { id: "notebook", label: "数据与分析", shortLabel: "分析", icon: StudioIcon },
  { id: "figures", label: "图件与重绘", shortLabel: "图件", icon: ChartIcon },
  { id: "changes", label: "文件与变更", shortLabel: "文件", icon: FileIcon },
];

export const R8_STUDIO_TABS = [
  ...STUDIO_TABS,
  { id: "harness", label: "驾驭与契约", shortLabel: "驾驭", icon: LayersIcon, customSvg: ShieldCheckSvg },
];

export const R14_STUDIO_TABS = [
  { id: "context", label: "会话脉络与领航", shortLabel: "脉络", icon: LayersIcon, customSvg: SlidersSvg },
  ...R8_STUDIO_TABS,
];

export function formatShortDigest(sha) {
  if (typeof sha !== "string") return "";
  const trimmed = sha.trim();
  return trimmed.length > 8 ? trimmed.slice(0, 8) : trimmed;
}

export function CompactSources({ instructionSources, skillSources, memorySources, memorySourceStatus, toolLoad }) {
  const inst = instructionSources || [];
  const skills = skillSources || [];
  const mems = memorySources || [];
  const total = inst.length + skills.length + mems.length;
  if (!total) return null;
  const scopeNames = { host: "主机", project: "工程", chat: "会话" };
  return h(
    "details",
    {
      "data-sources-summary": "true",
      "data-instruction-scopes": inst.length ? "true" : undefined,
      className: "mt-1.5 text-xs text-muted-foreground",
    },
    h(
      "summary",
      { className: "inline-flex items-center gap-1.5 text-xs text-muted-foreground" },
      `来源与校验 · ${total} 项`,
    ),
    h(
      "div",
      { className: "mt-1.5 flex flex-wrap items-center gap-1.5 pl-1" },
      inst.map((item) =>
        h(
          "span",
          {
            key: "inst-" + (item.path || item.scope) + "-" + item.sha256,
            "data-sciauto-tip": `${item.path || scopeNames[item.scope] || item.scope} SHA-256: ${item.sha256}`,
            "data-full-sha": item.sha256,
            className: "inline-flex items-center gap-1 rounded-full border bg-muted/40 px-2 py-0.5 text-[11px]",
          },
          h("span", null, scopeNames[item.scope] ? scopeNames[item.scope] + "指令" : item.scope),
          h("code", { className: "font-mono tabular-nums text-foreground/80" }, formatShortDigest(item.sha256)),
        ),
      ),
      toolLoad && h("span",{"data-loaded-tools":true,"data-sciauto-tip":toolLoad.names.join(", ")},"本轮工具 "+toolLoad.names.length+" 项 · schema 约 "+toolLoad.schemaTokens+" Token"),
      skills.map((s) =>
        h(
          "span",
          {
            key: "skill-" + s.slug,
            "data-skill-source": s.scope,
            "data-sciauto-tip": `/${s.slug} SHA-256: ${s.source}${s.packageDigest ? " · 包 " + s.packageDigest : ""}`,
            "data-full-sha": s.source,
            className: "inline-flex items-center gap-1 rounded-full border bg-muted/40 px-2 py-0.5 text-[11px]",
          },
          h("span", null, "/" + s.slug + " · " + (s.scope === "host" ? "主机" : "工程") + (s.cost?" · 已装载正文约 "+s.cost.bodyTokens+" Token":"")),
          h("code", { className: "font-mono tabular-nums text-foreground/80" }, formatShortDigest(s.source)),
        ),
      ),
      mems.map((m,index) =>
        h(
          "span",
          {
            key: "mem-" + m.filename,
            "data-memory-version": m.version,
            "data-sciauto-tip": `${m.title} · ${m.version}`,
            className: "inline-flex items-center gap-1 rounded-full border bg-muted/40 px-2 py-0.5 text-[11px]",
          },
          h("span", null, "记忆 · " + m.title),
          h("code", { className: "font-mono tabular-nums text-foreground/80" }, formatShortDigest(m.version)),
          memorySourceStatus?.[index]?.filename === m.filename &&
            memorySourceStatus?.[index]?.injectedVersion === m.version &&
            h("span", null, memorySourceStatus?.[index]?.label),
        ),
      ),
    ),
  );
}

export function resolveStudioIntent(payload = {}, prevSeq = 0) {
  const seq = (Number(prevSeq) || 0) + 1;
  const kind = payload.kind || "";
  const tool = payload.toolName || "";
  const target = String(payload.path || payload.name || "").toLowerCase();

  if (payload.uiDescriptor?.studioTab) {
    return {
      ...payload,
      tab: payload.uiDescriptor.studioTab,
      ...(payload.uiDescriptor.subview ? { subview: payload.uiDescriptor.subview } : {}),
      seq,
    };
  }
  if (kind === "context" || ["sciauto_plan_update", "sciauto_activate_toolpack"].includes(tool)) {
    return { ...payload, tab: "context", section: payload.section || "plan", seq };
  }
  if (kind === "file-change") {
    return { ...payload, tab: "changes", subview: payload.subview || "diff", seq };
  }
  if (kind === "git") {
    return { ...payload, tab: "changes", subview: "git", seq };
  }
  if (kind === "replay") {
    return { ...payload, tab: "changes", subview: "replay", seq };
  }
  if (kind === "preview") {
    return { ...payload, tab: "changes", subview: "preview", seq };
  }
  if (kind === "artifact") {
    return { ...payload, tab: "changes", subview: "artifact", seq };
  }
  if (
    kind === "harness" ||
    [
      "sciauto_harness_manage",
      "sciauto_idea_challenger",
      "sciauto_specialist_review",
      "sciauto_export_repro_bundle",
      "sciauto_export_ppt",
      "sciauto_export_patent",
      "sciauto_paper2agent",
    ].includes(tool)
  ) {
    return { ...payload, tab: "harness", seq };
  }
  if (/\.(mrc|map|rec|nii|nii\.gz|dcm|dicom|pdb|ent|cif|mmcif|sdf|mol|xyz|ply|pcd|stl|obj|vtk|npy|npz|h5|hdf5|mat|nc|fasta|fa|afa|faa|fna|aln|clustal|nwk|tre|newick|docx|pptx|drawio)$/i.test(target)) {
    return { ...payload, tab: "changes", subview: "preview", seq };
  }
  if (kind === "manuscript" || tool === "sciauto_compile_manuscript" || /\.(tex|typ|bib)$/i.test(target)) {
    return { ...payload, tab: "manuscript", seq };
  }
  if (
    kind === "notebook" ||
    ["sciauto_run_python", "sciauto_run_r", "sciauto_notebook_cell", "sciauto_persistent_notebook_cell", "sciauto_column_notebook"].includes(tool) ||
    /\.(ipynb|csv|tsv|sav|zsav|xlsx|py|r)$/i.test(target)
  ) {
    return { ...payload, tab: "notebook", subview: payload.subview || "cells", seq };
  }
  if (
    kind === "figure" ||
    kind === "data-plot" ||
    payload.figureId ||
    payload.figure ||
    tool === "sciauto_csv_summary" ||
    /\.svg$/i.test(target)
  ) {
    return { ...payload, tab: "figures", seq };
  }
  return { ...payload, tab: payload.tab || "changes", subview: payload.subview || "diff", seq };
}

export function clampStudioWidth(pct = 46, containerWidth = 1200, viewportWidth = 1280) {
  const vw = Number(viewportWidth) || 1280;
  const cw = Number(containerWidth) || vw;
  if (vw < 960 || cw < 740) {
    return { drawer: true, widthPx: vw, widthPct: Number(pct) || 46 };
  }
  const minPx = 380;
  const maxPx = Math.max(minPx, Math.min(Math.round(cw * 0.64), cw - 340));
  const rawPx = Math.round(((Number(pct) || 46) / 100) * cw);
  const widthPx = Math.min(maxPx, Math.max(minPx, rawPx));
  return {
    drawer: false,
    widthPx,
    widthPct: Math.max(30, Math.min(64, Math.round((widthPx / cw) * 100))),
  };
}

export function computeAdaptivePaneWidth(activeTab = "context", pct = 46, containerWidth = 1200, viewportWidth = 1280, railWidthPx = null) {
  const vw = Number(viewportWidth) || 1280;
  const cw = Number(containerWidth) || vw;
  if (vw < 960 || cw < 740) {
    return { drawer: true, mode: "drawer", widthPx: vw, widthPct: Number(pct) || 46 };
  }
  if (activeTab === "context") {
    if (railWidthPx !== null && railWidthPx !== undefined && Number.isFinite(Number(railWidthPx)) && Number(railWidthPx) > 0) {
      const maxRail = Math.max(300, Math.min(520, cw - 340));
      const clampedRail = Math.min(maxRail, Math.max(300, Math.round(Number(railWidthPx))));
      return { drawer: false, mode: "rail", widthPx: clampedRail, widthPct: Number(pct) || 46 };
    }
    const railPx = Math.min(360, Math.max(320, Math.round(cw * 0.26)));
    return { drawer: false, mode: "rail", widthPx: railPx, widthPct: Number(pct) || 46 };
  }
  const split = clampStudioWidth(pct, cw, vw);
  return { ...split, mode: split.drawer ? "drawer" : "split" };
}

export function StudioToggleBar({ open, activeTab, changeCount = 0, figureCount = 0, gitActive = false, onOpenTab, onToggle }) {
  const badgeCount = changeCount + figureCount;
  return h(
    "div",
    { className: "ml-auto flex items-center gap-1" },
    h(
      Button,
      {
        type: "button",
        variant: open && !gitActive ? "secondary" : "ghost",
        size: "sm",
        "aria-label": "右侧工作区",
        "data-sciauto-tip": "开关右侧科研工作区",
        "aria-expanded": open,
        className: "h-7 gap-1.5 rounded-full px-2.5 text-xs font-medium",
        onClick: onToggle,
      },
      h(Icon, { icon: StudioIcon, strokeWidth: 1.85, className: "size-4" }),
      badgeCount > 0
        ? h(
            "span",
            { className: "rounded-full bg-muted px-1.5 py-0.2 font-mono text-[11px] tabular-nums text-foreground" },
            String(badgeCount),
          )
        : h("span", { className: "max-sm:hidden" }, "工作区"),
    ),
    h(
      Button,
      {
        type: "button",
        variant: gitActive ? "secondary" : "ghost",
        size: "icon-sm",
        "aria-label": "Git",
        "data-sciauto-tip": "Git 版本与快照",
        "aria-expanded": gitActive,
        className: "size-7 rounded-full p-0",
        onClick: () => onOpenTab({ kind: "git" }),
      },
      h(GitBranchSvg, { className: "size-4" }),
    ),
  );
}

function FigurePreview({ file, request }) {
  const state = useRead(request, "vector", { project: file.project, image: file.figure });
  if (!state.data) return h("p", { role: "status", className: "text-sm text-muted-foreground" }, state.error || "正在读取图表…");
  return h("img", {
    alt: state.data.prompt,
    className: "max-w-full rounded-xl border bg-card p-2",
    src: "data:image/svg+xml;charset=utf-8," + encodeURIComponent(state.data.svg),
  });
}

function PreviewSubpanel({ project, preview, request }) {
  const scienceRequest = React.useCallback(
    (act, payload, sig) =>
      act === "science-inspect"
        ? request("lab-resources", { project: payload?.project || project?.id, op: "science-inspect", args: payload }, sig)
        : request(act, payload, sig),
    [request, project?.id],
  );
  if (!preview?.tabs?.length) {
    return h(
      "p",
      { className: "rounded-2xl border border-dashed px-4 py-8 text-center text-sm text-muted-foreground" },
      "点击左侧对话中的文件附件、MRC 冷冻电镜体数据、PDB 分子、Excel 全精度表格或修改快照即可在此预览。",
    );
  }
  const activeFile = preview.tabs.find((f) => f.id === preview.active) || preview.tabs[0];
  const fileTarget = activeFile.path || activeFile.name || "";
  return h(
    "section",
    { "aria-label": "文件预览", className: "flex min-h-0 flex-1 flex-col gap-2 rounded-2xl border bg-card/40 p-2.5" },
    h(
      "header",
      { className: "flex min-h-9 shrink-0 items-center gap-2 border-b pb-1.5" },
      h(FileTabs, {
        tabs: preview.tabs,
        active: activeFile.id,
        onActivate: preview.activate,
        onClose: preview.close,
        onCloseMany: preview.keep,
      }),
      h(
        Button,
        {
          size: "sm",
          variant: "ghost",
          className: "ml-auto size-7 p-0",
          onClick: () => preview.keep([], null),
          "aria-label": "关闭预览",
          "data-sciauto-tip": "关闭预览",
        },
        "×",
      ),
    ),
    h(
      "div",
      { className: "min-h-0 flex-1 overflow-auto p-2 text-sm" },
      activeFile.figure
        ? h(FigurePreview, { key: activeFile.id, file: activeFile, request })
        : isScientificPreviewFile(fileTarget) && !activeFile.sha
          ? h(ScientificFileViewer, {
              key: activeFile.id,
              project: activeFile.project || project?.id,
              file: activeFile,
              request: scienceRequest,
            })
          : /\.md$/i.test(activeFile.name || "")
            ? h(Reply, { text: activeFile.text || "" })
            : h(
                "pre",
                {
                  "data-snapshot-sha": activeFile.sha,
                  className: "whitespace-pre-wrap break-words font-mono text-xs leading-relaxed",
                },
                activeFile.text || "",
              ),
    ),
  );
}

function DataCleanLauncher({ project, session, request, writable }) {
  const [pickMode, setPickMode] = React.useState("");
  const [cleanItem, setCleanItem] = React.useState(null);
  const [savItem, setSavItem] = React.useState(null);
  const scope = { project: project.id, chat: session.id };
  return h(
    "div",
    { className: "space-y-3" },
    writable &&
      h(
        "div",
        { className: "flex flex-wrap items-center gap-2 rounded-2xl border bg-card/40 p-2.5 text-xs" },
        h(
          Button,
          {
            type: "button",
            size: "sm",
            variant: "outline",
            className: "h-7 rounded-full px-2.5 text-xs",
            onClick: () => setPickMode("clean"),
          },
          "启动数据清洗",
        ),
        h(
          Button,
          {
            type: "button",
            size: "sm",
            variant: "outline",
            className: "h-7 rounded-full px-2.5 text-xs",
            onClick: () => setPickMode("sav"),
          },
          "查看 .sav 数据字典",
        ),
      ),
    pickMode &&
      h(
        React.Suspense,
        { fallback: null },
        h(LazyMemberPicker, {
          project: project.id,
          request,
          title: pickMode === "sav" ? "选择 SPSS .sav / .zsav 数据文件" : "选择待清洗表格文件",
          filter: (row) => (pickMode === "sav" ? /\.(sav|zsav)$/i.test(row.name) : /\.(csv|tsv|sav|zsav|xlsx)$/i.test(row.name)),
          select: (item) => {
            if (pickMode === "sav") setSavItem(item);
            else setCleanItem(item);
            setPickMode("");
          },
          close: () => setPickMode(""),
        }),
      ),
    cleanItem &&
      renderLazy(
        h(CleanStart, {
          key: cleanItem.path,
          source: cleanItem,
          scope,
          request,
          sha: cleanItem.sha256,
        }),
      ),
    savItem &&
      renderLazy(
        h(LazySavDictionary, {
          key: savItem.path,
          load: () => request("data-dictionary", { project: project.id, item: savItem }),
        }),
      ),
    renderLazy(h(CleanHistory, { key: session.id, scope, request })),
  );
}

function NotebookTabBody({ project, session, request, writable, intent }) {
  const [subview, setSubview] = React.useState(() => intent?.subview || "cells");
  React.useEffect(() => {
    if (intent?.tab === "notebook" && intent.subview) setSubview(intent.subview);
  }, [intent?.seq]);
  const pills = [
    ["cells", "单元", "交互式 Notebook", TerminalSvg],
    ["analysis", "快算", "Python / R 快算", CodeSvg],
    ["clean", "清洗", "数据清洗与字典", SlidersSvg],
  ];
  return h(
    "div",
    { className: "flex h-full min-h-0 min-w-0 flex-1 flex-col gap-2.5 p-3" },
    h(
      "div",
      { className: "flex flex-wrap items-center gap-1.5" },
      pills.map(([id, shortTxt, fullLabel, SvgComp]) =>
        h(
          Button,
          {
            key: id,
            type: "button",
            size: "sm",
            variant: subview === id ? "secondary" : "ghost",
            "aria-label": fullLabel,
            "data-sciauto-tip": fullLabel,
            className: "h-7 gap-1.5 rounded-full px-2.5 text-xs font-medium",
            onClick: () => setSubview(id),
          },
          h(SvgComp, { className: "size-3.5 shrink-0" }),
          h("span", null, shortTxt),
        ),
      ),
    ),
    h(
      "div",
      { className: "min-h-0 min-w-0 flex-1 overflow-y-auto pr-0.5" },
      subview === "cells" && renderLazy(h(NotebookPanel, { key: project.id, project: project.id, request, embedded: true })),
      subview === "analysis" &&
        renderLazy(
          h(
            "div",
            { className: "space-y-3" },
            ["Python", "R"].map((lang) =>
              h(AnalysisTool, {
                key: lang + session.id,
                lang,
                scope: { project: project.id, chat: session.id },
                request,
                writable,
              }),
            ),
          ),
        ),
      subview === "clean" && h(DataCleanLauncher, { project, session, request, writable }),
    ),
  );
}

function ChangesTabBody({ project, session, preview, request, writable, onRefresh, onEditFile, onInsertPrompt, intent, onCloseGit }) {
  const defaultView =
    intent?.tab === "changes" && intent.subview
      ? intent.subview
      : preview?.tabs?.length
        ? "preview"
        : "diff";
  const [subview, setSubview] = React.useState(defaultView);
  const [selectedArtifact, setSelectedArtifact] = React.useState(() => intent?.artifact || null);
  const [commentPulse, setCommentPulse] = React.useState(0);
  const bumpComments = () => setCommentPulse((n) => n + 1);
  React.useEffect(() => {
    if (intent?.tab === "changes") {
      if (intent.subview) setSubview(intent.subview);
      if (intent.artifact) setSelectedArtifact(intent.artifact);
    }
  }, [intent?.seq]);
  React.useEffect(() => {
    if (preview?.tabs?.length && subview !== "preview" && (!intent || intent.subview === "preview")) {
      setSubview("preview");
    }
  }, [preview?.tabs?.length]);

  const changes = session.fileChanges || [];
  const allArtifacts =
    typeof React.useMemo === "function"
      ? React.useMemo(() => extractTurnArtifacts(session?.messages || []), [session?.messages])
      : extractTurnArtifacts(session?.messages || []);
  const activePrimary = ["git", "replay", "supervision"].includes(subview) ? "git" : subview;
  const pills = [
    ["diff", `差异${changes.length ? " · " + changes.length : ""}`, "文件差异", DiffSvg],
    ["preview", `预览${preview?.tabs?.length ? " · " + preview.tabs.length : ""}`, "文件预览", EyeSvg],
    ...(ClaudeArtifactStudio ? [["artifact", `画布${allArtifacts.length ? " · " + allArtifacts.length : ""}`, "多版本生成产物画布", CodeSvg]] : []),
    ["git", "版本", "版本与监督历史", GitBranchSvg],
  ];

  return h(
    "div",
    { className: "flex h-full min-h-0 min-w-0 flex-1 flex-col gap-2.5 p-3" },
    h(
      "div",
      { className: "flex flex-wrap items-center gap-1.5" },
      pills.map(([id, shortTxt, fullLabel, SvgComp]) =>
        h(
          Button,
          {
            key: id,
            type: "button",
            size: "sm",
            variant: activePrimary === id ? "secondary" : "ghost",
            "aria-label": fullLabel,
            "data-sciauto-tip": fullLabel,
            className: "h-7 gap-1.5 rounded-full px-2.5 text-xs font-medium",
            onClick: () => setSubview(id),
          },
          h(SvgComp, { className: "size-3.5 shrink-0" }),
          h("span", null, shortTxt),
        ),
      ),
      writable &&
        onEditFile &&
        h(
          Button,
          {
            type: "button",
            size: "icon-sm",
            variant: "outline",
            "aria-label": "编辑工程文件",
            "data-sciauto-tip": "编辑工程文件",
            className: "ml-auto size-7 rounded-full p-0",
            onClick: onEditFile,
          },
          h(EditPenSvg, { className: "size-3.5" }),
        ),
    ),
    h(
      "div",
      { className: "flex min-h-0 min-w-0 flex-1 flex-col overflow-y-auto pr-0.5" },
      subview === "preview" && h(PreviewSubpanel, { project, preview, request }),
      subview === "artifact" &&
        ClaudeArtifactStudio &&
        h(ClaudeArtifactStudio, {
          artifact: selectedArtifact || intent?.artifact || null,
          allArtifacts,
          theme: typeof document !== "undefined" && document.documentElement?.classList?.contains("light") ? "light" : "dark",
          writable,
          project,
          request,
          onSelectArtifact: (picked) => setSelectedArtifact(picked),
        }),
      subview === "diff" &&
        h(
          "div",
          { className: "space-y-2.5" },
          !changes.length &&
            h(
              "p",
              { className: "rounded-2xl border border-dashed px-4 py-8 text-center text-sm text-muted-foreground" },
              "当前会话尚无待核对或已生成的文件差异记录。",
            ),
          changes.map((row) =>
            h(FileChangeCard, {
              key: row.id,
              row,
              scope: { project: project.id, chat: session.id },
              request,
              open: (file) => {
                preview.open(file);
                setSubview("preview");
              },
                refresh: onRefresh,
                writable,
                onCommentSaved: bumpComments,
                onInsertPrompt,
              }),
            ),
            h(ReviewCommentsTray, {
              key: JSON.stringify([project.id, session.id, project.generation, project.role]),
              project: project.id,
              chat: session.id,
              request,
              writable,
              onInsertPrompt,
              refreshToken: commentPulse,
              compactWhenEmpty: true,
            }),
          ),
      ["git", "replay", "supervision"].includes(subview) &&
        (() => {
          const supPanel = h(SupervisionOverviewSubpanel, { project, session, request, writable, onInsertPrompt, onRefresh });
          const roundsAndReplay = renderLazy(
            h(
              "div",
              { className: "space-y-3" },
              h(EditRounds, { key: session.id + "-rounds", project: project.id, chat: session.id, request, writable }),
              h(Replay, { key: session.id + "-replay", session, request, role: project.role }),
            ),
          );
          if (subview === "supervision") return supPanel;
          if (subview === "replay") return roundsAndReplay;
          return h(
            "div",
            { className: "space-y-3" },
            renderLazy(
              h(GitPanel, {
                key: session.id,
                project: project.id,
                chat: session.id,
                writable,
                embedded: true,
                request,
                close: () => {
                  onCloseGit?.();
                  setSubview("diff");
                },
              }),
            ),
            supPanel,
            h(
              "details",
              { className: "rounded-2xl border bg-card/30 p-2.5 text-xs" },
              h("summary", { className: "cursor-pointer font-medium text-muted-foreground" }, "历史兼容快照轮次与轨迹回放"),
              h("div", { className: "mt-2.5" }, roundsAndReplay),
            ),
          );
        })(),
    ),
  );
}

export function StudioWorkspace({
  open,
  activeTab = "manuscript",
  widthPct = 46,
  railWidthPx = null,
  viewportWidth = 1280,
  containerWidth = 1200,
  intent = null,
  project,
  session,
  reviewerMode,
  preview,
  plotSource = null,
  clearPlotSource,
  onPickData,
  onEditFile,
  onInsertPrompt,
  request,
  onTabChange,
  onClose,
  onCloseGit,
  onWidthChange,
  onRailWidthChange,
  onRefresh,
}) {
  if (!open) return null;
  const writable = project?.role !== "reader";
  const currentTab = R14_STUDIO_TABS.some((t) => t.id === activeTab) ? activeTab : "context";
  const [visitedTabs, setVisitedTabs] = React.useState(() => [currentTab]);
  const visitedList = visitedTabs.includes(currentTab) ? visitedTabs : [...visitedTabs, currentTab];
  React.useEffect(() => {
    setVisitedTabs((prev) => (prev.includes(currentTab) ? prev : [...prev, currentTab]));
  }, [currentTab]);
  const hasVisited = (id) => visitedList.includes(id);
  const layout = computeAdaptivePaneWidth(currentTab, widthPct, containerWidth, viewportWidth, railWidthPx);

  React.useEffect(() => {
    if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
      const id = window.requestAnimationFrame(() => window.dispatchEvent(new Event("resize")));
      return () => window.cancelAnimationFrame?.(id);
    }
  }, [currentTab, layout.widthPx, layout.drawer]);

  function startResize(event) {
    if (layout.drawer) return;
    if (layout.mode === "rail" ? !onRailWidthChange && !onWidthChange : !onWidthChange) return;
    event.preventDefault();
    const target = event.currentTarget;
    target.setPointerCapture?.(event.pointerId);
    document.body?.setAttribute("data-studio-resizing", "true");
    const startX = event.clientX;
    const startWidth = layout.widthPx;
    const cw = Math.max(740, Number(containerWidth) || 1200);
    function onMove(moveEvent) {
      const delta = startX - moveEvent.clientX;
      const nextPx = startWidth + delta;
      if (layout.mode === "rail") {
        const clamped = Math.min(Math.max(300, Math.min(520, cw - 340)), Math.max(300, Math.round(nextPx)));
        if (onRailWidthChange) onRailWidthChange(clamped);
        else onWidthChange?.(Math.max(24, Math.min(48, Math.round((clamped / cw) * 100))));
      } else {
        const nextPct = Math.round((nextPx / cw) * 100);
        onWidthChange(Math.max(30, Math.min(64, nextPct)));
      }
    }
    function onEnd() {
      document.body?.removeAttribute("data-studio-resizing");
      target.removeEventListener("pointermove", onMove);
      target.removeEventListener("pointerup", onEnd);
      target.removeEventListener("pointercancel", onEnd);
    }
    target.addEventListener("pointermove", onMove);
    target.addEventListener("pointerup", onEnd);
    target.addEventListener("pointercancel", onEnd);
  }

  const tabHeader = h(
    TabsList,
    {
      variant: "default",
      className: layout.drawer
        ? "w-full justify-start overflow-x-auto no-scrollbar"
        : "max-w-full overflow-x-auto no-scrollbar",
    },
    R14_STUDIO_TABS.map((t) =>
      h(
        TabsTrigger,
        {
          key: t.id,
          value: t.id,
          "aria-label": t.label,
          "data-sciauto-tip": t.label,
          className: "shrink-0 gap-1 px-2 text-xs font-medium",
        },
        t.customSvg
          ? h(t.customSvg, { className: "size-3.5 shrink-0" })
          : h(Icon, { icon: t.icon, strokeWidth: 1.85, className: "size-3.5 shrink-0" }),
        h("span", null, t.shortLabel || t.label),
      ),
    ),
  );

  const tabsBody = h(
    Tabs,
    {
      value: currentTab,
      onValueChange: (val) => {
        if (val) onTabChange(val);
      },
      className: "flex h-full min-h-0 min-w-0 flex-1 flex-col gap-0",
    },
    layout.drawer
      ? h(
          "header",
          { className: "flex shrink-0 flex-col gap-1.5 border-b bg-sidebar/60 px-3 py-2" },
          h(
            "div",
            { className: "flex items-center justify-between gap-2" },
            h(
              Button,
              {
                type: "button",
                variant: "ghost",
                size: "sm",
                onClick: onClose,
                className: "h-7.5 gap-1 rounded-full px-2.5 text-xs font-medium",
              },
              h(Icon, { icon: BackIcon, strokeWidth: 2, className: "size-3.5" }),
              h("span", null, "返回对话"),
            ),
            h(
              "span",
              { className: "truncate text-xs font-medium text-muted-foreground" },
              R14_STUDIO_TABS.find((t) => t.id === currentTab)?.label || "科研工作区",
            ),
          ),
          tabHeader,
        )
      : h(
          "header",
          { className: "flex h-12 shrink-0 items-center justify-between gap-1.5 border-b px-2.5" },
          tabHeader,
          h(
            Button,
            {
              type: "button",
              variant: "ghost",
              size: "icon-sm",
              "aria-label": "收起工作区",
              "data-sciauto-tip": "收起工作区",
              onClick: onClose,
              className: "shrink-0 rounded-full",
            },
            h(Icon, { icon: CancelIcon, strokeWidth: 2, className: "size-4" }),
          ),
        ),
    h(
      TabsContent,
      { value: "context", keepMounted: true, className: "flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden" },
      hasVisited("context") &&
        h(ContextRail, {
          project,
          session,
          request,
          writable,
          onOpenTab: onTabChange,
          onInsertPrompt,
          onRefresh,
        }),
    ),
    h(
      TabsContent,
      { value: "manuscript", keepMounted: true, className: "flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden" },
      hasVisited("manuscript") &&
        renderLazy(
          h(ResearchDesk, {
            embedded: true,
            project,
            chat: session.id,
            request,
            initialResources: intent?.resource || null,
          }),
        ),
    ),
    h(
      TabsContent,
      { value: "notebook", keepMounted: true, className: "flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden" },
      hasVisited("notebook") && h(NotebookTabBody, { project, session, request, writable, intent }),
    ),
    h(
      TabsContent,
      { value: "figures", keepMounted: true, className: "flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden" },
      hasVisited("figures") &&
        h(
          "div",
          { className: "flex h-full min-h-0 min-w-0 flex-1 flex-col overflow-y-auto p-3" },
          renderLazy(
            h(DataFigures, {
              embedded: true,
              session,
              item: plotSource,
              clear: clearPlotSource,
              onPickData,
              request,
              update: onRefresh,
              writable,
              intent,
            }),
          ),
        ),
    ),
    h(
      TabsContent,
      { value: "changes", keepMounted: true, className: "flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden" },
      hasVisited("changes") &&
        h(ChangesTabBody, {
          project,
          session,
          preview,
          request,
          writable,
          onRefresh,
          onEditFile,
          onInsertPrompt,
          intent,
          onCloseGit,
        }),
    ),
    h(
      TabsContent,
      { value: "harness", keepMounted: true, className: "flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden" },
      hasVisited("harness") &&
        renderLazy(
          h(HarnessBoard, {
            project,
            session,
            reviewerMode,
            request,
            writable,
            onInsertPrompt,
            onRefresh,
          }),
        ),
    ),
  );

  if (layout.drawer) {
    return h(
      "aside",
      {
        "aria-label": "科研工作区",
        "data-studio-mode": "drawer",
        className: "sciauto-studio-drawer fixed inset-0 z-40 flex h-full w-full max-w-full min-w-0 flex-col bg-background",
      },
      tabsBody,
    );
  }

  return h(
    "aside",
    {
      "aria-label": "科研工作区",
      "data-studio-mode": layout.mode || "split",
      style: { width: layout.widthPx + "px" },
      className:
        "sciauto-studio-pane relative ml-2 flex h-full min-h-0 min-w-0 shrink-0 flex-col overflow-hidden rounded-3xl border bg-background",
    },
    h("div", {
      role: "separator",
      "aria-orientation": "vertical",
      "aria-label": "调整工作区宽度",
      "data-sciauto-tip": layout.mode === "rail" ? "拖拽调节脉络栏宽度 (300–520px)" : "拖拽调节工作区宽度",
      onPointerDown: startResize,
      className: "sciauto-studio-resizer absolute inset-y-0 left-0 z-20 w-1.5 cursor-col-resize",
    }),
    tabsBody,
  );
}
