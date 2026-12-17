import { n as react } from "./sciauto-jsx-runtime.js";
import { activeProgram, nodeBatch, ProgramProgress, useProgramRefresh } from "./program-progress.js";
import { ProgramReview, scriptReview } from "./program-review.js";
import { useRecompute, ClaimComparison } from "./workflow-recompute.js";
import { ExperimentHistory } from "./experiment-history.js";
import { ExperimentReuse } from "./experiment-reuse.js";
import { OutputProtection } from "./experiment-variant.js";
export { ClaimComparison, readTopology, currentEvidence, reviewNodes };
import { t as Button } from "./sciauto-button-primitive.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;

const React = react(),
  h = React.createElement;

const NODE_COLORS = {
  effect_unknown: { fill: "var(--dag-node-gated-bg, #fffbeb)", stroke: "var(--accent-amber, #d97706)", badge: "结果待核对", dashed: true },
  conflict: { fill: "var(--dag-node-gated-bg, #fffbeb)", stroke: "var(--accent-amber, #d97706)", badge: "等待冲突解除" },
  accepted: { fill: "var(--dag-node-running-bg, #eff6ff)", stroke: "var(--accent-sky, #0284c7)", badge: "已提交，等待结果" },
  done: { fill: "var(--dag-node-done-bg, #ecfdf5)", stroke: "var(--accent-emerald, #10b981)", badge: "已完成" },
  completed: { fill: "var(--dag-node-done-bg, #ecfdf5)", stroke: "var(--accent-emerald, #10b981)", badge: "已完成" },
  running: { fill: "var(--dag-node-running-bg, #eff6ff)", stroke: "var(--accent-sky, #0284c7)", badge: "并行执行中" },
  awaiting_human_gate: { fill: "var(--dag-node-gated-bg, #fffbeb)", stroke: "var(--accent-amber, #d97706)", badge: "⏸ 待确认断点", dashed: true },
  stale: { fill: "var(--dag-node-gated-bg, #fffbeb)", stroke: "var(--accent-amber, #d97706)", badge: "上游变动待重算", dashed: true },
  paused: { fill: "var(--dag-node-gated-bg, #fffbeb)", stroke: "var(--accent-amber, #d97706)", badge: "已暂停" },
  skipped: { fill: "var(--muted, #e4e4e7)", stroke: "var(--muted-foreground, #71717a)", badge: "已跳过" },
  failed: { fill: "var(--dag-node-failed-bg, #fef2f2)", stroke: "var(--destructive, #dc2626)", badge: "失败" },
  ready: { fill: "var(--dag-node-bg, #ffffff)", stroke: "var(--ring, #71717a)", badge: "就绪待跑" },
  pending: { fill: "var(--dag-node-bg, #ffffff)", stroke: "var(--border, #d4d4d8)", badge: "等待前驱" },
  todo: { fill: "var(--dag-node-bg, #ffffff)", stroke: "var(--border, #d4d4d8)", badge: "等待前驱" },
};

export function buildClientTopology(tasks = {}, state = {}) {
  const entries = Object.entries(tasks || {});
  if (!entries.length) return { nodes: [], edges: [], maxConcurrency: 2 };
  const doneSet = new Set(state.done || []);
  const nodeStates = state.nodeStates || {};
  const histMap = state.historicalSnapshots || {};
  const approvedGates = state.approvedGates || {};
  const depthMemo = new Map();

  function depthOf(id, visiting = new Set()) {
    if (depthMemo.has(id)) return depthMemo.get(id);
    if (visiting.has(id)) return 0;
    visiting.add(id);
    const deps = tasks[id]?.after || [];
    let d = 0;
    for (const dep of deps) {
      if (tasks[dep]) d = Math.max(d, depthOf(dep, visiting) + 1);
    }
    visiting.delete(id);
    depthMemo.set(id, d);
    return d;
  }

  const byLayer = new Map();
  for (const [id] of entries) {
    const layer = depthOf(id);
    if (!byLayer.has(layer)) byLayer.set(layer, []);
    byLayer.get(layer).push(id);
  }

  const nodes = [];
  const edges = [];
  for (const [layer, ids] of [...byLayer.entries()].sort((a, b) => a[0] - b[0])) {
    ids.forEach((id, lane) => {
      const spec = tasks[id] || {};
      const st = doneSet.has(id)
        ? nodeStates[id] === "skipped"
          ? "skipped"
          : "done"
        : nodeStates[id] || ((spec.after || []).every((p) => doneSet.has(p)) ? "ready" : "todo");
      const snaps = Array.isArray(histMap[id]) ? histMap[id] : [];
      nodes.push({
        id,
        title: spec.title || id,
        tool: spec.tool || "",
        args: spec.args || {},
        after: Array.isArray(spec.after) ? spec.after : [],
        requiresHumanApproval: Boolean(spec.requiresHumanApproval),
        gateApproval: approvedGates[id] || null,
        pilotAssessment: state.pilotAssessments?.[id],
        writeScope: Array.isArray(spec.writeScope) ? spec.writeScope : [],
        historicalCount: snaps.length,
        historicalSnapshots: snaps.slice(-5),
        status: st,
        layer,
        lane,
        x: 24 + layer * 204,
        y: 34 + lane * 70,
      });
      for (const dep of spec.after || []) {
        edges.push({ from: dep, to: id });
      }
    });
  }
  return { nodes, edges, maxConcurrency: state.maxConcurrency || 2 };
}

const ATTENTION = [
  ["effect_unknown","unknown","结果待核对","定位结果待核对的节点"],
  ["awaiting_human_gate","gate","待确认断点","定位待确认节点"],
  ["failed","failed","失败","定位失败节点"],
  ["stale","stale","上游变动待重算","定位待重算节点"],
];

function priorityNode(nodes) {
  return nodes.find(node=>node.status==="effect_unknown") || nodes.find(node=>node.status==="awaiting_human_gate")
    || nodes.find(node=>node.status==="failed") || nodes.find(runningProgram) || nodes[0];
}

function runningProgram(node) {
  return activeProgram(node.programProgress,node.id);
}

function attentionButtons(nodes,active,choose) {
  return ATTENTION.map(([status,name,text,label])=>{
    const group=nodes.filter(node=>node.status===status);
    if(!group.length)return null;
    const next=group[(group.indexOf(active)+1)%group.length];
    return h("button",{key:name,type:"button",["data-dag-"+name+"-badge"]:"true",
      "aria-label":label,title:label+" · "+next.id,onClick:()=>choose(next.id),
      className:"sciauto-attn-pill font-mono text-[11px] tabular-nums"},group.length+" 项"+text);
  });
}

function positionLayers(nodes) {
  const nextRow = new Map();
  return nodes.map(node => {
    const layer = node.layer ?? 0;
    const row = node.row ?? node.lane ?? nextRow.get(layer) ?? 0;
    nextRow.set(layer, Math.max(nextRow.get(layer) || 0, row + 1));
    return {...node, x:node.x ?? 24 + layer * 204, y:node.y ?? 34 + row * 70};
  });
}

