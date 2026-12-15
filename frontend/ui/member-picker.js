import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
const R=react(),h=R.createElement;

function useDirectory(request,key,path,done){
  const [data,setData]=R.useState(null),[error,fail]=R.useState("");
  const sequence=R.useRef(0);
  const location=key+"/"+path;
  R.useEffect(()=>{
    const turn=++sequence.current;setData(null);fail("");
    if(key)request("members",{project:key,path}).then(value=>{if(turn===sequence.current)setData({location,...value});})
      .catch(e=>{if(turn===sequence.current)fail(e.message);});
    return ()=>{sequence.current++;};
  },[key,path,request]);
  async function choose(row){
    const version=++sequence.current;
    try{
      const selected=await request("select-member",{project:key,item:row});
      if(version===sequence.current)done(key,selected);
    }catch(e){if(version===sequence.current)fail(e.message);}
  }
  return {data:data?.location===location?data:null,choose,error};
}

function ProjectSelect({projects,value,onChange}){
  return h(StudioSelect,{"aria-label":"工程",className:"mb-2 w-full bg-background",value,onChange:e=>onChange(e.target.value)},
    h("option",{value:""},"选择项目"),projects.map(p=>h("option",{key:p.id,value:p.id},p.title)));
}

function DirectoryRows({data,mode,enter,choose}){
  if(!data)return null;
  const extensions={academic:/\.(pdf|md|txt|tex|typ|bib)$/i,bib:/\.bib$/i,data:/\.(sav|csv|xlsx)$/i,paper:/\.pdf$/i,tex:/\.tex$/i,"tex-member":/\.(tex|bib|png|jpe?g|pdf)$/i,"typ-member":/\.(typ|csv|png|jpe?g)$/i,typ:/\.typ$/i,png:/\.png$/i,audio:/\.wav$/i};
  const rows=data.items.filter(row=>row.directory
    ? mode!=="data" || row.name.toLowerCase()!==".sciauto-progress"
    : mode==="file" || extensions[mode]?.test(row.name));
  if(!rows.length)return h("p",{role:"status"},"没有可选成员");
  return h("div",{className:"max-h-60 overflow-auto"},rows.map(row=>h(Button,{key:row.path,type:"button",
    variant:"ghost",className:"w-full justify-start",onClick:()=>row.directory?enter(row.path):choose(row)},
    (row.directory?"▸ ":"")+row.name)));
}

function Location({project,path,enter}){
  if(!project)return null;
  return h("div",{className:"flex items-center gap-2 text-sm"},path || "/",
    path && h(Button,{type:"button",variant:"ghost",onClick:()=>enter(path.split("/").slice(0,-1).join("/"))},"上一级"));
}

function openDialog(el){if(el && !el.open)el.showModal();}

export function MemberPicker({projects,project,request,mode,done,close,onData,onResource,errorMessage}) {
  const [key,setKey]=R.useState(project?.id || ""), [path,enter]=R.useState("");
  const {data,choose,error}=useDirectory(request,key,path,done);
  const isFolder=mode==="folder";
  return h("dialog",{ref:openDialog,onCancel:close,
    className:"m-auto w-96 max-w-full rounded-2xl border bg-background p-5 text-foreground shadow-xl"},
    h("h2",{className:"mb-3 font-medium"},isFolder?"选择文件夹":({data:"选择数据文件",paper:"添加工程文献",tex:"导入 LaTeX 文稿",typ:"导入 Typst 文稿",png:"选择工程 PNG",audio:"选择录音"}[mode]||"添加工程附件")),
    h(ProjectSelect,{projects,value:key,onChange:id=>{enter("");setKey(id);}}),
    h(Location,{project:key,path,enter}),h(DirectoryRows,{data,mode,enter,choose:row=>
      onResource?onResource(row):onData&&(mode==="data"||/\.sav$/i.test(row.name))?onData(row):choose(row)}),
    (errorMessage||error) && h("p",{role:"alert"},errorMessage||error),
    h("div",{className:"mt-3 flex justify-end gap-2"},h(Button,{type:"button",variant:"ghost",onClick:close},"取消"),
      isFolder && h(Button,{type:"button",disabled:!data,onClick:()=>done(key,data.folder)},"使用此目录")));
}
