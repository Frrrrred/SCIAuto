import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";

const React=react(), h=React.createElement;
const chunkSize=384*1024;
const formats={
  python:{label:"Python",suffix:".whl",capability:"python",hint:"选择兼容沙箱内 Linux 和 Python 版本的 .whl 文件。"},
  r:{label:"R",suffix:".tar.gz",capability:"Rscript",hint:"选择 R 源码包 .tar.gz。"},
};

function checkedFiles(language,files){
  if(!files.length)return;
  if(files.length>16)throw Error("每次最多添加 16 个包。");
  const {label,suffix}=formats[language];
  const names=new Set();
  let total=0;
  for(const file of files){
    const name=file.name.toLowerCase();
    if(!name.endsWith(suffix))throw Error("请选择 "+label+" 的 "+suffix+" 文件。");
    if(!file.size || names.has(name))throw Error("请移除空文件和重名文件。");
    names.add(name);
    total+=file.size;
  }
  if(total>128*1024*1024)throw Error("每次添加的文件合计不能超过 128 MiB。");
  return total;
}

async function encodedChunk(file,offset){
  const bytes=new Uint8Array(await file.slice(offset,offset+chunkSize).arrayBuffer());
  if(bytes.length!==Math.min(chunkSize,file.size-offset))throw Error("文件读取不完整，请重新选择文件。");
  let binary="";
  for(let i=0;i<bytes.length;i+=8192)binary+=String.fromCharCode(...bytes.subarray(i,i+8192));
  return btoa(binary);
}

async function transfer(files,send,progress){
  const manifest=files.map(({name,size})=>({name,size}));
  const {upload}=await send("begin",{files:manifest});
  if(!/^[a-f0-9]{32}$/i.test(upload))throw Error("未收到有效的上传凭据。");
  for(const [index,file] of files.entries()){
    for(let offset=0;offset<file.size;offset+=chunkSize){
      const encoded=await encodedChunk(file,offset);
      const reply=await send("chunk",{upload,index,offset,encoded});
      if(reply.offset!==Math.min(offset+chunkSize,file.size))throw Error("文件接收不完整，请重试。");
      progress(index,reply.offset-offset);
    }
  }
  return upload;
}

async function changePackages(plan,send,publish){
  if(plan.rollback)return send("rollback");
  let sent=0;
  const upload=await transfer(plan.files,send,(index,bytes)=>{
    sent+=bytes;
    publish({busy:"正在上传 "+(index+1)+" / "+plan.files.length+" · "+Math.floor(100*sent/plan.total)+"%"});
  });
  publish({busy:"正在计算沙箱中安装并检查依赖…"});
  return send("install",{upload});
}

function packageRows(items){
  return Array.isArray(items) && items.every(item=>typeof item?.name==="string" && typeof item.version==="string");
}

function validInventory(data){
  if(!packageRows(data.packages) || !/^[a-f0-9]{64}$/i.test(data.revision) || !packageRows(data.basePackages??[]))
    throw Error("包清单不完整，请重新读取。");
  return data;
}

class PackageStore {
  constructor(project,language){
    this.project=project;
    this.language=language;
    this.state={};
    this.listeners=new Set();
  }
  snapshot=()=>this.state;
  subscribe=fn=>{
    this.listeners.add(fn);
    return ()=>this.listeners.delete(fn);
  };
  publish=patch=>{
    this.state={...this.state,...patch};
    this.listeners.forEach(notify=>notify());
  };
  async call(request,action,options={}){
    const args={action,language:this.language,...options};
    const reply=await request("lab-resources",{project:this.project,op:"r16-science-packages",args});
    if(reply?.ok!==true)throw Error(reply?.error || "计算沙箱没有返回有效结果。");
    return reply;
  }
  async load(request){
    if(this.state.busy || this.state.plan)return;
    this.publish({busy:"正在读取包清单…",error:null});
    try{
      const inventory=validInventory(await this.call(request,"list"));
      this.publish({inventory,busy:null});
    }catch(e){this.publish({error:e.message,inventory:null,busy:null,notice:null});}
  }
  select(files){
    if(!this.state.inventory || this.state.busy || !files.length)return;
    try{
      const total=checkedFiles(this.language,files);
      this.publish({plan:{total,files},error:null,notice:null});
    }catch(e){this.publish({plan:null,error:e.message,notice:null});}
  }
  rollback=()=>{
    if(!this.state.busy && this.state.inventory?.canRollback)
      this.publish({plan:{rollback:true},error:null,notice:null});
  };
  cancel=()=>{
    if(!this.state.busy)this.publish({plan:null,error:null});
  };
  async confirm(request){
    const {plan,inventory,busy}=this.state;
    if(!plan || !inventory || busy)return;
    const send=(action,extra)=>this.call(request,action,{revision:inventory.revision,confirmed:true,...extra});
    this.publish({busy:plan.rollback?"正在回退…":"正在准备上传…",error:null,notice:null});
    try{
      const result=await changePackages(plan,send,this.publish);
      // An acknowledged write must not be replayed if the following read fails.
      this.publish({busy:"正在复检项目包…",plan:null,inventory:null});
      const current=validInventory(await this.call(request,"list"));
      const notice=current.revision===result.revision ?
        (plan.rollback?"已回退并复检。":"已添加并复检。") : "包清单已更新，请核对当前版本。";
      this.publish({inventory:current,busy:null,notice});
    }catch(e){
      this.publish({error:(this.state.plan?"":"变更已提交，复检未完成。")+e.message,busy:null});
    }
  }
}

// The settings view survives navigation. Never bind pending uploads to a later project.
export function createPackageShelf(){
  const stores=new Map();
  return (project,language)=>{
    const key=JSON.stringify([project,language]);
    if(!stores.has(key))stores.set(key,new PackageStore(project,language));
    return stores.get(key);
  };
}