export function DagTopologyGraph({ topology, goal, writable = false, onNodeAction, workflowRevision, changedNodes = [] }) {
  const computed = React.useMemo(
    () => (topology?.nodes?.length ? topology : buildClientTopology(goal?.tasks || {}, goal || {})),
    [topology, goal],
  );
  const [selectedId, setSelectedId] = React.useState("");
  const [steeringNotes, setSteeringNotes] = React.useState({});
  const [overrideTexts, setOverrideTexts] = React.useState({});
  const [showOverrideBox, setShowOverrideBox] = React.useState(false);
  const [overrideError, setOverrideError] = React.useState("");

  const anchors = React.useRef(new Map()).current;
  const nodes = React.useMemo(()=>positionLayers(computed.nodes || []),[computed]);
  const edges = computed.edges || [];
  const paletteFor = node => changedNodes.includes(node.id)
    ? {...NODE_COLORS.stale, badge:"文件待核对"}
    : NODE_COLORS[node.status] || NODE_COLORS.todo;
  if (!nodes.length) return null;

  const posMap = new Map(nodes.map((n) => [n.id, n]));
  const layers = [...new Set(nodes.map((n) => n.layer ?? 0))].sort((a, b) => a - b);
  const width = Math.max(380, ...nodes.map((n) => n.x + 188));
  const height = Math.max(118, ...nodes.map((n) => n.y + 64));
  const activeNode = posMap.get(selectedId) || priorityNode(nodes);
  function choose(id) {
    anchors.get(id)?.scrollIntoView?.({block:"nearest",inline:"nearest"});
    setSelectedId(id);
    setOverrideError("");
  }
  const maxConc = computed.maxConcurrency || 2;
  const activeScope = Array.isArray(activeNode?.writeScope) ? activeNode.writeScope : [];
  const histSnaps = Array.isArray(activeNode?.historicalSnapshots) ? activeNode.historicalSnapshots : [];
  const curSteeringNote = (activeNode && steeringNotes[activeNode.id]) || "";
  const curOverrideText = (activeNode && overrideTexts[activeNode.id]) || "";

  function submitGateApproval() {
    if (!onNodeAction || !activeNode) return;
    let parsedOverride = null;
    if (showOverrideBox && curOverrideText.trim()) {
      try {
        parsedOverride = JSON.parse(curOverrideText);
        if (!parsedOverride || typeof parsedOverride !== "object" || Array.isArray(parsedOverride)) {
          setOverrideError("节点覆盖参数须为合法 JSON 对象（如 {\"seed\": 42}）");
          return;
        }
      } catch {
        setOverrideError("节点覆盖参数 JSON 语法有误，请修正后再批准放行");
        return;
      }
    }
    setOverrideError("");
    onNodeAction(activeNode.id, "approve_gate", {
      steeringNote: curSteeringNote.trim(),
      overrideArgs: parsedOverride,
      executeNow: true,
    });
    setSteeringNotes((prev) => ({ ...prev, [activeNode.id]: "" }));
    setOverrideTexts((prev) => ({ ...prev, [activeNode.id]: "" }));
    setShowOverrideBox(false);
  }

  return h(
    "section",
    {
      "data-dag-topology": "true",
      "aria-label": "并行 DAG 拓扑执行图",
      className: "my-2.5 space-y-2 rounded-2xl border bg-card p-2.5 text-xs",
    },
    h(
      "div",
      { className: "flex flex-wrap items-center justify-between gap-2" },
      h(
        "div",
        { className: "flex flex-wrap items-center gap-1.5" },
        h("strong", { className: "font-medium text-foreground" }, `拓扑 · ${nodes.length} 节点 / ${edges.length} 依赖`),
        h(
          "span",
          { className: "sciauto-chip font-mono tabular-nums" },
          `并发 ${maxConc}`,
        ),
        attentionButtons(nodes,activeNode,choose),
      ),
    ),
    h(
      "div",
      { className: "sciauto-dag-canvas" },
      h(
        "svg",
        {
          width,
          height,
          viewBox: `0 0 ${width} ${height}`,
          role: "img",
          "aria-label": "目标 DAG 拓扑有向图",
          className: "block min-w-full",
        },
        layers.map((lv) => {
          const sampleX = nodes.find((n) => (n.layer ?? 0) === lv)?.x ?? 24 + lv * 204;
          const waveSize = nodes.filter((n) => (n.layer ?? 0) === lv).length;
          return h(
            "text",
            {
              key: `w-${lv}`,
              x: sampleX + 4,
              y: 15,
              fill: "var(--muted-foreground, #71717a)",
              fontSize: 10,
              fontFamily: "var(--font-mono, monospace)",
            },
            `第 ${lv + 1} 批${waveSize > 1 ? ` · ${waveSize} 个步骤` : ""}`,
          );
        }),
        edges.map((ed, idx) => {
          const src = posMap.get(ed.from);
          const dst = posMap.get(ed.to);
          if (!src || !dst) return null;
          const x1 = src.x + 164;
          const y1 = src.y + 25;
          const x2 = dst.x;
          const y2 = dst.y + 25;
          const cx = Math.round((x1 + x2) / 2);
          const isStaleEdge = dst.status === "stale" || dst.status === "awaiting_human_gate";
          const isLiveEdge = dst.status === "running" || (src.status === "done" && dst.status === "awaiting_human_gate");
          return h("path", {
            key: `e-${idx}`,
            d: `M ${x1} ${y1} C ${cx} ${y1}, ${cx} ${y2}, ${x2} ${y2}`,
            fill: "none",
            stroke: isStaleEdge
              ? "var(--accent-amber, #d97706)"
              : dst.status === "running"
                ? "var(--accent-sky, #0284c7)"
                : src.status === "done"
                  ? "var(--accent-emerald, #10b981)"
                  : "var(--dag-edge-idle, #9ca3af)",
            strokeWidth: 1.75,
            ...(isStaleEdge || isLiveEdge ? { strokeDasharray: "5 4", className: "sciauto-flow-edge" } : {}),
          });
        }),
        nodes.map((node) => {
          const palette = paletteFor(node);
          const isSelected = activeNode?.id === node.id;
          const gatePin = node.requiresHumanApproval ? "⏸ " : "";
          const scopeTag = Array.isArray(node.writeScope) && node.writeScope.length > 0 ? "写入文件" : node.tool ? "只读" : "";
          return h(
            "g",
            {
              key: node.id,
              tabIndex: 0,
              role: "button",
              "aria-label": `选择工作流节点 ${node.id} ${node.title || ""}`.trim(),
              "data-dag-node": node.id,
              ref:el=>el ? anchors.set(node.id,el) : anchors.delete(node.id),
              "data-dag-status": node.status,
              transform: `translate(${node.x}, ${node.y})`,
              "aria-pressed":isSelected,
              onClick: () => choose(node.id),
              onKeyDown: (e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault?.();
                  choose(node.id);
                }
              },
              style: { cursor: "pointer" },
            },
            h("rect", {
              width: 164,
              height: 50,
              rx: 10,
              fill: palette.fill,
              stroke: isSelected ? "var(--foreground, #18181b)" : palette.stroke,
              strokeWidth: isSelected ? 2.2 : 1.35,
              ...(palette.dashed ? { strokeDasharray: "4 2" } : {}),
            }),
            (node.status === "running" || node.status === "awaiting_human_gate") &&
              h("circle", {
                cx: 150,
                cy: 15,
                r: 5.5,
                fill: node.status === "running" ? "var(--accent-sky, #0284c7)" : "var(--accent-amber, #d97706)",
                fillOpacity: 0.35,
                className: "sciauto-node-pulse",
              }),
            h(
              "text",
              { x: 10, y: 19, fill: "var(--foreground, #18181b)", fontSize: 11, fontWeight: "600" },
              `${gatePin}${String(node.title || node.id)}`.slice(0, 14),
            ),
            h(
              "text",
              { x: 10, y: 37, fill: "var(--muted-foreground, #52525b)", fontSize: 10 },
              (!changedNodes.includes(node.id) && nodeBatch(node)) || `${palette.badge}${scopeTag ? " · " + scopeTag : ""}`,
            ),
          );
        }),
      ),
    ),
    activeNode &&
      h(
        "div",
        { className: "space-y-2 rounded-xl border bg-background/70 px-2.5 py-2" },
        h(
          "div",
          { className: "flex flex-wrap items-center justify-between gap-2" },
          h(
            "div",
            { className: "min-w-0 flex flex-wrap items-center gap-1.5" },
            h("strong", { className: "font-mono text-xs text-foreground break-all" }, [...new Set([activeNode.id,activeNode.title].filter(Boolean))].join(" · ")),
            h("span", { className: "text-[11px] text-muted-foreground" }, `状态：${paletteFor(activeNode).badge}`),
            activeNode.pilotAssessment && h("output",{"aria-label":"先导证据"},JSON.stringify(activeNode.pilotAssessment)),
            activeScope.length > 0
              ? h("span", { className: "sciauto-chip max-w-full truncate", title:activeScope.join(", ") },
                  activeScope.includes("*") ? "写入范围：整个项目" : `写入范围：${activeScope.join(", ")}`)
              : h("span", { className: "sciauto-chip text-emerald-600" }, "只读"),
            activeNode.requiresHumanApproval &&
              h("span", { className: "sciauto-chip text-amber-500" }, "已设人工断点"),
            (activeNode.historicalCount || histSnaps.length) > 0 &&
              h("span", { className: "sciauto-chip font-mono tabular-nums" }, `历史回执 ${activeNode.historicalCount || histSnaps.length}`),
          ),
          writable &&
            onNodeAction &&
            h(
              "div",
              { className: "flex flex-wrap items-center gap-1" },
              h(
                Button,
                {
                  type: "button",
                  size: "sm",
                  variant: activeNode.requiresHumanApproval ? "secondary" : "outline",
                  "aria-label": `切换人工断点 ${activeNode.id}`,
                  onClick: () => onNodeAction(activeNode.id, "toggle_breakpoint"),
                  className: "h-6 rounded-full px-2 text-[11px]",
                },
                activeNode.requiresHumanApproval ? "取消断点" : "⏸ 设为断点",
              ),
              ["pending","todo","ready"].includes(activeNode.status) &&
                h(
                  Button,
                  {
                    type: "button",
                    size: "sm",
                    variant: "outline",
                    "aria-label": `暂停节点 ${activeNode.id}`,
                    onClick: () => onNodeAction(activeNode.id, "pause"),
                    className: "h-6 rounded-full px-2 text-[11px]",
                  },
                  "暂停",
                ),
              activeNode.status === "paused" &&
                h(
                  Button,
                  {
                    type: "button",
                    size: "sm",
                    variant: "secondary",
                    "aria-label": `恢复节点 ${activeNode.id}`,
                    onClick: () => onNodeAction(activeNode.id, "resume_node"),
                    className: "h-6 rounded-full px-2 text-[11px]",
                  },
                  "恢复",
                ),
              (activeNode.status === "done" || activeNode.status === "completed") &&
                h(
                  Button,
                  {
                    type: "button",
                    size: "sm",
                    variant: "secondary",
                    "aria-label": `重跑节点 ${activeNode.id} 并级联标记下游待重算`,
                    onClick: () => onNodeAction(activeNode.id, "rerun_node"),
                    className: "h-6 rounded-full px-2 text-[11px]",
                  },
                  "重跑并标记后续步骤",
                ),
              nodes.some(node=>node.status==="stale") &&
                h(
                  Button,
                  {
                    type: "button",
                    size: "sm",
                    variant: "outline",
                    "aria-label": "恢复待重算步骤及其下游",
                    onClick: () => onNodeAction(activeNode.status==="stale" ? activeNode.id : nodes.find(n=>n.status==="stale").id, "recover_stale"),
                    className: "h-6 rounded-full px-2 text-[11px]",
                  },
                  "重算受影响的步骤",
                ),
              activeNode.status==="effect_unknown" && workflowRevision &&
                h(Button, {type:"button",size:"sm",variant:"outline",
                  title:"请确认没有其他任务正在执行，并备份已有成果。排队后还需单独点击运行。",
                  onClick:()=>onNodeAction(activeNode.id,"requeue_reviewed",{executeNow:false,workflowRevision}),
                  className:"h-6 rounded-full px-2 text-[11px]"},"核对后重新排队"),
              ["failed","skipped"].includes(activeNode.status) && h(
                Button,
                {
                  type: "button",
                  size: "sm",
                  variant: "outline",
                  "aria-label": `重试节点 ${activeNode.id}`,
                  onClick: () => onNodeAction(activeNode.id, "retry"),
                  className: "h-6 rounded-full px-2 text-[11px]",
                },
                "重试",
              ),
              ["ready","todo","pending","failed","paused","stale"].includes(activeNode.status) &&
                h(
                  Button,
                  {
                    type: "button",
                    size: "sm",
                    variant: "ghost",
                    "aria-label": `跳过节点 ${activeNode.id}`,
                    onClick: () => onNodeAction(activeNode.id, "skip"),
                    className: "h-6 rounded-full px-2 text-[11px]",
                  },
                  "跳过",
                ),
              h(
                Button,
                {
                  type: "button",
                  size: "sm",
                  variant: "ghost",
                  "aria-label": `检视节点 ${activeNode.id}`,
                  onClick: () => onNodeAction(activeNode.id, "inspect"),
                  className: "h-6 rounded-full px-2 text-[11px]",
                },
                "检视",
              ),
            ),
        ),
        h(ProgramProgress,{value:activeNode.programProgress,nodeId:activeNode.id}),
        writable &&
          onNodeAction &&
          activeNode.status === "awaiting_human_gate" &&
          h(
            "div",
            {
              "data-dag-gate-controller": activeNode.id,
              className: "space-y-1.5 rounded-xl border border-amber-500/40 bg-card p-2.5",
            },
            h(
              "div",
              { className: "flex flex-wrap items-center justify-between gap-2" },
              h("strong", { className: "text-amber-500" }, `⏸ 关键节点待确认：${activeNode.title}`),
              h(
                Button,
                {
                  type: "button",
                  size: "sm",
                  variant: "ghost",
                  onClick: () => {
                    if (!showOverrideBox && activeNode.args && !curOverrideText) {
                      setOverrideTexts((prev) => ({
                        ...prev,
                        [activeNode.id]: JSON.stringify(activeNode.args, null, 2),
                      }));
                    }
                    setOverrideError("");
                    setShowOverrideBox((v) => !v);
                  },
                },
                showOverrideBox ? "收起参数微调" : "微调节点参数",
              ),
            ),
            h(
              "div",
              { className: "flex flex-wrap items-center gap-1.5" },
              h("input", {
                "aria-label": `断点放行批注 ${activeNode.id}`,
                placeholder: "输入审核意见（如：指标达标，继续执行）…",
                value: curSteeringNote,
                onChange: (e) => {
                  const val = e.target?.value ?? "";
                  setSteeringNotes((prev) => ({ ...prev, [activeNode.id]: val }));
                },
                className: "min-w-0 flex-1 rounded-lg border bg-background px-2 py-1 text-xs",
              }),
              h(
                Button,
                {
                  type: "button",
                  size: "sm",
                  variant: "default",
                  "data-dag-approve-gate": activeNode.id,
                  onClick: submitGateApproval,
                },
                "批准放行并继续执行",
              ),
            ),
            showOverrideBox &&
              h("textarea", {
                "aria-label": `覆盖节点参数 ${activeNode.id}`,
                rows: 3,
                value: curOverrideText,
                onChange: (e) => {
                  const val = e.target?.value ?? "";
                  setOverrideError("");
                  setOverrideTexts((prev) => ({ ...prev, [activeNode.id]: val }));
                },
                className: "w-full rounded-lg border bg-background p-2 font-mono text-[11px]",
              }),
            overrideError && h("p", { role: "alert", className: "text-destructive text-[11px]" }, overrideError),
          ),
        histSnaps.length > 0 &&
          h(
            "details",
            { "data-dag-history": activeNode.id, className: "sciauto-disclosure" },
            h("summary", null, `展开已留存历史回执快照 (${histSnaps.length} 份)`),
            h(
              "ul",
              { className: "mt-1.5 space-y-1 text-[11px] text-muted-foreground" },
              histSnaps.map((snap, sIdx) =>
                h(
                  "li",
                  { key: sIdx, className: "flex items-center justify-between rounded border bg-background/70 px-2 py-1" },
                  h("span", null, `原因：${snap.reason || "重跑归档"}`),
                  h("code", { className: "font-mono text-[10px]" }, snap.detail?.tool || activeNode.tool || activeNode.id),
                ),
              ),
            ),
          ),
      ),
  );
}

