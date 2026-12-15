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
};

const STATUS_LABELS = {
  running: "运行中",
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

// The server returns the most recent 25 runs in descending order across projects.
function LatestRuleReport({rule,runs,busy,open}) {
  const latest=runs.find(run=>run.id && run.automationId===rule.id && run.projectId===rule.projectId);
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

function missionJob(m,project) {
  return JSON.stringify([m.projectId || project,m.chatId,m.stopId]);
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
}) {
  const [section, setSection] = React.useState(initialSection || "all");
  React.useEffect(() => {
    if (initialSection) setSection(initialSection);
  }, [initialSection]);
  const [scopePid, setScopePid] = React.useState("");
  const activePid = scopePid || project?.id || projects[0]?.id || "";
  const [mcData, setMcData] = React.useState(null);
  const [autoData, setAutoData] = React.useState({ items: [], recentRuns: [] });
  const [templates, setTemplates] = React.useState([]);
  const [loadError, setLoadError] = React.useState("");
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
  }, [section, reviewId]);
  const [editingRule, setEditingRule] = React.useState(null);
  const [receiptDrawer, setReceiptDrawer] = React.useState(null);
  const [expandedRuns,setExpandedRuns]=React.useState(false);
  const reportPanel=React.useRef(null);
  const reportOwner=React.useRef(null);
  const ruleTitle=React.useRef(null);
  React.useLayoutEffect(()=>{
    reportOwner.current=null;
    setReceiptDrawer(null);
  },[section,activePid,scopePid]);
  React.useLayoutEffect(()=>{
    if (receiptDrawer) revealPanel(reportPanel.current);
  },[receiptDrawer]);
  React.useLayoutEffect(()=>{
    if (editingRule) revealPanel(ruleTitle.current);
  },[editingRule?.id]);
  function closeReport() {
    setReceiptDrawer(null);
    revealPanel(reportOwner.current);
    reportOwner.current=null;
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

  const reloadAll = React.useCallback(async () => {
    if (typeof request !== "function") return;
    const seq = ++latest.current;
    reading.current=true;
    setRefreshing(true);
    try {
      const [mc, rules, catalog] = await Promise.all([
        request("mission-control", { project: activePid, op:"snapshot", args:{projectFilter:scopePid} }),
        request("automations", { project: activePid, op:"list", args:{} }),
        request("automations", { project: activePid, op:"templates", args:{} }),
      ]);
      if (seq !== latest.current) return;
      if (!mc?.ok || !mc.summary || !Array.isArray(mc.inbox) || !Array.isArray(mc.missions)
          || !rules?.ok || !Array.isArray(rules.items) || !catalog?.ok || !Array.isArray(catalog.templates)) {
        throw Error("总控数据不完整，请刷新重试");
      }
      const inScope = row => !scopePid || row.projectId === scopePid;
      const jobs = new Set(mc.missions.filter(m=>m.status==="running").map(m=>missionJob(m,activePid)));
      setStopRequests(prev=>prev.size ? new Set([...prev].filter(key=>jobs.has(key))) : prev);
      setMcData(mc);
      setAutoData({items:rules.items.filter(inScope), recentRuns:(rules.recentRuns || []).filter(inScope)});
      setTemplates(catalog.templates);
      setLoadError("");
      if (!scopePid) summaryRef.current?.(mc.summary);
    } catch (err) {
      if (seq === latest.current) setLoadError(err?.message || "读取总控台失败");
    } finally {
      if (seq===latest.current) {
        reading.current=false;
        setRefreshing(false);
      }
    }
  }, [request, activePid, scopePid]);

  function refresh() {
    if (reading.current || actionPending.current) return;
    return reloadAll();
  }

  React.useEffect(() => {
    setLoadError("");
    setMcData(null);
    setAutoData({items:[], recentRuns:[]});
    setTemplates([]);
    setNewTpl("");
    setNewTitle("");
    setNewSched("");
    setNewParam("");
    setNewForbidPat("");
    setNewMustContain("");
    setEditingRule(null);
    setExpandedRuns(false);
    setAskSelections({});
    setClaimChoices({});
    setReviewId("");
    setInboxNotes({});
    setBanner(null);
    reloadAll();
    return () => { latest.current++; };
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
    if (!request || actionPending.current) return;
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
      const submittedTurn = item.kind === "ask_question" || item.kind === "plan_approval";
      if (!res?.ok || (submittedTurn && res.result?.status && res.result.status !== "done")) {
        throw Error(res?.result?.notice || "待办处理未完成，请刷新后核对");
      }
      if (res?.targetChatId && onOpenSession) {
        onOpenSession(item.projectId || activePid, res.targetChatId);
      }
      await reloadAll();
    } catch (err) {
      setBanner({ tone: "error", text: err?.message || "处理收件箱事项失败" });
    } finally {
      setBusyId("");
    }
  }

  async function handleCreateAutomation(ev) {
    ev?.preventDefault?.();
    if (!request || actionPending.current) return;
    const schedRow = SCHEDULE_OPTIONS.find(([k]) => k === newSched);
    if (!tplRow || !activePid || !schedRow || loadError) return;
    if (newTpl === "literature_watch" && !newParam.trim()) {
      setBanner({tone:"error", text:"请输入要追踪的文献主题。"});
      return;
    }
    const params =
      newTpl === "literature_watch"
        ? { query: newParam.trim() }
        : newTpl === "manuscript_citation_check" && newParam.trim()
          ? { manuscriptPath: newParam.trim() }
          : newTpl === "custom_research_patrol"
            ? {
                targetGlob: newParam.trim() || "*.tex",
                forbidPattern: newForbidPat.trim(),
                mustContain: newMustContain.trim(),
              }
            : {};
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
      if (!result?.ok || !result.automation?.id) throw Error("未收到规则创建确认，请刷新后核对");
      setNewTitle("");
      setNewParam("");
      setNewForbidPat("");
      setNewMustContain("");
      setBanner({ tone: "ok", text: "已创建定时科研自动化规则" });
      await reloadAll();
    } catch (err) {
      setBanner({ tone: "error", text: err?.message || "创建自动化规则失败" });
    } finally {
      setBusyId("");
    }
  }

  async function changeRule(item, op, changes = {}) {
    if (!request || actionPending.current) return;
    setBusyId(item.id);
    setBanner(null);
    try {
      const res = await request("automations", {
        project: item.projectId || activePid, op, args:{id:item.id, ...changes},
      });
      if (!res?.ok) throw Error("未收到规则操作确认，请刷新后核对");
      if (op === "run-now") {
        if (res.skippedInFlight) {
          setBanner({tone:"idle", text:res.message || "巡检正在运行，已跳过重复触发"});
        } else {
          const run = res.run;
          if (run?.automationId !== item.id || !["ok", "attention", "error"].includes(run?.status)) {
            throw Error("未收到当前规则的运行回执，请刷新后核对");
          }
          setBanner({tone:run.status, text:run.summary || STATUS_LABELS[run.status]});
        }
      } else {
        const confirmed = op === "delete" ? res.deleted && res.id === item.id
          : res.automation?.id === item.id && (op !== "toggle" || res.automation.enabled === changes.enabled);
        if (!confirmed) throw Error("规则回执不匹配，请刷新后核对");
        if (editingRule?.id === item.id) setEditingRule(null);
        if (op === "update") setBanner({tone:"ok", text:"已保存巡检规则"});
      }
      await reloadAll();
    } catch (err) {
      setBanner({tone:"error", text:err?.message || "巡检操作失败"});
    } finally {
      setBusyId("");
    }
  }

  function handleSaveRuleEdit(ev) {
    ev.preventDefault?.();
    if (!editingRule) return;
    const schedule = SCHEDULE_OPTIONS.find(([key]) => key === editingRule.schedKey);
    return changeRule(editingRule, "update", {
      title: editingRule.title.trim(),
      ...(schedule && {scheduleKind:schedule[2], intervalMinutes:schedule[3]}),
    });
  }

  async function handleOpenReceiptDrawer(event, runId, artifactPath = "", projId = activePid) {
    if (!request || actionPending.current) return;
    const owner=event?.currentTarget || event?.target;
    reportOwner.current=owner;
    setReceiptDrawer(null);
    setBanner(null);
    setBusyId(`receipt:${runId || artifactPath}`);
    try {
      const res = await request("automations", {
        project: projId || activePid,
        op: "read-receipt",
        args: { runId, artifactPath },
      });
      if (reportOwner.current!==owner) return;
      if (!res?.ok || !res.run || (runId && runId !== res.run.id) || res.run.projectId !== projId) {
        throw Error("未收到当前项目的巡检报告");
      }
      setReceiptDrawer({run:res.run, markdown:String(res.markdown || "")});
    } catch (err) {
      if (reportOwner.current===owner) setBanner({ tone: "error", text: err?.message || "读取巡检报告失败" });
    } finally {
      setBusyId("");
    }
  }

  async function handleStopMissionSession(m) {
    if (!request || !m.chatId || !m.stopId || actionPending.current) return;
    const job=missionJob(m,activePid);
    if (stopRequests.has(job)) return;
    setBusyId(m.id);
    setBanner(null);
    try {
      const result=await request("stop-turn", { project: m.projectId || activePid, chat: m.chatId, job: m.stopId });
      if (result?.requested!==true) throw Error("未收到停止确认，请刷新后核对任务状态。");
      setStopRequests(prev=>new Set(prev).add(job));
      await reloadAll();
    } catch (err) {
      setBanner({ tone: "error", text: err?.message || "请求停止任务失败" });
    } finally {
      setBusyId("");
    }
  }

  const { summary, inbox = [], missions = [] } = mcData || {};
  const ready = Boolean(summary && !loadError);
  const count = value => ready && Number.isFinite(value) ? String(value) : "—";
  const showInbox = ready && (section === "all" || section === "inbox");
  const runningOnly = section === "running";
  const activeMissions = missions.filter(m => m.status === "running");
  const shownMissions = runningOnly ? activeMissions : missions;
  const showMissions = ready && (section === "all" || section === "missions" || runningOnly);
  const showAutomations = ready && (section === "all" || section === "automations");
  const live=showMissions && !refreshing && !busyId && shownMissions.some(m=>m.kind==="dag" && activeProgram(m.programProgress));
  const progressError=useProgramRefresh(live && JSON.stringify([activePid,scopePid]),async current=>{
    const seq=latest.current;
    const data=await request("mission-control",{project:activePid,op:"snapshot",args:{projectFilter:scopePid}});
    if (!current() || seq!==latest.current || reading.current || actionPending.current) return;
    if (!data?.ok || !data.summary || !Array.isArray(data.missions) || !Array.isArray(data.inbox))
      throw Error("未读取到任务进度");
    setMcData(data);
    if (!scopePid) summaryRef.current?.(data.summary);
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
      h(MissionShortcuts, {section, onSelect:setSection, rows:[
        ["inbox", "待办事项", count(inbox.length)],
        ["running", "运行中", count(activeMissions.length)],
        ["missions", "全部任务", count(missions.length)],
        ["automations", "定时规则", count(autoData.items.length)],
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
              disabled: Boolean(busyId), onChange: (e) => setScopePid(e.target.value),
              className: "sciauto-mc-input",
            },
            h("option", { value: "" }, "全部科研课题"),
            projects.map((p) => h("option", { key: p.id, value: p.id }, p.title || p.id)),
          ),
        h(
          Button,
          { size: "sm", variant: "outline", disabled:refreshing || Boolean(busyId), onClick:refresh },
          h(RefreshSvg, { className: "size-3.5" }),
          refreshing?"刷新中…":loadError?"重试":"刷新",
        ),
      ),
    ),

    !mcData && !loadError && h("p", {role:"status", className:"sciauto-mc-empty"}, "正在读取项目进度…"),
    loadError && h("p", {role:"alert", className:"sciauto-banner-error"}, loadError),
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
          h("strong", null, `待办收件箱 (${inbox.length})`),
          h("span", { className: "sciauto-mc-sub" }, "集中处理方案、提问、工具授权和巡检提醒"),
        ),
        inbox.length === 0
          ? h("p", { className: "sciauto-mc-empty" }, "收件箱已清空，当前无阻塞研究进度的待确认事项。")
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
                          disabled: Boolean(busyId) || (item.needsClassification && !claimChoices[claimKey(item)]),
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
                            disabled: Boolean(busyId),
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
          h("strong", null, `${runningOnly ? "运行中的任务" : "任务进度"} (${shownMissions.length})`),
          runningOnly
            ? h(Button, {size:"sm", variant:"outline", onClick:() => setSection("missions")}, "查看全部任务")
            : h("span", { className: "sciauto-mc-sub" }, "查看会话、工作流和智能体的进度与改动"),
        ),
        progressError && h("p",{role:"status",className:"sciauto-mc-sub"},progressError),
        shownMissions.length === 0
          ? h("p", { className: "sciauto-mc-empty", role:"status" }, runningOnly ? "当前没有正在运行的任务。" : "暂无活跃或近期研究会话。")
          : h(
              "div",
              { className: "sciauto-mc-grid" },
              shownMissions.map((m) => {
                const prog = m.stepProgress || { done: 0, total: 0, label: "待命" };
                const pct = prog.total > 0 ? Math.min(100, Math.round((prog.done / prog.total) * 100)) : 0;
                const ds = m.diffStats || { filesChanged: 0, additions: 0, deletions: 0 };
                const stopping = stopRequests.has(missionJob(m,activePid));
                return h(
                  "article",
                  { key: `${m.projectId}:${m.id}`, "data-mission-card": m.id, className: "sciauto-mc-card" },
                  h(
                    "div",
                    { className: "sciauto-mc-card-top" },
                    h("span", { className: "sciauto-mc-sub" }, `${m.projectTitle || "科研课题"} · ${m.model || "模型"}`),
                    h("span", { className: "sciauto-mc-status-pill", "data-tone": m.status }, m.workflowLabel || STATUS_LABELS[m.status] || m.status),
                  ),
                  h("strong", { className: "sciauto-mc-title" }, m.title),
                  h(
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
                  h("p", { className: "sciauto-mc-focus" }, m.focus || "等待下一步指令"),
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
                      m.chatId && m.stopId &&
                        m.status === "running" &&
                        h(
                          Button,
                          {
                            size: "sm",
                            variant: "outline",
                            disabled: Boolean(busyId) || stopping,
                            onClick: () => handleStopMissionSession(m),
                          },
                          stopping ? "已请求停止" : "停止运行",
                        ),
                      m.pendingInboxId &&
                        inbox.some((it) => it.id === m.pendingInboxId) &&
                        h(
                          Button,
                          {
                            size: "sm",
                            variant: "default",
                            disabled: busyId === m.pendingInboxId,
                            onClick: () => {
                              setReviewId(m.pendingInboxId);
                              setSection("inbox");
                            },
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
        !editingRule && h(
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
                disabled: !templates.length || busyId==="create", onChange: (e) => { setNewTpl(e.target.value); setNewParam(""); setNewSched(""); },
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
              { type: "submit", size: "sm", variant: "default", disabled: Boolean(busyId || !tplRow || !activePid || loadError) },
              h(PlusSvg, { className: "size-3.5" }),
              "添加定时规则",
            ),
          ),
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
                          disabled: Boolean(busyId),
                          onClick: () => changeRule(auto, "run-now"),
                        },
                        h(PlaySvg, { className: "size-3.5" }),
                        busyId === auto.id ? "运行中…" : "立即运行",
                      ),
                      h(LatestRuleReport,{rule:auto,runs:autoData.recentRuns,busy:Boolean(busyId),open:handleOpenReceiptDrawer}),
                      h(
                        Button,
                        {
                          size: "sm",
                          variant: "outline",
                          disabled: Boolean(busyId),
                          onClick: () => changeRule(auto, "toggle", {enabled:!auto.enabled}),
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
                              projectId: auto.projectId || activePid,
                              title: auto.title || "",
                              schedKey: "", scheduleLabel: auto.scheduleLabel,
                            }),
                        },
                        "编辑",
                      ),
                    ),
                    h(RuleDelete, {key:JSON.stringify([auto.projectId,auto.id,auto.title]), rule:auto,
                      busy:Boolean(busyId), onConfirm:() => changeRule(auto, "delete")}),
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
                ),
                h(
                  "div",
                  { className: "sciauto-mc-inbox-actions" },
                  r.artifactPath && h("code", { className: "sciauto-mc-code" }, r.artifactPath),
                  h(
                    Button,
                    {
                      size: "sm",
                      variant: "outline",
                      "data-automation-view-receipt": r.id, disabled:Boolean(busyId),
                      onClick: event => handleOpenReceiptDrawer(event,r.id, r.artifactPath || "", r.projectId || activePid),
                    },
                    "查看报告",
                  ),
                  h("span", { className: "sciauto-mc-code" }, Number.isFinite(r.durationMs) ? `${r.durationMs} ms` : "耗时未知"),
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
        receiptDrawer.run?.metrics?.citationTiers &&
          h(
            "div",
            { "data-citation-coverage-tiers": "true", className: "flex flex-wrap gap-2 py-1.5 text-xs" },
            h(
              "span",
              { className: "sciauto-mc-status-pill", "data-tone": receiptDrawer.run.metrics.citationAuditVersion >= 3 ? "ok" : "attention" },
              receiptDrawer.run.metrics.citationAuditVersion >= 3
                ? `已核对题名与年份：${(receiptDrawer.run.metrics.citationTiers.external_verified || []).length}`
                : "旧版引文回执，建议重新巡检",
            ),
            h(
              "span",
              { className: "sciauto-mc-status-pill", "data-tone": "idle" },
              `仅本地匹配·未外核：${(receiptDrawer.run.metrics.citationTiers.local_bib_only || []).length}`,
            ),
            h(
              "span",
              { className: "sciauto-mc-status-pill", "data-tone": "attention" },
              `元数据冲突存疑：${(receiptDrawer.run.metrics.citationTiers.metadata_conflict || []).length}`,
            ),
            h(
              "span",
              { className: "sciauto-mc-status-pill", "data-tone": "error" },
              `缺失引用键：${(receiptDrawer.run.metrics.citationTiers.missing_key || []).length}`,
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
