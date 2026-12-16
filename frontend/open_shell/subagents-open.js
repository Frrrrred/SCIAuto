// Shared by the chat, inspector and collaboration workspace.
import { n as react } from "./sciauto-jsx-runtime.js";
import * as events from "./sciauto-event-stream.js";
import { SwimlaneSvg } from "./sciauto-icons.js";

const React = react(), h = React.createElement;
const labels = {queued:"等待中", running:"运行中", completed:"已完成", interrupted:"已中断",
  stopped:"已停止", failed:"运行失败", unknown:"状态未记录"};
const laneState = lane => Object.hasOwn(labels,lane.status) ? lane.status : "unknown";
const active = lane => lane.status === "running" || lane.status === "queued";
const streams = new WeakMap();
const packet = (project,args) => ({project,op:"r12-subagent-control",args});
const scope = (project,chat) => JSON.stringify([project,chat]);

function normalize(reply) {
  const source = reply?.swimlanes ?? reply;
  if (!Array.isArray(source?.lanes) || source.lanes.some(lane => !lane?.childId)) {
    throw Error("子任务记录不完整，请重试");
  }
  return reply.swimlanes ? reply : {...reply,swimlanes:source};
}

const hidden = () => globalThis.document?.visibilityState === "hidden";

// One pending read per session. Long polls use the backend revision. Wakeups are
// coalesced, so a late response cannot race a second read for the same session.
class LaneStream {
  listeners = new Set();
  controller = new AbortController();

  constructor(request,project,chat) {
    this.request = request;
    this.project = project;
    this.chat = chat;
    this.wake = this.wake.bind(this);
    const {signal} = this.controller;
    globalThis.document?.addEventListener?.("visibilitychange",this.wake,{signal});
    globalThis.window?.addEventListener?.("sciauto-context-updated",this.wake,{signal});
    if (chat) this.unsubscribe = events.subscribeEvents?.({project,chat,topics:["subagents","turn","rail"]},this.wake);
  }

  add(notify) {
    this.listeners.add(notify);
    if (this.last) notify(this.last);
    else if (!this.busy) this.wake();
    return () => {
      this.listeners.delete(notify);
      if (this.listeners.size) return false;
      this.controller.abort();
      clearTimeout(this.timer);
      this.unsubscribe?.();
      return true;
    };
  }

  publish(update) {
    this.last = update;
    for (const notify of this.listeners) notify(update);
  }

  wake() {
    clearTimeout(this.timer);
    if (this.controller.signal.aborted || hidden()) return;
    if (this.busy) this.dirty = true;
    else this.pull();
  }

  accept(reply) {
    if (reply?.unchanged && this.cursor != null && this.cursor === reply.revision) {
      return this.last.data.swimlanes.lanes.some(active) ? 100 : 30000;
    }
    const data = normalize(reply);
    const changed = data.revision != null && data.revision !== this.cursor;
    this.cursor = data.revision;
    this.publish({data, error:""});
    if (!data.swimlanes.lanes.some(active)) return 30000;
    return changed ? 0 : 1200;
  }

  async pull() {
    this.busy = true;
    this.dirty = false;
    const {signal} = this.controller;
    let delay;
    try {
      const args = {action:"list"};
      if (this.chat) args.chat = this.chat;
      if (this.cursor != null) args.afterRevision = this.cursor;
      const reply = await this.request("lab-resources",packet(this.project,args),signal);
      if (signal.aborted) return;
      delay = this.accept(reply);
    } catch (error) {
      if (signal.aborted) return;
      this.cursor = undefined; // A retry needs a full snapshot even if nothing changed.
      this.publish({data:null,error:error?.message || "读取子任务失败"});
      delay = 1600;
    } finally {
      this.busy = false;
    }
    this.schedule(delay);
  }

  schedule(delay) {
    if (!this.chat || this.controller.signal.aborted || hidden()) return;
    if (this.dirty || !delay) this.pull();
    else this.timer = setTimeout(this.wake,delay);
  }
}

export function subscribeLanes(request,project,chat,notify) {
  if (!request || !project) return () => {};
  if (!streams.has(request)) streams.set(request,new Map());
  const map = streams.get(request), key = scope(project,chat);
  if (!map.has(key)) map.set(key,new LaneStream(request,project,chat));
  const stream = map.get(key), remove = stream.add(notify);
  return () => { if (map.get(key) === stream && remove()) map.delete(key); };
}