export function InlineWorkflowsPanel(props) {
  return h(ProjectWorkflows,{...props,key:JSON.stringify([props.project?.id,props.session?.id])});
}

function ProjectWorkflows({ downloads, project, session, request, writable = false, showBuilder = false, initialWorkflowId="",graphDraft }) {
  const [workflows, setWorkflows] = React.useState([]);
  const [pickedId, setPickedId] = React.useState("");
  const [problem, setProblem] = React.useState("");
  const [drafts,setDrafts]=React.useState(()=>graphDraft?.drafts || new Map());
  const history=React.useRef({});
  React.useLayoutEffect(()=>{if(graphDraft)graphDraft.drafts=drafts;},[graphDraft,drafts]);
  const revision=React.useRef(0);

  const loadList = React.useCallback(async (preferred,accept) => {
    if (!project?.id || !request) return;
    const stamp=++revision.current;
    try {
      const res = await request("lab-resources", {
        project: project.id,
        op: "r18-front",
        args: { action: "workflows-list", chat: session?.id || "" },
      });
      if (stamp!==revision.current) return;
      const wfs = res?.workflows;
      if (!Array.isArray(wfs)) throw Error("未读取到流程清单");
      if (accept && !accept(wfs.find(w=>w.id===preferred))) return;
      if (preferred && !wfs.some(w=>w.id===preferred)) {
        setWorkflows([]);
        setPickedId("");
        setProblem("流程清单尚未显示 "+preferred+"，请刷新清单。");
        return;
      }
      setProblem("");
      setWorkflows(wfs);
      if (accept) select(preferred);
      else setPickedId(prev=>{
        const id=preferred || prev || graphDraft?.picked;
        return wfs.some(w=>w.id===id) ? id : wfs[0]?.id || "";
      });
      return wfs.find(w=>w.id===preferred);
    } catch (err) {
      if (stamp===revision.current) setProblem(err?.message || "读取实验工作流失败");
    }
  }, [project?.id, session?.id, request,graphDraft]);

  // A mission link or creation receipt must match. Never open another workflow in its place.
  const requestedId=()=>graphDraft?.requested || (graphDraft?.picked && graphDraft.picked!==initialWorkflowId ? "" : initialWorkflowId);
  React.useEffect(() => {
    loadList(requestedId());
    return ()=>{++revision.current;};
  }, [initialWorkflowId,loadList]);

  function setNodeEditor(editor,expected) {
    setDrafts(prev=>{
      if (expected && prev.get(pickedId)!==expected) return prev;
      const next=new Map(prev);
      if (editor) next.set(pickedId,editor);
      else next.delete(pickedId);
      return next;
    });
  }
  if (!workflows.length && !showBuilder && !problem) return null;
  function select(id) {
    if(graphDraft) {graphDraft.requested="";graphDraft.picked=id;}
    setPickedId(id);
  }
  return h(WorkflowBody,{key:pickedId,downloads,project,session,request,writable,workflows,pickedId,setPickedId:select,history:graphDraft || history.current,
    loadList,problem,retry:()=>loadList(requestedId()),nodeEditor:drafts.get(pickedId),setNodeEditor});
}

