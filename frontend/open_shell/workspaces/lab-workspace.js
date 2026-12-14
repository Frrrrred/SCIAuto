// Primary Workspace 2: Wide Studio Bento Lab — Parallel DAG Topology, Blind Vault & Computational Suites.
import { n as react, ErrorBoundary } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { DagTopologyGraph, InlineWorkflowsPanel } from "./sciauto-dag-workflow.js";
import { SwimlaneSvg, ShieldCheckSvg, SparklesSvg, TerminalSvg, BookSvg, PlusSvg, CloseXSvg, PlaySvg, StopSvg } from "./sciauto-icons.js";
import { WorkspaceHeader, AccessibleTabs } from "../components/tabs.js";
import { BlindVaultCard } from "../gates/blind-vault-gate.js";
import { LabHarnessSuitePanel, Paper2AgentWorkshopPanel, InteractiveNotebookAndCleanSuite } from "../workspaces/lab-suite.js";
import { LabResourceCatalogPanel } from "../components/git-and-tickets-open.js";
import { ProjectPathPickerField } from "../components/member-picker-field.js";
import { makeIntent } from "../api/rpc-client.js";

const React = react(),
  h = React.createElement;

const LAB_SUBTABS = [
  ["dag", "流程图", SwimlaneSvg],
  ["harness", "任务单", ShieldCheckSvg],
  ["workshop", "工具箱", SparklesSvg],
  ["notebook", "笔记本", TerminalSvg],
  ["catalog", "资源库", BookSvg],
];

function newLab(scope) {
  return {scope,tab:"dag",graph:{},notebookDrafts:{current:{}},form:{
    showQuickCreate:false,wfTitle:"预实验与正式验证",mveCmd:"",mainCmd:"",
    protocol:"",dataset:"",measurement:"",fullOutput:"",creating:false,createdId:"",err:"",
  }};
}

export function LabWorkflowWorkspace({target,unavailable,...props}) {
  if (target?.workflowId) {
    if (!props.project || !props.session)
      return unavailable ? null : h("p",{role:"status",className:"p-4 text-sm"},"正在读取原会话…");
    if (props.project.id!==target.projectId || props.session.id!==target.chatId)
      return h("p",{role:"alert",className:"p-4 text-sm"},"未找到原会话，请返回总控刷新任务。");
  }
  return h(SelectedLab,{...props,key:target?.workflowId,workflowId:target?.workflowId});
}

function SelectedLab({view,workflowId,...props}) {
  const {id:pid,role}=props.project||{},cid=props.session?.id;
  const scope=JSON.stringify([pid,cid,role]);
  const draft=React.useMemo(()=>view?.lab?.scope===scope ? view.lab : newLab(scope),[view,scope]);
  const [labTab,setLabTab]=React.useState(workflowId?"dag":draft.tab);
  React.useLayoutEffect(()=>{
    draft.graph.requested=workflowId;
    if (workflowId) draft.graph.picked=workflowId;
  },[draft,workflowId]);
  React.useLayoutEffect(()=>{
    draft.tab=labTab;
    if(view && pid && cid)view.lab=draft;
  },[draft,view,labTab]);
  return h(LabWorkspace,{...props,key:scope,draft,labTab,setLabTab});
}

// A receipt belongs to the submitted form, even if its original screen has closed.
function updateLab(draft,patch) {
  draft.form={...draft.form,...patch};
  draft.notify?.(draft.form);
}

function useLabForm(draft,refresh) {
  const [form,notify]=React.useState(draft.form);
  React.useLayoutEffect(()=>{
    draft.notify=notify;
    draft.refresh=refresh;
    return ()=>{delete draft.notify;delete draft.refresh;};
  },[draft,refresh]);
  return form;
}

function workflowPayload(project,session,form,executeNow) {
  const {wfTitle,mveCmd,mainCmd,protocol,dataset,measurement,fullOutput}=form;
  return {
    project: project.id,
    op: "r18-front",
    args: {
      action: "workflow-create",
      chat: session?.id || "",
      objective: wfTitle.trim(),
      executeNow,
      nodes: [
        {
          id: "mve_probe",
          title: "预实验验证",
          tool: "sciauto_run_python",
          args: { code: mveCmd, use_docker: true },
          inputs: [protocol.trim(), dataset.trim()],
          outputs: [measurement.trim()],
          writeScope: [measurement.trim()],
        },
        {
          id: "main_benchmark",
          title: "正式实验（需确认）",
          after: ["mve_probe"],
          requiresHumanApproval: true,
          tool: "sciauto_run_python",
          pilotGate: { node: "mve_probe", protocol: protocol.trim(), measurement: measurement.trim() },
          args: { code: mainCmd, use_docker: true },
          outputs: [fullOutput.trim()],
          writeScope: [fullOutput.trim()],
        },
      ],
    },
  };
}

