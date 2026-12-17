// Pure-MIT Antigravity 2.0-inspired Live Execution HUD (Steps k/N Checklist + Pulsing Focus),
// Comprehensive Tool-Name Humanizer (eliminating raw sciauto_* snake_case), and 4-Card Context Rail.
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import * as iconsMod from "./sciauto-icons.js";
import { rulePanelKey, ruleSource, useRules } from "../open_shell/store/rule-editor.js";

const React = react(),
  h = React.createElement;

const NullSvg = () => null;
const CheckSvg = iconsMod.CheckSvg || NullSvg;
const ChevronDownSvg = iconsMod.ChevronDownSvg || NullSvg;
const ChevronRightSvg = iconsMod.ChevronRightSvg || NullSvg;
const PlusSvg = iconsMod.PlusSvg || NullSvg;
const SparklesSvg = iconsMod.SparklesSvg || NullSvg;

export const TOOL_HUMAN_LABELS = {
  sciauto_list_files: "浏览工程目录",
  sciauto_read_file: "读取工程文件",
  sciauto_write_file: "写入工程文件",
  sciauto_edit_file: "修订工程文件",
  sciauto_run_python: "执行 Python 科研计算",
  sciauto_run_r: "执行 R 统计计算",
  sciauto_run_command: "运行受控终端命令",
  sciauto_notebook_cell: "运行 Notebook 单元",
  sciauto_persistent_notebook_cell: "运行持久 Jupyter 内核单元",
  sciauto_column_notebook: "分析数据列统计",
  sciauto_csv_summary: "汇总表格统计量",
  sciauto_literature_search: "检索学术文献数据库",
  sciauto_literature_read: "研读开放获取文献全文",
  sciauto_literature_ingest: "导入文献至引文书架",
  sciauto_verify_references: "逐条核验参考文献与 DOI",
  sciauto_compile_manuscript: "编译学术文稿 PDF",
  sciauto_humanize_prose: "精修学术表达语感",
  sciauto_peer_review_response: "起草审稿意见逐点回复",
  sciauto_delegate_subagent: "委派专职子智能体",
  sciauto_delegate_parallel: "并行调度异构评审智能体",
  sciauto_harness_manage: "更新科研阶段计划与验收",
  sciauto_excel_precision_audit: "核查表格数值精度与公式",
  sciauto_drawio_diagram: "生成可编辑科研架构图",
  sciauto_panel_redraw: "按框选批注重绘科研图件",
  sciauto_idea_challenger: "选题查新与反证检验",
  sciauto_specialist_review: "专家视角联合审查",
  sciauto_export_repro_bundle: "导出可复现证据压缩包",
  sciauto_rigor_repro_audit: "执行仓库可复现性审计",
  sciauto_export_ppt: "导出可编辑学术汇报课件",
  sciauto_export_patent: "导出发明专利技术交底书",
  sciauto_zotero_sync: "同步本机 Zotero 文献库",
  sciauto_publication_figure_kit: "生成刊物级科研图表",
  sciauto_biomed_registry_query: "检索生物医学注册数据库",
  sciauto_paper2agent: "论文与代码转可执行工具",
  sciauto_quality_gate: "运行代码质量与测试门禁",
  sciauto_plan_update: "更新当前研究步骤清单",
  sciauto_memory_store: "记录受监督科研记忆",
  sciauto_memory_recall: "检索工程科研记忆",
  sciauto_handoff_pack: "生成 Process.md 交接文档",
  sciauto_browser_research: "提取学术网页结构化信息",
  sciauto_activate_toolpack: "按需装载专业工具包",
  sciauto_ask_question: "征询研究者决策选项",
  sciauto_search_attachment_chunks: "分块检索大型科研附件",
  sciauto_read_attachment: "读取所附科研文件",
  sciauto_mcp_summary: "调用科研连接器",
  sciauto_science_inspect: "解析科学数据切片",
  sciauto_send_artifact: "发送阶段版本产物",
  sciauto_open_artifact: "打开阶段版本产物",
  sciauto_artifact_feedback: "提交产物审阅反馈",
  bound_scientific_cli: "执行受控科研命令行工具",
};

