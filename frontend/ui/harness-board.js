import { n as react } from "./sciauto-jsx-runtime.js";
import {MemberPicker} from "./sciauto-member-picker.js";
import { t as Button } from "./sciauto-button-primitive.js";
import {
  PlusSvg,
  ChevronUpSvg,
  CheckSvg,
  UndoSvg,
  PackageZipSvg,
  SlidesSvg,
  PatentStampSvg,
  ShieldCheckSvg,
  SendPromptSvg,
  SparklesSvg,
} from "./sciauto-icons.js";
import * as eventStreamMod from "./sciauto-event-stream.js";
import * as dagMod from "./sciauto-dag-workflow.js";
import * as chatStateMod from "./sciauto-chat-state.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;

const React = react(),
  h = React.createElement;
const subscribeEvents = eventStreamMod.subscribeEvents || (() => () => {});
const DagTopologyGraph = dagMod.DagTopologyGraph || (() => null);
const readSessionReviewerMode = chatStateMod.readSessionReviewerMode || (() => null);
const resolveGoalReviewer = chatStateMod.resolveGoalReviewer || (() => undefined);
const reviewerFingerprintToken = chatStateMod.reviewerFingerprintToken || ((r, s) => r || { mode: "inherit", saved: s || null });

const BLOCKING_GOAL_STATUSES = ["running", "ready", "resume", "unknown"];
const BLOCKING_GOAL_LABELS = {
  running: "正在执行中",
  ready: "已排队待执行",
  resume: "可从检查点恢复",
  unknown: "执行状态待核查确认",
};

const STATUS_BADGES = {
  verified: "border-emerald-500/40 bg-emerald-500/10 text-emerald-600 dark:text-emerald-400",
  approved: "border-emerald-500/40 bg-emerald-500/10 text-emerald-600 dark:text-emerald-400",
  executing: "border-sky-500/40 bg-sky-500/10 text-sky-600 dark:text-sky-400",
  pending_user_review: "border-amber-500/40 bg-amber-500/10 text-amber-600 dark:text-amber-400",
  revision_requested: "border-amber-500/40 bg-amber-500/10 text-amber-600 dark:text-amber-400",
  stale: "border-rose-500/40 bg-rose-500/10 text-rose-600 dark:text-rose-400",
  todo: "border-border bg-muted/40 text-muted-foreground",
};

