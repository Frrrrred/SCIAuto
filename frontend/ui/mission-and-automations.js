// Pure-MIT Codex-inspired Mission Control, Cross-Session Attention Inbox & Scheduled Research Automations Hub.
import { AccessibleTabs } from "../open_shell/components/tabs.js";
import { activeProgram, ProgramProgress, useProgramRefresh } from "./program-progress.js";
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import * as iconsMod from "./sciauto-icons.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;

const React = react(),
  h = React.createElement;

const NullSvg = () => null;
const TargetSvg = iconsMod.TargetSvg || NullSvg;
const RefreshSvg = iconsMod.RefreshSvg || NullSvg;
const PlaySvg = iconsMod.PlaySvg || NullSvg;
const CheckSvg = iconsMod.CheckSvg || NullSvg;
const PlusSvg = iconsMod.PlusSvg || NullSvg;
const TrashSvg = iconsMod.TrashSvg || NullSvg;

const SCHEDULE_OPTIONS = [
  ["interval:30", "每 30 分钟", "interval", 30],
  ["interval:60", "每 60 分钟", "interval", 60],
  ["interval:720", "每 12 小时", "interval", 720],
  ["interval:240", "每 4 小时", "interval", 240],
  ["daily:1440", "每日定时", "daily", 1440],
  ["manual:60", "仅手动运行", "manual", 60],
];

const INBOX_KIND_LABELS = {
  plan_approval: "方案待批",
  ask_question: "决策待答",
  tool_permission: "权限待批",
  context_handoff: "换窗建议",
  memory_proposal: "记忆待审",
  micro_skill_candidate: "经验待审",
  dag_breakpoint: "门禁断点",
  automation_alert: "巡检提醒",
  unknown_job: "状态待核对",
};

const STATUS_LABELS = {
  running: "运行中",
  stopping: "正在停止",
  cancelled: "已取消",
  interrupted: "已中断",
  unknown: "状态待核对",
  failed: "已失败",
  stopped: "已停止",
  done: "已结束",
  queued: "排队中",
  stalled: "进展停滞",
  awaiting_human: "待确认",
  idle: "就绪",
  ok: "正常",
  attention: "需关注",
  error: "异常",
};

function canInlineResolve(item) {
  return [
    "plan_approval",
    "ask_question",
    "dag_breakpoint",
    "memory_proposal",
    "micro_skill_candidate",
    "tool_permission",
    "context_handoff",
    "automation_alert",
  ].includes(item?.kind);
}

function primaryResolveLabel(item) {
  if (item?.kind === "automation_alert") return "标为已处理";
  if (item?.kind === "context_handoff") return "新窗口接力";
  if (item?.kind === "tool_permission") return "授权一次";
  if (item?.kind === "plan_approval") return "批准执行";
  if (item?.kind === "ask_question") return "提交答复";
  if (item?.kind === "dag_breakpoint") {
    return item?.subKind === "stale_invalidation" ? "重验失效节点" : "批准放行";
  }
  return "批准采纳";
}

function MissionLink({item,open,workflow,project,inbox=false}) {
  if (item.archived) return h("span",{className:"sciauto-mc-sub"},
    (item.projectArchived?"课题":"会话")+"已归档，请先取消归档再定位。");
  if (!item.chatId) return null;
  if (workflow && item.workflowId && item.projectId)
    return h(Button,{size:"sm",variant:"outline","data-open-workflow":item.workflowId,
      onClick:()=>workflow(item.projectId,item.chatId,item.workflowId)},"查看流程");
  return open && h(Button,{size:"sm",variant:inbox?"secondary":"outline",onClick:()=>open(item.projectId || project,item.chatId)},
    inbox?"前往会话":"打开会话");
}

function MissionShortcuts({ section, onSelect, rows }) {
  return h(AccessibleTabs,{
    label:"总控视图切换", className:"sciauto-mc-kpis", tabClass:"sciauto-mc-tab sciauto-mc-kpi",
    activeId:section, onSelect:id=>onSelect(id===section?"all":id),
    items:[["all","总览"],...rows.map(([id,label,total])=>[id,
      h(React.Fragment,null,label,h("strong",{className:"sciauto-mc-kpi-num"},total))])],
  });
}

const INITIAL_REPORTS=6;
const CITATION = "manuscript_citation_check";
const runningPatrol = run => run.status === "running" || run.status === "stopping";
const sameRule = (run, rule) => run.automationId === rule.id && run.projectId === rule.projectId;

function CitationConsent({checked, disabled, onChange}) {
  return h("label", {className:"sciauto-mc-sub flex items-center gap-2"},
    h("input", {type:"checkbox", checked, disabled, "aria-label":"允许在线核验引文",
      onInput:e=>onChange(e.target.checked)}),
    "允许每次巡检向 OpenAlex 提交 DOI 或题名。未勾选时仅在本地核对。");
}

function patrolParams(tpl, input, onlineVerify, forbidPattern, mustContain) {
  const path=input.trim();
  if (tpl===CITATION) return {onlineVerify, ...(path && {manuscriptPath:path})};
  if (tpl==="literature_watch") return {query:path};
  if (tpl==="custom_research_patrol") return {targetGlob:path || "*.tex",
    forbidPattern:forbidPattern.trim(), mustContain:mustContain.trim()};
  return {};
}

function coverageText(c) {
  if (!c) return "";
  const {candidateCount:total, checkedCount:done, uncheckedCount:left}=c;
  if (![total,done,left].every(n=>Number.isSafeInteger(n) && n>=0) || done+left!==total)
    return "检查范围待核对";
  if (c.complete!==true || left>0) return "部分检查 · "+done+"/"+total+" · 未检查 "+left;
  return total ? "已检查 "+done+"/"+total : "无匹配文件";
}

function Coverage({data,label,expanded}) {
  if (!data) return null;
  const dirs=data.excludedDirectoryCount;
  const rows=[...(data.unchecked || []),...(data.excludedDirectories || [])];
  return h("div",{className:"sciauto-mc-sub"},
    label+coverageText(data)+(dirs ? " · 未遍历目录 "+dirs : ""),
    expanded && rows.map(({path,reason},index)=>
      h("div",{key:index,className:"break-all"},path+" · "+reason)));
}

function lookupDetails(m) {
  const retry=Number.isFinite(m.retryAt) ? "计划重试 "+new Date(m.retryAt*1000).toLocaleString() : "";
  const lookup={failed:"查询失败",no_result:"未命中",found:"已找到文献"}[m.lookupStatus];
  const failed=m.lookupFailureCount ?? m.lookupFailures?.length;
  const missed=m.noResultCount ?? m.noResults?.length;
  return [lookup,failed && "查询失败 "+failed,missed && "未命中 "+missed,retry].filter(Boolean).join(" · ");
}

function PatrolDetails({run, expanded=false}) {
  const m=run.metrics || {};
  const details=lookupDetails(m);
  return h(React.Fragment,null,
    h(Coverage,{data:m.coverage,label:"",expanded}),
    h(Coverage,{data:m.bibCoverage,label:"文献库 · ",expanded}),
    details && h("span",{className:"sciauto-mc-sub"},details));
}

function ReceiptPages({page,load,busy}) {
  if (!page) return null;
  const {offset,limit,total,nextOffset}=page;
  return h("div",{className:"sciauto-mc-inbox-actions"},
    h(Button,{size:"sm",variant:"outline",disabled:busy || !offset,"data-receipt-page":"previous",
      onClick:()=>load(Math.max(0,offset-limit))},"上一页"),
    h("span",{className:"sciauto-mc-sub"},"异常明细 "+(offset/limit+1)+" / "+Math.ceil(total/limit)),
    h(Button,{size:"sm",variant:"outline",disabled:busy || nextOffset==null,"data-receipt-page":"next",
      onClick:()=>load(nextOffset)},"下一页"));
}

function tierCount(metrics,tier) {
  return metrics.citationTierCounts?.[tier] ?? metrics.citationTiers[tier]?.length ?? 0;
}