export function humanizeToolName(rawName = "", fallbackLabel = "") {
  const candidate = String(fallbackLabel || "").trim();
  if (candidate && !candidate.includes("sciauto_") && !candidate.startsWith("mcp__") && !candidate.startsWith("p2a_")) {
    return candidate;
  }
  const key = String(rawName || candidate || "").trim();
  if (!key) return "执行研究步骤";
  if (TOOL_HUMAN_LABELS[key]) return TOOL_HUMAN_LABELS[key];
  let replaced = key;
  for (const [k, lbl] of Object.entries(TOOL_HUMAN_LABELS)) {
    if (replaced.includes(k)) replaced = replaced.replaceAll(k, lbl);
  }
  if (replaced !== key && !replaced.includes("sciauto_")) return replaced;
  if (replaced.startsWith("mcp__")) {
    return `调用连接器 · ${replaced.slice(5).replaceAll("__", " / ").replaceAll("_", " ")}`;
  }
  if (replaced.startsWith("p2a_")) {
    return `论文工具 · ${replaced.slice(4).replaceAll("_", " ")}`;
  }
  if (replaced.includes("sciauto_")) {
    replaced = replaced.replace(/sciauto_([a-z0-9_]+)/gi, (_m, rest) => `执行科研操作 · ${rest.replaceAll("_", " ")}`);
  }
  return replaced;
}

const STEP_BADGE_LABELS = {
  done: "已完成",
  completed: "已完成",
  verified: "已核验",
  in_progress: "进行中",
  running: "进行中",
  pending_review: "待确认",
  blocked: "受阻",
  todo: "待执行",
  pending: "待执行",
};

export function LiveExecutionHud({
  preview = null,
  planSteps = [],
  tools = [],
  streaming = false,
  defaultExpanded = false,
}) {
  const [expanded, setExpanded] = React.useState(() => Boolean(defaultExpanded || planSteps.length > 0));
  const steps = Array.isArray(planSteps) ? planSteps : [];
  const toolList = Array.isArray(tools) ? tools : [];

  if (!preview && steps.length === 0 && toolList.length === 0) return null;

  const doneSteps = steps.filter((s) => ["done", "completed", "verified"].includes(s?.status)).length;
  const totalSteps = steps.length || Number(preview?.maxSteps || preview?.stepTotal || toolList.length || 0);
  const currentStep =
    steps.length > 0
      ? Math.min(totalSteps, doneSteps + (steps.some((s) => ["in_progress", "running"].includes(s?.status)) ? 1 : 0))
      : Number(preview?.step || preview?.stepIndex || toolList.length || 1);

  const rawFocus =
    preview?.focus ||
    preview?.toolLabel ||
    preview?.activeTool ||
    steps.find((s) => ["in_progress", "running"].includes(s?.status))?.title ||
    (toolList.length ? toolList[toolList.length - 1]?.summary || toolList[toolList.length - 1]?.name : "") ||
    (streaming ? "正在综合研究证据与推理…" : "已完成当前阶段执行");
  const focusPhrase = humanizeToolName(rawFocus);
  const elapsedSec =
    preview?.elapsedMs != null && Number.isFinite(Number(preview.elapsedMs))
      ? `${(Number(preview.elapsedMs) / 1000).toFixed(1)}s`
      : "";

  return h(
    "section",
    {
      "data-antigravity-hud": "true",
      "data-live-step-focus": "true",
      "data-streaming": String(Boolean(streaming)),
      role: "status",
      className: "sciauto-hud-card",
    },
    h(
      "div",
      { className: "sciauto-hud-top" },
      h(
        "button",
        {
          type: "button",
          "data-hud-toggle": "true",
          "aria-expanded": expanded,
          onClick: () => setExpanded((v) => !v),
          className: "sciauto-hud-focus-btn",
        },
        h("span", { className: "sciauto-hud-pulse" }),
        totalSteps > 0 && h("code", { className: "sciauto-hud-step-pill" }, `${currentStep} / ${totalSteps}`),
        h("span", { className: "sciauto-hud-focus-text truncate" }, focusPhrase),
        (steps.length > 0 || toolList.length > 0) &&
          (expanded ? h(ChevronDownSvg, { className: "size-3 shrink-0" }) : h(ChevronRightSvg, { className: "size-3 shrink-0" })),
      ),
      elapsedSec && h("code", { className: "sciauto-hud-elapsed" }, elapsedSec),
    ),
    expanded &&
      (steps.length > 0 || toolList.length > 0) &&
      h(
        "div",
        { "data-hud-steps-list": "true", className: "sciauto-hud-body" },
        steps.length > 0 &&
          h(
            "ul",
            { className: "sciauto-hud-checklist" },
            steps.map((st, idx) => {
              const isDone = ["done", "completed", "verified"].includes(st.status);
              const isRun = ["in_progress", "running"].includes(st.status);
              return h(
                "li",
                { key: st.id || idx, "data-hud-step-status": st.status || "todo", className: "sciauto-hud-step-row" },
                h("span", { className: "sciauto-hud-check-glyph" }, isDone ? "✓" : isRun ? "◉" : "○"),
                h("span", { className: "sciauto-hud-step-title truncate" }, humanizeToolName(st.title || `步骤 ${idx + 1}`)),
                h("span", { className: "sciauto-hud-step-tag" }, STEP_BADGE_LABELS[st.status] || "待执行"),
              );
            }),
          ),
        toolList.length > 0 &&
          h(
            "div",
            { className: "sciauto-hud-tools-row" },
            toolList.map((t, ti) =>
              h(
                "span",
                { key: t.id || ti, className: "sciauto-hud-tool-chip" },
                humanizeToolName(t.name, t.summary || t.label),
                t.duration ? ` · ${t.duration}` : "",
              ),
            ),
          ),
      ),
  );
}

