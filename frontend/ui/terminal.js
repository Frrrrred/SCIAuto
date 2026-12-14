import {n as react} from "./sciauto-jsx-runtime.js";
import {Terminal,FitAddon,bindTheme} from "./sciauto-xterm.js";
import {FileTabs,HostItem,TabAction,TabSeparator,tabActionsClass,useTabOrder} from "./sciauto-file-tabs.js";
import {terminalIcon} from "./sciauto-host-icons.js";
import {t as Plus} from "./PlusSignIcon-CwG3nxfu.js";
import {t as Button} from "./sciauto-button-primitive.js";
import {tr} from "./sciauto-i18n.js";
import {useRead} from "./sciauto-use-read.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
const R=react(),h=R.createElement,selectionKey="sciauto.host.terminal.selected";
const READ_BACKOFF=[80,200,500,1200];

function TerminalPane({id,request,visible=true,paused,resume,replaceExited}){
  const element=R.useRef(null),[attempt,retry]=R.useReducer(n=>n+1,0);
  const [status,set]=R.useState(null);
  const visibleRef=R.useRef(visible);visibleRef.current=visible;
  const wakeRef=R.useRef(null);
  R.useEffect(()=>{if(visible)wakeRef.current?.();},[visible]);
  R.useEffect(()=>{
    if(paused)return;
    const box=element.current;
    const term=new Terminal({cursorBlink:true,fontFamily:getComputedStyle(box).getPropertyValue("--font-mono").trim()||"monospace",fontSize:13});
    const fit=new FitAddon();term.loadAddon(fit);term.open(box);
    const untheme=bindTheme(term,box);
    let active=true,live=true,inFlight=false,backoff=0,connection=null,sequence=0,cursor=0,timer,sending=Promise.resolve();
    const isHidden=()=>!visibleRef.current||(typeof document!=="undefined"&&document.visibilityState==="hidden");
    const release=()=>{if(connection)request("terminal-detach",{connection}).catch(()=>{});};
    function lost(error){
      if(!active||!live)return;
      live=false;clearTimeout(timer);release();set({message:error.message});
    }
    const observer=new ResizeObserver(()=>{if(box.clientWidth&&box.clientHeight)fit.fit();});
    observer.observe(box);
    function schedule(delay){
      clearTimeout(timer);
      if(!active||!live||!connection||isHidden())return;
      timer=setTimeout(()=>read().catch(lost),delay);
    }
    async function read(){
      if(!active||!live||!connection||inFlight||isHidden())return;
      inFlight=true;
      try{
        const result=await request("terminal-read",{session:connection,cursor});
        if(!active||!live)return;
        if(result.truncated)term.writeln(tr("早期终端输出已超出回放范围"));
        cursor=result.cursor;
        if(result.text){term.write(result.text);backoff=0;}
        else backoff=Math.min(backoff+1,READ_BACKOFF.length-1);
        if(result.closed){live=false;set({exited:true,message:tr("终端已关闭")});return;}
      }finally{inFlight=false;}
      schedule(READ_BACKOFF[backoff]);
    }
    wakeRef.current=()=>{backoff=0;schedule(0);};
    const onVis=()=>{if(!isHidden())wakeRef.current?.();else clearTimeout(timer);};
    if(typeof document!=="undefined")document.addEventListener("visibilitychange",onVis);
    function queue(input){
      backoff=0;
      for(let i=0;i<input.length;i+=1000){
        const chunk=input.slice(i,i+1000);
        sending=sending.then(async()=>{
          if(!active||!live)return;
          const ack=await request("terminal-write",{session:connection,sequence:sequence+1,input:chunk});
          sequence=ack.sequence;
          schedule(READ_BACKOFF[0]);
        }).catch(lost);
      }
    }
    async function attach(){
      const lease=await request("terminal-attach",{session:id});
      if(lease.disconnected){if(active)set({exited:true,message:tr("终端连接已断开")});return;}
      connection=lease.connection;sequence=lease.sequence;
      if(!active){release();return;}
      term.onData(queue);
      term.onResize(({cols,rows})=>{if(live)request("terminal-resize",{session:connection,cols,rows}).catch(lost);});
      fit.fit();
      await request("terminal-resize",{session:connection,cols:term.cols,rows:term.rows});
      if(!active||!live)return;
      set(null);term.focus();await read();
    }
    set(null);attach().catch(lost);
    return ()=>{
      active=false;wakeRef.current=null;clearTimeout(timer);
      if(typeof document!=="undefined")document.removeEventListener("visibilitychange",onVis);
      release();observer.disconnect();untheme();term.dispose();
    };
  },[id,request,attempt,paused]);
  const message=paused?tr("终端连接已断开"):status?.message;
  return h("div",{"data-terminal-pane":id,className:"relative min-h-0 flex-1"},
    h("div",{ref:element,className:"absolute inset-0 overflow-hidden rounded-2xl border bg-popover p-3 [&_.xterm-viewport]:bg-transparent!"}),
    message&&h("div",{className:"absolute inset-0 flex flex-col items-center justify-center gap-3 bg-popover/80"},
      h("p",{role:"status",className:"text-muted-foreground text-sm"},message),
      h(Button,{size:"sm",onClick:paused?resume:status.exited?replaceExited:retry},tr("重新连接"))));
}