function workflowLabel(w) {
  return Number.isInteger(w.doneCount) && Number.isInteger(w.totalCount) ? w.id+" ("+w.doneCount+"/"+w.totalCount+")" : w.id;
}

function recoveryNotice(recovery,unknown) {
  const count=recovery?.restored.length || 0;
  const prefix=count ? "已自动恢复 "+count+" 个步骤。" : "";
  if (unknown) return prefix+"请先核对节点记录和已有文件，确认不会重复执行或覆盖成果后再重新排队。";
  if (!recovery) return "";
  if (recovery.state==="active") return "流程仍在执行，可稍后刷新进度。";
  if (recovery.state==="waiting") return "任务已提交。刷新进度只核对本地结果，不会重复提交。";
  if (recovery.state==="changed") return "流程进度已更新。";
  if (recovery.state==="review") return prefix+"请先核对输入、输出文件和节点执行记录，未确认的步骤没有自动重跑。";
  return prefix+(recovery.state==="complete" ? "流程已完成。" : "请确认后再运行后续步骤。");
}

async function readTopology(request,project,session,workflowId,verify) {
  const topo=await request("lab-resources",{project:project.id,op:"r18-front",
    args:{action:"workflow-topology",workflowId,chat:session?.id || "",...verify}});
  if (topo?.workflowId && topo.workflowId!==workflowId) throw Error("流程图与当前流程不符");
  return topo;
}

function hasRunningProgram(topology) {
  return topology?.status!=="complete" && topology?.nodes?.some(runningProgram);
}

const sha256=value=>typeof value==="string" && /^[a-f0-9]{64}$/.test(value);
const exactFields=(object,names)=>object && typeof object==="object" && !Array.isArray(object) &&
  Object.keys(object).every(key=>names.includes(key));

function validFiles(files) {
  return files && typeof files==="object" && !Array.isArray(files) &&
    Object.entries(files).every(([path,hash])=>sha256(hash) && !/^[a-z]:|\\|\0/i.test(path) &&
      path.split("/").every(part=>part && part!=="." && part!==".."));
}

function validReceipt(row) {
  if (!exactFields(row,["id","tool","inputs","outputs","operationId","inputSha","attempt","codeSha256","runtime"]) ||
      typeof row.tool!=="string" || !row.tool || !sha256(row.operationId) || !sha256(row.inputSha) ||
      !Number.isSafeInteger(row.attempt) || row.attempt<1 || !validFiles(row.inputs) || !validFiles(row.outputs) ||
      ("codeSha256" in row && !sha256(row.codeSha256))) return false;
  if (!("runtime" in row)) return true;
  const rt=row.runtime;
  const hashes=["launcherPathSha256","inputSha256","packageRevision"];
  return exactFields(rt,["language","version","transport","elapsedMs","projectPackages","packageProofs",...hashes]) &&
    ["host","staged_docker","project_rpc"].includes(rt.transport) &&
    hashes.every(field=>!(field in rt) || sha256(rt[field])) &&
    (!("packageProofs" in rt) || (row.tool==="sciauto_run_python" && rt.transport==="host" && rt.language==="python" &&
      sha256(rt.packageRevision) && !/^0+$/.test(rt.packageRevision) &&
      typeof rt.packageProofs==="string" && /^(?:[vm][a-f0-9]{16}){1,32}$/.test(rt.packageProofs))) &&
    ["language","version"].every(field=>!(field in rt) || (typeof rt[field]==="string" && /^[\w.-]+$/.test(rt[field]))) &&
    (!("elapsedMs" in rt) || Number.isFinite(rt.elapsedMs)) &&
    (!("projectPackages" in rt) || typeof rt.projectPackages==="boolean");
}