function PlanDetails({pkg,run,busy,writable}){
  const [observation,setObservation]=React.useState("");
  const [draft,setDraft]=React.useState(null);
  const [reason,setReason]=React.useState(""),[lesson,setLesson]=React.useState(""),[error,fail]=React.useState("");
  const tasks=Object.values(pkg.tasks||{});
  const bound={taskId:pkg.taskId,revision:pkg.revision,digest:pkg.reviewDigest};
  const send=(op,t)=>run(op,{...bound,phaseId:t.id,runId:t.runId,observation},"阶段操作");
  function revise(){
    try{
      const phases=JSON.parse(draft);
      if(!Array.isArray(phases))throw Error("请提供阶段数组");
      fail("");run("harness-replan",{...bound,phases,reason,lesson},"提交新修订").then(ok=>{if(ok)setDraft(null);});
    }catch(e){fail(e.message);}
  }
  return h("div",{className:"space-y-2"},
    h("details",{className:"sciauto-disclosure"},h("summary",null,"契约、依赖与验收条件"),
      pkg.scope&&h("p",null,pkg.scope),pkg.nonGoals&&h("p",null,pkg.nonGoals),
      h("p",null,"恢复时由系统校验批准记录和文件，请复核修订与输入输出。若文件改变，重新核验失效阶段及后继。"),
      ...tasks.map(t=>h("article",{key:t.id,"data-harness-phase":t.id,className:"my-2 rounded border p-2"},
        h("strong",null,t.title+" · "+t.status),h("p",null,"前置："+(t.dependsOn||[]).join(", ")),
        h("p",null,"输入："+(t.inputs||[]).join(", ")),h("p",null,"产物："+(t.outputs||[]).join(", ")),
        t.method&&h("p",null,"方法："+t.method),h("p",null,"验收："+t.acceptance),t.onFailure&&h("p",null,t.onFailure),
        h("p",null,t.checks?.length?"宿主核验："+JSON.stringify(t.checks):"人工核对实际产物并记录观察"),
        h("p",null,t.manualReview||(t.outputs||[]).some(o=>!(t.checks||[]).some(c=>c.path===o))?"提交后须由人核验放行":"全部声明产物由上述宿主用例验收"),
        (t.lastError||t.staleReason)&&h("p",{role:"alert"},t.staleReason||t.lastError),
        t.runId&&h("code",null,"执行 "+t.runId),
        t.receipt&&h("details",{className:"sciauto-disclosure"},h("summary",null,"验收记录"),h("pre",{className:"sciauto-code-block whitespace-pre-wrap"},JSON.stringify(t.receipt,null,2))),
        writable&&pkg.approved&&h("div",{className:"flex gap-2"},
          ["todo","failed","blocked","stale"].includes(t.status)&&h(Button,{disabled:busy||pkg.replanRequired,onClick:()=>send("harness-begin",t)},"领取阶段"),
          t.status==="executing"&&h(Button,{disabled:busy,onClick:()=>send("harness-submit",t)},"提交实际产物"),
          t.status==="executing"&&h(Button,{disabled:busy,onClick:()=>send("harness-stop",t)},"结束本轮并记录阻断"),
          t.status==="pending_acceptance"&&h(Button,{disabled:busy||!observation.trim(),onClick:()=>send("harness-verify",t)},"记录观察并验收")))),
      writable&&pkg.approved&&h("label",null,"本轮观察",h("input",{"aria-label":"本轮实际观察",value:observation,onChange:e=>setObservation(e.target.value)}))),
    writable&&pkg.kind==="project-harness-state"&&h(Button,{disabled:busy,onClick:()=>setDraft(draft===null?JSON.stringify(tasks.map(({id,title,inputs,outputs,dependsOn,acceptance,checks,manualReview,method,onFailure})=>({id,title,inputs,outputs,dependsOn,acceptance,checks,manualReview,method,onFailure})),null,2):null)},"编辑修订方案"),
    draft!==null&&h("div",{className:"space-y-1"},h("textarea",{"aria-label":"修订阶段 JSON",className:"w-full",rows:8,value:draft,onChange:e=>setDraft(e.target.value)}),
      h("input",{"aria-label":"修订原因",placeholder:"修订原因",value:reason,onChange:e=>setReason(e.target.value)}),
      h("input",{"aria-label":"已有观察",placeholder:"已核实的观察或教训",value:lesson,onChange:e=>setLesson(e.target.value)}),
      h(Button,{disabled:busy||!reason.trim()||!lesson.trim(),onClick:revise},"提交新修订"),error&&h("p",{role:"alert"},error)));
}

function CitationDetails({row}) {
  const labels = {doi:"DOI", title:"题名", year:"年份"};
  const receipts = row.receipts || [];
  const discrepancies = receipts.flatMap(t => Object.entries(t.conflicts || {}).map(([name, values]) =>
    h("p", {key:t.provider + name, className:"break-words text-amber-600 dark:text-amber-300"},
      `${t.provider} · ${labels[name] || name} · ${row.authoritySource} 记录为 ${values.reference}，该来源记录为 ${values.reported}`)));
  return h("details", {className:"sciauto-disclosure"},
    h("summary", null, row.key + " · " + (discrepancies.length ? "来源冲突，需复核" : row.verificationStatus)),
    discrepancies,
    h("p", null, row.authoritySource),
    Object.entries(row.fields).map(([name,v]) => h("p",{key:name},name+" · "+v.status+" · "+JSON.stringify(v.submitted)+" → "+JSON.stringify(v.authority))),
    receipts.map((t,i) => h("p",{key:i},t.url+" · "+(t.error||t.responseJsonSha256||"未核验"))));
}