function ProfileList({profiles}) {
  return profiles.map(p => h("span", {key:p.name, title:p.evidencePolicy || p.name,
    className:"rounded-full border border-border/60 bg-background/80 px-2 py-0.5 text-[11px] text-muted-foreground"}, p.name));
}

function Source({source}) {
  return h("div",{"data-source-child":source.childId},
    h("strong",null,source.role+" · "+(source.stance || "未对齐")),
    h("span",null,[source.evidence,source.locator,source.sha256].filter(Boolean).join(" · ")),
    h("pre",{className:"whitespace-pre-wrap"},source.original || source.statement));
}

function Consensus({matrix}) {
  const groups = [["agreements","共识"],["disagreements","分歧"],["uniqueFindings","独立意见"]];
  const rows = groups.flatMap(([key,title]) => (matrix?.[key] || []).map((item,i) =>
    h("details",{key:key+i,className:"rounded-lg bg-background/50 px-2 py-1 text-[11px] text-muted-foreground"},
      h("summary",null,title+" · "+(item.roles || [item.role]).join("、")+" · "+item.statement),
      (item.sources || [item]).map((source,j) => h(Source,{key:j,source})))));
  if (!rows.length) return null;
  return h("div",null,h("h4",{className:"pt-1 text-[11px] font-semibold text-muted-foreground"},"共识与分歧矩阵"),
    h("div",{className:"team-opinions",role:"group","aria-label":"意见分类统计"},
      groups.filter(([key])=>matrix[key]?.length).map(([key,title])=>
        h("span",{key,"data-team-opinion":key},title+" ",h("strong",null,matrix[key].length)))),
    rows);
}

async function control({request,project,chat,jobId},target,action,instruction) {
  const args = {chat,jobId,action,target};
  if (action === "steer") args.instruction = instruction;
  const result = await request("lab-resources",packet(project,args));
  const field = action === "stop" ? "stoppedTarget" : "target";
  if (!result || result.ok !== true || result.jobId !== jobId || result[field] !== target) {
    throw Error("未确认本次操作，请核对任务进度");
  }
}

function useLaneAction(lane,options) {
  const [draft,setDraft] = React.useState(""), [error,fail] = React.useState("");
  const [busy,lock] = React.useState(false), sending = React.useRef(false);
  async function submit(action) {
    if (sending.current || (action === "steer" && !draft.trim())) return;
    sending.current = true;
    lock(true); fail("");
    try {
      await control(options,lane.childId,action,draft.trim());
      if (action === "steer") setDraft("");
      options.reload();
    } catch (problem) {
      fail(problem?.message || "控制子任务失败");
    } finally {
      sending.current = false;
      lock(false);
    }
  }
  return {submit,draft,setDraft,error,busy};
}

function Controls({lane,options}) {
  const {rail} = options;
  const {submit,draft,setDraft,error,busy} = useLaneAction(lane,options);
  return h("div",{className:"flex flex-wrap items-center gap-1.5 pt-1"},
    h("input",{"aria-label":rail?"泳道纠偏 "+lane.role:lane.role+" 纠偏指令",placeholder:"追加纠偏指令…",
      value:draft,onChange:e=>setDraft(e.target.value),disabled:busy,maxLength:1200,
      className:"min-w-0 flex-1 rounded-lg border bg-background px-2 py-1 text-[11px]"}),
    h("button",{type:"button",disabled:busy || !draft.trim(),onClick:()=>submit("steer"),
      className:"sciauto-btn rounded-full border border-sky-500/40 bg-sky-500/10 px-2 py-1 text-[11px] font-medium text-sky-600"},"纠偏"),
    h("button",{type:"button",disabled:busy,onClick:()=>submit("stop"),
      className:"rounded-full border border-border px-2 py-1 text-[11px] text-muted-foreground hover:text-destructive"},rail?"停":"停止此路"),
    error && h("p",{role:"alert",className:"w-full text-destructive"},error));
}

function ReviewRound({round}) {
  return h("details",{className:"sciauto-disclosure"},
    h("summary",null,round.stage==="spec"?"规格审查":"质量审查"),
    h("p",{className:"mt-1 text-[11px] text-muted-foreground"},round.text || "本轮未返回结论"));
}

function teamStage(counts) {
  if (counts.running > 1) return ["concurrent","并发执行"];
  if (counts.running) return ["running","执行中"];
  if (counts.queued) return ["waiting","等待执行"];
  return counts.unknown ? ["unknown","状态待核实"] : ["finished","执行结束"];
}