const dependencyReasons={
  undeclared_input:"脚本可能读取未声明的文件，请核对输入清单。",
  dynamic_input:"动态输入路径无法确认，请核对脚本和实际读取的文件。",
  unsupported_reader:"无法核对该读取方式，请检查脚本和实际读取的文件。",
  unsupported_program:"无法静态核对该程序的输入，请在原流程检查实际读取的文件。",
  definition_changed:"脚本、参数或声明与执行回执不一致，请核对原流程。"
};

function dependencyNotice(graph,issues){
  const issue=Array.isArray(issues) && issues[0];
  if(!issue || typeof issue.node!=="string" || !Array.isArray(graph.nodes) ||
      !graph.nodes.some(row=>row?.id===issue.node) || typeof issue.reason!=="string" ||
      !Object.hasOwn(dependencyReasons,issue.reason))return "";
  const line=Number.isSafeInteger(issue.line) && issue.line>0 ? " · 第 "+issue.line+" 行" : "";
  return "步骤 "+issue.node+line+" · "+dependencyReasons[issue.reason];
}

function currentEvidence(graph, workflowId, revision) {
  const data=graph?.evidence;
  if (!data || data.format!=="sciauto.workflow-evidence.v1" || graph.status!=="complete" ||
      graph.workflowId!==workflowId || graph.workflowRevision!==revision ||
      data.workflowId!==workflowId || data.workflowRevision!==revision) return null;
  if (data.status==="changed" && !Array.isArray(data.changedNodes)) return null;
  if (data.status==="unverified") return {status:data.status,
    dependencyNotice:dependencyNotice(graph,data.dependencyIssues)};
  if ("dependencyCoverage" in data && data.dependencyCoverage!=="declared_files") return null;
  if (data.status!=="verified") return data;
  if (!exactFields(data,["format","workflowId","workflowRevision","checkedAt","status","fileCount","nodes","dependencyCoverage"]) ||
      !Number.isFinite(Date.parse(data.checkedAt)) || !Array.isArray(graph.nodes)) return null;
  const keys=new Map(graph.nodes.map(node=>[node.id,node.tool]));
  if (!keys.size || keys.size!==graph.nodes.length || !Array.isArray(data.nodes) ||
      !data.nodes.every(row=>validReceipt(row) && row.tool===keys.get(row.id) && keys.delete(row.id)) ||
      keys.size || !Number.isInteger(data.fileCount) || data.fileCount<0) return null;
  return data;
}

const shortVersion=value=>String(value).slice(0,8);

function LinkedManuscript({doc,plots}) {
  return h("div",{className:"pt-1"},
    h("strong",null,(doc.kind==="typ"?"Typst":"LaTeX")+" v"+doc.rev),
    doc.attachments.map(({id,name,version},i)=>{
      const plot=plots.get(id);
      return plot && h("p",{key:i,className:plot.affected?"text-destructive":""},
        name+" 与图 "+shortVersion(id)+(version===plot.version?" 当前图版":" 历史图版")+" "+shortVersion(version)+
        " 内容一致"+(plot.affected?" · 待复核":""));
    }),
    doc.bibliography.map(({name,rev,latest})=>h("p",{key:name},name+
      (rev?" · 文献库 v"+rev+(rev===latest?"":"，当前 v"+latest):" · 未匹配工程文献库"))));
}

function sameInspection(data,impact) {
  return data && impact && data.workflowId===impact.workflowId && data.workflowRevision===impact.workflowRevision &&
    data.checkedAt===impact.checkedAt && ["verified","changed"].includes(data.status) &&
    [impact.changes,impact.figures,impact.manuscripts].every(Array.isArray);
}

function reviewNodes(data,impact) {
  if (!sameInspection(data,impact) || !Number.isFinite(Date.parse(data.checkedAt))) return null;
  const raw=data.status==="changed"?data.changedNodes:[];
  const {changedNodes,pendingNodes}=impact;
  if (!Array.isArray(changedNodes) || !Array.isArray(pendingNodes) ||
      changedNodes.length!==raw.length || changedNodes.some((id,i)=>raw[i]!==id)) return null;
  const ids=new Set(raw);
  return pendingNodes.every(id=>ids.delete(id)) ? pendingNodes : null;
}

function ResultLinks({data,impact}) {
  if (!sameInspection(data,impact)) return null;
  const {changes,figures,manuscripts}=impact;
  const plots=new Map(figures.map(item=>[item.id,item]));
  return h("div",{className:"space-y-1 border-l-2 pl-3 text-xs break-words","aria-label":"关联成果"},
    h("strong",null,"关联成果 · "+figures.length+" 张图 · "+manuscripts.length+" 份已保存稿件"),
    h("div",{className:"max-h-56 space-y-1 overflow-auto"},
      changes.map(({node,path,role,status},i)=>h("p",{key:i},
        path+" "+(status==="missing"?"缺失":"已变更")+" · "+node+(role==="input"?" 的输入":" 的输出"))),
      figures.map(item=>h("p",{key:item.id,className:item.affected?"text-destructive":""},
        item.node+(item.role==="input"?" 输入 ":" 输出 ")+item.path+" → 图 "+shortVersion(item.id)+
        (item.affected?" · 待复核":" · 此流程未发现影响"))),
      manuscripts.map(doc=>h(LinkedManuscript,{key:doc.kind,doc,plots}))),
    h("p",{className:"text-muted-foreground"},"按本会话的文件路径与摘要匹配图件。稿件仅核对最新保存版的附件，正文引用和 PDF 内容需另行确认。"),
    impact.partial && h("p",{role:"status"},"仅显示部分结果。存在未能核对的版本、图件或附件。"));
}

function evidenceMessage(data,changedNodes) {
  if(data?.status==="unverified" && data.dependencyNotice)return data.dependencyNotice;
  return changedNodes.length ? "输入或输出文件已变化，请核对受影响的步骤 " + changedNodes.join("、") :
    data?.status==="changed" ? "已核验采用版本，文件与原始执行记录的差异已确认。" :
    data?.status==="deferred" ? "含大文件，尚未核对内容。" :
    data?.status==="verified" ? (data.fileCount ? "已核对 "+data.fileCount+" 个文件及对应执行回执" : "已核对执行回执，流程未声明文件") :
    "当前流程图仅有历史完成记录，尚未核实当前文件与执行回执。";
}