export function HostTerminal({visible,request}){
  const [revision,refresh]=R.useReducer(n=>n+1,0);
  R.useEffect(()=>{const changed=()=>refresh();window.addEventListener("sciauto-ssh-changed",changed);return ()=>window.removeEventListener("sciauto-ssh-changed",changed);},[]);
  const hosts=useRead(request,"ssh-hosts",{},revision),projects=useRead(request,"projects",{});
  const [alias,setAlias]=R.useState(()=>sessionStorage.getItem("sciauto.terminal.host")||"");
  const [project,setProject]=R.useState(()=>sessionStorage.getItem("sciauto.terminal.project")||"");
  const profile=hosts.data?.items.find(row=>row.alias===alias);
  const bridge=R.useCallback((action,args)=>request("ssh-terminal",{alias,version:profile?.version,project,op:action.slice(9),args}),[request,alias,profile?.version,project]);
  function choose(key,set,value){sessionStorage.setItem("sciauto.terminal."+key,value);set(value);}
  const selectClass="max-w-56 rounded-md border bg-background px-2 py-1 text-sm";
  return h("section",{hidden:!visible,"aria-label":tr("终端"),className:"relative flex min-w-0 min-h-0 flex-1 flex-col"},
    h("div",{className:"flex gap-2 px-4 pt-2"},
      h(StudioSelect,{"aria-label":"终端主机",className:selectClass,value:alias,onChange:e=>choose("host",setAlias,e.target.value)},
        h("option",{value:""},"本机"),...(hosts.data?.items||[]).map(r=>h("option",{key:r.alias,value:r.alias},r.alias+" · "+r.hostName))),
      alias&&h(StudioSelect,{"aria-label":"远程终端工程",className:selectClass,value:project,onChange:e=>choose("project",setProject,e.target.value)},
        h("option",{value:""},"选择已迁移的工程"),...(projects.data||[]).filter(r=>!r.title.startsWith(".personal-")).map(r=>h("option",{key:r.id,value:r.id},r.title)))),
    (!alias||profile&&project)&&h(TerminalWorkspace,{key:alias+":"+project+":"+(profile?.version||""),request:alias?bridge:request,visible,remote:!!alias,scope:alias+":"+project}));
}

