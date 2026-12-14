import {downloadFile} from "./sciauto-downloads.js";
import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import {tr} from "./sciauto-i18n.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
const R=react(),h=R.createElement;
function download(profile){
  return downloadFile("SCIAuto-host.json",new Blob([JSON.stringify(profile)],{type:"application/json"}));
}
export function HostMigration({request,editor,disabled}){
  const dialog=R.useRef(null),[peers,list]=R.useState([]),[selected,choose]=R.useState(""),[busy,lock]=R.useState(false),[notice,tell]=R.useState("");
  async function run(work){
    lock(true);tell("");
    try{await work();}catch(e){tell(e.message);}finally{lock(false);}
  }
  async function open(){
    await editor.beforeSend();
    const sources=await request("host-sources");list(sources);choose(sources[0]?.id||"");dialog.current.showModal();
  }
  async function addFile(file){
    if(!file)return;
    if(file.size>2000000)throw Error("主机资料过大");
    const profile=JSON.parse(await file.text());
    if(profile.format!=="sciauto.host-instructions.v1"||typeof profile.host!=="string")throw Error("无法识别来源主机");
    list(old=>[...old.filter(x=>x.id!==profile.id),{...profile,portable:true}]);choose(profile.id);
  }
  async function copy(){
    await editor.beforeSend();
    const {version}=editor.state.data,peer=peers.find(x=>x.id===selected);
    if(peer.portable){
      const {portable,...fields}=peer;await request("import-host",{version,fields});
    }else await request("copy-host",{version,source:peer.id,stamp:peer.version});
    await editor.refresh();dialog.current.close();tell(tr("迁移成功"));
  }
  return h(R.Fragment,null,
    h(Button,{size:"sm",variant:"outline",disabled:busy||disabled,onClick:()=>run(open)},tr("从其他主机迁移")),
    h(Button,{size:"sm",variant:"ghost",disabled:busy||disabled,onClick:()=>run(async()=>{await editor.beforeSend();download(await request("export-host"));})},tr("导出主机指令")),
    h("dialog",{ref:dialog,className:"m-auto w-full max-w-md space-y-4 rounded-2xl border bg-background p-6 text-foreground"},
      h("h2",{className:"font-semibold"},tr("从其他主机迁移")),h("p",{className:"text-sm text-muted-foreground"},tr("目标主机当前的人格与指令将被替换。")),
      h("label",{htmlFor:"copy-source"},tr("来源主机")),h(StudioSelect,{id:"copy-source",className:"w-full rounded-lg border bg-background p-2",value:selected,onChange:e=>choose(e.target.value)},peers.map(x=>h("option",{key:x.id,value:x.id},x.host))),
      h("label",null,tr("载入主机资料"),h("input",{type:"file",accept:".json",onChange:e=>run(()=>addFile(e.target.files[0]))})),
      h("footer",{className:"flex justify-end gap-2"},h(Button,{variant:"outline",disabled:busy,onClick:()=>dialog.current.close()},tr("取消")),h(Button,{disabled:busy||!selected,onClick:()=>run(copy)},tr("迁移"))),
      notice&&h("p",{role:"alert"},notice)),notice&&!dialog.current?.open&&h("span",{role:"status"},notice));
}

