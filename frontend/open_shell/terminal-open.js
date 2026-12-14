// Clean-room MIT interactive multi-session streaming PTY client for SCIAuto Open Shell.
// Supports ANSI 16 / 256 / 24-bit TrueColor SGR rendering, carriage-return (\r) line overwrite,
// direct canvas keyboard & paste capture (Tab, arrows, Ctrl+C/D/L), and Local vs Remote SSH host switching.
import { openTerminalChannel, watchTerminal, forgetTerminal } from "./api/terminal-channel.js";
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { PlusSvg, CloseXSvg, RestartSvg, TerminalSvg } from "./sciauto-icons.js";
import * as _studioPrim from "../ui/studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;

const React = react(),
  h = React.createElement;

const MAX_BUFFER = 56000;
const POLL_BACKOFF_MS = [80, 180, 420, 1000];
const SIZE_PRESETS = [
  [100, 26, "100×26 标准"],
  [132, 34, "132×34 宽屏"],
  [80, 24, "80×24 紧凑"],
];

const ANSI_16_FG = {
  30: "#52525b", 31: "#ef4444", 32: "#22c55e", 33: "#eab308",
  34: "#3b82f6", 35: "#a855f7", 36: "#06b6d4", 37: "#e4e4e7",
  90: "#71717a", 91: "#f87171", 92: "#4ade80", 93: "#facc15",
  94: "#60a5fa", 95: "#c084fc", 96: "#22d3ee", 97: "#fafafa",
};
const ANSI_16_BG = {
  40: "rgba(24,24,27,0.85)", 41: "rgba(185,28,28,0.35)", 42: "rgba(21,128,61,0.35)", 43: "rgba(161,98,7,0.35)",
  44: "rgba(29,78,216,0.35)", 45: "rgba(126,34,206,0.35)", 46: "rgba(14,116,144,0.35)", 47: "rgba(228,228,231,0.25)",
  100: "rgba(63,63,70,0.5)", 101: "rgba(239,68,68,0.35)", 102: "rgba(34,197,94,0.35)", 103: "rgba(234,179,8,0.35)",
  104: "rgba(59,130,246,0.35)", 105: "rgba(168,85,247,0.35)", 106: "rgba(6,182,212,0.35)", 107: "rgba(250,250,250,0.35)",
};

function xterm256ToCss(idx) {
  const n = Math.max(0, Math.min(255, Number(idx) || 0));
  if (n < 8) return ANSI_16_FG[30 + n];
  if (n < 16) return ANSI_16_FG[90 + (n - 8)];
  if (n >= 232) {
    const g = 8 + (n - 232) * 10;
    return `rgb(${g},${g},${g})`;
  }
  const c = n - 16;
  const levels = [0, 95, 135, 175, 215, 255];
  const r = levels[Math.floor(c / 36) % 6];
  const g = levels[Math.floor(c / 6) % 6];
  const b = levels[c % 6];
  return `rgb(${r},${g},${b})`;
}

// Normalize \r\n and simulate bare \r carriage-return overwrites while preserving SGR sequences
export function normalizeTerminalBuffer(prevBuf = "", incomingChunk = "") {
  const combined = (prevBuf + String(incomingChunk || ""))
    .replace(/\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)/g, "")
    .replace(/\x1b\[[0-9;?]*[ -/]*[@-ln-zA-Z~]/g, (seq) => (seq.endsWith("m") ? seq : ""))
    .replace(/\r\n/g, "\n");
  const lines = combined.split("\n").map((ln) => {
    if (!ln.includes("\r")) return ln;
    const parts = ln.split("\r");
    let acc = "";
    for (const part of parts) {
      if (!part) continue;
      acc = part + acc.slice(part.length);
    }
    return acc || parts.at(-1) || "";
  });
  return lines.join("\n").slice(-MAX_BUFFER);
}