function TeamFlow({lanes}) {
  if (!lanes.length) return null;
  const counts = Object.fromEntries(Object.keys(labels).map(state=>[state,0]));
  for (const lane of lanes) counts[laneState(lane)]++;
  const [stage,title] = teamStage(counts);
  const states = Object.keys(counts).filter(state=>counts[state]);
  const caption = state => labels[state]+" "+counts[state]+" 路";
  // This is a distribution of observed states, never a time or token estimate.
  return h("div",{className:"team-flow","data-team-stage":stage,role:"group","aria-label":"子任务分流与执行状态"},
    h("div",{className:"team-phases","aria-live":"polite","aria-atomic":"true"},
      h("span",null,"分派 "+lanes.length+" 路"),h("strong",null,title),
      h("span",null,"完成 "+counts.completed+" / "+lanes.length)),
    h("div",{className:"team-strip",role:"img","aria-label":states.map(caption).join("，")},
      states.map(state=>h("span",{key:state,title:caption(state),"data-team-segment":state,
        "data-team-state":state,style:{flexGrow:counts[state]}}))),
    h("div",{className:"team-legend"},states.filter(state=>!["running","completed"].includes(state)).map(state=>
      h("span",{key:state,"data-team-state":state},caption(state)))));
}

const recordedRows = value => Array.isArray(value) ? value.filter(row=>row && typeof row==="object") : [];

function recordedWork(lane) {
  const facts=[];
  if (Number.isInteger(lane.roundsUsed) && lane.roundsUsed>0) {
    facts.push("第 "+lane.roundsUsed+" 轮");
    if (Number.isInteger(lane.maxRounds) && lane.maxRounds>=lane.roundsUsed) facts.push("上限 "+lane.maxRounds);
  }
  const tools = recordedRows(lane.toolTrace), checks = recordedRows(lane.requirementChecks);
  if (tools.length) {
    facts.push("工具 "+tools.length+" 次");
    const rejected=tools.filter(tool=>tool.rejected===true).length;
    if (rejected) facts.push("拒绝 "+rejected+" 次");
  }
  if (checks.length) {
    const verified=checks.filter(check=>check.verified===true).length;
    facts.push("已核验 "+verified+" / "+checks.length+" 项");
  }
  return facts;
}

function LaneFacts({lane}) {
  const model = lane.modelLabel || lane.model || "模型未记录";
  const facts = recordedWork(lane);
  if (Number.isFinite(lane.durationMs) && lane.durationMs>=0) facts.push(Math.round(lane.durationMs)+" ms");
  return h("div",{className:"team-facts"},
    h("span",{className:"team-model",title:lane.model || model},model),
    facts.length ? h("span",null,facts.join(" · ")) : null);
}

function LaneProgress({lane,rail}) {
  const text = lane.summary || lane.liveText;
  const partial = ["failed","interrupted","stopped"].includes(lane.status);
  return h("div",null,
    lane.eventLogError && h("p",{role:"alert",className:"text-destructive"},"进度记录写入失败 · "+lane.eventLogError),
    lane.steerNotice && h("p",{role:"status",className:"text-sky-500"},lane.steerNotice),
    lane.stallDetected && h("p",{role:"status",className:"text-xs text-amber-600"},lane.stallReason),
    recordedRows(lane.reviewRounds).map(round=>h(ReviewRound,{key:round.stage,round})),
    text && h("p",{className:rail?"line-clamp-2 text-[11px] text-muted-foreground":"text-muted-foreground leading-relaxed"},
      partial && "未完成的输出 · ",text));
}

function Lane({lane,options,hidden,number}) {
  const {rail,openTranscript} = options;
  const role = lane.role || lane.childId, admission = lane.admissionLabel || lane.admissionReason;
  const state = laneState(lane);
  return h("div",{[rail?"data-rail-lane":"data-lane"]:lane.childId,"data-team-state":state,hidden,className:"team-route"},
    h("span",{className:"team-route-number","aria-hidden":"true"},String(number).padStart(2,"0")),
    h("div",{className:"team-route-card space-y-1 rounded-xl border border-border/60 bg-background/70 p-2 text-xs"},
      h("div",{className:"team-route-heading"},
        h("strong",{className:"font-medium text-foreground",title:role},role),
        h("span",{className:"team-state"},labels[state]),
        openTranscript && h("button",{type:"button","aria-label":"查看泳道轨迹 "+role,onClick:()=>openTranscript(lane.childId),
          className:"rounded-full border px-2 py-0.5 text-[10px] text-foreground hover:bg-muted"},"轨迹")),
      h(LaneFacts,{lane}),
      admission && h("div",{className:"team-reason"},admission),
      h(LaneProgress,{lane,rail}),
      options.canControl && active(lane) && h(Controls,{lane,options})));
}

