import { n as react } from "./sciauto-jsx-runtime.js";
import { humanizeToolName, LiveExecutionHud } from "../../ui/live-execution-hud.js";
import { taskState } from "../store/task-state.js";

const React=react(), h=React.createElement;

export function useConversationScroll({ session, routeState, outgoing }, key) {
  const ref = React.useRef(null), follow = React.useRef(true);
  const [paused, setPaused] = React.useState(false);
  const pending = outgoing?.[key];
  const chat = routeState.surface === "/";
  function resume() {
    follow.current = true;
    setPaused(false);
  }
  React.useLayoutEffect(resume, [key,chat]);
  React.useLayoutEffect(() => { if (pending) resume(); }, [pending?.intent]);
  React.useLayoutEffect(() => {
    const feed = ref.current;
    if (chat && feed && follow.current && (session || pending)) feed.scrollTop = feed.scrollHeight;
  }, [chat,key,pending,session?.preview,session?.messages,session?.goals,paused]);
  const live = pending || taskState(session).running || session?.goals?.some(g=>g.status==="running");
  function onScroll() {
    const feed = ref.current;
    if (!feed || !chat) return;
    follow.current = feed.scrollHeight - feed.scrollTop - feed.clientHeight <= 40;
    setPaused(!follow.current);
  }
  return { feed:{ref,onScroll}, jump:chat && live && paused && h("button",{
    type:"button",className:"sciauto-live-jump","aria-label":"回到实时输出",onClick:resume,
  },"↓ 回到实时输出") };
}

const labels=new Map([["waiting","等待授权"],["running","执行中"],["done","已完成"],["failed","失败"]]);

function ToolProgress({steps,open}) {
  if(!Array.isArray(steps)) return null;
  const rows=steps.filter(s=>labels.has(s?.status) && typeof s.tool==="string" &&
    Number.isSafeInteger(s.step) && s.step>0).slice(-12);
  if(!rows.length) return null;
  return h("div",{className:"sciauto-live-tools"},
    h("ol",{"aria-label":"本轮工具进度","aria-live":"polite"},
      rows.map(({step,tool,status},i)=>h("li",{key:i,"data-live-tool":status},
        h("span",null,"第 "+step+" 步"),
        h("strong",null,tool==="tool"?"工具操作":humanizeToolName(tool)),
        h("span",null,labels.get(status))))),
    open && rows.some(s=>s.status==="waiting") &&
      h("button",{type:"button",className:"sciauto-live-jump",onClick:open},"打开会话查看授权请求"));
}

export function LiveTurn({pending,preview,echoed,planSteps,onOpenLiveChat,phase}) {
  if(!pending && !preview) return null;
  const prompt=preview?.prompt || pending?.prompt;
  const text=preview?.text ?? preview?.content;
  const open=pending?.reservedChat && !pending.chat && onOpenLiveChat ?
    ()=>onOpenLiveChat(pending.reservedChat) : null;
  return h("section",{"data-live-turn":"true",className:"sciauto-live-turn","aria-label":"当前回合"},
    prompt && !echoed && h("article",{className:"sciauto-msg-user","data-turn-prompt":"true"},prompt),
    preview && h(ToolProgress,{steps:preview.steps,open}),
    text && h("article",{className:"sciauto-msg-assistant","data-turn-reply":"true",dir:"auto"},text),
    phase ? h("div",{className:"sciauto-live-phase",role:"status"},phase) :
    preview && (preview.focus || preview.activeTool || preview.step) ?
      h(LiveExecutionHud,{preview,planSteps,streaming:true}) :
      h("div",{className:"sciauto-live-phase",role:"status"},
        text?"正在输出":preview?"已接收指令，等待模型输出":pending.retired?"正在核对本轮状态…":"正在发送…"));
}
