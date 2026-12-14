import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import {Viewer} from "./sciauto-vnc.js";
import {useRead} from "./sciauto-use-read.js";
import {decodeBase64Bytes} from "./sciauto-downloads.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;

const R=react(),h=R.createElement;

class DesktopChannel{
  constructor(call){
    Object.assign(this,{protocol:"binary",binaryType:"arraybuffer",readyState:0,onmessage:null,onerror:null,onopen:null,onclose:null});
    this.call=call;this.pending=Promise.resolve();
    setTimeout(()=>this.start(),0);
  }
  async start(){
    if(this.readyState!==0)return;
    if(!this.onmessage){setTimeout(()=>this.start(),15);return;}
    this.readyState=1;this.onopen?.({});
    try{
      while(this.readyState===1){
        const {data,end}=await this.call("read",{});
        if(this.readyState!==1)return;
        if(end){this.close();return;}
        if(data)this.onmessage?.({data:decodeBase64Bytes(data).buffer});
      }
    }catch(error){this.fail(error);}
  }
  send(value){
    const bytes=new Uint8Array(value);
    for(let pos=0;pos<bytes.length;pos+=16384){
      const data=btoa(String.fromCharCode(...bytes.subarray(pos,pos+16384)));
      this.pending=this.pending.then(()=>this.readyState===1&&this.call("write",{data})).catch(e=>this.fail(e));
    }
  }
  fail(error){
    if(this.readyState>=2)return;
    this.onerror?.({message:error.message});this.close();
  }
  close(){
    if(this.readyState>=2)return;
    this.readyState=3;this.call("detach",{}).catch(()=>{});
    this.onclose?.({code:1000,wasClean:true,reason:"detached"});
  }
}

function saved(key){return sessionStorage.getItem("sciauto.gui."+key)||"";}
function save(key,value){sessionStorage.setItem("sciauto.gui."+key,value);}

export function HostDesktop({request}){
  const hosts=useRead(request,"ssh-hosts",{}),projects=useRead(request,"projects",{});
  const [alias,pick]=R.useState(()=>saved("alias")),[project,choose]=R.useState(()=>saved("project"));
  const [password,secret]=R.useState(""),[view,display]=R.useState(null),[state,tell]=R.useState(""),[busy,lock]=R.useState(false);
  const guard=R.useRef(false),alive=R.useRef(true),channel=R.useRef(null),viewer=R.useRef(null);
  const row=hosts.data?.items.find(r=>r.alias===alias);
  const sessionKey=JSON.stringify([alias,row?.version,project]);
  R.useEffect(()=>{alive.current=true;return ()=>{alive.current=false;channel.current?.close();};},[]);
  const live=R.useCallback(r=>{viewer.current=r;tell("已连接远端桌面");},[]);
  const ended=R.useCallback(()=>{viewer.current=null;channel.current=null;display(null);tell("桌面连接已断开");},[]);
  function disconnect(){channel.current?.close();channel.current=null;viewer.current=null;display(null);tell("桌面连接已断开");}
  async function act(op,allowGeneral=false){
    if(guard.current||!row||!project)return;
    guard.current=true;lock(true);secret("");tell(op==="finish"?"正在结束桌面…":"正在连接远端桌面…");
    const target={alias:row.alias,version:row.version,project};
    const call=(op,args)=>request("gui-desktop",{...target,op,args});
    try{
      const reply=await call(op,{password,session:saved(sessionKey),...(allowGeneral?{allowGeneral:true}:{})});
      if(op==="finish"){save(sessionKey,"");disconnect();tell("临时桌面已结束");return;}
      save(sessionKey,reply.session);
      const transport=new DesktopChannel((op,fields)=>call(op,{...fields,channel:reply.channel}));
      if(!alive.current){transport.close();return;}
      channel.current?.close();channel.current=transport;
      display({transport,password:reply.password,source:reply.source,id:reply.session,host:reply.host,window:reply.window});
    }catch(e){if(alive.current)tell(e.message);}
    finally{guard.current=false;if(alive.current)lock(false);}
  }
  function openFile(){
    const r=viewer.current;if(!r||!view?.source)return;
    r.sendKey(0xffe3,"ControlLeft",true);r.sendKey(108,"KeyL");r.sendKey(0xffe3,"ControlLeft",false);
    for(const ch of view.source)r.sendKey(ch.codePointAt(0),null);
    r.sendKey(0xff0d,"Enter");r.focus();
  }
  const button=(label,fn,disabled,extra={})=>h(Button,{type:"button",variant:"outline",size:"sm",disabled,onClick:fn,...extra},label);
  return h("section",{"aria-label":"远程桌面",className:"flex min-w-0 min-h-0 flex-1 flex-col gap-2 p-3"},
    h("header",{className:"flex flex-wrap items-center gap-2"},
      h(StudioSelect,{"aria-label":"桌面主机",value:alias,disabled:!!view||busy,onChange:e=>{pick(e.target.value);save("alias",e.target.value);}},h("option",{value:""},"选择 SSH 主机"),...(hosts.data?.items||[]).map(r=>h("option",{key:r.alias,value:r.alias},r.alias))),
      h(StudioSelect,{"aria-label":"桌面工程",value:project,disabled:!!view||busy,onChange:e=>{choose(e.target.value);save("project",e.target.value);}},h("option",{value:""},"选择已迁移的工程"),...(projects.data||[]).filter(x=>!x.title.startsWith(".personal-")).map(x=>h("option",{key:x.id,value:x.id},x.title))),
      h("input",{type:"password","aria-label":"桌面本次 SSH 密码",autoComplete:"off",placeholder:"SSH 密码（密钥登录留空）",value:password,onChange:e=>secret(e.target.value),className:"max-w-48 rounded border px-2 py-1"}),
      !view&&button("启动通用 Linux 桌面",()=>act("open",true),busy||!row||!project),
      !view&&button("连接桌面并打开产物",()=>act("open",false),busy||!row||!project),
      !view&&button("重新连接",()=>act("reconnect",true),busy||!row||!project),
      view&&view.source&&button("打开远端产物",openFile,!viewer.current),
      view&&button("断开连接",disconnect,busy),
      button("结束临时桌面",()=>act("finish"),busy||!saved(sessionKey))),
    h("p",{role:"status","data-gui-status":true,className:"text-sm"},state),
    view&&h("div",{"data-gui-session":view.id,"data-gui-host":view.host,className:"flex min-h-0 flex-1 overflow-hidden rounded-xl border"},
       h(Viewer,{key:view.id,url:view.transport,password:view.password,viewOnly:false,onRetry:disconnect,retrying:busy,onLive:live,onEnded:ended})));
}