async function requestPatrolStop(request,run) {
  const res=await request("automations",{project:run.projectId,op:"stop-run",args:{runId:run.id}});
  const next=res?.run;
  if (!res?.ok || next?.id!==run.id || next.projectId!==run.projectId ||
      next.automationId!==run.automationId || !["stopping","cancelled"].includes(next.status))
    throw Error("未收到本次巡检的停止确认，请刷新核对");
  return {tone:"idle",text:STATUS_LABELS[next.status]};
}

function canStopPatrol(run) {
  return run.canStop===true && run.id && run.projectId && run.status==="running";
}

function receiptContent({artifactStatus,markdown}) {
  if (artifactStatus==="changed") return "报告已改变，已隐藏与本次回执不符的正文。";
  if (artifactStatus==="none") return "";
  const body=String(markdown || "");
  if (artifactStatus==="verified") return "报告摘要一致\n\n"+body;
  if (artifactStatus==="unverified" || artifactStatus===undefined)
    return body && "历史报告未校验，仅供参考。\n\n"+body;
  return "报告不可用，请检查原文件和读取权限。";
}

function StopPatrol({run, request, onResult}) {
  const lock=React.useRef(false);
  const [pending,setPending]=React.useState(false);
  async function stop() {
    if (lock.current) return;
    lock.current=true;
    setPending(true);
    try {
      onResult(await requestPatrolStop(request,run));
    } catch (err) {
      onResult({tone:"error",text:err?.message || "停止巡检失败"});
    } finally {
      lock.current=false;
      setPending(false);
    }
  }
  if (!canStopPatrol(run)) return null;
  return h(Button,{size:"sm",variant:"outline","data-automation-stop":run.id,disabled:pending,onClick:stop},
    pending ? "请求停止中…" : "停止本次");
}

function checkRuleReceipt(rule, project, params) {
  if (!rule?.id || rule.projectId!==project) return false;
  if (params?.onlineVerify===undefined) return true;
  return rule.params?.onlineVerify===params.onlineVerify;
}

function expectedVersion(rule) {
  return Number.isFinite(rule.updatedAt) ? {expectedUpdatedAt:rule.updatedAt} : {};
}

function executionScope(rule) {
  if (rule.template==="literature_watch") return "OpenAlex 检索 · "+(rule.params?.query || "缺少检索主题");
  if (rule.template!==CITATION) return "";
  return (rule.params?.onlineVerify===true ? "已允许在线核验" : "仅本地核对")+
    " · "+(rule.params?.manuscriptPath || "工程内文稿");
}

function manualRun(rule) {
  const online=rule.template==="literature_watch" || (rule.template===CITATION && rule.params?.onlineVerify===true);
  return {...expectedVersion(rule),expectedOnlineVerify:online};
}

function runBanner(res, item) {
  if (res.skippedInFlight) return {tone:"idle",text:res.message || "巡检正在运行，已跳过重复触发"};
  const {run}=res;
  if (!run?.id || !sameRule(run,item) ||
      !["ok","attention","error","running","stopping","interrupted","cancelled"].includes(run.status))
    throw Error("未收到当前规则的运行回执，请刷新后核对");
  return {tone:run.status==="interrupted"?"error":run.status,text:run.summary || STATUS_LABELS[run.status]};
}

// The server returns the most recent 25 runs in descending order across projects.
function LatestRuleReport({rule,runs,busy,open}) {
  const latest=runs.find(run=>run.id && sameRule(run,rule) && !runningPatrol(run));
  if (!latest) return null;
  return h(Button,{size:"sm",variant:"outline","data-automation-latest":rule.id,disabled:busy,
    onClick:event=>open(event,latest.id,latest.artifactPath,latest.projectId)},"最近报告");
}

function revealPanel(node) {
  node?.focus?.({preventScroll:true});
  node?.scrollIntoView?.({block:"nearest"});
}

function RuleDelete({ rule, busy, onConfirm }) {
  const [confirming, setConfirming] = React.useState(false);
  if (!confirming) return h(Button, {
    size:"sm", variant:"ghost", "aria-label":`删除规则 ${rule.title}`, disabled:busy,
    onClick:() => setConfirming(true),
  }, h(TrashSvg, {className:"size-3.5"}));
  return h("div", {className:"sciauto-mc-inbox-actions"},
    h("span", {role:"status", className:"sciauto-mc-sub"}, "删除后将停止此项巡检。"),
    h(Button, {size:"sm", variant:"ghost", disabled:busy, onClick:() => setConfirming(false)}, "取消"),
    h(Button, {size:"sm", variant:"destructive", disabled:busy,
      onClick:() => { setConfirming(false); onConfirm(); }}, "确认删除"));
}

const INBOX_LIMIT=50;
const missionStatus=m=>m.taskState?.status || m.status;
const isRunning=m=>missionStatus(m)==="running";
const natural=n=>Number.isSafeInteger(n) && n>=0;

function legacyInbox(result) {
  const {summary,inbox,coverage}=result;
  if (summary.inboxCount===undefined || summary.inboxCount===inbox.length) return result;
  // Older servers can report a stale count. Keep identifiable rows, never claim full coverage.
  return {...result,summary:{...summary,inboxCount:inbox.length},
    coverage:{...coverage,complete:false,unavailableSources:["旧版待办统计"]}};
}

function validPage(page,rows,count) {
  const {offset,limit,total,nextOffset}=page;
  if (![offset,limit,total].every(natural) || !limit || total!==count) return false;
  const end=Math.min(total,offset+limit);
  return offset<=Math.max(0,total-1) && end-offset===rows.length &&
    nextOffset===(end<total?end:null);
}

const records=rows=>Array.isArray(rows) && rows.every(row=>row && typeof row==="object" && !Array.isArray(row));

function checkScope(result,projectFilter) {
  if (!result?.ok || !result.summary || !records(result.missions) || !records(result.inbox))
    throw Error("总控数据不完整，请刷新重试");
  if (projectFilter && [...result.inbox,...result.missions].some(row=>row.projectId!==projectFilter))
    throw Error("返回数据与所选课题范围不符，请刷新后核对");
}

function checkRunning({missionPage:page,summary,missions},missionOffset) {
  if (!page && (missionOffset===null || summary.allMissionCount===undefined)) return;
  if (missionOffset===null || page?.filter!=="running" || !missions.every(isRunning)
      || !validPage(page,missions,summary.activeCount)) throw Error("运行状态与分页不一致，请刷新核对");
}

async function readSnapshot(request,project,projectFilter,inboxOffset,missionOffset) {
  const result=await request("mission-control",{project,op:"snapshot",
    args:{projectFilter,inboxOffset,inboxLimit:INBOX_LIMIT,
      ...(missionOffset!==null && {missionFilter:"running",missionOffset})}});
  checkScope(result,projectFilter);
  checkRunning(result,missionOffset);
  if (!result.inboxPage) return legacyInbox(result);
  if (!validPage(result.inboxPage,result.inbox,result.summary.inboxCount))
    throw Error("待办条数与分页不一致，请刷新核对");
  return result;
}

async function readAutomations(request,project,op,field) {
  const reply=await request("automations",{project,op,args:{}});
  if (!reply?.ok || !records(reply[field])) throw Error("无法读取完整数据");
  if (reply.recentRuns!=null && !records(reply.recentRuns)) throw Error("巡检记录不完整");
  return reply;
}

async function readPanel(label,pending) {
  try { return {data:await pending}; }
  catch (err) { return {data:null,error:label+" · "+(err?.message || "读取失败")}; }
}

function coverageWarning(coverage) {
  if (!coverage || coverage.complete===true) return "";
  const {unavailableProjects:n,unavailableSources:sources}=coverage;
  const missing=n>0 ? n+" 个课题" : "部分来源";
  const detail=Array.isArray(sources) && sources.length ? "（"+sources.join("、")+"）" : "";
  return missing+detail+"未能完整读取，待办和近期任务仅显示已读取项，请重试。";
}