function SelectedPaperActions({project,request,writable}) {
  const [item,select]=React.useState(null),[picking,pick]=React.useState(false);
  const [result,show]=React.useState(null),[error,fail]=React.useState(""),[busy,lock]=React.useState(false);
  const bib=/\.bib$/i.test(item?.name||"");
  const prose=/\.(md|txt|tex|typ)$/i.test(item?.name||"");
  async function run(kind) {
    lock(true);fail("");show(null);
    try {
      const data=await request("lab-resources",{project:project.id,op:"export-deliverable",args:{kind,item,expected_sha:item.sha256}});
      if(!data.ok) throw Error(data.error||"处理失败");
      show(data);
    }catch(e){ fail(e.message); }finally{lock(false);}
  }
  function action(label,kind,enabled,icon,shortLabel=label) {
    return h(Button,{type:"button",size:"sm",variant:"outline",title:label,"aria-label":label,
      disabled:busy||!enabled,onClick:()=>run(kind)},icon&&h(icon,{className:"size-3.5"}),shortLabel);
  }
  return h("div",{"aria-label":"论文交付与核验",className:"space-y-2"},
    h(Button,{type:"button",size:"sm",disabled:busy,onClick:()=>pick(true)},"选择来源文件"),
    h("span",{"aria-label":"当前来源"},item?.path||"请选择论文、文稿或参考文献库"),
    picking&&h(MemberPicker,{projects:[project],project,request,mode:"academic",close:()=>pick(false),onResource:async row=>{
      pick(false);select(null);show(null);fail("");lock(true);
      try {
        const source=await request("lab-resources",{project:project.id,op:"export-deliverable",args:{kind:"bind-source",item:row}});
        if(!source.ok||!source.sha256)throw Error(source.error||"无法核对所选来源");
        select({...row,sha256:source.sha256});
      }catch(e){fail(e.message);}finally{lock(false);}
    }}),
    h("div",{className:"flex flex-wrap gap-1"},
      action("导出组会/答辩课件 (.pptx)","pptx",item&&!bib&&writable,SlidesSvg,"课件"),
      action("导出发明专利交底书 (.docx)","patent",item&&!bib&&writable,PatentStampSvg,"专利"),
      action("逐字段核验引文","references",bib),action("预览润色","preview",prose)),
    error&&h("p",{role:"alert"},error),
    result&&h("div",{"aria-label":"本轮学术交付结果",role:"status"},
      result.source&&h("p",null,(result.pptxPath||result.docxPath)+" · "+result.source.path+" · SHA-256 "+result.source.sha256),
      result.revisedText&&h("div",null,h("p",null,"原文 SHA-256 "+result.sourceSha+" · 已核对数值、引文与限定词"),h("pre",{className:"whitespace-pre-wrap"},result.revisedText)),
      result.results?.map(row=>h(CitationDetails,{key:row.key,row}))));
}