function LaneHeader({rail,lanes,profiles}) {
  const count = rail ? lanes.filter(lane=>lane.status==="running").length : lanes.length;
  return h("div",{className:"flex flex-wrap items-center justify-between gap-2"},
    h("span",{className:"inline-flex items-center gap-1.5 font-medium text-foreground"},
      h(SwimlaneSvg,{className:"size-3.5 text-sky-500"}),"子任务进度",
      count>0 && h("span",{className:"sciauto-chip font-mono text-sky-500 tabular-nums"},rail?count+" 项运行中":String(count))),
    !rail && h("div",{className:"flex flex-wrap gap-1"},h(ProfileList,{profiles})));
}

function LaneList({lanes,options}) {
  // Delay the overflow rows until first expansion, then keep their drafts mounted.
  const [showAllLanes,expand] = React.useState(null);
  return h(React.Fragment,null,
    h("div",{className:"team-routes"},
      (showAllLanes===null ? lanes.slice(0,8) : lanes).map((lane,i)=>h(Lane,{key:lane.childId,number:i+1,lane,options,hidden:i>=8&&!showAllLanes}))),
    lanes.length>8 && h("button",{type:"button","aria-expanded":!!showAllLanes,onClick:()=>expand(v=>!v),
      className:"w-full rounded-lg border border-border/50 py-1 text-center text-[11px] text-muted-foreground hover:bg-muted"},
      showAllLanes?"收起子任务":"展开全部 "+lanes.length+" 项任务"));
}

function Activity({options,data}) {
  const {lanes} = data.swimlanes, {rail} = options;
  const ended = lanes.length && lanes.every(lane=>["completed","stopped","failed","interrupted"].includes(lane.status));
  const history = ended && !rail;
  return h(history?"details":"section",{
    "data-lanes-state":ended?"history":lanes.length?"active":"idle","aria-label":"专家与子任务进度",
    className:rail?"mt-2.5 space-y-1.5":"space-y-2.5 rounded-2xl border border-border/60 bg-card/50 p-3 text-xs"},
    history ? h("summary",null,"已结束的子任务 · "+lanes.length+" 项") : null,
    h(LaneHeader,{rail,lanes,profiles:data.profiles || []}),
    h(TeamFlow,{lanes}),
    h(LaneList,{lanes,options}),
    h(Consensus,{matrix:data.matrix}));
}

function useLanes(request,project,chat) {
  const [snapshot,set] = React.useState(null);
  const key = scope(project,chat);
  React.useEffect(()=>subscribeLanes(request,project,chat,update=>set({...update,key,request})),[request,key]);
  if (snapshot?.key!==key || snapshot.request!==request) return {};
  return {...snapshot,reload:streams.get(request)?.get(key)?.wake};
}

function Loading({chat,error,reload}) {
  return h("section",{"aria-label":chat?"子任务状态":"内置专家",role:error?"alert":"status"},
    error || (chat?"正在读取子任务…":"正在读取专家档案…"),
    error && h("button",{type:"button",onClick:reload},"重试"));
}

export function SubagentSwimlanesPanel(props) {
  const {project,chat="",request,compactWhenIdle} = props;
  const {data,error,reload} = useLanes(request,project,chat);
  if (!project || !request) return null;
  if (!data) return h(Loading,{chat,error,reload});
  if (compactWhenIdle && !data.swimlanes.lanes.length) return null;
  if (!chat) return h("details",{"aria-label":"内置专家",className:"rounded-xl border border-border/60 bg-muted/20 px-3 py-2 text-xs"},
    h("summary",{className:"cursor-pointer select-none font-medium text-foreground"},"查看内置专家与职责"),
    h("div",{className:"mt-2 flex flex-wrap gap-1.5"},h(ProfileList,{profiles:data.profiles || []})));
  const jobId = data.swimlanes.jobId;
  const canControl = props.writable === true && !!jobId;
  return h(Activity,{key:jobId,options:{...props,jobId,canControl,reload},data});
}

export function ProjectSettings({project,request}) {
  return h(SubagentSwimlanesPanel,{project,request});
}