function MissionPager({page,busy,move,label}) {
  if (!page || page.total<=page.limit) return null;
  const {offset,total,nextOffset,limit}=page;
  const last=Math.floor((total-1)/limit)*limit;
  const button=(name,target)=>h(Button,{size:"sm",variant:"outline","aria-label":label+name,
    disabled:busy || target===offset || target===null,onClick:()=>move(target)},name);
  return h("div",{className:"sciauto-mc-inbox-actions"},
    h("span",{className:"sciauto-mc-sub",role:"status"},(offset+1)+"–"+(nextOffset ?? total)+" / "+total),
    button("首页",0),button("上一页",Math.max(0,offset-limit)),
    button("下一页",nextOffset),button("末页",last));
}

function stopIdentityMatches(m,snapshot) {
  // Legacy, unpaged replies had no separate task state. A modern reply must bind both IDs.
  if (m.taskState===undefined) return !snapshot.inboxPage && !snapshot.missionPage;
  return m.taskState?.status==="running" && m.taskState.running!==false && m.taskState.job===m.stopId;
}

function missionJob(m,snapshot) {
  if (!isRunning(m) || (m.kind && m.kind!=="session")) return null;
  const identity=[m.projectId,m.chatId,m.stopId];
  if (!identity.every(id=>typeof id==="string" && id.trim())) return null;
  if (String(m.id).startsWith("session:") && m.id!=="session:"+m.projectId+":"+m.chatId) return null;
  return stopIdentityMatches(m,snapshot) ? JSON.stringify(identity) : null;
}