export function HarnessBoard({ project, session, reviewerMode, request, writable = true, onInsertPrompt, onRefresh }) {
  const [data, setData] = React.useState({ packages: [], contracts: [], specialists: [], reviewerModel: null });
  const [busy, setBusy] = React.useState("");
  const [notice, setNotice] = React.useState("");
  const [error, setError] = React.useState("");
  const [researchGoal,setResearchGoal] = React.useState("");
  const [design,setDesign]=React.useState({});
  const [runChoice,chooseRun]=React.useState("");
  const runs=(session?.goals||[]).filter(g=>g.status==="complete"&&g.outputs?.evidenceBundle?.runEvidenceDigest);
  const [paths,setPaths] = React.useState("");
  const [releaseManifest,setReleaseManifest] = React.useState("");
  const intent = React.useRef(null);
  const [creating, setCreating] = React.useState(false);
  const [newTaskId, setNewTaskId] = React.useState("");
  const [newGoal, setNewGoal] = React.useState("");
  const [selectedContractId, setSelectedContractId] = React.useState("");

  const load = React.useCallback(async () => {
    if (!project?.id || !request) return;
    try {
      const res = await request("lab-resources", { project: project.id, op: "harness-list", args: {} });
      setData(res || { packages: [], contracts: [], specialists: [] });
      setError("");
    } catch (err) {
      setError(err?.message || "读取驾驭与契约状态失败");
    }
  }, [project?.id, request]);

  React.useEffect(() => {
    load();
  }, [load, session?.messages?.length]);

  async function runLabOp(op, args, label) {
    if (busy) return false;
    setBusy(label);
    setError("");
    setNotice("");
    try {
      const out = await request("lab-resources", { project: project.id, op, args });
      await load();
      onRefresh?.();
      if (out?.bundlePath && (!out.ok || !out.selfVerified)) throw Error("复现包校验失败");
      if (out?.bundlePath) setNotice(`${out.kind==="run-bundle"?"运行归档已复核 · "+out.runId:"工程快照已校验文件字节"}：${out.bundlePath}（共 ${out.fileCount} 项，SHA-256 ${(out.bundleDigest || "").slice(0, 12)}）`);
      else if (out?.pptxPath) setNotice(`已生成可编辑学术汇报课件：${out.pptxPath}（${out.slideCount} 页）`);
      else if (out?.docxPath) setNotice(`已生成中国发明专利技术交底书：${out.docxPath}（权利要求 ${out.claimCount} 项）`);
      else if (out?.package?.approved) setNotice(`已批准执行驾驭包 ${out.package.taskId}（修订 r${out.package.revision}）`);
      else setNotice(`${label}已完成`);
      return true;
    } catch (err) {
      setError(err?.message || `${label}失败`);
      return false;
    } finally {
      setBusy("");
    }
  }

  const blockingGoal = (session?.goals || []).find((g) =>
    typeof g?.blockingNewGoal === "boolean" ? g.blockingNewGoal : BLOCKING_GOAL_STATUSES.includes(g?.status),
  );
  const activeGoal = Boolean(session?.goals?.some((g) => g.status === "running" || g.status === "ready"));
  React.useEffect(() => {
    if (!project?.id) return;
    return subscribeEvents(
      { topics: ["turn", "rail", "files"], project: project.id, chat: session?.id || "" },
      () => {
        load();
        if (activeGoal) Promise.resolve(onRefresh?.()).catch((e) => setError(e.message));
      },
    );
  }, [project?.id, session?.id, activeGoal, load, onRefresh]);

  function locateBlockingGoal(goalId) {
    if (typeof document === "undefined" || !goalId) return;
    const el = document.querySelector?.(`[data-goal="${goalId}"]`);
    el?.scrollIntoView?.({ behavior: "smooth", block: "center" });
  }

  async function resumeBlockingGoal(goalId) {
    if (busy || !session?.id || !goalId) return;
    setBusy("恢复已有科研目标");
    setError("");
    setNotice("");
    try {
      await request("resume-goal", { project: project.id, chat: session.id, goal: goalId });
      setNotice("已从检查点恢复目标 · " + goalId);
      await onRefresh?.();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy("");
    }
  }

  async function startResearch(selection) {
    if (busy || blockingGoal || !session?.id || !researchGoal.trim()) return;
    setBusy("启动科研目标"); setError(""); setNotice("");
    try {
      const scope = {project:project.id,chat:session.id};
      const catalog = await request("models",scope);
      const files = [...paths.split(/\r?\n/).map(p=>p.trim()).filter(Boolean).map(researchPath=>({researchPath})),selection];
      if (selection.releaseManifest && !files.some(f=>f.researchPath===selection.releaseManifest))
        files.unshift({researchPath:selection.releaseManifest});
      const prompt = researchGoal.trim(), model = session.model;
      const effRevMode = reviewerMode !== undefined ? reviewerMode : readSessionReviewerMode(project.id, session.id);
      const reviewer = resolveGoalReviewer(effRevMode);
      const revToken = reviewerFingerprintToken(reviewer, session?.reviewerPolicy);
      const fingerprint = JSON.stringify([scope,prompt,model,files,revToken]);
      if (intent.current?.fingerprint !== fingerprint)
        intent.current = {fingerprint,id:crypto.randomUUID().replace(/-/g,"")};
      const out = await request("start-goal",{...scope,model,version:catalog.version,intent:intent.current.id,prompt,files,...(reviewer?{reviewer}:{})});
      setNotice("科研目标已提交 · "+out.id);
      intent.current = null;
      await onRefresh?.();
    } catch(e) {setError(e.message);} finally {setBusy("");}
  }
  const cannotStart = !!busy || !!blockingGoal || !writable || !session?.model || !researchGoal.trim();

  return h(
    "div",
    { "data-harness-board": "true", className: "flex h-full min-h-0 min-w-0 flex-1 flex-col gap-3 overflow-y-auto p-3 text-xs" },
    notice &&
      h(
        "p",
        { role: "status", className: "rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-700 dark:text-emerald-300" },
        notice,
      ),
    error && h("p", { role: "alert", className: "text-xs" }, error),
    blockingGoal &&
      h(
        "div",
        {
          role: "status",
          "data-blocking-goal": blockingGoal.id,
          className: "flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs",
        },
        h(
          "span",
          { className: "font-medium text-foreground" },
          `当前会话已有未结束目标（${BLOCKING_GOAL_LABELS[blockingGoal.status] || blockingGoal.status}）：${blockingGoal.objective || blockingGoal.id}`,
        ),
        h(
          "div",
          { className: "flex items-center gap-1.5" },
          h(
            Button,
            {
              type: "button",
              size: "sm",
              variant: "outline",
              "aria-label": "定位已有目标",
              className: "h-6 rounded-full px-2.5 text-[11px]",
              onClick: () => locateBlockingGoal(blockingGoal.id),
            },
            "定位已有目标",
          ),
          writable &&
            blockingGoal.status === "resume" &&
            h(
              Button,
              {
                type: "button",
                size: "sm",
                variant: "secondary",
                "aria-label": "从检查点恢复已有目标",
                disabled: !!busy,
                className: "h-6 rounded-full px-2.5 text-[11px]",
                onClick: () => resumeBlockingGoal(blockingGoal.id),
              },
              "从检查点恢复",
            ),
        ),
      ),

    // Section 1: SCIAutoHarness Packages & Final Human Review Gate
    h(
      "section",
      { "aria-label": "SCIAutoHarness 阶段驾驭与人审门", className: "space-y-2.5 rounded-2xl border bg-card/50 p-3" },
      h(
        "header",
        { className: "flex flex-wrap items-center justify-between gap-2" },
        h(
          "div",
          null,
          h("h3", { className: "text-sm font-semibold text-foreground" }, "SCIAutoHarness 分层驾驭与人审门"),
        ),
        writable &&
          h(
            Button,
            {
              type: "button",
              size: "sm",
              variant: "outline",
              "aria-label": creating ? "收起新建" : "新建驾驭计划",
              title: creating ? "收起新建计划表单" : "新建分层科研驾驭计划",
              className: "h-7 gap-1 rounded-full px-2.5 text-xs",
              onClick: () => setCreating((v) => !v),
            },
            creating ? h(ChevronUpSvg, { className: "size-3.5" }) : h(PlusSvg, { className: "size-3.5" }),
            h("span", null, creating ? "收起" : "新建"),
          ),
      ),
      creating &&
        h(
          "form",
          {
            className: "space-y-2 rounded-xl border bg-background/70 p-2.5",
            onSubmit: async (e) => {
              e.preventDefault();
              if (!newTaskId.trim() || !newGoal.trim()) return;
              const ok = await runLabOp(
                "harness-init",
                {
                  taskId: newTaskId.trim(),
                  goal: newGoal.trim(),
                  chat: session?.id,
                },
                "创建驾驭计划",
              );
              if (ok) {
                setCreating(false);
                setNewGoal("");
              }
            },
          },
          h(
            "div",
            { className: "flex flex-wrap gap-2" },
            h("input", {
              "aria-label": "计划标识",
              value: newTaskId,
              onChange: (e) => setNewTaskId(e.target.value),
              placeholder: "计划 ID（如 stem-r1）",
              className: "w-36 rounded-xl border border-border/70 bg-background px-2.5 py-1 text-xs",
            }),
            h("input", {
              "aria-label": "总研究目标",
              value: newGoal,
              onChange: (e) => setNewGoal(e.target.value),
              placeholder: "输入复杂科研或跨模块工程目标…",
              className: "min-w-48 flex-1 rounded-xl border border-border/70 bg-background px-2.5 py-1 text-xs",
            }),
            h(
              Button,
              {
                type: "submit",
                size: "sm",
                "aria-label": "生成待审计划",
                title: "生成待人工审核的分层驾驭计划",
                className: "h-7 gap-1 rounded-full px-2.5 text-xs",
                disabled: !!busy || !newTaskId.trim() || !newGoal.trim(),
              },
              h(SparklesSvg, { className: "size-3.5" }),
              h("span", null, "生成"),
            ),
          ),
        ),
      !(data.packages || []).length
        ? h(
            "div",
            { className: "flex flex-col items-center gap-2 rounded-xl border border-dashed px-3 py-4 text-center text-muted-foreground" },
            h(
              "p",
              null,
              "当前工程尚无分层 Harness 计划。简单任务自动走轻量直达路径；复杂多阶段任务将在此挂起等待人审批准。",
            ),
            writable &&
              !creating &&
              h(
                Button,
                {
                  type: "button",
                  size: "sm",
                  variant: "outline",
                  "aria-label": "创建首个科研驾驭计划",
                  title: "创建首个科研驾驭计划",
                  className: "h-7 gap-1.5 rounded-full px-3 text-xs",
                  onClick: () => setCreating(true),
                },
                h(PlusSvg, { className: "size-3.5" }),
                h("span", null, "新建计划"),
              ),
          )
        : (data.packages || []).map((pkg) => {
            const tasks = Object.values(pkg.tasks || {});
            const phase = pkg.phase || (pkg.approved ? "approved" : "pending_user_review");
            return h(
              "div",
              { key: pkg.taskId, "data-harness-package": pkg.taskId, className: "space-y-2 rounded-xl border bg-background/70 p-2.5" },
              h(
                "div",
                { className: "flex flex-wrap items-center gap-2" },
                h("strong", { className: "font-mono text-xs" }, pkg.taskId),
                h("span", { className: "rounded border bg-muted/50 px-1.5 py-0.5 font-mono text-[10px] tabular-nums text-muted-foreground" }, `r${pkg.revision || 1}`),
                h(
                  "span",
                  { className: `rounded-full border px-2 py-0.5 text-[11px] ${STATUS_BADGES[phase] || STATUS_BADGES.todo}` },
                  pkg.approved ? `已批准 (${phase})` : `待人工审批 (${phase})`,
                ),
                pkg.reviewDigest &&
                  h("code", { className: "ml-auto font-mono text-[11px] text-muted-foreground" }, `摘要 ${pkg.reviewDigest.slice(0, 8)}`),
              ),
              pkg.goal && h("p", { className: "text-muted-foreground leading-relaxed" }, pkg.goal),
              h(PlanDetails,{key:pkg.taskId+"-"+pkg.revision,pkg,run:runLabOp,busy,writable}),
              tasks.length > 0 &&
                h(
                  "div",
                  { className: "flex flex-wrap gap-1.5" },
                  tasks.map((t) =>
                    h(
                      "span",
                      {
                        key: t.id,
                        title: t.staleReason || (t.outputs || []).join(", "),
                        className: `rounded-lg border px-2 py-0.5 font-mono text-[11px] ${STATUS_BADGES[t.status] || STATUS_BADGES.todo}`,
                      },
                      `${t.id}: ${t.status}`,
                    ),
                  ),
                ),
              writable &&
                pkg.kind === "project-harness-state" &&
                !pkg.approved &&
                h(
                  "div",
                  { className: "flex flex-wrap gap-1.5 pt-1" },
                  h(
                    Button,
                    {
                      type: "button",
                      size: "sm",
                      "aria-label": "批准执行",
                      title: "人工审核批准执行该分层计划",
                      className: "h-7 gap-1 rounded-full px-2.5 text-xs",
                      disabled: !!busy,
                      onClick: () => runLabOp("harness-approve", { taskId: pkg.taskId, revision:pkg.revision, digest:pkg.reviewDigest,message: "右侧工作区人工审核批准执行" }, "批准执行"),
                    },
                    h(CheckSvg, { className: "size-3.5" }),
                    h("span", null, "批准"),
                  ),
                  h(
                    Button,
                    {
                      type: "button",
                      size: "sm",
                      variant: "outline",
                      "aria-label": "要求修订",
                      title: "退回要求补充对照与止损边界",
                      className: "h-7 gap-1 rounded-full px-2.5 text-xs",
                      disabled: !!busy,
                      onClick: () => runLabOp("harness-revise", { taskId: pkg.taskId, revision:pkg.revision,digest:pkg.reviewDigest,decision: "revise", message: "请补充对照与止损边界" }, "退回修订"),
                    },
                    h(UndoSvg, { className: "size-3.5" }),
                    h("span", null, "修订"),
                  ),
                ),
            );
          }),
    ),

    h("details",{"data-harness-rules":true,className:"rounded-xl border border-border/60 bg-muted/20 px-3 py-2 text-xs"},
      h("summary",{className:"cursor-pointer select-none font-medium text-foreground/90"},"证据纪律及出处（"+(data.rules||[]).length+" 项）"),
      ...(data.rules||[]).map(r=>h("div",{key:r.id,"data-rule-id":r.id,className:"my-2 rounded-lg border border-border/40 bg-background/70 p-2"},
        h("strong",{className:"text-foreground"},r.id+" · "+data.ruleTriggers[r.trigger]),h("p",{className:"mt-0.5 text-muted-foreground leading-relaxed"},r.text),
        h("small",{className:"text-[10px] text-muted-foreground"},"恢复清单 originals.json 第 "+r.recoveryLine+" 行；政策第 "+r.policyLine+" 行。"+
          (r.sourceStatus==="recovered-full-text"?"R34 原件已核对。":"现行条文含后续修订。R34 原文："+r.historicalText))))),
    h("fieldset",{className:"space-y-2.5 rounded-2xl border bg-card/50 p-3", "aria-label":"科研目标与输入"},
      h("label",{className:"block space-y-1 text-xs font-medium text-foreground/90"},"本轮研究目标或待反证主张",
        h("textarea",{rows:2,"aria-label":"本轮研究目标",placeholder:"写明可检验假设、统计指标或待证伪机制…",className:"mt-1 block w-full rounded-xl border border-border/70 bg-background/80 px-2.5 py-1.5 text-xs font-normal text-foreground",value:researchGoal,onChange:e=>setResearchGoal(e.target.value)})),
      h("label",{className:"block space-y-1 text-xs font-medium text-foreground/90"},"输入文件（每行一个工程相对路径）",
        h("textarea",{rows:2,"aria-label":"本轮科研输入",placeholder:"例如：data/cohort.csv 或 paper/main.tex",className:"mt-1 block w-full rounded-xl border border-border/70 bg-background/80 px-2.5 py-1.5 font-mono text-xs font-normal text-foreground",value:paths,onChange:e=>setPaths(e.target.value)})),
      h("details",{className:"sciauto-disclosure space-y-1.5"},h("summary",null,"填写反证与实验设计"),...Object.entries({
        independent_unit:"独立实验单元",measurement:"测量与单位",proposed_method:"方法",alternative_explanation:"替代解释",control:"判别对照",
        prediction_claim:"主张成立时的预期观察",prediction_alternative:"替代解释成立时的预期观察",resources:"资源与数据边界",stop_condition:"停止条件",domain_query:"可选检索词"
      }).map(([key,label])=>h("label",{key,className:"block"},label,h("input",{"aria-label":label,"data-design-field":key,value:design[key]||"",onChange:e=>setDesign({...design,[key]:e.target.value})})))),
      h(Button,{size:"sm",variant:"outline",className:"h-7 rounded-full px-3 text-xs",disabled:cannotStart,onClick:()=>startResearch({researchAction:"idea",design}),"aria-label":"启动选题反证与 MVE"},"选题与预实验")),
    ...(session?.goals||[]).flatMap(g=>{
      const event=(g.events||[]).findLast(e=>e.kind==="工具"&&e.detail?.tool==="sciauto_idea_challenger");
      const card=event?.detail?.result;
      if(!card?.mve)return [];
      return [h("details",{key:g.id,"data-design-run":g.id,className:"sciauto-disclosure"},h("summary",null,g.objective+" · "+(card.designStatus==="needs_input"?"待补充设计":card.designStatus==="design_ready"?"设计已就绪":"历史设计卡")),
        h("p",null,"实验："+card.mve.resultStatus+" · 检索："+card.searchStatus),
        (card.missingFields||[]).length>0&&h("p",null,"缺项："+card.challenges.map(c=>c.dimension).join("、")),
        h("p",null,"归档："+card.reportPath),h("pre",{className:"whitespace-pre-wrap"},JSON.stringify(card.design||card.mve,null,2)))];
    }),
    // Section 2: One-Click Deliverables & Tamper-Evident Bundle
    h(
      "section",
      { "aria-label": "一键学术交付与复现包", className: "space-y-2 rounded-2xl border bg-card/50 p-3" },
      h("h3", { className: "text-sm font-semibold text-foreground" }, "一键学术交付与可验证复现归档"),
      h(
        "div",
        { className: "flex flex-wrap gap-1.5" },
        h(StudioSelect,{"aria-label":"正式科研运行",value:runs.some(g=>g.id===runChoice)?runChoice:"",onChange:e=>chooseRun(e.target.value)},
          h("option",{value:""},"选择已完成的科研运行"),...runs.map(g=>h("option",{key:g.id,value:g.id},g.objective+" · "+g.id))),
        h(Button,{"aria-label":"复核本轮复现包",disabled:!!busy||!runs.some(g=>g.id===runChoice),
          onClick:()=>runLabOp("export-deliverable",{kind:"repro-bundle",runId:runChoice,chat:session.id},"复核本轮复现包")},h(PackageZipSvg,{className:"size-3.5"}),"复现包"),
        h(Button,{"aria-label":"工程快照",disabled:!!busy||!writable,
          onClick:()=>runLabOp("export-deliverable",{kind:"project-snapshot"},"工程快照")},h(PackageZipSvg,{className:"size-3.5"}),"工程快照"),
        h(SelectedPaperActions,{key:project.id,project,request,writable}),
        h(
          Button,
          {
            type: "button",
            size: "sm",
            variant: "secondary",
            "aria-label": "五位专家并发审查",
            title: "启动五位专家的只读并发审查",
            className: "h-7 gap-1.5 rounded-full px-2.5 text-xs",
            disabled: cannotStart || !paths.trim(),
            onClick: () => startResearch({researchAction:"review"}),
          },
          h(ShieldCheckSvg, { className: "size-3.5" }),
          h("span", null, "终审"),
        ),
      ),
    ),

    // Section 3: ResearchFlow Autonomous Scientific Contract Template Selector (Consolidated)
    h(
      "section",
      { "aria-label": "ResearchFlow 12 类科研契约", className: "space-y-2 rounded-2xl border bg-card/50 p-3" },
      h(
        "div",
        { className: "flex flex-wrap items-center justify-between gap-2" },
        h("h3", { className: "text-sm font-semibold text-foreground" }, "ResearchFlow 全周期科研契约模板"),
        h("span", { className: "rounded-full border bg-muted/40 px-2 py-0.5 font-mono text-[11px]" }, data.reviewerModel ? "当前推荐评审型号 "+data.reviewerModel : "尚未观测到可用评审型号"),
      ),
      (() => {
        const list = data.contracts || [];
        const chosen = list.find((c) => c.id === selectedContractId) || list[0] || null;
        return h(
          "div",
          { className: "space-y-2" },
          h(
            StudioSelect,
            {
              "aria-label": "选择全周期科研契约模板",
              value: chosen?.id || "",
              onChange: (e) => setSelectedContractId(e.target.value),
              className: "w-full rounded-xl border bg-background px-2.5 py-1.5 text-xs",
            },
            list.length === 0 && h("option", { value: "" }, "加载契约模板中…"),
            list.map((c) => h("option", { key: c.id, value: c.id }, `${c.title} (${c.id})`)),
          ),
          chosen &&
            h(
              "div",
              { "data-contract-card": chosen.id, className: "flex flex-col justify-between gap-2 rounded-xl border bg-background/70 p-2.5" },
              h(
                "div",
                { className: "space-y-1" },
                h("div", { className: "font-medium text-foreground" }, chosen.title),
                h("p", { className: "text-[11px] leading-relaxed text-muted-foreground" }, chosen.summary),
                chosen.id==="release" && h("input",{value:releaseManifest,onChange:e=>setReleaseManifest(e.target.value),"aria-label":"发布清单路径",placeholder:"项目内发布清单 JSON 路径"}),
              ),
              h(
                "div",
                { className: "flex items-center justify-end gap-1.5 pt-1" },
                writable &&
                  onInsertPrompt &&
                  h(
                    Button,
                    {
                      type: "button",
                      size: "sm",
                      variant: "outline",
                      "aria-label": "装填入草稿",
                      className: "h-7 gap-1 rounded-full px-2.5 text-xs",
                      onClick: () => onInsertPrompt("/goal [contract:" + chosen.id + "] " + (researchGoal.trim() || chosen.title)),
                    },
                    h(SendPromptSvg, { className: "size-3.5" }),
                    h("span", null, "填入草稿"),
                  ),
                h(
                  Button,
                  {
                    type: "button",
                    size: "sm",
                    variant: "secondary",
                    "aria-label": "启动 " + chosen.id + " 科研契约",
                    disabled: cannotStart || (chosen.id==="release" && !releaseManifest.trim()),
                    className: "h-7 gap-1 rounded-full px-2.5 text-xs",
                    onClick: () => startResearch(chosen.id==="release" ? {contract:chosen.id,releaseManifest:releaseManifest.trim()} : {contract:chosen.id}),
                  },
                  h(SparklesSvg, { className: "size-3.5" }),
                  h("span", null, "按此契约启动"),
                ),
              ),
            ),
        );
      })(),
    ),
  );
}