const RESET_STYLE = {fg:"", bg:"", bold:false, italic:false, underline:false};
const SGR = {
  0:RESET_STYLE, 1:{bold:true}, 22:{bold:false}, 3:{italic:true}, 23:{italic:false},
  4:{underline:true}, 24:{underline:false}, 39:{fg:""}, 49:{bg:""},
};
for (const [code,fg] of Object.entries(ANSI_16_FG)) SGR[code]={fg};
for (const [code,bg] of Object.entries(ANSI_16_BG)) SGR[code]={bg};

function applyStyle(state, codes) {
  for (let i=0; i<codes.length; i++) {
    const code=codes[i];
    if (SGR[code]) Object.assign(state,SGR[code]);
    if (code!==38 && code!==48) continue;
    const key=code===38?"fg":"bg";
    if (codes[i+1]===5 && i+2<codes.length) {
      state[key]=xterm256ToCss(codes[i+2]);
      i+=2;
    } else if (codes[i+1]===2 && i+4<codes.length) {
      state[key]="rgb("+codes.slice(i+2,i+5).join(",")+")";
      i+=4;
    }
  }
}

export function parseAnsiSegments(raw = "") {
  const src=String(raw || ""), state={...RESET_STYLE}, out=[];
  const pushChunk=text=>{
    if (!text) return;
    const styled=Object.values(state).some(Boolean);
    out.push({text,styled,style:styled?{...state}:null});
  };
  let start=0;
  for (const match of src.matchAll(/\x1b\[([0-9;]*)m/g)) {
    pushChunk(src.slice(start,match.index));
    start=match.index+match[0].length;
    applyStyle(state,match[1].split(";").map(Number));
  }
  pushChunk(src.slice(start));
  return out;
}

function makeUuidHex() {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID().replaceAll("-", "");
  return Array.from({ length: 32 }, () => Math.floor(Math.random() * 16).toString(16)).join("");
}

const DIRECT_KEY_MAP = {
  Enter: "\r",
  Tab: "\t",
  Backspace: "\x7f",
  Escape: "\x1b",
  ArrowUp: "\x1b[A",
  ArrowDown: "\x1b[B",
  ArrowRight: "\x1b[C",
  ArrowLeft: "\x1b[D",
  Home: "\x1b[H",
  End: "\x1b[F",
  Delete: "\x1b[3~",
};


// Output, cursor and process status have exactly the lifetime of one listed tab.
function sessionTabs(rows, previous) {
  const old = new Map(previous.map(s => [s.id, s.output]));
  return rows.map(({id, number}) => ({
    id, number, output:old.get(id) ?? {buffer:"", cursor:0, closed:false},
  }));
}

async function inventory(invoke, size) {
  const {sessions} = await invoke("terminal-workspace", size) ?? {};
  if (!Array.isArray(sessions) || sessions.length > 4) throw Error("终端列表无效");
  const ids = new Set();
  for (const row of sessions) {
    if (typeof row?.id !== "string" || !row.id.trim() || ids.has(row.id)) throw Error("终端列表无效");
    ids.add(row.id);
  }
  return sessions;
}

async function loadTabs(invoke, [cols,rows], create, current) {
  const size = {cols,rows};
  if (!create) {
    const list = await inventory(invoke, size);
    if (list.length || !current()) return {list};
  }
  return createTab(invoke,size,current);
}

async function createTab(invoke,size,current) {
  const opened = await invoke("terminal-create", {...size, intent:makeUuidHex()});
  if (!current()) return {};
  const next = opened?.session || opened?.id;
  if (!next) throw Error("终端创建失败");
  const list = await inventory(invoke, size);
  if (!list.some(s => s.id === next)) throw Error("终端列表已改变，请重新同步");
  return {list,next};
}

function readOutput(out, snap) {
  if (!Number.isSafeInteger(snap?.cursor) || snap.cursor < out.cursor) throw Error("终端输出游标无效，请重新同步");
  const chunk = snap.text ?? snap.output ?? snap.data ?? "";
  if (typeof chunk!=="string") throw Error("终端输出格式无效");
  out.cursor = snap.cursor;
  if (chunk) out.buffer = normalizeTerminalBuffer(out.buffer, chunk);
  if (snap.truncated) {
    const hint = "[提示：早期终端输出超出缓冲区已截断]\n";
    out.buffer = hint + out.buffer.slice(hint.length - MAX_BUFFER);
  }
  out.closed = Boolean(snap.closed);
  return chunk.length > 0;
}

async function pollOutput(stream) {
  const {channel,out,live,refresh,schedule,fail} = stream;
  if (!live() || stream.inFlight) return;
  stream.inFlight = true;
  try {
    const snap = await channel.read(out.cursor);
    if (!live()) return;
    const changed = readOutput(out,snap);
    if (changed || snap.truncated || out.closed) refresh();
    stream.backoff = changed ? 0 : Math.min(stream.backoff+1,POLL_BACKOFF_MS.length-1);
    if (!out.closed) schedule(POLL_BACKOFF_MS[stream.backoff]);
  } catch (err) {
    fail(err,"读取终端输出中断");
  } finally {
    stream.inFlight=false;
  }
}

function terminalError(error, fallback) {
  return error?.message || fallback;
}

function streamTerminal(channel,out,refs,refresh,setError) {
  let timer;
  const live=()=>refs.channel===channel;
  const fail=(err,message)=>{ if (live()) setError(terminalError(err,message)); };
  const schedule=ms=>{
    clearTimeout(timer);
    if (live()) timer=setTimeout(pollOutput,ms,stream);
  };
  const stream={channel,out,live,refresh,schedule,fail,backoff:0};
  refs.channel=channel;
  refs.wake=()=>schedule(20);
  channel.resize(...refs.dims).then(()=>{
    if (!live()) return;
    out.closed=false;
    refresh();
    return pollOutput(stream);
  }).catch(err=>fail(err,"附着终端失败"));
  return ()=>{
    clearTimeout(timer);
    if (live()) refs.channel=refs.wake=null;
    return channel.close();
  };
}

function useTerminalView(request, scope, invoke, tab, refs, setError) {
  const [waiting, setWaiting] = React.useState(false);
  const [,refresh] = React.useReducer(n => n + 1, 0);
  React.useLayoutEffect(() => {
    setWaiting(false);
    if (!tab || !request) return;
    const key = JSON.stringify([scope,tab.id]);
    const view = watchTerminal(request, key, () => {
      setWaiting(false);
      return streamTerminal(openTerminalChannel(invoke,tab.id), tab.output, refs, refresh, setError);
    }, () => setWaiting(true), () => refs.forget(tab.id));
    refs.take = view.take;
    refs.reconnect = view.reconnect;
    return view.release;
  }, [request, scope, invoke, tab?.id]);
  return {waiting, refresh};
}

function ptyRequest(request, target, alias, version, project, password) {
  if (!request) return () => Promise.reject(Error("RPC 未就绪"));
  if (target==="__local__") return request;
  return (name,args={})=>{
    const op=name.replace(/^terminal-/,"");
    const payload={...args,direct:true};
    if (op==="create" && password) payload.password=password;
    return request("ssh-terminal",{alias,version,project,op,args:payload});
  };
}

export function HostTerminal({visible=true,project=null,sshHosts=[],request,initialTarget="__local__",auth={}}) {
  const [hostTarget,setHostTarget]=React.useState(initialTarget);
  const local=hostTarget==="__local__";
  const selected=sshHosts.find(s=>"ssh:"+s.alias===hostTarget);
  const pid=project?.id || "";
  const {alias,version=""}=selected || {};
  const password=auth[version]?.password;
  const invokePty=React.useMemo(()=>ptyRequest(request,hostTarget,alias,version,pid,password),[request,hostTarget,alias,version,pid,password]);
  if (!visible) return null;
  // An SSH host can disappear during a profile refresh. Never redirect commands to the local shell.
  if (!local && !selected) return h("div",{
    "data-host-terminal":"true",role:"status",className:"sciauto-banner-warn flex flex-wrap items-center gap-2 rounded-xl p-3 text-xs"},
    h(TerminalTarget,{sshHosts,hostTarget,setHostTarget,missing:true}),
    "所选 SSH 主机暂不可用，请切换终端目标或检查主机配置。");
  const scope=local ? hostTarget : JSON.stringify([hostTarget,version,pid]);
  return h(TerminalPane,{key:JSON.stringify([scope,pid]),scope,request,invokePty,sshHosts,hostTarget,setHostTarget});
}

async function syncTabs(tab,create,current) {
  const {list,next} = await loadTabs(tab.invokePty,tab.dims,create,current);
  if (!current()) return;
  tab.setSessions(prev => sessionTabs(list,prev));
  if (!next && list.some(s=>s.id===tab.activeId)) tab.refs.reconnect();
  else tab.setActiveId(next || list[0].id);
}

async function removeTab(tab,id,current) {
  const channel = tab.refs.channel;
  if (channel?.sessionId === id) {
    tab.refs.channel = null;
    await channel.close();
  }
  if (!current()) return;
  const ack = await tab.invokePty("terminal-close", {session:id});
  if (ack?.closed !== true) throw Error("终端关闭回执不完整，请同步核对");
  forgetTerminal(tab.request,JSON.stringify([tab.scope,id]));
  if (current() && id !== tab.activeId) tab.refs.forget(id);
}

async function updateWorkspace(tab,action) {
  const owner=tab.workspace.current;
  if (!tab.request || !owner || owner.busy) return;
  owner.busy = true;
  tab.setBusy(true);
  tab.setError("");
  const current = () => tab.workspace.current === owner;
  try {
    if (action.close) await removeTab(tab,action.close,current);
    else await syncTabs(tab,action.create,current);
  } catch (err) {
    if (!current()) return;
    if (action.close === tab.activeId) tab.refs.reconnect();
    tab.setError(terminalError(err,"终端暂不可用"));
  } finally {
    owner.busy = false;
    if (current()) tab.setBusy(false);
  }
}

async function resizeTerminal(tab, size) {
  const [cols, rows]=size.split("x").map(Number);
  if (!cols || !rows) return;
  tab.setDims([cols, rows]);
  const channel=tab.refs.channel;
  if (channel?.sessionId !== tab.activeId) return;
  try { await channel.resize(cols, rows); }
  catch (err) { if (tab.refs.channel === channel) tab.setError(terminalError(err,"调整终端尺寸失败")); }
}

async function writeTerminal({refs,activeId,blocked,setError},text) {
  const channel=refs.channel;
  if (blocked || channel?.sessionId !== activeId || !text) return false;
  setError("");
  try {
    const sent=await channel.write(text);
    if (refs.channel !== channel || !sent) return false;
    refs.wake();
    return true;
  } catch (err) {
    if (refs.channel === channel) setError(terminalError(err,"写入终端失败，请重新同步"));
    return false;
  }
}

function useTerminalTabs({scope,request,invokePty}) {
  const [sessions,setSessions]=React.useState([]);
  const [activeId,setActiveId]=React.useState("");
  const [dims,setDims]=React.useState([100,26]);
  const [error,setError]=React.useState("");
  const [busy,setBusy]=React.useState(false);
  const refs=React.useRef({}).current;
  const workspace=React.useRef(null);
  const active=sessions.find(s=>s.id===activeId);
  const {waiting,refresh}=useTerminalView(request,scope,invokePty,active,refs,setError);
  const isClosed=Boolean(active?.output.closed);
  const tab={scope,request,invokePty,sessions,setSessions,activeId,setActiveId,dims,setDims,error,setError,
    busy,setBusy,refs,workspace,active,waiting,isClosed,blocked:waiting||isClosed};
  refs.dims=dims;
  refs.forget=id=>{
    const remaining=sessions.filter(s=>s.id!==id);
    setSessions(remaining);
    if (id===activeId) setActiveId(remaining[0]?.id || "");
  };
  React.useLayoutEffect(()=>{
    workspace.current={busy:false};
    updateWorkspace(tab,{});
    return ()=>{ workspace.current=null; };
  },[invokePty]);
  tab.syncWorkspace=create=>{
    if (create && sessions.length>=4) return;
    return updateWorkspace(tab,{create});
  };
  tab.closeTab=id=>updateWorkspace(tab,{close:id});
  tab.clear=()=>{ active.output.buffer=""; refresh(); };
  tab.sendInputText=text=>writeTerminal(tab,text);
  tab.changeDimensions=size=>resizeTerminal(tab,size);
  return tab;
}

function TerminalTarget({sshHosts,hostTarget,setHostTarget,missing}) {
  return h(StudioSelect,{
    "data-terminal-host-select":"true", "aria-label":"选择终端目标主机",
    value:hostTarget,onChange:e=>setHostTarget(e.target.value),
    className:"h-6 rounded-full px-2 py-0 text-[11px]",
  },
    h("option",{value:"__local__"},"本机终端"),
    missing && h("option",{value:hostTarget,disabled:true},"SSH · "+hostTarget.slice(4)+"（不可用）"),
    sshHosts.map(({alias})=>h("option",{key:alias,value:"ssh:"+alias},"SSH · "+alias)));
}

function TerminalTabs({tab}) {
  const {sessions,activeId,setActiveId,closeTab,syncWorkspace,busy,waiting} = tab;
  return h(
    "div",
    { role: "tablist", "aria-label": "终端会话标签栏", className: "flex flex-wrap items-center gap-1" },
    sessions.map((s) => {
      const selected = s.id === activeId;
      return h(
        "div",
        {
          key: s.id,
          className: `sciauto-term-tab ${selected ? "sciauto-term-tab-active" : ""}`,
        },
        h(
          "button",
          {
            type: "button",
            role: "tab",
            disabled: busy,
            "aria-selected": selected,
            onClick: () => setActiveId(s.id),
            className: "inline-flex items-center gap-1 bg-transparent px-1.5 py-0.5 text-[11px] font-medium cursor-pointer",
            style: { border: "none" },
          },
          h(TerminalSvg, { className: "size-3 text-muted-foreground" }),
          `终端 ${s.number}`,
        ),
        h(
          "button",
          {
            type: "button",
            "aria-label": `关闭终端 ${s.number}`,
            title: "关闭此终端会话",
            disabled: busy || (selected && waiting),
            onClick: () => closeTab(s.id),
            className: "inline-flex size-4 items-center justify-center rounded-full bg-transparent text-muted-foreground hover:text-destructive cursor-pointer",
            style: { border: "none", padding: 0 },
          },
          h(CloseXSvg, { className: "size-2.5" }),
        ),
      );
    }),
    sessions.length > 0 && sessions.length < 4 &&
      h(
        Button,
        {
          type: "button",
          size: "sm",
          variant: "ghost",
          disabled: busy,
          "aria-label": "新建终端会话",
          onClick: () => syncWorkspace(true),
          className: "h-6 rounded-full px-2 text-[11px]",
        },
        h(PlusSvg, { className: "size-3" }),
        "新建",
      ),
  );
}

function TerminalToolbar({config,tab}) {
  const {dims,changeDimensions,sendInputText,clear,activeId,blocked,busy,syncWorkspace} = tab;
  const action = (label,onClick,options={}) => h(Button,{
    type:"button", size:"sm", variant:"ghost", onClick, className:"h-6 rounded-full px-2 text-[10px]", ...options,
  }, label);
  return h("div",{className:"mb-1.5 flex flex-wrap items-center justify-between gap-1.5 border-b pb-1.5"},
    h("div",{className:"flex flex-wrap items-center gap-1"},
      config.sshHosts.length>0 && h(TerminalTarget,config),
      activeId && h(TerminalTabs,{tab})),
    activeId && h("div",{className:"flex items-center gap-1"},
      h(StudioSelect,{"aria-label":"终端窗口行列尺寸",value:dims.join("x"),
        onChange:e=>changeDimensions(e.target.value),className:"h-6 rounded-full px-2 py-0 text-[10px]"},
        SIZE_PRESETS.map(([c,r,label]) => h("option",{key:c+"x"+r,value:c+"x"+r},label))),
      action("Ctrl+C",()=>sendInputText("\x03"),{disabled:blocked,title:"向当前进程发送中断信号 (Ctrl+C)"}),
      action("清屏",clear),
      action([h(RestartSvg,{key:"icon",className:"size-3"}),"同步"],()=>syncWorkspace(),{disabled:busy,title:"同步或重连终端会话"})));
}

const CONTROL_KEYS = {c:"\x03",d:"\x04",l:"\x0c",z:"\x1a"};
function controlKey(e) {
  const key=String(e.key).toLowerCase();
  if (key==="c" && String(globalThis.window?.getSelection?.() || "")) return;
  return CONTROL_KEYS[key] || DIRECT_KEY_MAP[e.key];
}

function directKey(e) {
  const modified=e.altKey || e.metaKey;
  if (!modified && e.ctrlKey) return controlKey(e);
  if (DIRECT_KEY_MAP[e.key]) return DIRECT_KEY_MAP[e.key];
  if (!modified && e.key?.length===1) return e.key;
}

function renderSegment({text,style},key) {
  if (!style) return text;
  const css={};
  if (style.fg) css.color=style.fg;
  if (style.bg) css.backgroundColor=style.bg;
  if (style.bold) css.fontWeight=700;
  if (style.italic) css.fontStyle="italic";
  if (style.underline) css.textDecoration="underline";
  return h("span",{key,"data-ansi-styled":"true",style:css},text);
}

function TerminalScreen({tab}) {
  const {activeId,active,dims,sendInputText,blocked,isClosed} = tab;
  const scrollRef = React.useRef(null);
  const currentBuf = active.output.buffer;
  const ansiSegments = React.useMemo(() => parseAnsiSegments(currentBuf), [currentBuf]);
  React.useLayoutEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [currentBuf, activeId]);
  function forward(e, input) {
    if (!input || blocked) return;
    e.preventDefault?.();
    sendInputText(input);
  }
  return h(
    "pre",
    {
      ref: scrollRef,
      tabIndex: 0,
      "aria-label": "终端输出回显区",
      onKeyDown: e => forward(e,directKey(e)),
      onPaste: e => forward(e,e.clipboardData?.getData?.("text")),
      className: "sciauto-terminal-screen min-h-0 flex-1 overflow-auto whitespace-pre-wrap rounded-lg border p-2.5 text-[11px] leading-relaxed",
    },
    ansiSegments.length > 0
      ? ansiSegments.map(renderSegment)
      : `# 终端会话 ${activeId.slice(0, 8)} 已就绪（${dims[0]}×${dims[1]}）· 点击此处可直接按键交互，或在下方输入命令`,
    isClosed ? "\n[会话进程已退出，可点击「新建」开启新终端]" : "",
  );
}