async function submitWorkflow(draft,request,payload) {
  const key=JSON.stringify(payload);
  if (draft.pending?.key!==key) draft.pending={key,intent:makeIntent()};
  const {intent}=draft.pending;
  const workflowId="wf_"+intent;
  const result=await request("lab-resources", {...payload,args:{...payload.args,intent,workflowId}});
  const id=confirmedWorkflow(result,workflowId);
  draft.pending=null;
  draft.graph.requested="";
  draft.graph.picked=id;
  const phase=payload.args.executeNow?"预实验未完成":"流程未就绪";
  const err=result.ok?"":"已创建流程 "+id+"，"+phase+"。请在该流程中查看节点并重试。";
  updateLab(draft,{showQuickCreate:false,createdId:id,err});
  draft.refresh?.();
}

function confirmedWorkflow(result,workflowId) {
  const id=result?.workflowId;
  if (id!==workflowId || typeof result.ok!=="boolean") {
    throw Error(typeof result?.error==="string" ? result.error : "未确认提交结果，请先核对流程图再重试。");
  }
  return id;
}

function LabWorkspace({ draft,labTab,setLabTab,project, session, goals = [], tourSpotlight = "", request, writable, onInsertPrompt, onVaultChanged, onRefreshSession }) {
  const {notebookDrafts}=draft;
  const {showQuickCreate,wfTitle,mveCmd,mainCmd,protocol,dataset,measurement,fullOutput,creating,createdId,err}=useLabForm(draft,onRefreshSession);
  const change=field=>value=>updateLab(draft,{[field]:value});
  const complete=[wfTitle,protocol,dataset,measurement,fullOutput,mveCmd,mainCmd].every(s=>s.trim());
  const canSubmit=!!(writable && project?.id && request && complete);

  React.useEffect(() => {
    if (tourSpotlight === "lab" || tourSpotlight === "vault") setLabTab("dag");
  }, [tourSpotlight]);

  async function createGatedWorkflow(e,executeNow=false) {
    e.preventDefault();
    if (!canSubmit || draft.form.creating) return;
    updateLab(draft,{creating:true,err:""});
    try {
      await submitWorkflow(draft,request,workflowPayload(project,session,draft.form,executeNow));
    } catch (ex) {
      updateLab(draft,{err:ex?.message || "创建实验工作流失败"});
    } finally {
      updateLab(draft,{creating:false});
    }
  }

  return h(
    "div",
    { "data-surface": "lab", className: "sciauto-studio-canvas" },
    h(WorkspaceHeader, {title:"工作流"},
      h(AccessibleTabs, {label:"实验工作流子套件", items:LAB_SUBTABS,
        activeId:labTab, onSelect:setLabTab, itemAttribute:"data-lab-subtab"}),
        writable &&
          labTab === "dag" &&
          h(
            Button,
            {
              size: "sm",
              variant: showQuickCreate ? "secondary" : "default",
              "aria-label": showQuickCreate ? "收起新建流程" : "新建工作流",
              disabled: creating,
              title: "新建两阶段流程",
              onClick: () => updateLab(draft,{showQuickCreate:!showQuickCreate,err:""}),
              className: "rounded-full",
            },
            showQuickCreate ? h(CloseXSvg, { className: "size-3.5" }) : h(PlusSvg, { className: "size-3.5" }),
            showQuickCreate ? "收起" : "新建流程",
          ),
    ),
    labTab==="dag" && err && h("p", { role: "alert", className: "rounded-lg px-3 py-1.5 text-xs sciauto-banner-error" }, err),
    labTab === "harness" &&
      h(LabHarnessSuitePanel, {
        project,
        session,
        request,
        writable,
        onInsertPrompt,
        onRefreshSession,
      }),
    labTab === "workshop" &&
      h(Paper2AgentWorkshopPanel, {
        project,
        request,
        writable,
        onInsertPrompt,
      }),
    labTab === "notebook" &&
      h(InteractiveNotebookAndCleanSuite, {
        key: JSON.stringify([project?.id, session?.id]),
        notebookDrafts,
        project,
        session,
        request,
        writable,
      }),
    labTab === "catalog" &&
      h(LabResourceCatalogPanel, {
        onInsertPrompt,
      }),
    labTab === "dag" &&
      showQuickCreate &&
      writable &&
      h(
        "form",
        { onSubmit: createGatedWorkflow, className: "sciauto-drawer-card space-y-2.5 text-xs" },
        h(
          "div",
          { className: "flex items-center justify-between gap-2" },
          h("strong", { className: "font-semibold text-foreground" }, "新建流程"),
          h("input", {
            "aria-label": "工作流目标名称",
              disabled:creating,
            value: wfTitle,
            onChange: (e) => change("wfTitle")(e.target.value),
            className: "min-w-48 flex-1 text-xs",
          }),
        ),
        h(
          "div",
          { className: "sciauto-form-grid" },
          [
            ["配置文件", protocol, change("protocol"), "protocols/pilot.json", "file"],
            ["数据路径", dataset, change("dataset"), "data/pilot.csv", "data"],
            ["预实验输出", measurement, change("measurement"), "outputs/pilot_metrics.json", null],
            ["正式输出", fullOutput, change("fullOutput"), "outputs/full_benchmark.json", null],
          ].map(([label, value, change, ph, pickMode]) =>
            h(
              "div",
              { key: label, className: "sciauto-field" },
              h("span", null, label),
              pickMode
                ? h(ProjectPathPickerField, {
                    project,
                    request,
                    mode: pickMode,
                    ariaLabel: label,
                    required: true,
                    disabled: creating,
                    placeholder: ph,
                    value,
                    onChange: change,
                  })
                  : h("input", { "aria-label": label, required: true, disabled:creating, placeholder: ph, value, onChange: (e) => change(e.target.value), className: "w-full font-mono text-xs" }),
            ),
          ),
          h(
            "label",
            { className: "sciauto-field" },
            h("span", null, "阶段 1 · 预实验脚本"),
            h("textarea", { "aria-label":"预实验脚本", disabled:creating, rows: 3, placeholder: "import json\n# 预实验代码…", value: mveCmd, onChange: (e) => change("mveCmd")(e.target.value), className: "w-full font-mono text-[11px]" }),
          ),
          h(
            "label",
            { className: "sciauto-field" },
            h("span", { className: "text-muted-foreground" }, "阶段 2 · 正式实验（需确认）"),
            h("textarea", { "aria-label":"正式实验脚本", disabled:creating, rows: 3, placeholder: "# 确认后运行…", value: mainCmd, onChange: (e) => change("mainCmd")(e.target.value), className: "w-full font-mono text-[11px]" }),
          ),
        ),
        h(
          "div",
          { className: "flex flex-wrap items-center justify-end gap-2" },
          !complete && h("span",{className:"text-muted-foreground"},"请填写目标、四个路径和两段脚本"),
          h(Button,{type:"submit",size:"sm",variant:"outline",disabled:creating || !canSubmit},"仅创建"),
          h(Button,{type:"button",size:"sm",disabled:creating || !canSubmit,onClick:e=>createGatedWorkflow(e,true)},
            h(PlaySvg,{className:"size-3"}),creating?"提交中…":"启动预实验"),
        ),
      ),
    labTab === "dag" &&
      h(
        "div",
        { className: "sciauto-bento-asym items-start" },
        h(
          "div",
          {
            "data-tour-anchor": "lab",
            "data-tour-spotlight": tourSpotlight === "lab" ? "true" : undefined,
            className: "space-y-3 min-w-0",
          },
          h(
            ErrorBoundary,
            { fallbackTitle: "实验工作流面板渲染异常" },
            h(InlineWorkflowsPanel, { project, session, request, writable, showBuilder: true, initialWorkflowId: createdId, graphDraft:draft.graph }),
          ),
          (goals || []).map((goal) =>
            h(
              ErrorBoundary,
              { key: goal.id, fallbackTitle: `工作流拓扑 ${goal.id} 渲染异常` },
              h(
                "div",
                { className: "sciauto-rail-card space-y-2" },
                h(
                  "div",
                  { className: "flex flex-wrap items-center justify-between gap-2 text-xs" },
                  h("strong", { className: "text-foreground" }, goal.objective || goal.id),
                  h(
                    "div",
                    { className: "flex items-center gap-1" },
                    h("span", { className: "sciauto-chip font-mono" }, goal.status || "ready"),
                    writable && (goal.status === "running"
                      ? h(
                          "button",
                          {
                            type: "button",
                            "aria-label": "暂停工作流",
                            title: "暂停工作流",
                            onClick: () => request("stop-goal", { project: project.id, chat: session.id, goal: goal.id }).then(onRefreshSession),
                            className: "sciauto-icon-action",
                          },
                          h(StopSvg, { className: "size-3.5" }),
                        )
                      : goal.status !== "complete" &&
                        h(
                          "button",
                          {
                            type: "button",
                            "aria-label": "继续执行工作流",
                            title: "继续执行工作流",
                            onClick: () => request("resume-goal", { project: project.id, chat: session.id, goal: goal.id }).then(onRefreshSession),
                            className: "sciauto-icon-action text-emerald-600",
                          },
                          h(PlaySvg, { className: "size-3.5" }),
                        )),
                  ),
                ),
                h(DagTopologyGraph, {
                  goal,
                  topology: goal.topology,
                  writable,
                  onNodeAction: (nodeId, action, extra) =>
                    request("goal-node-action", { project: project.id, chat: session.id, goal: goal.id, node: nodeId, action, ...(extra || {}) }).then(
                      onRefreshSession,
                    ),
                }),
              ),
            ),
          ),
        ),
        h(BlindVaultCard, { project, spotlight: tourSpotlight === "vault", request, writable, onVaultChanged }),
      ),
  );
}
