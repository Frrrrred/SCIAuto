"""Bind the installed SSH directory and server dialog to local OpenSSH profiles."""
from local_shell import between


def directory(source):
    page=between(source,"function oQ({ initialHostId: e }) {","var sQ =")
    page=page.replace(between(page,"function oQ(","    [l, u]"),"""export function SSHDirectory({request}){
  const [revision,refresh]=Z.useReducer(n=>n+1,0),state=useRead(request,"ssh-hosts",{},revision);
  const r={id:"local"},o=null,s=true,a=false;
  const c={...state,data:state.data?.items,isFetching:state.isPending,refetch:refresh};
  const t=[r],i=()=>{};
  const Tt=row=>row.user+"@"+(row.hostName.includes(":")?"["+row.hostName+"]":row.hostName)
    +(row.port===22?"":":"+row.port)+(row.proxyJump?" · 经 "+row.proxyJump:"");
  const gJ=()=>"登记工作台可访问的 SSH 服务器。",DJ=()=>"搜索服务器",jt=()=>"新建服务器",
    RJ=({query})=>"没有匹配“"+query+"”的服务器",G=()=>"暂无服务器",zt=At=hT=()=>"",Vt=String;
  let """.replace("zt=At=hT=()=>\"\"","zt=()=>\"\",At=zt,hT=zt"))
    page=page.replace(between(page,"          (0, Q.jsx)(LZ, {","        ],\n      }),\n      r"),"")
    return page.replace("It, { open: d, hostId: r.id, server: p, onOpenChange: f }",
                        "SSHForm, {open:d,request,server:p,refresh,onOpenChange:f}")


def form(source):
    editor=between(source,"function QR({","var ez =")
    editor=editor.replace(between(editor,"function QR(","    [s, c]"),"""function QR({open:e,request,server:n,refresh,onOpenChange:r}){
  const [pending,setPending]=q.useState(false),[problem,setProblem]=q.useState(""),[config,setConfig]=q.useState("");
  const busy=q.useRef(false);
  async function run(action,args,after){
    if(busy.current)return;
    busy.current=true;setPending(true);setProblem("");
    try{after(await request(action,args));}catch(error){setProblem(error.message);}
    finally{busy.current=false;setPending(false);}
  }
  const write=(action,args,done)=>run(action,args,()=>{refresh();window.dispatchEvent(new Event("sciauto-ssh-changed"));done();});
  const i={isPending:pending,reset:()=>{setProblem("");setConfig("");},mutate:(value,{onSuccess})=>{
    const {mode,privateKey,...updates}=value, merged={...n,...updates};
    const fields=Object.fromEntries(["alias","user","hostName","port","note"].map(key=>[key,merged[key]]));
    for(const key of ["proxyJump","identityName"]) if(n?.[key]) fields[key]=n[key];
    write("put-ssh",{version:n?.version??null,fields},onSuccess);
  }};
  const a={isPending:pending,reset:()=>{},mutate:(alias,{onSuccess})=>write("drop-ssh",{alias,version:n.version},onSuccess)};
  let """)
    editor=editor.replace(between(editor,"    D = i.error","  return (0, K.jsx)(fn,"),"    O=problem;\n")
    start="                (0, K.jsx)($R, { text: VI() }),"
    end="                (0, K.jsx)($R, { text: bL() }),"
    editor=editor.replace(between(editor,start,end),"""                (0,K.jsx)($R,{text:"身份验证"}),
                (0,K.jsx)("p",{className:"text-sm text-muted-foreground",children:"由本机 OpenSSH 管理密钥。"}),
                e&&n&&(0,K.jsx)(SSHCheck,{request,row:n},n.version),
                n&&(0,K.jsx)(A,{variant:"outline",disabled:pending,onClick:()=>run("ssh-export",{alias:n.alias,version:n.version},value=>setConfig(value.text)),children:"查看 OpenSSH 配置"}),
                config&&(0,K.jsx)("pre",{className:"select-text text-xs",children:config})
              ]
            }),
            (0,K.jsxs)("div",{className:"space-y-1",children:[
""")
    labels='const XP=()=>"编辑服务器",zP=()=>"新建服务器",sF=()=>"保存本机连接配置",vF=()=>"别名",kF=()=>"research",BF=()=>"别名格式无效",ZF=()=>"用户",cI=()=>"主机名",yI=()=>"localhost",AI=()=>"端口",bL=()=>"备注",jL=()=>"备注",uR=()=>"确认删除",qt=()=>"删除",Xt=()=>"取消",Qt=()=>"保存",Zt=()=>"创建";'
    regex=between(source,"var VR =","  WR =").strip().rstrip(",")+";"
    return ("const SSHForm=(()=>{const q=Z,K=Q,fn=nr,un=er,ln=$n,dn=tr,cn=Qn,sn=Zn,U=pr,A=R,W=Cr;\n"+
            labels+"\n"+regex+"\n"+editor+"\nreturn QR;})();")