function packageAction(id,title,onClick,primary=false){
  return h(Button,{type:"button",size:"sm",variant:primary?undefined:"outline",onClick,"data-package-action":id},title);
}

function PackageList({title,items}){
  if(!items?.length)return null;
  return h("div",{className:"sciauto-env-packages-list"},
    h("strong",null,title," · ",items.length),
    h("ul",{"aria-label":title},items.map(({name,version})=>h("li",{key:name},name," ",version))));
}

function ImportReview({store,state,request,language}){
  const {plan,error}=state;
  const ordered=language==="r" && state.inventory?.dependencyOrder==="description";
  function earlier(index){
    const files=plan.files.slice();
    [files[index-1],files[index]]=[files[index],files[index-1]];
    store.select(files);
  }
  return h(React.Fragment,null,
    h("p",null,plan.rollback?"回退到上次添加前的项目包版本？":
      "仅添加来自可信来源的包。安装和加载时可能运行包中的代码。"+
      (ordered?"沙箱将自动按依赖关系排序，不会下载缺失的包。":language==="r"?"请将依赖包放在目标包之前。":"请一并选择所需依赖包。")),
    plan.files && h("ol",{"aria-label":"待添加的包"},plan.files.map((file,i)=>h("li",{key:file.name},
      (i+1)+". "+file.name,
      language==="r" && !ordered && i>0 && h(Button,{type:"button",size:"sm",variant:"outline",
        "data-package-action":"earlier-"+i,"aria-label":"提前安装 "+file.name,onClick:()=>earlier(i)},"上移")))),
    h("div",{className:"sciauto-env-actions"},
      packageAction("confirm",error?"重试":plan.rollback?"确认回退":"确认添加",()=>store.confirm(request),true),
      packageAction("cancel","取消",store.cancel)));
}

function PackageActions({store,state,request,language}){
  const input=React.useRef(null);
  if(state.plan)return h(ImportReview,{store,state,request,language});
  const choose=e=>{
    store.select(Array.from(e.target.files || []));
    e.target.value="";
  };
  const {label,suffix,hint}=formats[language];
  return h("div",{className:"sciauto-env-actions"},
    h("input",{type:"file",hidden:true,ref:input,multiple:true,accept:suffix,onChange:choose,
      "aria-label":"选择 "+label+" 包","data-package-action":"files"}),
    packageAction("choose","添加 "+label+" 包",()=>input.current?.click(),true),
    state.inventory.canRollback && packageAction("rollback","回退上次添加",store.rollback),
    h("span",null,hint+"可同时选择依赖包。"));
}

function Inventory({state,modules}){
  const {inventory,busy}=state;
  if(!inventory)return !busy && modules.length>0 ? h("p",null,"已检测到的模块 · "+modules.join("、")) : null;
  if(!inventory.packages.length && !inventory.basePackages?.length)return h("p",null,"当前项目尚未添加包。");
  return h(React.Fragment,null,
    h("small",null,"项目包版本 "+inventory.revision.slice(0,12)+" · 新启动的沙箱任务使用此版本"),
    h(PackageList,{title:"项目已添加",items:inventory.packages}),
    h(PackageList,{title:"沙箱预装",items:inventory.basePackages}));
}

function EditablePackages({environment,writable,state,store,language}){
  if(!writable)return h("p",null,"项目只读，可查看已安装版本。");
  if(environment.doctor.safeMode!==false)return h("p",null,"请先确认工作台已退出安全模式。");
  if(environment.pending || environment.problem || !state.inventory || state.busy)return null;
  return h(PackageActions,{store,state,request:environment.request,language});
}

function PackageStatus({busy,error,notice}){
  if(error)return h("p",{role:"alert",className:"sciauto-env-alert"},error);
  return busy || notice ? h("p",{role:"status"},busy || notice) : null;
}

function ProjectPackages({environment,language,writable,modules}){
  const {project,view,request,pending,problem}=environment;
  const store=view.packages(project,language);
  const state=React.useSyncExternalStore(store.subscribe,store.snapshot);
  const {busy,error}=state;
  React.useEffect(()=>{
    if(!pending && !problem)void store.load(request);
  },[store,request,pending,problem]);
  return h("section",{className:"sciauto-env-packages","aria-label":"项目包管理","aria-busy":!!busy},
    h("header",null,h("strong",null,"当前项目 · "+formats[language].label+" 包"),
      !busy && !state.plan && packageAction("refresh",error?"重新读取":"刷新清单",()=>store.load(request))),
    h("p",null,"仅影响本项目在计算沙箱中运行的脚本。"),
    h(Inventory,{state,modules}),
    h(PackageStatus,state),
    h(EditablePackages,{environment,writable,state,store,language}));
}

function verifiedModules(language,science){
  if(language!=="python")return [];
  return Object.keys(science.pythonModules || {}).filter(name=>science.pythonModules[name]===true);
}

export function SciencePackages({language,environment,writable}){
  const {doctor,project}=environment;
  const science=doctor.checks.find(c=>c.id==="container_sidecars")?.components?.find(c=>c.id==="science-runner");
  if(!project)return h("p",null,"请先打开项目，再管理项目包。");
  if(!science)return h("p",null,"启用离线计算沙箱后，可为本项目添加包。");
  if(!science.ok || science.state!=="ready" || science.capabilities?.[formats[language].capability]!==true)
    return h("p",null,"计算沙箱完成运行环境检测后，才能管理项目包。");
  const modules=verifiedModules(language,science);
  return h(ProjectPackages,{key:JSON.stringify([project,language]),language,environment,writable,modules});
}