function canEditProjectRules({writable,project,persona,request}) {
  return !!(writable && project?.id && !project.personal && project.role!=="reader" && request
    && persona?.projectInstruction?.canWrite !== false);
}

function ruleSources(persona) {
  const sources = Array.isArray(persona?.hits) ? persona.hits : persona?.layers;
  if (!Array.isArray(sources) || !sources.length) return null;
  return h("div",{className:"sciauto-hud-tools-row"},
    sources.map((item,index)=>h("span",{key:item.path || index, title:ruleSource(item),
      className:"sciauto-hud-tool-chip max-w-full"},
      h("span",{className:"truncate"},(item.path || item.scope)+(item.active===false ? " (未启用)" : "")))));
}

function ruleEditForm(rules, close) {
  const disabled = rules.busy || !rules.editable;
  async function save() {
    if (await rules.save()) close();
  }
  return h("div",{className:"sciauto-hud-rail-edit"},
    h("p",{className:"sciauto-hud-rail-hint"},"仅写入 .sciauto/AGENTS.md"),
    h("textarea",{"aria-label":"编辑工程级规则指令",rows:4,value:rules.content,
      disabled,onChange:e=>rules.change(e.target.value),
      placeholder:"输入跨会话共享的学科规范与统计口径…",className:"sciauto-hud-rail-input"}),
    h("div",{className:"flex flex-wrap gap-1"},
      rules.dirty && h(Button,{size:"sm",variant:"ghost",disabled:rules.busy,
        onClick:()=>rules.read(true)},"放弃草稿并重读"),
      h(Button,{size:"sm",variant:"default",disabled:disabled || !rules.dirty,
        onClick:save},"保存规则")));
}

function ruleCardHeader(rules, open, toggle) {
  return h("div",{className:"sciauto-hud-rail-head"},
    h("strong",null,"人格与规则"),
    rules.hasDraft && h("span",{role:"status",className:"sciauto-hud-rail-hint"},"未保存"),
    toggle && h(Button,{size:"sm",variant:"ghost",disabled:rules.busy,onClick:toggle},
      open ? "收起" : "修订指令"));
}

function ruleNotice(banner) {
  return banner && h("p",{role:banner.tone==="error"?"alert":"status",className:"sciauto-hud-rail-hint"},
    banner.text);
}

function ProjectRuleCard(props) {
  const canEdit = canEditProjectRules(props);
  const rules = useRules({...props,writable:canEdit},"project-instructions",{project:props.project?.id},true);
  const [open, setOpen] = React.useState(false);
  async function toggle() {
    if (open) setOpen(false);
    else if (rules.dirty || await rules.read()) setOpen(true);
  }
  return h("article", {"data-rail-card":"rules",className:"sciauto-rail-card"},
    ruleCardHeader(rules, open, canEdit ? toggle : null),
    ruleSources(props.persona),
    ruleNotice(rules.banner),
    open && canEdit && rules.version && ruleEditForm(rules,()=>setOpen(false)));
}