function EvidenceStatus({data,changedNodes,busy,onCheck,canExport,canInspect}) {
  const changed=changedNodes.length>0 || !!data?.dependencyNotice;
  const verified=data?.status==="verified";
  const text=evidenceMessage(data,changedNodes);
  return h("div",{className:"flex flex-wrap items-center gap-2 text-xs"},
    h("span",{role:changed?"alert":"status",className:changed?"sciauto-banner-error":"text-muted-foreground"},text),
    data?.dependencyCoverage==="declared_files" &&
      h("span",{className:"text-muted-foreground"},"仅核对声明的文件，未追踪程序运行时的全部读取。"),
    h(Button,{type:"button",size:"sm",variant:"ghost",disabled:busy,onClick:()=>onCheck(false)},"重新核对"),
    canInspect && h(Button,{type:"button",size:"sm",variant:"outline",disabled:busy,
      title:"读取当前流程文件，核对本会话图件和稿件附件，不重跑流程。",
      onClick:()=>onCheck(false,true)},"核对关联成果"),
    verified && canExport && h(Button,{type:"button",size:"sm",variant:"outline",disabled:busy,
      title:"重新核对后下载 JSON，含工程相对路径、输入输出摘要和执行信息，不含文件正文。",
      onClick:()=>onCheck(true)},"导出运行清单"));
}