function historyIndex(key,idx,length) {
  if (!length) return;
  if (key==="ArrowUp") return Math.max(0,(idx<0?length:idx)-1);
  if (key==="ArrowDown" && idx>=0) return idx+1;
}

function navigateCommand(e, editor) {
  const {history,idx,cmd,send,setCmd,setIdx}=editor;
  if (e.key==="Tab") {
    e.preventDefault();
    send(cmd+"\t").then(sent=>{ if (sent) setCmd(current=>current===cmd?"":current); });
    return;
  }
  const next=historyIndex(e.key,idx,history.length);
  if (next===undefined) return;
  e.preventDefault();
  setIdx(next<history.length?next:-1);
  setCmd(history[next] ?? editor.output.draft ?? "");
}

async function submitCommand({send,refs,cmd,setHistory,setIdx,setCmd}) {
  const channel=refs.channel;
  if (!channel || refs.pending===channel || !cmd.trim()) return;
  refs.pending=channel;
  try {
    if (!await send(cmd+"\r")) return;
    setHistory(prev=>[...prev.slice(-39),cmd]);
    setIdx(-1);
    setCmd(current=>current===cmd?"":current);
  } finally {
    if (refs.pending===channel) refs.pending=null;
  }
}

function TerminalCommand({tab}) {
  const {sendInputText:send,refs,isClosed,blocked}=tab;
  const output=tab.active.output;
  const [cmd,setCmd]=React.useState(output.draft ?? "");
  const [history,setHistory]=React.useState(output.history ?? []);
  const [idx,setIdx]=React.useState(-1);
  React.useLayoutEffect(()=>{
    if (idx<0) output.draft=cmd;
    output.history=history;
  },[output,cmd,history,idx]);
  const editor={send,refs,cmd,setCmd,history,setHistory,idx,setIdx,output};
  function sendLine(e) {
    e.preventDefault();
    return submitCommand(editor);
  }
  return h(
    "form",
    { onSubmit: sendLine, className: "mt-1.5 flex items-center gap-1.5" },
    h("span", { className: "font-mono text-xs text-emerald-600 select-none" }, "$"),
    h("input", {
      "aria-label": "终端命令输入",
      disabled: blocked,
      value: cmd,
      onChange: (e) => { setIdx(-1);setCmd(e.target.value); },
      onKeyDown: e=>navigateCommand(e,editor),
      placeholder: isClosed ? "当前终端已关闭" : "输入 Shell 命令按 Enter 执行（或点击上方黑色终端屏幕直接按键 / Tab 补全）…",
      className: "min-w-0 flex-1 rounded-lg border bg-background px-2.5 py-1 font-mono text-xs text-foreground",
    }),
    h(Button, { type: "submit", size: "sm", variant: "secondary", disabled: blocked || !cmd.trim() }, "执行"),
  );
}

