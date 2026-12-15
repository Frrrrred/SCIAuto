// Primary Workspace 4: Methodology Skills, Multi-Agent Gate, Watermarks, Context Cache Telemetry & Hypothesis Tree.
import { n as react, ErrorBoundary } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { LiveAgentsCard } from "./sciauto-context-rail-ext.js";
import { TargetSvg, CitationSealSvg, PeerReviewSvg, ChartSvg, RelayWindowSvg, CodeSvg,
  SparklesSvg, BrainMemorySvg, EditPenSvg, FlaskMveSvg, ShieldCheckSvg, TerminalSvg, SwimlaneSvg,
  CommentPinSvg, GitBranchSvg, RefreshSvg } from "./sciauto-icons.js";
import { AccessibleTabs, WorkspaceHeader } from "../components/tabs.js";
import { RadialContextMeter, DonutScoreRing, TokenCacheSparkline } from "../components/visual-graphics.js";
import {
  ThreeLayerInstructionsPanel,
  ConnectorsAndRemoteComputePanel,
} from "../workspaces/settings-suite.js";
import { OpenTicketsPanel } from "../components/git-and-tickets-open.js";
import { SkillDirectory, useSkillCatalog } from "./skills-workspace.js";
import { ModelProviderManagerPanel } from "../../ui/model-picker.js";
import { createEnvironmentView, EnvironmentChecks, useEnvironment } from "../../ui/environment-checks.js";
import { ReleaseCenterPanel } from "../../ui/release-center.js";
import { parseRoute } from "../router/spa-router.js";

const React = react(),
  h = React.createElement;

function pickSkillIcon(slug = "", name = "") {
  const s = `${slug} ${name}`.toLowerCase();
  if (/writing|deai|polish|humaniz|文风|写作/.test(s)) return EditPenSvg;
  if (/dag|orchestrat|workflow|并行|拓扑/.test(s)) return SwimlaneSvg;
  if (/cli|wrapper|tool|终端/.test(s)) return TerminalSvg;
  if (/claim|release-gate|integrity|门禁/.test(s)) return ShieldCheckSvg;
  if (/ledger|autoresearch|实验账本/.test(s)) return FlaskMveSvg;
  if (/office-hours|grill|question|问诊/.test(s)) return CommentPinSvg;
  if (/mve|idea|hypo|选题|假设/.test(s)) return TargetSvg;
  if (/cit|lit|ref|paper|文献|引文/.test(s)) return CitationSealSvg;
  if (/review|rebuttal|审稿|评审/.test(s)) return PeerReviewSvg;
  if (/fig|plot|diagram|图|视/.test(s)) return ChartSvg;
  if (/submi|handoff|plan|排期|交接/.test(s)) return RelayWindowSvg;
  if (/repro|code|clean-code|bench|复现|代码/.test(s)) return CodeSvg;
  return SparklesSvg;
}

const HYPOTHESIS_STATE_BADGES = {
  unverified: ["待验证", "text-muted-foreground", "sciauto-led-idle"],
  investigating: ["实验中", "text-sky-500", "sciauto-led-warn"],
  verified: ["已支持", "text-emerald-600", "sciauto-led-ok"],
  falsified: ["已排除", "text-destructive", "sciauto-led-danger"],
  needs_revisit: ["待复核", "text-amber-500", "sciauto-led-warn"],
};