function WorkflowBody({downloads,project,session,request,writable,workflows,pickedId,setPickedId,loadList,problem,retry,nodeEditor,setNodeEditor,history}) {
  const [topology,setTopology]=React.useState(null);
  const [variantBusy,setVariantBusy]=React.useState(false);
  const protectedOutputs=topology?.outputProtection?.blocked===true;
  const [inspected,setInspected]=React.useState(null);
  const [failure,setError]=React.useState("");
  const [busy,setBusy]=React.useState(false);
  const pending=React.useRef(false);
  const executing=React.useRef(false);
  const revision=React.useRef(0);
  const error=failure || problem;
  const curWf = workflows.find((w) => w.id === pickedId) || workflows[0];
  const [recovery,setRecovery]=React.useState(null);
  const [review,setReview]=React.useState(null);
  const unsettled=Object.values(curWf?.unsettledNodes || {}).map(row=>row?.state);
  const waiting=unsettled.includes("accepted");
  const running=curWf?.status==="running" || topology?.status==="running";
  const recovering=writable && curWf?.id===pickedId && (running || waiting) && (topology?.workflowRevision || curWf.workflowRevision);
  const live=curWf?.status!=="complete" && hasRunningProgram(topology);
  const watch=executing.current || (!review && !busy && live);
  const progressError=useProgramRefresh(watch && JSON.stringify([project.id,session?.id,pickedId,executing.current]),async current=>{
    const stamp=revision.current,local=executing.current;
    const sample=await readTopology(request,project,session,pickedId);
    if (!current() || stamp!==revision.current || local!==executing.current) return;
    if (!Array.isArray(sample?.nodes)) throw Error("未读取到步骤进度");
    // The running command owns the final receipt. A pre-launch or terminal sample
    // can arrive before it and must not finish the action or reload the list.
    if (hasRunningProgram(sample)) setTopology(sample);
    else if (!local) {
      setTopology(sample);
      setRecovery(null);
      await loadList(pickedId);
    }
  });
  React.useLayoutEffect(()=>{
    if (!pickedId || !request) return;
    setReview(null);
    function stop() {
      ++revision.current;
      pending.current=executing.current=false;
    }
    if (recovering) {
      runNodeOp("", "recover_checkpoint", {workflowRevision:recovering});
      return stop;
    }
    setBusy(false);
    const stamp=++revision.current;
    async function load() {
      try {
        const topo=await readTopology(request,project,session,pickedId);
        if (stamp!==revision.current) return;
        setTopology(topo);
      } catch(err) {
        if (stamp===revision.current) setError(err?.message || "读取流程图失败");
      }
    }
    load();
    return stop;
  },[project?.id,session?.id,pickedId,request,writable]);

  async function openReview(data,stamp,nodeOp,extra) {
    const {nodes,approval}=scriptReview(data);
    const {workflowRevision}=approval;
    if (workflowRevision!==extra.workflowRevision) {
      const [updated,graph]=await Promise.all([loadList(pickedId),readTopology(request,project,session,pickedId)]);
      if (stamp!==revision.current) return;
      if (updated?.workflowRevision!==workflowRevision || graph?.workflowRevision!==workflowRevision)
        throw Error("流程已变化，请核对最新进度后重新运行。");
      setTopology(graph);
      setRecovery(null);
    }
    setReview({nodes,approval,nodeOp,stamp,extra:{...extra,workflowRevision}});
  }

  function answerReview(approved,selected=[]) {
    if (review.stamp!==revision.current || pending.current) return;
    if (approved) {
      const programApproval=selected.length?{...review.approval,recoverInterrupted:selected}:review.approval;
      return runNodeOp("",review.nodeOp,{...review.extra,programApproval});
    }
    ++revision.current;
    setReview(null);
  }

  async function runNodeOp(nodeId, nodeOp, extra = {}) {
    if (protectedOutputs && ["run","resume_workflow","run_next_wave"].includes(nodeOp)) return;
    if (!project?.id || !pickedId || !request || pending.current || (!writable && nodeOp!=="inspect")) return;
    const stamp=++revision.current;
    pending.current=true;
    setReview(null);
    executing.current=extra.executeNow===true || ["run","resume_workflow","run_next_wave"].includes(nodeOp);
    setBusy(true);
    try {
      setError("");
      const res = await request("lab-resources", {
        project: project.id,
        op: "r18-front",
        args: {
          action: "workflow-node",
          workflowId: pickedId,
          chat: session?.id || "",
          node: nodeId,
          nodeOp,
          ...(extra || {}),
        },
      });
      if (stamp!==revision.current) return;
      executing.current=false;
      if (res?.ok===false && res.programReview) {
        const direct=["resume_workflow","run_next_wave"].includes(nodeOp);
        if (!direct && res.programReview.continuation!=="resume_workflow")
          throw Error("未确认后续操作，请刷新流程后重试。");
        // The gate or edit has already committed. Recheck the new revision and
        // resume only the workflow, never the node action or its overrides.
        await openReview(res.programReview,stamp,direct?nodeOp:"resume_workflow",direct?extra:{});
        return;
      }
      if (res?.ok===false || (!res?.node && res?.ok!==true)) throw Error("未确认节点操作，请核对流程后重试。");
      if (res?.topology) setTopology(res.topology);
      if (nodeOp==="recover_checkpoint") {
        if (!res?.recovery || !Array.isArray(res.recovery.restored)) throw Error("未确认恢复结果，请刷新进度。");
        setRecovery(res.recovery);
      } else if (nodeOp!=="inspect") setRecovery(null);
      if (nodeOp === "inspect" && res?.node) setInspected(res.node);
      if (nodeOp!=="inspect") await loadList(pickedId);
      return stamp===revision.current;
    } catch (err) {
      if (stamp===revision.current && err?.code==="experiment_protected") {
        setTopology(prev=>({...prev,outputProtection:{blocked:true,paths:[]}}));
        setError("已阻止可能覆盖原实验文件的运行，请刷新流程后重新核对。");
      } else if (stamp===revision.current) setError(err?.message || "执行工作流节点操作失败");
    } finally {
      if (stamp===revision.current) {executing.current=false;pending.current=false;setBusy(false);}
    }
  }

  async function checkEvidence(save, includeImpact=false) {
    if (pending.current || !curWf?.workflowRevision || curWf.id!==pickedId) return;
    const workflowRevision=curWf.workflowRevision;
    const stamp=++revision.current;
    pending.current=true;
    setBusy(true);
    setError("");
    try {
      const graph=await readTopology(request,project,session,pickedId,{verifyFiles:true,workflowRevision,...(includeImpact?{includeImpact}:{})});
      if (stamp!==revision.current) return;
      const data=currentEvidence(graph,pickedId,workflowRevision);
      if (!data) throw Error("流程版本不符或回执不完整，请刷新流程。");
      setTopology(graph);
      if (includeImpact && !data.dependencyNotice && !sameInspection(data,graph.impact))
        setError("缺少可核实的执行或关联记录，请确认原始会话与流程版本。");
      if (save && data.status==="verified") {
        const blob=new Blob([JSON.stringify(data,null,2)+"\n"],{type:"application/json"});
        if (!downloads.enqueueExport(pickedId+"-evidence.json",blob,"application/json"))
          throw Error("无法加入下载队列，请重新导出。");
      }
    } catch(err) {
      if (stamp===revision.current) {
        setTopology(prev=>prev && {...prev,evidence:null});
        setError(err?.message || "核对流程失败");
      }
    } finally {
      if (stamp===revision.current) {pending.current=false;setBusy(false);}
    }
  }

  async function submitNodeEditor(e) {
    e.preventDefault();
    if (!nodeEditor || !pickedId) return;
    let parsedArgs = {};
    try {
      parsedArgs = nodeEditor.argsText?.trim() ? JSON.parse(nodeEditor.argsText) : {};
    } catch {
      setError("节点参数须为合法 JSON 对象");
      return;
    }
    const spec = {
      id: nodeEditor.id.trim(),
      title: nodeEditor.title.trim(),
      after: nodeEditor.afterText
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean),
      tool: nodeEditor.tool.trim() || "sciauto_run_python",
      args: parsedArgs,
      writeScope: nodeEditor.scopeText
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean),
      requiresHumanApproval: Boolean(nodeEditor.requiresHumanApproval),
    };
    const saved=await runNodeOp(spec.id,nodeEditor.mode==="edit"?"update_node":"add_node",{nodeSpec:spec});
    if (saved) setNodeEditor(null,nodeEditor);
  }

  const unknown=unsettled.includes("effect_unknown") || topology?.nodes?.some(node=>node.status==="effect_unknown");
  const canRun = !review && writable && pickedId && curWf?.id === pickedId && curWf.status !== "complete" && !unknown &&
    (!recovering || recovery?.state==="review");
  const checkpoint=curWf?.workflowRevision ? {workflowRevision:curWf.workflowRevision} : {};
  const evidence=currentEvidence(topology,pickedId,curWf?.workflowRevision);
  const changedNodes=reviewNodes(evidence,topology?.impact) ?? evidence?.changedNodes ?? [];
  const needsRestore=topology?.lastVersion?.status==="pending" &&
    topology.lastVersion.workflowRevision===curWf?.workflowRevision;
  const recompute=useRecompute({request,project,session,writable,workflow:curWf?.id===pickedId?curWf:null,
    graph:topology,evidence:changedNodes.length?evidence:null,downloads,revision,pending,busy,setBusy,setError,setTopology});
  return h(
    "section",
    { "data-inline-dag-panel": "true", "aria-busy":busy, className: "sciauto-rail-card space-y-2 text-xs" },
    h(
      "div",
      { className: "flex flex-wrap items-center justify-between gap-2" },
      h("strong", { className: "font-semibold text-foreground" }, workflows.length ? `任务流程 (${workflows.length})` : "流程图"),
      curWf?.totalCount>0 && Number.isInteger(curWf.doneCount) &&
        h("span",{className:"text-muted-foreground tabular-nums"},(changedNodes.length ? "已执行 " : "已完成 ")+curWf.doneCount+"/"+curWf.totalCount+" 个节点"),
      h(
        "div",
        { className: "flex min-w-0 max-w-full flex-wrap items-center gap-1" },
        workflows.length > 1 &&
          h(
            StudioSelect,
            {
              "aria-label": "选择实验工作流",
              style:{maxWidth:"100%",minWidth:0},
              value: pickedId,
              onChange: (e) => setPickedId(e.target.value),
              className: "rounded-lg border bg-background px-2 py-0.5 font-mono text-[11px]",
            },
            workflows.map((w) => h("option", { key: w.id, value: w.id }, workflowLabel(w))),
          ),
        !review && !recompute.reviewing && !needsRestore && !variantBusy && writable &&
          pickedId &&
          h(
            Button,
            {
              size: "sm",
              variant: "outline",
              onClick: () =>
                setNodeEditor(
                  nodeEditor
                    ? null
                    : {
                        mode: "add",
                        id: `step_${(topology?.nodes?.length || 2) + 1}`,
                        title: "",
                        afterText: topology?.nodes?.at(-1)?.id || "",
                        tool: "sciauto_run_python",
                        argsText: '{"code": "print(\'ready\')"}',
                        scopeText: "",
                        requiresHumanApproval: true,
                      },
                ),
            },
            nodeEditor ? "收起节点表单" : "+ 新增节点",
          ),
        !review && recovering && !canRun && !live && !executing.current &&
          h(Button, { size: "sm", variant: "outline", disabled: busy,
            onClick: () => runNodeOp("", "recover_checkpoint", {workflowRevision:recovering}) }, busy ? "正在核对进度…" : "刷新进度"),
        canRun && !live && !executing.current && curWf.status==="ready" && checkpoint.workflowRevision && curWf.pendingNodes?.length>1 &&
          h(Button, {size:"sm", variant:"outline", disabled:busy || protectedOutputs || variantBusy, title:"执行当前可并行的一批步骤，保存进度后暂停",
            onClick:()=>runNodeOp("", "run_next_wave", checkpoint)}, "仅运行一批"),
        (executing.current || canRun) &&
          h(Button, { size: "sm", variant: "secondary", disabled: busy || live || protectedOutputs || variantBusy, onClick: () => runNodeOp("", "resume_workflow", checkpoint) },
            executing.current || live ? "执行中…" : "▶ 运行就绪步骤"),
      ),
    ),
    canRun && protectedOutputs && h(OutputProtection,{value:topology.outputProtection}),
    canRun && !busy && !live && !problem && !nodeEditor && !needsRestore && !recompute.reviewing &&
      h(ExperimentReuse,{project,session,request,workflow:curWf,graph:topology,pending,downloads,variantBusy,setVariantBusy}),
    h(ExperimentHistory,{store:history,project,session,request,writable,workflow:curWf,graph:topology,loadList,
      blocked:Boolean(busy || variantBusy || review || recompute.reviewing || problem)}),
    !recompute.reviewing && curWf?.status==="complete" && curWf.id===pickedId && curWf.workflowRevision && topology?.status==="complete" &&
      h(EvidenceStatus,{data:evidence,changedNodes,busy,onCheck:checkEvidence,
        canInspect:!!session?.id && (!curWf.chatId || curWf.chatId===session.id),
        canExport:typeof downloads?.enqueueExport==="function"}),
    !busy && !recompute.reviewing && h(ResultLinks,{data:evidence,impact:topology?.impact}),
    !review && recompute.panel,
    review && writable && h(ProgramReview,{key:review.approval.reviewId,review,cancel:()=>answerReview(false),
      confirm:selected=>answerReview(true,selected)}),
    progressError && h("p",{role:"status",className:"text-[11px] text-muted-foreground"},progressError),
    ((recovery && !live) || unknown) && h("p", {role:"status", className:"text-[11px] text-muted-foreground"}, recoveryNotice(recovery,unknown)),
    canRun && curWf.hasCompletedOutputs &&
      h("p", { className: "text-[11px] text-muted-foreground" }, "运行时会重新生成已变更的输出文件，可能覆盖手动修改。请先备份。"),
    curWf?.objective && h("p", { className: "text-[11px] text-muted-foreground" }, curWf.objective),
    error && h("p", { role: "alert", className: "text-destructive" }, error),
    problem && h(Button,{size:"sm",variant:"outline",onClick:retry},"刷新清单"),
    !review && !recompute.reviewing && !needsRestore && writable && nodeEditor &&
      h(
        "form",
        { onSubmit: submitNodeEditor, className: "space-y-2 rounded-xl border bg-background/80 p-2.5" },
        h("strong", { className: "block text-foreground" }, nodeEditor.mode === "edit" ? `编辑节点 ${nodeEditor.id}` : "新增实验工作流节点"),
        h(
          "div",
          { className: "grid grid-cols-2 gap-2" },
          h("input", {
            "aria-label": "节点标识",
            required: true,
            disabled: nodeEditor.mode === "edit",
            placeholder: "节点 ID (如 pilot_check)",
            value: nodeEditor.id,
            onChange: (e) => setNodeEditor({ ...nodeEditor, id: e.target.value }),
            className: "font-mono text-xs",
          }),
          h("input", {
            "aria-label": "节点标题",
            required: true,
            placeholder: "步骤名称 (如 验证子集方差)",
            value: nodeEditor.title,
            onChange: (e) => setNodeEditor({ ...nodeEditor, title: e.target.value }),
            className: "text-xs",
          }),
        ),
        h(
          "div",
          { className: "grid grid-cols-2 gap-2" },
          h("input", {
            "aria-label": "前置依赖节点",
            placeholder: "依赖节点 ID（逗号分隔）",
            value: nodeEditor.afterText,
            onChange: (e) => setNodeEditor({ ...nodeEditor, afterText: e.target.value }),
            className: "font-mono text-xs",
          }),
          h("input", {
            "aria-label": "写入范围路径",
            placeholder: "输出文件路径（逗号分隔，防写冲突）",
            value: nodeEditor.scopeText,
            onChange: (e) => setNodeEditor({ ...nodeEditor, scopeText: e.target.value }),
            className: "font-mono text-xs",
          }),
        ),
        h("textarea", {
          "aria-label": "节点工具参数 JSON",
          rows: 2,
          value: nodeEditor.argsText,
          onChange: (e) => setNodeEditor({ ...nodeEditor, argsText: e.target.value }),
          className: "w-full font-mono text-[11px]",
        }),
        h(
          "div",
          { className: "flex flex-wrap items-center justify-between gap-2" },
          h(
            "label",
            { className: "inline-flex items-center gap-1.5 cursor-pointer" },
            h("input", {
              type: "checkbox",
              checked: Boolean(nodeEditor.requiresHumanApproval),
              onChange: (e) => setNodeEditor({ ...nodeEditor, requiresHumanApproval: e.target.checked }),
            }),
            "执行此节点前暂停并等待人工确认（关键节点断点）",
          ),
          h("div", { className: "flex gap-1" }, h(Button, { type: "submit", size: "sm", disabled:busy,variant: "default" }, "保存节点")),
        ),
      ),
    !problem && !workflows.length &&
      !nodeEditor &&
      h(
        "div",
        { className: "sciauto-empty-graphic" },
        h(
          "svg",
          { xmlns: "http://www.w3.org/2000/svg", viewBox: "0 0 220 56", fill: "none", className: "h-12 w-full", "aria-hidden": "true" },
          h("rect", { x: 18, y: 16, width: 48, height: 24, rx: 6, stroke: "var(--accent-emerald)", strokeWidth: 1.5 }),
          h("path", { d: "M66 28H92", stroke: "var(--accent-sky)", strokeWidth: 1.6, strokeDasharray: "4 3", className: "sciauto-flow-edge" }),
          h("circle", { cx: 110, cy: 28, r: 12, stroke: "var(--accent-amber)", strokeWidth: 1.6 }),
          h("circle", { cx: 110, cy: 28, r: 4, fill: "var(--accent-amber)", className: "sciauto-node-pulse" }),
          h("path", { d: "M122 28H152", stroke: "var(--border)", strokeWidth: 1.5, strokeDasharray: "4 3" }),
          h("rect", { x: 152, y: 16, width: 50, height: 24, rx: 6, stroke: "var(--border)", strokeWidth: 1.5 }),
        ),
        h("span", { className: "text-[11px] text-muted-foreground" }, "暂无流程"),
      ),
    topology && !recompute.reviewing && h(DagTopologyGraph, { topology, changedNodes, writable:writable && !review && !needsRestore && !variantBusy, onNodeAction: runNodeOp,
      workflowRevision:topology.workflowRevision || curWf?.workflowRevision }),
    !review && !recompute.reviewing && inspected &&
      h(
        "div",
        { className: "space-y-1.5 rounded-xl border bg-background/80 p-2.5 text-[11px]" },
        h(
          "div",
          { className: "flex items-center justify-between" },
          h("strong", { className: "font-mono text-foreground" }, `节点详情 · ${inspected.id} (${inspected.title})`),
          h(
            "div",
            { className: "flex items-center gap-1" },
            writable &&
              h(
                Button,
                {
                  size: "sm",
                  variant: "outline",
                  onClick: () =>
                    setNodeEditor({
                      mode: "edit",
                      id: inspected.id,
                      title: inspected.title || inspected.id,
                      afterText: (inspected.after || []).join(", "),
                      tool: inspected.tool || "sciauto_run_python",
                      argsText: JSON.stringify(inspected.args || {}, null, 2),
                      scopeText: (inspected.writeScope || []).join(", "),
                      requiresHumanApproval: Boolean(inspected.requiresHumanApproval),
                    }),
                },
                "编辑此节点",
              ),
            writable &&
              (topology?.nodes?.length || 0) > 2 &&
              h(Button, { size: "sm", variant: "ghost", onClick: async () => {if(await runNodeOp(inspected.id,"delete_node"))setInspected(null);} }, "删除"),
            h(Button, { size: "sm", variant: "ghost", onClick: () => setInspected(null) }, "收起"),
          ),
        ),
        inspected.attempts?.length > 0 &&
          h(
            "details",
            { className: "sciauto-disclosure" },
            h("summary", null, "节点执行记录（最近 100 条）"),
            h(
              "ol",
              { className: "mt-1.5 space-y-1 font-mono text-[10px] text-muted-foreground" },
              inspected.attempts.map((a) =>
                h("li", { key: a.sequence }, [a.kind, "代次 " + a.generation, "尝试 " + a.attempt, a.owner, a.externalJob, a.effect, a.reason].filter(Boolean).join(" · ")),
              ),
            ),
          ),
        inspected.receipt && h("div",{className:"break-all text-muted-foreground"},
          h("p",null,"操作 "+inspected.receipt.operationId+" · 尝试 "+(inspected.receipt.attempt ?? "待核")),
          h("p",null,"持有者 "+(inspected.receipt.owner || "待核")+" · 外部作业 "+(inspected.receipt.jobId || "无")),
          h("p",null,inspected.receipt.error || inspected.receipt.effectState || inspected.status)),
        h("p", { className: "text-muted-foreground" }, `调用工具：${inspected.tool || "未绑定"} · 历史快照：${inspected.historicalCount || 0} 份`),
      ),
  );
}