export function MissionAndAutomationsHub({
  project = null,
  projects = [],
  initialSection = "all",
  request,
  subscribeEvents = null,
  onOpenSession,
  onOpenWorkflow,
  onSummaryChange,
  HealthDiagnostics,
}) {
  const [section, setSection] = React.useState(initialSection || "all");
  React.useEffect(() => {
    if (initialSection && initialSection!==section) selectSection(initialSection);
  }, [initialSection]);
  const [scope,setScope]=React.useState({});
  const scopePid=scope.owner===project?.id && projects.some(p=>p.id===scope.pid) ? scope.pid : "";
  const activePid = scopePid || project?.id || projects[0]?.id || "";
  const [mcData, setMcData] = React.useState(null);
  const [autoData, setAutoData] = React.useState({ items: [], recentRuns: [] });
  const [templates, setTemplates] = React.useState([]);
  const [errors,setErrors]=React.useState({});
  const summaryRef = React.useRef(onSummaryChange);
  summaryRef.current = onSummaryChange;
  const latest = React.useRef(0);
  const reading=React.useRef(false);
  const [refreshing,setRefreshing]=React.useState(false);
  const [stopRequests,setStopRequests]=React.useState(()=>new Set());
  const [busyId, publishBusyId] = React.useState("");
  const actionPending=React.useRef(false);
  // Guard a second submit before disabled controls have rendered.
  function setBusyId(id) {
    actionPending.current=Boolean(id);
    publishBusyId(id);
  }
  const [banner, setBanner] = React.useState(null);
  const [inboxNotes, setInboxNotes] = React.useState({});
  const [askSelections, setAskSelections] = React.useState({});
  const [claimChoices, setClaimChoices] = React.useState({});
  const [reviewId, setReviewId] = React.useState("");
  const reviewRow = React.useRef(null);
  React.useLayoutEffect(() => {
    if (section === "inbox" && reviewId) {
      revealPanel(reviewRow.current);
    }
  }, [section, reviewId, mcData?.inboxPage?.offset]);
  const [editingRule, setEditingRule] = React.useState(null);
  const [receiptDrawer, setReceiptDrawer] = React.useState(null);
  const [expandedRuns,setExpandedRuns]=React.useState(false);
  const reportPanel=React.useRef(null);
  const reportOwner=React.useRef(null);
  const ruleTitle=React.useRef(null);
  const visibility=JSON.stringify([project?.id,project?.role,project?.generation,
    projects.filter(p=>p.id!==project?.id).map(p=>[p.id,p.role,p.generation]).sort()]);
  function hideReport() {
    reportOwner.current=null;
    setReceiptDrawer(null);
  }
  React.useLayoutEffect(hideReport,[section,activePid,scopePid,visibility]);
  React.useLayoutEffect(()=>{
    if (receiptDrawer) revealPanel(reportPanel.current);
  },[receiptDrawer]);
  React.useLayoutEffect(()=>{
    if (editingRule) revealPanel(ruleTitle.current);
  },[editingRule?.id]);
  function closeReport() {
    revealPanel(reportOwner.current?.opener);
    hideReport();
  }

  const [templateId, setNewTpl] = React.useState("");
  const tplRow = templates.find(t => t.id === templateId) || templates[0];
  const newTpl = tplRow?.id || "";
  const [newTitle, setNewTitle] = React.useState("");
  const [schedule, setNewSched] = React.useState("");
  const preferred = "interval:" + tplRow?.defaultIntervalMinutes;
  const newSched = schedule || (SCHEDULE_OPTIONS.some(([id]) => id === preferred) ? preferred : "interval:60");
  const [newParam, setNewParam] = React.useState("");
  const [newForbidPat, setNewForbidPat] = React.useState("");
  const [newMustContain, setNewMustContain] = React.useState("");
  const [onlineVerify,setOnlineVerify]=React.useState(false);
  const [runningRule,setRunningRule]=React.useState("");
  const listProject=projects.length>1 ? scopePid : activePid;

  const offset=React.useRef(0);
  const runningOffset=React.useRef(null);
  const displayed=React.useRef(null);
  const [progressStale,setProgressStale]=React.useState(false);

  function publishMissions(mc) {
    const jobs=new Set((mc?.missions || []).map(m=>missionJob(m,mc)));
    if (mc) setStopRequests(prev=>prev.size ? new Set([...prev].filter(key=>jobs.has(key))) : prev);
    offset.current=mc?.inboxPage?.offset ?? offset.current;
    if (mc?.missionPage) runningOffset.current=mc.missionPage.offset;
    displayed.current=mc;
    setMcData(mc);
    setProgressStale(false);
    if (!scopePid) summaryRef.current?.(mc?.summary ?? null,mc?.coverage ?? null);
  }

  function publishRules(rules) {
    const inScope=row=>!scopePid || row.projectId===scopePid;
    const items=(rules?.items || []).filter(inScope);
    const recentRuns=(rules?.recentRuns || []).filter(inScope);
    const owner=reportOwner.current;
    if (owner && !recentRuns.some(r=>r.projectId===owner.projectId && r.id===owner.runId)) hideReport();
    if (rules) setEditingRule(cur=>cur && items.some(it=>it.id===cur.id && it.projectId===cur.projectId) ? cur : null);
    setAutoData({items,recentRuns,ready:Boolean(rules)});
  }

  function readPanels(page,pageOnly) {
    const snapshot=readPanel("总控",readSnapshot(request,activePid,scopePid,page,runningOffset.current));
    if (pageOnly) return Promise.all([snapshot]);
    return Promise.all([
      snapshot,
      readPanel("定时规则",readAutomations(request,listProject,"list","items")),
      readPanel("巡检模板",readAutomations(request,activePid,"templates","templates")),
    ]);
  }

  const reloadAll = React.useCallback(async (page=offset.current,pageOnly=false) => {
    if (view.current!==reloadAll || typeof request!=="function") return;
    const seq=++latest.current;
    offset.current=page;
    reading.current=true;
    setRefreshing(true);
    try {
      const [mc,rules,catalog]=await readPanels(page,pageOnly);
      if (seq!==latest.current || view.current!==reloadAll) return;
      if (pageOnly) {
        setErrors(prev=>({...prev,mission:mc.error}));
      } else {
        publishRules(rules.data);
        setTemplates(catalog.data?.templates || []);
        setErrors({rules:rules.error,catalog:catalog.error,mission:mc.error});
      }
      publishMissions(mc.data);
    } finally {
      if (seq===latest.current) {
        reading.current=false;
        setRefreshing(false);
      }
    }
  }, [request, activePid, scopePid, listProject, visibility]);

  const view=React.useRef(reloadAll);
  React.useLayoutEffect(()=>{
    view.current=reloadAll;
    offset.current=0;
    runningOffset.current=section==="running" ? 0 : null;
    reading.current=false;
    displayed.current=null;
    setProgressStale(false);
    setBusyId("");
    setRunningRule("");
    setStopRequests(new Set());
    return ()=>{ view.current=null; latest.current++; };
  },[reloadAll]);

  function canAct() {
    return request && view.current===reloadAll && !actionPending.current;
  }

  function currentSnapshot() {
    return canAct() && !reading.current && mcData && displayed.current===mcData;
  }

  function refresh() {
    if (reading.current || !canAct()) return;
    return reloadAll();
  }

  function selectSection(next) {
    setSection(next);
    const running=next==="running";
    if (running===(runningOffset.current!==null)) return;
    if (running && !mcData?.inboxPage && mcData) return;
    runningOffset.current=running ? 0 : null;
    return reloadAll(offset.current,Boolean(mcData) && !reading.current);
  }

  function moveRunning(page) {
    if (!currentSnapshot() || !natural(page)) return;
    runningOffset.current=page;
    return reloadAll(offset.current,true);
  }

  async function movePage(page,review="") {
    if (!currentSnapshot() || !natural(page)) return;
    setReviewId(review);
    const fromRunning=runningOffset.current!==null;
    if (review) setSection("inbox");
    runningOffset.current=null;
    if (page!==offset.current || fromRunning) await reloadAll(page,true);
  }

  React.useLayoutEffect(() => {
    if (scope.pid && !scopePid) setScope({});
    setErrors({});
    setMcData(null);
    setAutoData({items:[], recentRuns:[]});
    setTemplates([]);
    setNewTpl("");
    setNewTitle("");
    setNewSched("");
    setNewParam("");
    setNewForbidPat("");
    setNewMustContain("");
    setOnlineVerify(false);
    setEditingRule(null);
    setExpandedRuns(false);
    setAskSelections({});
    setClaimChoices({});
    setReviewId("");
    setInboxNotes({});
    setBanner(null);
    reloadAll();
  }, [reloadAll]);

  React.useEffect(() => {
    let disposed = false;
    let unsub = null;
    let timer = null;
    const scheduleReload = (ev) => {
      if (disposed) return;
      if (ev?.topic && !["automations", "supervision", "rail", "turn", "dag", "resync"].includes(ev.topic)) return;
      clearTimeout(timer);
      timer = setTimeout(() => {
        if (!disposed) reloadAll();
      }, 150);
    };
    if (typeof subscribeEvents === "function") {
      unsub = subscribeEvents({ project: scopePid || "" }, scheduleReload);
    } else {
      import("./sciauto-event-stream.js")
        .then((mod) => {
          if (!disposed && typeof mod?.subscribeEvents === "function") {
            unsub = mod.subscribeEvents({ project: scopePid || "" }, scheduleReload);
          }
        })
        .catch(() => {});
    }
    return () => {
      disposed = true;
      clearTimeout(timer);
      unsub?.();
    };
  }, [subscribeEvents, scopePid, reloadAll]);

  function toggleAskOption(itemId, q, opt) {
    setAskSelections((prev) => {
      const byQ = { ...(prev[itemId] || {}) };
      const cur = Array.isArray(byQ[q.id]) ? byQ[q.id] : [];
      if (q.isMultiSelect) {
        byQ[q.id] = cur.includes(opt) ? cur.filter((x) => x !== opt) : [...cur, opt];
      } else {
        byQ[q.id] = [opt];
      }
      return { ...prev, [itemId]: byQ };
    });
  }

  const claimKey = item => `${item.id}:${item.memoryRevision}`;
  async function handleResolveInbox(item, decision = "approve") {
    if (!currentSnapshot() || !canInlineResolve(item)) return;
    const claimType = decision === "approve" ? claimChoices[claimKey(item)] : undefined;
    if (item.needsClassification && decision === "approve" && !claimType) {
      setBanner({ tone: "error", text: "请先核对证据并选择记忆类型。" });
      return;
    }
    const answers = {};
    if (item.kind === "ask_question") {
      if (!item.questions?.length) return;
      for (const q of item.questions) {
        const picks = askSelections[item.id]?.[q.id];
        if (!picks?.length || !picks.every(p => q.options.includes(p))) {
          setBanner({tone:"error", text:"请逐题选择答案，再提交答复。"});
          return;
        }
        answers[q.id] = picks;
      }
    }
    setBusyId(item.id);
    setBanner(null);
    try {
      const res = await request("mission-control", {
        project: item.projectId || activePid,
        op: "resolve-inbox",
        args: {
          itemId: item.id,
          decision,
          projectId: item.projectId || activePid,
          chatId: item.chatId || "",
          workflowId: item.workflowId || "",
          memoryId: item.memoryId || "",
          ...(item.memoryId && { memoryRevision: item.memoryRevision, claimType }),
          proposalId: item.proposalId || "",
          skillId: item.skillId || "",
          requestId: item.requestId || "",
          revision: item.revision ?? 1,
          ...(item.kind === "dag_breakpoint" && {
            workflowRevision: item.workflowRevision, gatedNodes: item.gatedNodes, staleNodes: item.staleNodes,
          }),
          alertId: item.alertId || "",
          note: String(inboxNotes[item.id] || "").trim(),
          ...(item.turnDecision && {turnDecision:item.turnDecision}),
          ...(item.kind === "ask_question" && {answers}),
        },
      });
      if (view.current!==reloadAll) return;
      const submittedTurn = item.kind === "ask_question" || item.kind === "plan_approval";
      if (!res?.ok || (submittedTurn && res.result?.status && res.result.status !== "done")) {
        throw Error(res?.result?.notice || "待办处理未完成，请刷新后核对");
      }
      if (res?.targetChatId && onOpenSession && !item.archived) {
        onOpenSession(item.projectId || activePid, res.targetChatId);
      }
      await reloadAll();
    } catch (err) {
      if (view.current===reloadAll) setBanner({ tone: "error", text: err?.message || "处理收件箱事项失败" });
    } finally {
      if (view.current===reloadAll) setBusyId("");
    }
  }

  async function handleCreateAutomation(ev) {
    ev?.preventDefault?.();
    if (!canAct()) return;
    const schedRow = SCHEDULE_OPTIONS.find(([k]) => k === newSched);
    if (!tplRow || !activePid || !schedRow || !autoData.ready) return;
    if (newTpl === "literature_watch" && !newParam.trim()) {
      setBanner({tone:"error", text:"请输入要追踪的文献主题。"});
      return;
    }
    const params=patrolParams(newTpl,newParam,onlineVerify,newForbidPat,newMustContain);
    setBusyId("create");
    setBanner(null);
    try {
      const result = await request("automations", {
        project: activePid,
        op: "create",
        args: {
          projectId: activePid,
          template: newTpl,
          title: newTitle.trim() || tplRow?.title || "定时科研巡检",
          scheduleKind: schedRow[2],
          intervalMinutes: schedRow[3],
          params,
        },
      });
      if (view.current!==reloadAll) return;
      if (!result?.ok || !checkRuleReceipt(result.automation,activePid,params))
        throw Error("未收到规则创建确认，请刷新后核对");
      setOnlineVerify(false);
      setNewTitle("");
      setNewParam("");
      setNewForbidPat("");
      setNewMustContain("");
      setBanner({ tone: "ok", text: "已创建定时科研自动化规则" });
      await reloadAll();
    } catch (err) {
      if (view.current===reloadAll) setBanner({ tone: "error", text: err?.message || "创建自动化规则失败" });
    } finally {
      if (view.current===reloadAll) setBusyId("");
    }
  }

  async function changeRule(item, op, changes = {}) {
    if (!canAct()) return;
    setBusyId(item.id);
    if (op==="run-now") setRunningRule(item.id);
    setBanner(null);
    try {
      const res = await request("automations", {
        project: item.projectId || activePid, op, args:{id:item.id, ...changes},
      });
      if (view.current!==reloadAll) return;
      if (!res?.ok) throw Error("未收到规则操作确认，请刷新后核对");
      if (op === "run-now") {
        setBanner(runBanner(res,item));
      } else {
        const confirmed = op === "delete" ? res.deleted && res.id === item.id
          : checkRuleReceipt(res.automation,item.projectId,changes.params) &&
            res.automation.id === item.id && (op !== "toggle" || res.automation.enabled === changes.enabled);
        if (!confirmed) throw Error("规则回执不匹配，请刷新后核对");
        if (editingRule?.id === item.id) setEditingRule(null);
        if (op === "update") setBanner({tone:"ok", text:"已保存巡检规则"});
      }
      await reloadAll();
    } catch (err) {
      if (view.current===reloadAll) setBanner({tone:"error", text:err?.message || "巡检操作失败"});
    } finally {
      if (view.current===reloadAll) setRunningRule("");
      if (view.current===reloadAll) setBusyId("");
    }
  }

  function handleSaveRuleEdit(ev) {
    ev.preventDefault?.();
    if (!editingRule) return;
    const schedule = SCHEDULE_OPTIONS.find(([key]) => key === editingRule.schedKey);
    return changeRule(editingRule, "update", {
      title: editingRule.title.trim(),
      ...expectedVersion(editingRule),
      ...(editingRule.onlineVerify!==editingRule.initialOnline && {params:{onlineVerify:editingRule.onlineVerify}}),
      ...(schedule && {scheduleKind:schedule[2], intervalMinutes:schedule[3]}),
    });
  }

  async function handleOpenReceiptDrawer(event, runId, artifactPath = "", projId = activePid, offset) {
    if (!canAct()) return;
    const owner={opener:event?.currentTarget || event?.target || reportOwner.current?.opener,runId,projectId:projId};
    reportOwner.current=owner;
    if (offset===undefined) setReceiptDrawer(null);
    setBanner(null);
    setBusyId(`receipt:${runId || artifactPath}`);
    try {
      const res = await request("automations", {
        project: projId || activePid,
        op: "read-receipt",
        args: { runId, artifactPath, ...(offset!==undefined && {offset}) },
      });
      if (reportOwner.current!==owner) return;
      if (!res?.ok || !res.run || (runId && runId !== res.run.id) || res.run.projectId !== projId) {
        throw Error("未收到当前项目的巡检报告");
      }
      if (offset!==undefined && res.run.metrics?.detailPage?.offset!==offset)
        throw Error("未收到对应页的巡检明细，请刷新报告");
      setReceiptDrawer({run:res.run, markdown:receiptContent(res)});
    } catch (err) {
      if (reportOwner.current===owner) setBanner({ tone: "error", text: err?.message || "读取巡检报告失败" });
    } finally {
      if (view.current===reloadAll) setBusyId("");
    }
  }

  async function handleStopMissionSession(m,job) {
    if (!currentSnapshot() || !job || missionJob(m,mcData)!==job || stopRequests.has(job)) return;
    setBusyId(m.id);
    setBanner(null);
    try {
      const result=await request("stop-turn", { project: m.projectId, chat: m.chatId, job: m.stopId });
      if (view.current!==reloadAll) return;
      if (result?.requested!==true) throw Error("未收到停止确认，请刷新后核对任务状态。");
      setStopRequests(prev=>new Set(prev).add(job));
      await reloadAll();
    } catch (err) {
      if (view.current===reloadAll) setBanner({ tone: "error", text: err?.message || "请求停止任务失败" });
    } finally {
      if (view.current===reloadAll) setBusyId("");
    }
  }

  const { summary, inbox = [], missions = [], inboxPage, missionPage, coverage } = mcData || {};
  const partial=coverageWarning(coverage);
  const loadError=[errors.mission,partial,errors.rules,errors.catalog].filter(Boolean).join(" · ");
  const ready=Boolean(summary);
  const count=value=>{
    if (!ready || progressStale) return "—";
    if (!partial) return String(value);
    return value ? "≥"+value : "—";
  };
  const total=count(summary?.inboxCount ?? inbox.length);
  const showInbox=ready && (section==="all" || section==="inbox");
  const runningOnly=section==="running";
  const activeMissions=missions.filter(isRunning);
  const runningCount=count(inboxPage && natural(summary.activeCount) ? summary.activeCount : activeMissions.length);
  const recentCount=count(summary?.missionCount ?? missions.length);
  const shownMissions=runningOnly ? activeMissions : missions;
  const showMissions=ready && (section==="all" || section==="missions" || runningOnly);
  const showAutomations=autoData.ready && (section==="all" || section==="automations");
  const locked=Boolean(busyId || refreshing || progressStale);
  const watching=runningRule || autoData.recentRuns.some(runningPatrol);
  useProgramRefresh(watching && JSON.stringify([activePid,scopePid]), async current=>{
    if (current() && !reading.current) await reloadAll();
  });
  function stopResult(message) {
    if (view.current!==reloadAll) return;
    setBanner(message);
    reloadAll();
  }
  const live=showMissions && !refreshing && !busyId && shownMissions.some(m=>m.kind==="dag" && activeProgram(m.programProgress));
  const progressError=useProgramRefresh(live && JSON.stringify([activePid,scopePid]),async current=>{
    const seq=latest.current;
    const result=await readPanel("总控",readSnapshot(request,activePid,scopePid,offset.current,runningOffset.current));
    if (!current() || seq!==latest.current || reading.current || actionPending.current) return;
    if (result.error) {
      displayed.current=null;
      setProgressStale(true);
      if (!scopePid) summaryRef.current?.(null,null);
      throw Error(result.error);
    }
    publishMissions(result.data);
  });

  return h(
    "div",
    { "data-mission-hub": "true", className: "sciauto-mc-root" },
    h(
      "header",
      { className: "sciauto-mc-header" },
      h(
        "div",
        { className: "sciauto-mc-title-wrap" },
        h(
          "h1",
          { className: "sciauto-workspace-title sciauto-mc-title" },
          h(TargetSvg, { className: "size-4 shrink-0" }),
          h("span", null, "总控与自动化"),
        ),
      ),
      h(MissionShortcuts, {section, onSelect:selectSection, rows:[
        ["inbox", "待办事项", total],
        ["running", "运行中", runningCount],
        ["missions", "近期任务", recentCount],
        ["automations", "定时规则", autoData.ready ? String(autoData.items.length) : "—"],
      ]}),
      h(
        "div",
        { className: "sciauto-mc-inbox-actions" },
        projects.length > 1 &&
          h(
            StudioSelect,
            {
              "aria-label": "按课题筛选总控范围",
              value: scopePid,
              disabled: Boolean(busyId), onChange: (e) => setScope({owner:project?.id,pid:e.target.value}),
              className: "sciauto-mc-input",
            },
            h("option", { value: "" }, "全部科研课题"),
            projects.map((p) => h("option", { key: p.id, value: p.id }, p.title || p.id)),
          ),
        h(
          Button,
          { size: "sm", variant: "outline", disabled:refreshing || Boolean(busyId), onClick:refresh },
          h(RefreshSvg, { className: "size-3.5" }),
          refreshing?"刷新中…":loadError || progressStale?"重试":"刷新",
        ),
      ),
      HealthDiagnostics && h(HealthDiagnostics,{key:activePid,request,project:activePid,compact:true}),
    ),

    !mcData && !loadError && h("p", {role:"status", className:"sciauto-mc-empty"}, "正在读取项目进度…"),
    loadError && h("p", {role:"alert", className:"sciauto-banner-error"}, loadError),
    progressStale && h("p",{role:"alert",className:"sciauto-banner-error"},"总控暂不可达，当前为上次进度，请重试后处理待办。"),
    banner &&
      h(
        "p",
        {
          role: ["error", "attention"].includes(banner.tone) ? "alert" : "status",
          "data-tone":banner.tone,
          className: "sciauto-mc-empty",
        },
        banner.text,
      ),

    /* 1. Attention Inbox */
    showInbox &&
      h(
        "section",
        { "data-attention-inbox": "true", "aria-label": "待办收件箱", className: "sciauto-mc-section" },
        h(
          "div",
          { className: "sciauto-mc-section-head" },
          h("strong", null, `待办收件箱 (${total})`),
          inboxPage?.total>inboxPage?.limit
            ? h(MissionPager,{page:inboxPage,busy:locked,move:movePage,label:"待办"})
            : h("span", { className: "sciauto-mc-sub" }, "集中处理方案、提问、工具授权和巡检提醒"),
        ),
        inbox.length === 0
          ? h("p", { className: "sciauto-mc-empty" }, partial || progressStale ? "已读取范围内暂无待办，仍有状态待核对。" : "当前范围内暂无待办。")
          : h(
              "ul",
              { className: "sciauto-mc-inbox-list" },
              inbox.map((item) =>
                h(
                  "li",
                  { key: item.id, "data-inbox-item": item.id, className: "sciauto-mc-inbox-row",
                    tabIndex: -1, ref: item.id === reviewId ? reviewRow : null },
                  h(
                    "div",
                    { className: "sciauto-mc-inbox-main" },
                    h("span", { className: "sciauto-mc-status-pill", "data-tone": item.severity }, INBOX_KIND_LABELS[item.kind] || item.kind),
                    h("strong", null, item.title),
                    h("span", { className: "sciauto-mc-sub" }, item.subtitle),
                    item.kind === "dag_breakpoint" &&
                      (item.staleNodes?.length > 0 || item.gatedNodes?.length > 0) &&
                      h(
                        "div",
                        { className: "flex flex-wrap gap-1 pt-1" },
                        ...(item.staleNodes || []).map((nid) =>
                          h("code", { key: `st-${nid}`, className: "sciauto-mc-code" }, `待重验:${nid}`),
                        ),
                        ...(item.gatedNodes || []).map((nid) =>
                          h("code", { key: `gt-${nid}`, className: "sciauto-mc-code" }, `门禁:${nid}`),
                        ),
                      ),
                    item.needsClassification &&
                      h("div", { className: "flex flex-wrap items-center gap-1.5 pt-1" },
                        h("span", { className: "sciauto-mc-sub" }, "请核对证据并选择记忆类型"),
                        Object.entries(item.claimTypes || {}).map(([type, label]) => {
                          const key = claimKey(item), chosen = claimChoices[key] === type;
                          return h("button", {
                            key: type, type: "button", "data-inbox-claim-type": type, "aria-pressed": chosen,
                            className: "sciauto-mc-tab", "data-active": String(chosen),
                            onClick: () => setClaimChoices(prev => ({ ...prev, [key]: type })),
                          }, label);
                        }),
                      ),
                    item.kind === "ask_question" &&
                      Array.isArray(item.questions) &&
                      item.questions.map((q) => {
                        const selected = askSelections[item.id]?.[q.id] || [];
                        return h(
                          "div",
                          { key: q.id, className: "flex flex-wrap items-center gap-1.5 pt-1" },
                          h("span", { className: "sciauto-mc-sub" }, q.question),
                          (q.options || []).map((opt) =>
                            h(
                              "button",
                              {
                                key: opt,
                                type: "button",
                                "data-inbox-ask-option": `${q.id}:${opt}`,
                                "aria-pressed": selected.includes(opt),
                                onClick: () => toggleAskOption(item.id, q, opt),
                                className: "sciauto-mc-tab",
                                "data-active": String(selected.includes(opt)),
                              },
                              opt,
                            ),
                          ),
                        );
                      }),
                    ["plan_approval", "ask_question", "dag_breakpoint"].includes(item.kind) &&
                      h("input", {
                        type: "text",
                        "data-inbox-note-input": item.id,
                        value: inboxNotes[item.id] || "",
                        onChange: (e) => setInboxNotes((prev) => ({ ...prev, [item.id]: e.target.value })),
                        placeholder:
                          item.kind === "plan_approval"
                            ? "补充执行要求或修订意见（选填）…"
                            : item.kind === "ask_question"
                              ? "补充参数说明（选填）…"
                              : "门禁放行备注（选填）…",
                        className: "sciauto-mc-input mt-1",
                      }),
                  ),
                  h(
                    "div",
                    { className: "sciauto-mc-inbox-actions" },
                    item.kind === "automation_alert" &&
                      (item.runId || item.artifactPath) &&
                      h(
                        Button,
                        {
                          size: "sm",
                          variant: "outline",
                          "data-inbox-view-receipt": item.id, disabled:Boolean(busyId),
                          onClick: event => handleOpenReceiptDrawer(event,item.runId || "", item.artifactPath || "", item.projectId || activePid),
                        },
                        "查看报告",
                      ),
                    canInlineResolve(item) &&
                      h(
                        Button,
                        {
                          size: "sm",
                          variant: "default",
                          "data-inbox-resolve": item.id,
                          disabled: locked || (item.needsClassification && !claimChoices[claimKey(item)]),
                          onClick: () => handleResolveInbox(item, item.kind === "automation_alert" ? "dismiss" : "approve"),
                        },
                        h(CheckSvg, { className: "size-3.5" }),
                        primaryResolveLabel(item),
                      ),
                    ["memory_proposal", "micro_skill_candidate", "tool_permission", "plan_approval", "dag_breakpoint"].includes(item.kind) &&
                      h(
                        Button,
                        {
                          size: "sm",
                          variant: "outline",
                          disabled: locked,
                          onClick: () => handleResolveInbox(item, "reject"),
                        },
                        item.kind === "plan_approval" ? "退回修订" : item.kind === "dag_breakpoint" ? "暂停门禁" : "拒绝",
                      ),
                    h(MissionLink,{item,open:onOpenSession,workflow:onOpenWorkflow,project:activePid,inbox:true}),
                  ),
                ),
              ),
            ),
      ),

    /* 2. Mission Control Concurrent Card Wall */
    showMissions &&
      h(
        "section",
        { "data-mission-control-wall": "true", "aria-label": "并发总控卡片墙", className: "sciauto-mc-section" },
        h(
          "div",
          { className: "sciauto-mc-section-head" },
          h("strong", null, runningOnly ? "运行中的任务 ("+runningCount+")" : "近期任务进度 ("+recentCount+")"),
          runningOnly && h(MissionPager,{page:missionPage,busy:locked,move:moveRunning,label:"运行任务"}),
          runningOnly
            ? h(Button, {size:"sm", variant:"outline", onClick:() => selectSection("missions")}, "查看近期任务")
            : h("span", { className: "sciauto-mc-sub" }, "此处仅展示近期任务，运行中与待办按所选范围汇总"),
        ),
        progressError && h("p",{role:"status",className:"sciauto-mc-sub"},progressError),
        shownMissions.length === 0
          ? h("p", { className: "sciauto-mc-empty", role:"status" }, refreshing ? "正在读取任务进度…" :
            runningOnly ? "已读取范围内暂无运行项。" : "暂无可展示的近期任务。")
          : h(
              "div",
              { className: "sciauto-mc-grid" },
              shownMissions.map((m) => {
                const unknown=missionStatus(m)==="unknown";
                const prog = m.stepProgress || { done: 0, total: 0, label: "待命" };
                const pct = prog.total > 0 ? Math.min(100, Math.round((prog.done / prog.total) * 100)) : 0;
                const ds = m.diffStats || { filesChanged: 0, additions: 0, deletions: 0 };
                const job=missionJob(m,mcData);
                const stopping=stopRequests.has(job);
                return h(
                  "article",
                  { key: `${m.projectId}:${m.id}`, "data-mission-card": m.id, className: "sciauto-mc-card" },
                  h(
                    "div",
                    { className: "sciauto-mc-card-top" },
                    h("span", { className: "sciauto-mc-sub" }, `${m.projectTitle || "科研课题"} · ${m.model || "模型"}`),
                    h("span", { className: "sciauto-mc-status-pill", "data-tone": missionStatus(m) }, m.taskState?.label || m.workflowLabel || STATUS_LABELS[missionStatus(m)] || missionStatus(m)),
                  ),
                  h("strong", { className: "sciauto-mc-title" }, m.title),
                  (!unknown || m.stepProgress) && h(
                    "div",
                    { className: "sciauto-mc-progress-row" },
                    h(
                      "div",
                      { className: "sciauto-mc-progress-track" },
                      h("div", { className: "sciauto-mc-progress-fill", style: { width: `${pct}%` } }),
                    ),
                    h("code", { className: "sciauto-mc-code" }, prog.label,m.kind==="dag" && prog.total>0?" 个节点":""),
                  ),
                  m.kind==="dag" && h(ProgramProgress,{value:m.programProgress}),
                  h("p", { className: "sciauto-mc-focus" }, m.focus || (unknown ? "请核对最近的执行记录" : "等待下一步指令")),
                  h(
                    "div",
                    { className: "sciauto-mc-card-foot" },
                    h(
                      "div",
                      { className: "sciauto-mc-inbox-actions" },
                      (ds.additions > 0 || ds.deletions > 0 || ds.filesChanged > 0) &&
                        h(
                          "span",
                          { className: "sciauto-mc-code" },
                          ds.filesChanged > 0 ? `${ds.filesChanged} 文件 ` : "",
                          h("span", { className: "sciauto-mc-diff-add" }, `+${ds.additions}`),
                          " ",
                          h("span", { className: "sciauto-mc-diff-del" }, `-${ds.deletions}`),
                        ),
                      m.elapsedLabel && h("span", { className: "sciauto-mc-sub" }, m.elapsedLabel),
                    ),
                    h(
                      "div",
                      { className: "sciauto-mc-inbox-actions" },
                      job &&
                        h(
                          Button,
                          {
                            size: "sm",
                            variant: "outline",
                            disabled: locked || stopping,
                            onClick: () => handleStopMissionSession(m,job),
                          },
                          stopping ? "已请求停止" : "停止运行",
                        ),
                      m.pendingInboxId &&
                        (natural(m.pendingInboxOffset) || inbox.some((it) => it.id === m.pendingInboxId)) &&
                        h(
                          Button,
                          {
                            size: "sm",
                            variant: "default",
                            disabled: locked,
                            onClick: () => movePage(m.pendingInboxOffset ?? offset.current,m.pendingInboxId),
                          },
                          "查看待办",
                        ),
                      h(MissionLink,{item:m,open:onOpenSession,workflow:onOpenWorkflow,project:activePid}),
                    ),
                  ),
                );
              }),
            ),
      ),

    /* 3. Scheduled Research Automations */
    showAutomations &&
      h(
        "section",
        { "data-automations-panel": "true", "aria-label": "定时科研自动化", className: "sciauto-mc-section" },
        h(
          "div",
          { className: "sciauto-mc-section-head" },
          h("strong", null, `定时规则 (${autoData.items.length})`),
          h("span", { className: "sciauto-mc-sub" }, editingRule?"正在编辑规则":"软件运行时按计划检查，也可立即运行"),
        ),
        !editingRule && !errors.catalog && h(
          "form",
          { onSubmit: handleCreateAutomation, className: "sciauto-mc-create-card" },
          h(
            "div",
            { className: "sciauto-mc-form-row" },
            h(
              StudioSelect,
              {
                "aria-label": "选择自动化巡检模板",
                value: newTpl,
                disabled: !templates.length || busyId==="create", onChange: (e) => { setNewTpl(e.target.value); setNewParam(""); setNewSched(""); setOnlineVerify(false); },
                className: "sciauto-mc-input",
              },
              templates.map((t) => h("option", { key: t.id, value: t.id }, t.title)),
            ),
            h(
              StudioSelect,
              {
                "aria-label": "选择巡检周期",
                disabled: busyId==="create",
                value: newSched,
                onChange: (e) => setNewSched(e.target.value),
                className: "sciauto-mc-input",
              },
              SCHEDULE_OPTIONS.map(([key, lbl]) => h("option", { key, value: key }, lbl)),
            ),
            h("input", {
              "aria-label": "自动化规则标题",
              disabled: busyId==="create",
              value: newTitle,
              onChange: (e) => setNewTitle(e.target.value),
              placeholder: "规则名称（选填，留空沿用模板标题）",
              className: "sciauto-mc-input",
            }),
            (newTpl === "literature_watch" || newTpl === "manuscript_citation_check" || newTpl === "custom_research_patrol") &&
              h("input", {
                "aria-label": "巡检参数",
                disabled: busyId==="create",
                value: newParam,
                onChange: (e) => setNewParam(e.target.value),
                placeholder:
                  newTpl === "literature_watch"
                    ? "检索主题（如 cryo-EM heterogeneity）"
                    : newTpl === "custom_research_patrol"
                      ? "目标通配符（如 results/*.json）"
                      : tplRow?.paramSchema?.manuscriptPath || "主文稿相对路径（如 paper/main.tex）",
                className: "sciauto-mc-input",
              }),
            newTpl === "custom_research_patrol" &&
              h("input", {
                "aria-label": "禁用异常模式",
                disabled: busyId==="create",
                value: newForbidPat,
                onChange: (e) => setNewForbidPat(e.target.value),
                placeholder: "禁止命中（如 NaN|Infinity|TODO）",
                className: "sciauto-mc-input",
              }),
            newTpl === "custom_research_patrol" &&
              h("input", {
                "aria-label": "必含复现标记",
                disabled: busyId==="create",
                value: newMustContain,
                onChange: (e) => setNewMustContain(e.target.value),
                placeholder: "必含标记（如 random_seed）",
                className: "sciauto-mc-input",
              }),
            h(
              Button,
              { type: "submit", size: "sm", variant: "default", disabled: Boolean(busyId || !tplRow || !activePid) },
              h(PlusSvg, { className: "size-3.5" }),
              "添加定时规则",
            ),
          ),
          h("div",{className:"sciauto-mc-form-row mt-1"},
            h("span",{className:"sciauto-mc-sub"},"执行工程 · "+(projects.find(p=>p.id===activePid)?.title || project?.title || activePid)),
            newTpl===CITATION && h(CitationConsent,{checked:onlineVerify,disabled:busyId==="create",onChange:setOnlineVerify}),
            newTpl==="literature_watch" && h("span",{className:"sciauto-mc-sub"},"每次巡检将向 OpenAlex 提交检索主题。")),
        ),
        editingRule &&
          h(
            "form",
            { "data-automation-edit-form": editingRule.id, onSubmit: handleSaveRuleEdit, className: "sciauto-mc-create-card" },
            h(
              "div",
              { className: "sciauto-mc-form-row" },
              h("input", {
                ref:ruleTitle, "aria-label": "编辑规则标题",
                disabled: Boolean(busyId),
                value: editingRule.title,
                onChange: (e) => setEditingRule((r) => ({ ...r, title: e.target.value })),
                className: "sciauto-mc-input",
              }),
              h(
                StudioSelect,
                {
                  "aria-label": "编辑巡检周期",
                  disabled: Boolean(busyId),
                  value: editingRule.schedKey,
                  onChange: (e) => setEditingRule((r) => ({ ...r, schedKey: e.target.value })),
                  className: "sciauto-mc-input",
                },
                h("option", {value:""}, editingRule.scheduleLabel || "保持当前周期"),
                SCHEDULE_OPTIONS.map(([key, lbl]) => h("option", { key, value: key }, lbl)),
              ),
              h(
                Button,
                { type: "submit", size: "sm", variant: "default", disabled:Boolean(busyId), "data-automation-edit-save": editingRule.id },
                "保存修改",
              ),
              h(
                Button,
                { type: "button", size: "sm", variant: "ghost", disabled:Boolean(busyId), onClick: () => setEditingRule(null) },
                "取消",
              ),
            ),
            editingRule.template===CITATION && h("div",{className:"sciauto-mc-form-row mt-1"},
              h("span",{className:"sciauto-mc-sub break-all"},editingRule.manuscript || "工程内文稿"),
              h(CitationConsent,{checked:editingRule.onlineVerify,
                disabled:Boolean(busyId),onChange:checked=>setEditingRule(r=>({...r,onlineVerify:checked}))})),
          ),
        autoData.items.length === 0
          ? h("p", { className: "sciauto-mc-empty" }, "尚未创建定时科研自动化规则，可在上方选择模板一键添加。")
          : h(
              "div",
              { className: "sciauto-mc-grid" },
              autoData.items.map((auto) =>
                h(
                  "article",
                  { key: auto.id, "data-automation-card": auto.id, className: "sciauto-mc-card" },
                  h(
                    "div",
                    { className: "sciauto-mc-card-top" },
                    h("span", { className: "sciauto-mc-sub" }, `${auto.scheduleLabel || "定时"} · 已运行 ${auto.runCount || 0} 次`),
                    h(
                      "span",
                      { className: "sciauto-mc-status-pill", "data-tone": auto.enabled ? (auto.lastStatus || "ok") : "idle" },
                      !auto.enabled ? "已暂停" : STATUS_LABELS[auto.lastStatus] || "已启用",
                    ),
                  ),
                  h("strong", { className: "sciauto-mc-title" }, auto.title),
                  h("span",{className:"sciauto-mc-sub break-all"},
                    [projects.find(p=>p.id===auto.projectId)?.title || auto.projectId,executionScope(auto)].filter(Boolean).join(" · ")),
                  auto.lastSummary && h("p", { className: "sciauto-mc-focus" }, auto.lastSummary),
                  h(
                    "div",
                    { className: "sciauto-mc-card-foot" },
                    h(
                      "div",
                      { className: "sciauto-mc-inbox-actions" },
                      h(
                        Button,
                        {
                          size: "sm",
                          variant: "secondary",
                          "data-automation-run-now": auto.id,
                          disabled: Boolean(busyId) || autoData.recentRuns.some(r=>sameRule(r,auto) && runningPatrol(r)),
                          onClick: () => changeRule(auto, "run-now", manualRun(auto)),
                        },
                        h(PlaySvg, { className: "size-3.5" }),
                        runningRule === auto.id ? "运行中…" : "立即运行",
                      ),
                      h(LatestRuleReport,{rule:auto,runs:autoData.recentRuns,busy:Boolean(busyId),open:handleOpenReceiptDrawer}),
                      h(
                        Button,
                        {
                          size: "sm",
                          variant: "outline",
                          disabled: Boolean(busyId),
                          onClick: () => changeRule(auto, "toggle", {enabled:!auto.enabled,...expectedVersion(auto)}),
                        },
                        auto.enabled ? "暂停" : "启用",
                      ),
                      h(
                        Button,
                        {
                          size: "sm",
                          variant: "ghost",
                          "data-automation-edit": auto.id,
                          disabled: Boolean(busyId),
                          onClick: () =>
                            setEditingRule({
                              id: auto.id,
                              updatedAt:auto.updatedAt,manuscript:auto.params?.manuscriptPath,
                              template:auto.template,initialOnline:auto.params?.onlineVerify===true,
                              onlineVerify:auto.params?.onlineVerify===true,
                              projectId: auto.projectId || activePid,
                              title: auto.title || "",
                              schedKey: "", scheduleLabel: auto.scheduleLabel,
                            }),
                        },
                        "编辑",
                      ),
                    ),
                    h(RuleDelete, {key:JSON.stringify([auto.projectId,auto.id,auto.title]), rule:auto,
                      busy:Boolean(busyId), onConfirm:() => changeRule(auto, "delete",expectedVersion(auto))}),
                  ),
                ),
              ),
            ),
        autoData.recentRuns.length > 0 &&
          h(
            "div",
            { className: "sciauto-mc-run-list" },
            h("div",{className:"sciauto-mc-section-head"},
              h("strong",{className:"sciauto-mc-sub"},"最近巡检报告"),
              autoData.recentRuns.length>INITIAL_REPORTS && h(Button,{
                size:"sm",variant:"ghost","data-expand-receipts":"true","aria-expanded":expandedRuns,
                onClick:()=>setExpandedRuns(v=>!v),
              },expandedRuns?"收起":"展开 "+autoData.recentRuns.length+" 份报告")),
            (expandedRuns?autoData.recentRuns:autoData.recentRuns.slice(0,INITIAL_REPORTS)).map((r) =>
              h(
                "div",
                { key: r.id, "data-automation-run-receipt": r.id, className: "sciauto-mc-run-row" },
                h(
                  "div",
                  { className: "sciauto-mc-inbox-main" },
                  h("span", { className: "sciauto-mc-status-pill", "data-tone": r.status }, STATUS_LABELS[r.status] || r.status),
                  h("strong", null, r.title),
                  h("span", { className: "sciauto-mc-sub" }, r.summary),
                  h(PatrolDetails,{run:r}),
                ),
                h(
                  "div",
                  { className: "sciauto-mc-inbox-actions" },
                  r.artifactPath && h("code", { className: "sciauto-mc-code" }, r.artifactPath),
                  runningPatrol(r) ? h(StopPatrol,{run:r,request,onResult:stopResult}) : h(
                    Button,
                    {
                      size: "sm",
                      variant: "outline",
                      "data-automation-view-receipt": r.id, disabled:Boolean(busyId),
                      onClick: event => handleOpenReceiptDrawer(event,r.id, r.artifactPath || "", r.projectId || activePid),
                    },
                    "查看报告",
                  ),
                  !runningPatrol(r) && h("span", { className: "sciauto-mc-code" }, Number.isFinite(r.durationMs) ? `${r.durationMs} ms` : "耗时未知"),
                ),
              ),
            ),
          ),
      ),

    receiptDrawer &&
      h(
        "section",
        {
          ref:reportPanel,tabIndex:-1,"data-automation-receipt-drawer": "true",
          "aria-label": "巡检报告审阅抽屉",
          className: "sciauto-mc-section",
        },
        h(
          "div",
          { className: "sciauto-mc-section-head" },
          h("strong", null, `巡检报告全文：${receiptDrawer.run?.title || receiptDrawer.run?.id || "回执"}`),
          h(
            Button,
            { size: "sm", variant: "outline", onClick: closeReport },
            "收起报告",
          ),
        ),
        h(PatrolDetails,{run:receiptDrawer.run,expanded:true}),
        h(ReceiptPages,{page:receiptDrawer.run.metrics?.detailPage,busy:Boolean(busyId),
          load:offset=>handleOpenReceiptDrawer(null,receiptDrawer.run.id,receiptDrawer.run.artifactPath,
            receiptDrawer.run.projectId,offset)}),
        receiptDrawer.run?.metrics?.citationTiers &&
          h(
            "div",
            { "data-citation-coverage-tiers": "true", className: "flex flex-wrap gap-2 py-1.5 text-xs" },
            h(
              "span",
              { className: "sciauto-mc-status-pill", "data-tone": receiptDrawer.run.metrics.citationAuditVersion >= 3 ? "ok" : "attention" },
              receiptDrawer.run.metrics.citationAuditVersion >= 3
                ? `已核对题名与年份：${tierCount(receiptDrawer.run.metrics,"external_verified")}`
                : "旧版引文回执，建议重新巡检",
            ),
            h(
              "span",
              { className: "sciauto-mc-status-pill", "data-tone": "idle" },
              `仅本地匹配·未外核：${tierCount(receiptDrawer.run.metrics,"local_bib_only")}`,
            ),
            h(
              "span",
              { className: "sciauto-mc-status-pill", "data-tone": "attention" },
              `元数据冲突存疑：${tierCount(receiptDrawer.run.metrics,"metadata_conflict")}`,
            ),
            h(
              "span",
              { className: "sciauto-mc-status-pill", "data-tone": "error" },
              `缺失引用键：${tierCount(receiptDrawer.run.metrics,"missing_key")}`,
            ),
          ),
        h(
          "pre",
          {
            className:
              "max-h-80 overflow-auto whitespace-pre-wrap rounded-xl border bg-background/70 p-3 font-mono text-xs leading-relaxed",
          },
          receiptDrawer.markdown || "（报告正文为空）",
        ),
      ),
  );
}