function hypothesisSummary(proposal) {
  const outcome = { tested: "登记人工意见", supported: "支持→已核观测", falsified: "证伪→阴性账本" };
  const sources = proposal.provenance || {};
  const files = [sources.file_line, ...Object.keys(sources.data_sha256 || {})].flat().filter(Boolean);
  return [outcome[proposal.proposedOutcome] || "待核验", proposal.memoryTitle || proposal.title,
    ...files, proposal.evidenceNote].filter(Boolean).join(" · ");
}

export function OpenContextFourCardRail({
  project,
  session,
  railSnap = null,
  writable = true,
  request,
  onMutated,
  windowDrafts,
}) {
  const [newStep, setNewStep] = React.useState("");
  const [openLaneId, setOpenLaneId] = React.useState("");
  const [reviewError, setReviewError] = React.useState("");
  const [busy, setBusy] = React.useState(false);

  const plan = railSnap?.plan || { steps: [], summary: { total: 0, completed: 0 }, revision: 0 };
  const steps = Array.isArray(plan.steps) ? plan.steps : [];
  const memory = railSnap?.memory;
  const entries = memory?.proposals ?? memory?.fabric?.proposed;
  const proposals = memory?.hypothesisProposals;
  const memProposals = [
    ...(Array.isArray(entries) ? entries : []),
    ...(Array.isArray(proposals) ? proposals : []).map(prop => ({
      ...prop, id: prop.proposalId || prop.id, title: hypothesisSummary(prop),
    })),
  ];
  const lanes = Array.isArray(railSnap?.agents?.lanes)
    ? railSnap.agents.lanes
    : Array.isArray(session?.delegates)
      ? session.delegates
      : [];

  async function addPlanStep(ev) {
    ev?.preventDefault?.();
    if (!newStep.trim() || !project?.id || !session?.id || typeof request !== "function" || busy) return;
    setBusy(true);
    try {
      await request("lab-resources", {
        project: project.id,
        op: "r14-context-rail",
        args: {
          action: "plan-save",
          chat: session.id,
          expectedRevision: Number(plan.revision || 0),
          steps: [...steps, { id: `step_${steps.length + 1}`, title: newStep.trim(), status: "todo" }],
        },
      });
      setNewStep("");
      onMutated?.();
    } finally {
      setBusy(false);
    }
  }

  async function decideMemProposal(prop, decision) {
    if (!project?.id || typeof request !== "function" || busy) return;
    setReviewError("");
    setBusy(true);
    try {
      await request("mission-control", {
        project: project.id,
        op: "resolve-inbox",
        args: {
          itemId: `inbox:${prop.memoryId ? "hyp_prop" : "mem_entry"}:${project.id}:${prop.id}`,
          decision,
          projectId: project.id,
          memoryId: prop.memoryId ? "" : prop.id,
          memoryRevision: prop.revision,
          proposalId: prop.memoryId ? prop.id : "",
        },
      });
      onMutated?.();
    } catch (error) {
      setReviewError(error?.message || "记忆提案审阅失败，请刷新后核对");
    } finally {
      setBusy(false);
    }
  }

  return h(
    "div",
    { "data-four-card-context-rail": "true", className: "sciauto-hud-rail-stack" },
    /* Card 1: 计划 (Live Plan) */
    h(
      "article",
      { "data-rail-card": "plan", className: "sciauto-rail-card" },
      h(
        "div",
        { className: "sciauto-hud-rail-head" },
        h("strong", null, "计划"),
        h("code", { className: "sciauto-hud-step-pill" }, `${steps.filter((s) => s.status === "completed" || s.status === "done").length} / ${steps.length}`),
      ),
      steps.length > 0
        ? h(
            "ul",
            { className: "sciauto-hud-checklist" },
            steps.map((s, idx) =>
              h(
                "li",
                { key: s.id || idx, className: "sciauto-hud-step-row" },
                h("span", { className: "sciauto-hud-check-glyph" }, s.status === "completed" || s.status === "done" ? "✓" : s.status === "in_progress" ? "◉" : "○"),
                h("span", { className: "sciauto-hud-step-title truncate" }, humanizeToolName(s.title)),
              ),
            ),
          )
        : h("p", { className: "sciauto-hud-rail-hint" }, "按阶段维护研究步骤与人工审阅门禁"),
      writable &&
        session?.id &&
        h(
          "form",
          { onSubmit: addPlanStep, className: "sciauto-hud-inline-form" },
          h("input", {
            "aria-label": "新增研究步骤",
            value: newStep,
            onChange: (e) => setNewStep(e.target.value),
            placeholder: "新增步骤…",
            className: "sciauto-hud-rail-input",
          }),
          h(Button, { type: "submit", size: "sm", variant: "secondary", disabled: busy || !newStep.trim() }, h(PlusSvg, { className: "size-3.5" })),
        ),
    ),

    /* Card 2: 人格与规则 (AGENTS.md & Instruction Hierarchy) */
    h(ProjectRuleCard, {
      key: rulePanelKey({windowDrafts, project, session, writable}),
      project, session, writable, request, onMutated, windowDrafts, persona:railSnap?.persona,
    }),

    /* Card 3: 受监督记忆 (Supervised Memory Proposals) */
    h(
      "article",
      { "data-rail-card": "memory", className: "sciauto-rail-card" },
      h(
        "div",
        { className: "sciauto-hud-rail-head" },
        h("strong", null, "受监督记忆"),
        h("code", { className: "sciauto-hud-step-pill" }, `${memProposals.length} 待审`),
      ),
      reviewError && h("p", { role: "alert", className: "text-xs" }, reviewError),
      memProposals.length === 0
        ? h("p", { className: "sciauto-hud-rail-hint" }, "当前无待审记忆提案，阴性结论与标定常数已受出处保护。")
        : h(
            "ul",
            { className: "sciauto-hud-checklist" },
            memProposals.slice(0, 4).map((mp) =>
              h(
                "li",
                { key: mp.id, className: "sciauto-hud-step-row" },
                h("span", { className: mp.memoryId ? "min-w-0 flex-1 break-all" : "sciauto-hud-step-title truncate" }, mp.title || mp.id),
                writable &&
                  h(
                    "span",
                    { className: "sciauto-hud-tools-row" },
                    mp.needsClassification
                      ? h("span", { className: "sciauto-hud-rail-hint" }, "请在记忆面板核对分类")
                      : h(Button, { size: "sm", variant: "secondary", disabled: busy, onClick: () => decideMemProposal(mp, "approve") }, h(CheckSvg, { className: "size-3" }), "采纳"),
                    h(Button, { size: "sm", variant: "ghost", disabled: busy, onClick: () => decideMemProposal(mp, "reject") }, "驳回"),
                  ),
              ),
            ),
          ),
    ),

    /* Card 4: 智能体泳道 (Subagent Swimlanes & Transcript Drawer) */
    h(
      "article",
      { "data-rail-card": "agents", className: "sciauto-rail-card" },
      h(
        "div",
        { className: "sciauto-hud-rail-head" },
        h("strong", null, "智能体泳道"),
        h("code", { className: "sciauto-hud-step-pill" }, `${lanes.length} 活跃`),
      ),
      lanes.length === 0
        ? h("p", { className: "sciauto-hud-rail-hint" }, "在输入框输入 @agent: 可点名委派文献、方法或统计复核角色。")
        : h(
            "ul",
            { className: "sciauto-hud-checklist" },
            lanes.map((ln, idx) => {
              const lid = ln.id || `lane_${idx}`;
              const isOpen = openLaneId === lid;
              return h(
                "li",
                { key: lid, className: "sciauto-hud-lane-item" },
                h(
                  "button",
                  {
                    type: "button",
                    onClick: () => setOpenLaneId(isOpen ? "" : lid),
                    className: "sciauto-hud-focus-btn",
                  },
                  h(SparklesSvg, { className: "size-3 shrink-0" }),
                  h("span", { className: "sciauto-hud-step-title truncate" }, ln.role || ln.title || lid),
                  h("span", { className: "sciauto-hud-step-tag" }, ln.status || "ready"),
                ),
                isOpen && ln.summary && h("p", { className: "sciauto-hud-rail-hint" }, humanizeToolName(ln.summary)),
              );
            }),
          ),
    ),
  );
}