function TerminalWorkspace({request,visible=true,remote,scope}){
  const selection=remote?selectionKey+"."+scope:selectionKey;
  const [closePassword,setClosePassword]=R.useState("");
  const [rows,list]=R.useState([]),[selected,select]=R.useState(()=>sessionStorage.getItem(selection));
  const [paused,pause]=R.useState(false),[error,fail]=R.useState(""),[busy,lock]=R.useState(false);
  const [closing,confirm]=R.useState(null),creating=R.useRef(null),pending=R.useRef(false);
  const current=rows.find(item=>item.id===selected)??rows[0];
  const sync=()=>request("terminal-workspace",{cols:80,rows:24});
  R.useEffect(()=>{
    let alive=true;
    sync().then(data=>{if(alive)list(data.sessions);}).catch(e=>{if(alive)fail(e.message);});
    return ()=>{alive=false;};
  },[request]);
  function activate(id){select(id);sessionStorage.setItem(selection,id);pause(false);}
  async function change(action){
    if(pending.current)return;
    pending.current=true;lock(true);fail("");
    try{await action();}catch(e){fail(e.message);}
    finally{pending.current=false;lock(false);}
  }
  async function add(exited){
    creating.current??=crypto.randomUUID().replaceAll("-","");
    if(exited)await request("terminal-close",{session:exited});
    const opened=await request("terminal-create",{intent:creating.current,cols:80,rows:24});
    list((await sync()).sessions);creating.current=null;activate(opened.session);
  }
  async function remove(){
    const fields=remote?{session:closing.id,password:closePassword}:{session:closing.id};setClosePassword("");
    await request("terminal-close",fields);
    const next=(await sync()).sessions;
    list(next);confirm(null);if(current?.id===closing.id&&next.length)activate(next[0].id);
  }
  async function move(session,after){
    const result=await request("terminal-reorder",{session,after});
    list(result.sessions);
  }
  const order=useTabOrder(rows,move,"x",err=>{fail(err.message);sync().then(s=>list(s.sessions)).catch(e=>fail(e.message));});
  const name=row=>tr("终端")+" "+row.number;
  const ask=id=>{setClosePassword("");confirm(rows.find(row=>row.id===id));};
  async function restore(){
    if(!remote){pause(false);return;}
    await request("terminal-resume",{session:current.id,cols:80,rows:24});pause(false);bump();
  }
  async function disconnect(){
    if(remote)await request("terminal-disconnect",{session:current.id});pause(true);
  }
  const [epoch,bump]=R.useReducer(x=>x+1,0);
  return h("div",{className:"relative min-w-0 min-h-0 flex-1"},
    h("div",{className:"flex h-full min-h-0 flex-col"},
      h("header",{className:"flex h-14 shrink-0 items-center gap-2 px-4"},
        h(FileTabs,{tabs:order.rows.map(row=>({id:row.id,label:name(row),icon:terminalIcon})),active:current?.id,onActivate:activate,onClose:ask,closeLabel:tr("终止终端"),
          menu:tab=>h(HostItem,{onClick:()=>ask(tab.id)},tr("终止终端")),reorder:order}),
        h(TabSeparator,{}),h("div",{className:tabActionsClass},
          h(TabAction,{label:tr("新建终端"),icon:Plus,busy,onClick:()=>change(()=>add())}),
          current&&!paused&&h(Button,{size:"sm",variant:"ghost",disabled:busy,onClick:()=>change(disconnect)},tr("断开连接")))),
      error&&h("p",{role:"alert"},error),
      current&&h(TerminalPane,{key:current.id+epoch,id:current.id,request,visible,paused,resume:()=>change(restore),replaceExited:()=>change(remote?restore:()=>add(current.id))}),
      closing&&h("div",{role:"alertdialog","aria-label":tr("终止终端"),className:"absolute inset-0 z-10 flex flex-col items-center justify-center gap-3 bg-popover/95"},
        h("p",null,tr("终止终端")+" "+name(closing)),
        remote&&h("input",{type:"password","aria-label":"关闭远程终端的本次 SSH 密码",value:closePassword,autoComplete:"off",placeholder:"SSH 密码（密钥登录留空）",onChange:e=>setClosePassword(e.target.value)}),
        h("div",{className:"flex gap-2"},
          h(Button,{variant:"outline",onClick:()=>confirm(null)},tr("取消")),h(Button,{disabled:busy,onClick:()=>change(remove)},tr("终止终端"))))));
}