export function HypothesisThoughtTreeCard({ project, request }) {
  const [treeData, setTreeData] = React.useState(null);
  const [original,setOriginal]=React.useState(null);
  React.useEffect(()=>{setOriginal(null)},[project?.id]);
  async function openOriginal(source) {
    try {
      const conversation=await request("conversation",{project:project.id,chat:source.chat});
      const message=conversation.messages.find(m=>m.messageId===source.messageId && m.content.includes(source.quote));
      setOriginal(message?message.content:"当前可见消息中找不到该引文");
    } catch(error) {setOriginal(error.message)}
  }

  React.useEffect(() => {
    if (!project?.id || !request) return;
    request("lab-resources", {
      project: project.id,
      op: "r18-front",
      args: { action: "hypothesis-tree" },
    })
      .then((res) => setTreeData(res))
      .catch(() => setTreeData(null));
  }, [project?.id, request]);

  const nodes = Array.isArray(treeData?.nodes) ? treeData.nodes : [];
  if (!nodes.length) return null;

  return h(
    "section",
    { "data-hypothesis-tree": "true", className: "sciauto-rail-card space-y-2 text-xs" },
    h(
      "div",
      { className: "flex items-center justify-between" },
      h(
        "span",
        { className: "inline-flex items-center gap-1.5 font-semibold text-foreground" },
        h(BrainMemorySvg, { className: "size-3.5 text-muted-foreground" }),
        `研究假设 (${nodes.length})`,
      ),
    ),
    h(
      "ul",
      { className: "space-y-1.5" },
      original && h("li",{role:"status"},original),
      nodes.map((n) => {
        const [lbl, cls, ledCls] = HYPOTHESIS_STATE_BADGES[n.state] || [n.state || "状态未知", "text-muted-foreground", "sciauto-led-idle"];
        return h(
          "li",
          { key: n.id, className: `space-y-1.5 rounded-lg border bg-background/70 px-2.5 py-2 ${n.parentId ? "sciauto-tree-branch" : ""}`.trim() },
          h(
            "div",
            { className: "flex items-center justify-between gap-2" },
            h(
              "span",
              { className: "inline-flex min-w-0 items-center gap-1.5 truncate font-medium text-foreground" },
              h("span", { className: `sciauto-led ${ledCls}` }),
              n.parentId && h(GitBranchSvg, { className: "size-3 shrink-0 text-muted-foreground" }),
              h("span", { className: "truncate" }, n.statement || n.title || n.id),
            ),
            h("span", { className: `shrink-0 font-mono text-[10px] ${cls}` }, lbl),
          ),
          h(
            "details",
            { className: "sciauto-disclosure" },
            h("summary", null, "来源与依赖"),
            h(
              "div",
              { className: "mt-1.5 space-y-1.5" },
              ...(n.sources || [])
                .filter((s) => s.chat && s.messageId != null)
                .map((s) => h(Button, { key: s.chat + ":" + s.messageId, size: "sm", variant: "outline", onClick: () => openOriginal(s) }, "打开原消息 " + s.messageId)),
              Array.isArray(n.evidence) &&
                n.evidence.length > 0 &&
                h(
                  "div",
                  { className: "flex flex-wrap gap-1" },
                  n.evidence.map((ev, ei) =>
                    h("span", { key: ei, className: "sciauto-chip font-mono" }, typeof ev === "string" ? ev : ev.summary || ev.path || ev.id || "证据记录"),
                  ),
                ),
              Array.isArray(treeData.dependents?.[n.id]) &&
                treeData.dependents[n.id].length > 0 &&
                h("p", { className: "text-[11px] text-muted-foreground" }, `下游依赖假设：${treeData.dependents[n.id].join(", ")}`),
              Array.isArray(treeData.history) &&
                treeData.history.filter((v) => v.id === n.id || n.restatements?.includes(v.id)).map((hv, hi) =>
                  h("p", { key: hi, className: "font-mono text-[10px] text-muted-foreground" }, `${hv.state || "历史记录"} · ${hv.statement || hv.updatedAt || hv.id}`),
                ),
            ),
          ),
        );
      }),
    ),
  );
}

async function readCatalogue(request,project,row) {
  const r=await request("probe-connector",{project,name:row.name,version:row.version});
  if (r?.registrationVersion!==row.version || r.catalogStatus!=="complete" || !Array.isArray(r.tools))
    throw Error("连接器回执无效，请重新核对目录");
}

function useCatalogueProbe({row,request,project,refresh,canProbe}) {
  const [message,report]=React.useState("");
  const [busy,setBusy]=React.useState(false);
  const guard=React.useRef({active:false,locked:false}).current;
  React.useLayoutEffect(()=>{guard.active=true;return ()=>{guard.active=false;};},[]);
  async function verify() {
    if (!canProbe || !guard.active || guard.locked) return;
    guard.locked=true;
    setBusy(true);
    report("");
    try {
      await readCatalogue(request,project,row);
      if (guard.active) refresh();
    } catch (error) {
      if (guard.active) report(error.message || "核验失败");
    } finally {
      guard.locked=false;
      if (guard.active) setBusy(false);
    }
  }
  return {busy,verify,message};
}

