import {n as react} from "./sciauto-jsx-runtime.js";

const React=react(), h=React.createElement;
const statusLabels={succeeded:"已返回",failed:"失败",unknown:"结果待核对",cancelled:"已取消"};
const amount=new Intl.NumberFormat("en-US",{maximumSignificantDigits:6,useGrouping:false});
const scores=[1,2,3,4,5];
const known=value=>Number.isFinite(value) && value>=0;

function usage({inputTokens,outputTokens,estimated}) {
  if (!known(inputTokens) && !known(outputTokens)) return "用量未知";
  const source=estimated===true ? "用量估算" : estimated===false ? "渠道回报" : "来源未知";
  const show=n=>known(n)?n:"未知";
  return "输入 "+show(inputTokens)+" · 输出 "+show(outputTokens)+" Token（"+source+"）";
}

function metrics(performance) {
  const {status,durationMs,costUsd,cacheReadInputTokens}=performance;
  return [statusLabels[status]||"状态待核对",
    known(durationMs)?durationMs+" ms":"耗时未知",
    usage(performance),
    known(cacheReadInputTokens) && cacheReadInputTokens>0 && "缓存读取 "+cacheReadInputTokens+" Token",
    performance.estimated===false && known(performance.inputTokens) && known(performance.outputTokens) && known(costUsd)
      ?"成本估算 $"+amount.format(costUsd):"成本未知"].filter(Boolean).join(" · ");
}

export function MemberMetrics({member,adaptive}) {
  if (!member) return null;
  const {performance,historyCount,feedbackCount}=member;
  const parts=[];
  if (adaptive?.learn && Number.isInteger(historyCount))
    parts.push("本工程同主题、同渠道历史 "+historyCount+" 条，评价 "+(feedbackCount??0)+" 条");
  if (performance) parts.push(metrics(performance));
  return parts.length ? h("span",{className:"block text-xs text-muted-foreground"},parts.join(" · ")) : null;
}

function mayRate(goal,perf) {
  return goal.adaptive?.learn===true && goal.status==="complete" && perf?.status==="succeeded" &&
    Number.isInteger(perf.revision) && perf.revision>=0;
}

function confirmedPerformance(reply,body,model) {
  if (reply?.id!==body.goal) return;
  const row=reply.team?.members?.find(m=>m.role===body.role && m.model===model);
  const perf=row?.performance;
  if (!mayRate(reply,perf) || perf.revision!==body.revision+1 || perf.feedback!==body.feedback) return;
  const opinion=reply.team.opinions?.find(o=>o.role===body.role && o.model===model);
  if (opinion?.summary?.trim()) return perf;
}

async function submitFeedback(request,body,model) {
  try {
    const reply=await request("team-feedback",body);
    const receipt=confirmedPerformance(reply,body,model);
    return receipt?{receipt}:{error:"未确认评价结果，请刷新任务后核对。"};
  } catch (err) {
    return {error:err?.message||"未确认评价结果，请刷新任务后核对。"};
  }
}

async function refreshFeedback(refresh) {
  try { await refresh?.();return ""; }
  catch { return "评价已保存，任务刷新失败。"; }
}

function useFeedback({scope,member,request,onRefreshSession}) {
  const [saved,setSaved]=React.useState(null);
  const [busy,setBusy]=React.useState(false);
  const [error,setError]=React.useState("");
  const phase=React.useRef("idle");
  React.useLayoutEffect(()=>()=>{phase.current="closed";},[]);
  const latest=saved?.revision>member.performance.revision?saved:member.performance;
  async function mark(feedback){
    if (phase.current!=="idle" || latest.feedback===feedback) return;
    phase.current="saving";
    setBusy(true);
    setError("");
    const body={...scope,role:member.role,feedback,revision:latest.revision};
    const result=await submitFeedback(request,body,member.model);
    if (phase.current==="closed") return;
    if (result.receipt) setSaved(result.receipt);
    const message=result.error || await refreshFeedback(onRefreshSession);
    if (phase.current==="closed") return;
    setError(message);
    phase.current="idle";
    setBusy(false);
  }
  return {latest,mark,busy,error};
}

function FeedbackButtons(props) {
  const {latest,mark,busy,error}=useFeedback(props);
  const rated=scores.includes(latest.feedback);
  function button(value,label) {
    const selected=value===latest.feedback;
    return h("button",{key:value??"clear",type:"button","data-team-feedback":value??"clear",
      className:"rounded border px-2 py-1 text-xs"+(selected?" bg-muted font-medium":""),
      disabled:busy||selected,"aria-pressed":String(selected),onClick:()=>mark(value)},label);
  }
  return h("div",{role:"group","aria-label":"评价"+props.member.role+"意见",className:"mt-2 flex flex-wrap items-center gap-1 text-xs"},
    h("span",{role:"status"},busy?"保存中…":rated?"已评价 "+latest.feedback+"/5":"评价此意见"),
    scores.map(n=>button(n,n===1?"1 有问题":n===5?"5 有用":String(n))),
    rated && button(null,"撤回评价"),
    error && h("span",{role:"alert"},error));
}

export function TeamFeedback({goal,member,access}) {
  const perf=member?.performance;
  if (!mayRate(goal,perf)) return null;
  const {project,session,writable,request,onRefreshSession}=access;
  if (!writable || !project || !session?.id || session.project!==project || !request)
    return scores.includes(perf.feedback)?h("span",{className:"text-xs"},"已评价 "+perf.feedback+"/5"):null;
  return h(FeedbackButtons,{member,request,onRefreshSession,scope:{project,chat:session.id,goal:goal.id}});
}