function EmptyTerminal({tab,config}) {
  const missing=config.hostTarget==="__local__" && tab.error.includes("本机终端运行组件不可用");
  const message=missing
    ? "请检查工作台的终端组件，修复后重新检测。"
    : "最多可同时打开 4 个终端。";
  const action=missing ? "重新检测" : "启动终端";
  return h("div",{className:"flex flex-wrap items-center justify-between gap-2 rounded-xl border bg-muted/20 px-3 py-2"},
    h("span",{className:"font-sans text-xs text-muted-foreground"},message),
    h(Button,{size:"sm",variant:"secondary",disabled:tab.busy,onClick:()=>tab.syncWorkspace()},
      tab.busy?"正在连接…":action));
}

function TerminalPane(config) {
  const tab = useTerminalTabs(config);
  const {waiting,busy,error,refs,activeId} = tab;
  return h(
    "div",
    { "data-host-terminal": "true", className: "sciauto-terminal-surface flex min-h-0 flex-1 flex-col p-2 font-mono text-xs" },
    (tab.sessions.length>0 || config.sshHosts.length>0) && h(TerminalToolbar,{config,tab}),
    waiting && h("div",{role:"status",className:"flex items-center justify-between gap-2 text-xs"},
      "该终端正在其他面板中使用",
      h(Button,{size:"sm",variant:"outline",disabled:busy,onClick:()=>refs.take()},"切换到此处")),
    error && h("p", { role: "alert", className: "sciauto-banner-error mb-1 rounded-lg px-2.5 py-1 text-[11px]" }, error),

    activeId ? h(React.Fragment,null,h(TerminalScreen,{tab}),h(TerminalCommand,{key:activeId,tab}))
      : h(EmptyTerminal,{tab,config}),
  );
}