function ConnectorStatus(props) {
  const {row,canProbe}=props;
  const {busy,verify,message}=useCatalogueProbe(props);
  return h("li",{className:"sciauto-topo-tile font-mono text-[11px]"},
    h("button",{type:"button",className:"min-w-0 flex-1 text-left truncate",
      "aria-label":"管理连接器 "+row.name,onClick:()=>props.onManage(row.name)},describeConnector(row)),
    message && h("span",{role:"alert"},message),
    canProbe && h("button",{type:"button","aria-label":"核验目录 "+row.name,"data-sciauto-tip":"核验目录",
      onClick:verify,disabled:busy,className:"sciauto-icon-action"},h(RefreshSvg,{className:"size-3.5"})));
}

function describeConnector(row) {
  const info=row.catalogue;
  const tools=info?.lastComplete?.tools;
  return [row.name,info?.status || "待探测",Array.isArray(tools) && tools.length+" 项工具",info?.error].filter(Boolean).join(" · ");
}

const SETTINGS_TABS = [
  ["models", "模型服务 · 套餐"],
  ["environment", "环境管理"],
  ["instructions", "规则"],
  ["connectors", "连接器"],
  ["runtime", "上下文与诊断"],
  ["tickets", "工单"],
  ["about", "关于与更新"],
];

// Standalone settings have no navigation rail for the skills and agents workspaces.
function settingsTabs(standalone,catalog) {
  if (!standalone) return SETTINGS_TABS;
  const skills = catalog.status==="loading" ? "技能" : `技能 (${catalog.label})`;
  return [["skills",skills],...SETTINGS_TABS.slice(0,4),["agents","智能体"],...SETTINGS_TABS.slice(4)];
}

function settingsSection(section,standalone) {
  const tab=({providers:"models",rules:"instructions",general:"runtime",imports:"connectors",discover:"connectors"})[section] || section;
  if (SETTINGS_TABS.some(([id])=>id===tab)) return tab;
  if (!standalone) return "instructions";
  return tab==="agents" ? "agents" : "skills";
}

const settingsPath = tab => "/settings/"+(tab==="instructions"?"rules":tab);

const taskLabels = {manuscript:"返回文稿编译",latex:"返回论文",notebook:"返回笔记"};

function taskPath(surface) {
  const current = window.location.pathname;
  return surface !== "/" && parseRoute(current).surface === surface ? current : surface;
}

function taskEnvironmentAction({scope,route,settingsView,jumpSurface,store,ownsSelection}, setOrigin) {
  return panel => id => {
    if (!ownsSelection() || !["docker","r","tex_typst"].includes(id)) return;
    setOrigin({scope,panel,path:taskPath(route.surface),section:route.subSection});
    settingsView.environment.select(id);
    settingsView.environment.checkOnReturn(id);
    // Keep the editor mounted while making room for the environment cards.
    if (panel !== "manuscript") store.patch({rightCollapsed:true});
    jumpSurface("/settings/environment");
  };
}

// The editor owns its draft. Keep only the way back, local to this conversation.
export function useTaskEnvironment(context) {
  const {scope, route, jumpSurface, ownsSelection, openRightDock} = context;
  const [origin, setOrigin] = React.useState(null);
  const valid = origin?.scope === scope && route.surface === "/settings";
  React.useEffect(() => {
    if (origin && !valid) setOrigin(null);
  }, [origin,valid]);
  const open = taskEnvironmentAction(context, setOrigin);
  function resume() {
    if (!valid || !ownsSelection()) return;
    setOrigin(null);
    jumpSurface(origin.path, origin.section);
    if (origin.panel !== "manuscript") openRightDock(origin.panel);
  }
  return {open,back:valid ? {label:taskLabels[origin.panel],onClick:resume} : null};
}

export function createSettingsView() {
  return {path:"", environment:createEnvironmentView()};
}

export function CapabilitiesAndSettingsWorkspace({
  settingsView,
  resolvingProject = false,
  taskReturn,
  initialSection,
  project,
  session,
  railSnap,
  watermarks,
  request,
  writable,
  onInsertSkill,
  onWatermarksChanged,
  onMutated,
  onNavigateSurface,
  modelActions,
}) {
  const standalone=typeof onNavigateSurface!=="function";
  const initialTab=settingsSection(initialSection,standalone);
  const [sectionTab, setSectionTab] = React.useState(initialTab);
  React.useEffect(() => setSectionTab(initialTab), [initialTab]);
  React.useLayoutEffect(()=>{
    if (settingsView) settingsView.path=settingsPath(sectionTab);
  },[settingsView,sectionTab]);
  const pid = project?.id || "";
  const cid = session?.id || "";
  const [draftOpen,setDraftOpen]=React.useState(false);
  const [destination,setDestination]=React.useState(null);
  function selectTab(tab) {
    setSectionTab(tab);
    if (tab!==sectionTab) onNavigateSurface?.(settingsPath(tab));
  }
  function manageConnection(kind,name) {
    if (kind==="ssh" && !standalone) return onNavigateSurface("/hosts/ssh");
    setDestination({kind,name});
    selectTab("connectors");
  }
  const catalog = useSkillCatalog(pid, sectionTab==="skills" ? request : null, cid);
  const [draftPolicy, setDraftPolicy] = React.useState(null);
  const policyReady = typeof watermarks?.autoHandoff === "boolean" &&
    Number.isFinite(watermarks?.softWatermarkPct) && Number.isFinite(watermarks?.hardWatermarkPct);
  const policyKey = JSON.stringify([project?.id, watermarks?.version, watermarks?.softWatermarkPct,
    watermarks?.hardWatermarkPct, watermarks?.autoHandoff]);
  const policy = draftPolicy?.key === policyKey ? draftPolicy.value : watermarks;
  const softVal = policyReady ? policy.softWatermarkPct : "";
  const hardVal = policyReady ? policy.hardWatermarkPct : "";
  const autoVal = policyReady && policy.autoHandoff;
  const { minSoft = 0, maxSoft = 100, maxHard = 100 } = watermarks?.watermarkBounds || {};
  const validPolicy = policyReady && Number.isInteger(softVal) && Number.isInteger(hardVal) &&
    softVal >= minSoft && softVal <= maxSoft && hardVal > softVal && hardVal <= maxHard;
  function changePolicy(field, value) {
    setSaveMsg("");
    setDraftPolicy(current => ({key: policyKey, value: {
      ...(current?.key === policyKey ? current.value : watermarks), [field]: value,
    }}));
  }
  const [feedback, setFeedback] = React.useState(null);
  const saveMsg = feedback?.pid === pid ? feedback.message : "";
  const setSaveMsg = message => setFeedback({ pid, message });
  const [saveTone, setSaveTone] = React.useState("ok");
  const [inventory, setInventory] = React.useState(null);
  const [connectorRevision, refreshConnectors] = React.useState(0);
  const [diagnostics, setDiagnostics] = React.useState(null);
  const needDiagnostics = sectionTab === "runtime";
  const needInventory = needDiagnostics || sectionTab==="connectors";
  // Do not expose an unscoped card that would be replaced when the first project opens.
  const environment = useEnvironment(request, pid, sectionTab === "environment" && !resolvingProject, settingsView?.environment);
  const { connectors=[], connectorStatus="加载中", canWrite=false, canProbe=false } =
    inventory?.pid === pid && inventory.revision === connectorRevision ? inventory : {};
  const reloadConnectors=()=>refreshConnectors(v=>v+1);
  const { ctxTimeline, runtimeRows = [], toolTrace = [] } =
    diagnostics?.pid === pid && diagnostics.cid === cid ? diagnostics : {};

  React.useEffect(() => {
    if (!request || !needInventory) return;
    let current = true;
    request("connectors", { project: pid || null }).then(result => {
      if (!Array.isArray(result?.items)) throw Error("目录响应不完整");
      if (current) setInventory({pid,revision:connectorRevision,connectors:result.items,connectorStatus:"",
        canWrite:result.canWrite===true,canProbe:result.canProbe===true});
    }).catch(error => {
      if (current) setInventory({pid,revision:connectorRevision,connectorStatus: error?.message || "连接目录不可用" });
    });
    return () => { current = false; };
  }, [pid, request, connectorRevision, needInventory]);

  React.useEffect(() => {
    if (!request || !needDiagnostics) return;
    let current = true;
    const front = args => pid ? request("lab-resources", { project: pid, op: "r18-front", args }).catch(() => null) : null;
    Promise.all([
      front({ action: "context-timeline", chat: cid }),
      front({ action: "runtime-catalogue" }),
      pid && cid ? request("tool-events", { project: pid, chat: cid, after: 0 }).catch(() => null) : null,
    ]).then(([ctxTimeline, runtime, trace]) => {
      if (current) setDiagnostics({ pid, cid, ctxTimeline,
        runtimeRows: Array.isArray(runtime?.items) ? runtime.items : [], toolTrace: Array.isArray(trace) ? trace : [] });
    });
    return () => { current = false; };
  }, [pid, cid, request, needDiagnostics]);

  async function saveWatermarks(e) {
    e.preventDefault();
    if (!request || !validPolicy || !writable) return;
    setSaveMsg("");
    try {
      const res = await request("lab-resources", {
        project: project?.id || "",
        op: "r18-front",
        args: {
          action: "set-watermarks",
          ...(watermarks.version ? { version: watermarks.version } : {}),
          softWatermarkPct: Number(softVal),
          hardWatermarkPct: Number(hardVal),
          autoHandoff: Boolean(autoVal),
        },
      });
      onWatermarksChanged?.(res);
      setSaveTone("ok");
      setSaveMsg(`已保存。${res.softWatermarkPct}% 整理交接单，${res.hardWatermarkPct}% ${res.autoHandoff ? "尝试自动接续" : "提醒手动交接"}`);
    } catch (err) {
      setSaveTone("error");
      setSaveMsg(err?.message || "保存水位策略失败");
    }
  }

  return h(
    "div",
    { "data-surface": "settings", className: "sciauto-studio-canvas" },
    h(WorkspaceHeader, {title: "设置"},
      h(AccessibleTabs, {
        label: "能力与设置子页签",
        activeId: sectionTab,
        onSelect: selectTab,
        items:settingsTabs(standalone,catalog),
      }),
    ),
    sectionTab === "about" &&
      h(ReleaseCenterPanel, {
        project,
        request,
        onNavigateWorkspace: (route, routeTab) => {
          if (route === "settings") {
            selectTab(settingsSection(routeTab,standalone));
          } else if (route === "skills") {
            if (typeof onNavigateSurface === "function") onNavigateSurface("/skills");
            else selectTab("skills");
          } else if (route === "manuscript") {
            onNavigateSurface?.("/manuscript");
          } else if (route === "automations") {
            onNavigateSurface?.("/automations");
          } else if (route === "chat") {
            onNavigateSurface?.("/");
          }
        },
      }),
    sectionTab === "models" &&
      h(ModelProviderManagerPanel, {
        ...modelActions,
        request,
        key:pid, projectId: pid,
        writable,
      }),
    sectionTab === "environment" && resolvingProject && h("p",{role:"status",className:"text-xs text-muted-foreground"},"正在读取项目权限…"),
    sectionTab === "environment" && !resolvingProject && h(EnvironmentChecks, {
      key:pid, environment, writable, taskReturn, onManageModels:() => selectTab("models"),
    }),
    sectionTab === "skills" && h(SkillDirectory, {
      key: pid, project, catalog, request, writable: Boolean(writable), onInsertSkill, onMutated, settingsIcon: pickSkillIcon,
    }),
    (sectionTab === "instructions" || draftOpen) &&
      h("div",{hidden:sectionTab!=="instructions"},
        h(ThreeLayerInstructionsPanel, {project,session,request,writable,onMutated,onDirty:setDraftOpen})),
    sectionTab === "connectors" &&
      h(ConnectorsAndRemoteComputePanel, {
        onManageHosts:standalone ? null : ()=>manageConnection("ssh"),
        revealImports:initialSection==="discover" ? "discover" : initialSection==="imports",
        project,
        session,
        connectors,
        request,
        writable,
        destination,onArrive:setDestination,canWrite,canProbe,connectorStatus,onRefreshConnectors:reloadConnectors,
      }),
    sectionTab === "agents" &&
      h(
        ErrorBoundary,
        { fallbackTitle: "智能体协作面板加载异常" },
        h(LiveAgentsCard, {
          agents: railSnap?.agents || {},
          project,
          session,
          request,
          writable,
          onInsertPrompt: onInsertSkill,
          onMutated,
        }),
      ),
    sectionTab === "runtime" &&
      h(
        "div",
        { className: "space-y-3 text-xs" },
        h(
          "div",
          { className: ctxTimeline ? "sciauto-bento-2" : "" },
          h(
            "form",
            { onSubmit: saveWatermarks, className: "sciauto-rail-card space-y-2.5" },
            h(
              "div",
              { className: "flex items-center justify-between gap-2" },
              h("h2", { className: "font-semibold text-foreground" }, "上下文阈值"),
              validPolicy &&
                h(
                  "div",
                  { className: "flex items-center gap-2" },
                  h(RadialContextMeter, { pct: softVal, softPct: softVal, hardPct: hardVal, size: 22, strokeWidth: 2.6 }),
                  h(RadialContextMeter, { pct: hardVal, softPct: softVal, hardPct: hardVal, size: 22, strokeWidth: 2.6 }),
                ),
            ),
            !policyReady && h("p", { role: "status", className: "text-muted-foreground" }, "加载中…"),
            h(
              "div",
              { className: "sciauto-form-grid" },
              h(
                "label",
                { className: "sciauto-field" },
                h("span", null, `自动汇总阈值：${softVal}%`),
                h("input", {
                  "aria-label": "软预警水位百分比",
                  type: "number",
                  min: minSoft,
                  max: maxSoft,
                  value: softVal,
                  disabled: !policyReady || !writable,
                  onChange: (e) => changePolicy("softWatermarkPct", Number(e.target.value)),
                  className: "w-full font-mono",
                }),
              ),
              h(
                "label",
                { className: "sciauto-field" },
                h("span", null, `交接阈值：${hardVal}%`),
                h("input", {
                  "aria-label": "硬临界水位百分比",
                  type: "number",
                  min: policyReady ? softVal + 1 : minSoft + 1,
                  max: maxHard,
                  value: hardVal,
                  disabled: !policyReady || !writable,
                  onChange: (e) => changePolicy("hardWatermarkPct", Number(e.target.value)),
                  className: "w-full font-mono",
                }),
              ),
            ),
            h(
              "div",
              { className: "flex flex-wrap items-center justify-between gap-2" },
              h(
                "label",
                { className: "inline-flex items-center gap-1.5 cursor-pointer" },
                h("input", { type: "checkbox", checked: Boolean(autoVal), disabled: !policyReady || !writable, onChange: (e) => changePolicy("autoHandoff", e.target.checked) }),
                "达到阈值自动切换新窗口",
              ),
              h(Button, { type: "submit", size: "sm", variant: "default", disabled: !validPolicy || !writable, className: "rounded-full" }, "保存"),
            ),
            policyReady && !validPolicy && h("p", { role: "alert" }, `整理阈值为 ${minSoft}–${maxSoft} 的整数，交接阈值须高于整理阈值且不超过 ${maxHard}%。`),
            saveMsg &&
              h(
                "p",
                {
                  role: saveTone === "error" ? "alert" : "status",
                  className: `rounded-lg px-2.5 py-1 ${saveTone === "error" ? "sciauto-banner-error" : "sciauto-banner-ok"}`,
                },
                saveMsg,
              ),
          ),
          ctxTimeline &&
            (() => {
              const roundRows =
                Array.isArray(ctxTimeline.chatTimeline) && ctxTimeline.chatTimeline.length
                  ? ctxTimeline.chatTimeline
                  : Array.isArray(ctxTimeline.timeline)
                    ? ctxTimeline.timeline
                    : [];
              const evList = Array.isArray(ctxTimeline.events) ? ctxTimeline.events : [];
              const fam = ctxTimeline.family || null;
              return h(
                "section",
                { "data-context-timeline": "true", className: "sciauto-rail-card space-y-2" },
                h(
                  "div",
                  { className: "flex flex-wrap items-center justify-between gap-2" },
                  h(DonutScoreRing, {
                    score: Math.round(Number(ctxTimeline.cacheHitPct || 0)),
                    label: "缓存命中率",
                    meta: "",
                    tone: "emerald",
                    size: 48,
                  }),
                  h(
                    "span",
                    { "data-family-tokens": "true", className: "sciauto-chip font-mono tabular-nums" },
                    fam
                      ? `会话 ${Number(fam.familyTotalTokens || 0).toLocaleString()} tok · 子任务 ${Array.isArray(fam.children) ? fam.children.length : 0}`
                      : `总计 ${Number(ctxTimeline.fleetTotalTokens || 0).toLocaleString()} tok`,
                  ),
                ),
                roundRows.length > 0 && h(TokenCacheSparkline, { rounds: roundRows }),
                roundRows.length > 0 &&
                  h(
                    "ul",
                    { "data-timeline-rounds": "true", className: "space-y-1 pt-1" },
                    roundRows.slice(-6).map((r) =>
                      h(
                        "li",
                        { key: `r-${r.round}`, className: "flex flex-wrap items-center justify-between gap-2 rounded border bg-background/60 px-2 py-1 font-mono text-[10px]" },
                        h("span", null, `R${r.round}`),
                        r.model && h("span", { className: "break-all", title: "会话选择与本轮执行型号" },
                          r.requestedModel && r.requestedModel !== r.model ? r.requestedModel + " → " + r.model : r.model),
                        h(
                          "span",
                          { className: "tabular-nums text-muted-foreground" },
                          `in ${Number(r.inputTokens || 0)} · cache ${Number(r.cacheReadTokens || 0)} · out ${Number(r.outputTokens || 0)}${r.usageEstimated ? " (est)" : ""}`,
                        ),
                      ),
                    ),
                  ),
                evList.length > 0 &&
                  h(
                    "div",
                    { "data-timeline-events": "true", className: "flex flex-wrap gap-1 pt-1" },
                    evList.slice(-8).map((ev, idx) =>
                      h(
                        "span",
                        { key: `ev-${idx}`, className: "sciauto-host-tag font-mono" },
                        `R${ev.afterRound || 0} ${ev.kind}${ev.detail ? `: ${ev.detail}` : ""}`,
                      ),
                    ),
                  ),
              );
            })(),
        ),
        h(HypothesisThoughtTreeCard, { project, request }),
        h(
          "section",
          {"data-system-diagnostics":"true",className:"sciauto-rail-card space-y-2"},
          h("div",{className:"flex flex-wrap items-center justify-between gap-2"},
            h("span",{className:"font-medium text-muted-foreground"},connectorStatus?"连接目录":`连接目录 (${connectors.length})`),
            h("div",{className:"flex flex-wrap items-center gap-2"},
              connectorStatus && connectorStatus!=="加载中" && h(Button,{size:"sm",variant:"outline",onClick:reloadConnectors},"重试"),
              h(Button,{size:"sm",variant:"outline",onClick:()=>manageConnection("ssh")},"管理 SSH 主机"),
              h(Button,{size:"sm",variant:"outline",onClick:()=>manageConnection("mcp")},"管理连接器"))),
          runtimeRows.map((row) => h("p", { key: row.generation }, row.name + " · " + row.generation + " · " + row.lifecycle + " · 在途 " + row.inflight + (row.error ? " · " + row.error : ""))),
          connectors.length > 0
            ? h(
                "ul",
                { className: "mt-1 space-y-1" },
                connectors.map(row=>h(ConnectorStatus,{
                  key:JSON.stringify([pid,row.name,row.version,canProbe,writable]),row,request,project:pid||null,
                  onManage:name=>manageConnection("mcp",name),refresh:reloadConnectors,canProbe:!!writable && canProbe})),
              )
            : h("p",{className:"text-[11px] text-muted-foreground"},connectorStatus || "暂无连接器"),
        ),
        toolTrace.length > 0 && h("details", {"data-tool-history":"true", className:"sciauto-disclosure"},
          h("summary",null,`工具调用记录 (${toolTrace.length})`),
          h("div",{className:"max-h-60 overflow-y-auto text-muted-foreground", style:{overflowWrap:"anywhere"}},
            toolTrace.map(row => h("p", {key:row.seq}, [
              row.tool, row.callId, row.kind,
              row.elapsedMs != null && row.elapsedMs + " ms",
              row.artifacts?.map(a => typeof a === "string" ? a : a?.path || a?.name).filter(Boolean).join(", "),
            ].filter(Boolean).join(" · "))),
          ),
        ),
      ),
    sectionTab === "tickets" && h(OpenTicketsPanel, {project,request,writable:Boolean(writable)}),
  );
}
