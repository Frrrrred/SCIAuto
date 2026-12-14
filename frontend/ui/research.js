import {n as react} from "./sciauto-jsx-runtime.js";
import {downloadFile as download,decodeBase64Bytes} from "./sciauto-downloads.js";
import {t as Button} from "./sciauto-button-primitive.js";
import {t as Select,i as SelectTrigger,a as SelectValue,n as SelectContent,r as SelectItem} from "./select-D0WNNTAV.js";
import {t as Tabs,r as TabsList,i as TabsTrigger} from "./tabs-Dv22XLgw.js";
import {CodeEditor} from "./CodeEditor-Xd16dZwI.js";
import {GitDiffEditor} from "./GitDiffEditor-DG3IGJxh.js";
import PdfViewer from "./sciauto-host-pdf.js";
import {useFiles,FileSelect,isText,versionText} from "./sciauto-manuscript-files.js";
import {saveSource,Conflict,DocumentDevices} from "./sciauto-document-devices.js";
import {Proposal} from "./sciauto-proposal.js";
import {ProjectBibtex,useBibtex} from "./sciauto-project-bibtex.js";
import {useCompileOptions,CompileOptions,CleanHistory} from "./sciauto-compile-options.js";
import {useLabels,LabelIssues} from "./sciauto-label-navigation.js";
import {MemberPicker} from "./sciauto-member-picker.js";
import {PdfMarkup} from "./sciauto-pdf-markup.js";
import {ScanReceipts,confidenceLabel} from "./sciauto-scan-receipts.js";
import {PublicLiterature,pdfMark} from "./sciauto-public-literature.js";
import * as inlineEditMod from "./sciauto-inline-selection-edit.js";
import {FolderSvg,PlusSvg,SaveSvg,PlaySvg,TargetSvg,DownloadSvg,UndoSvg,CodeSvg,EyeSvg,ColumnsSvg,BookSvg,DiffSvg} from "./sciauto-icons.js";

const R=react(),h=R.createElement;
const InlineSelectionEditBar=inlineEditMod.InlineSelectionEditBar||null,useMonacoInlineEditBridge=inlineEditMod.useMonacoInlineEditBridge||(()=>null);
const button=(label,click,disabled=false,IconSvg=null,iconOnly=false,ariaLabel="")=>h(Button,{
  type:"button",
  size:iconOnly?"icon-sm":"sm",
  variant:"outline",
  onClick:click,
  disabled,
  "aria-label":ariaLabel||label,
  title:ariaLabel||label,
  className:iconOnly?"size-7 shrink-0 rounded-full p-0":"h-7 shrink-0 gap-1.5 rounded-full px-2.5 text-xs font-medium",
},IconSvg&&h(IconSvg,{className:"size-3.5 shrink-0"}),!iconOnly&&h("span",null,label));
const openDialog=node=>{if(node&&!node.open)node.showModal();};
const KIND_LABELS={tex:"LaTeX",typ:"Typst"};

function pdfBlob(pdf){return new Blob([decodeBase64Bytes(pdf)],{type:"application/pdf"});}

function Preview({pdf,mark,inverse}){
  const source=R.useMemo(()=>pdf?pdfBlob(pdf):null,[pdf]);
  return source?h(PdfViewer,{source,highlight:mark,onPagePointDoubleClick:inverse}):h("p",{className:"p-6 text-center text-sm text-muted-foreground"},"编译文稿或选择文献后在此实时预览 PDF。");
}

function DocumentPreview({view,api,run,busy,writable,inverse}){
  const render=copy=>h(Preview,{key:copy?.digest||view.label,pdf:copy?.pdf||view.pdf,mark:copy?undefined:view.mark,inverse});
  if(!view.edition)return h("div",{className:"min-h-0 flex-1 overflow-hidden rounded-xl border bg-card/30"},render(null));
  return h(PdfMarkup,{key:view.edition.sha,edition:view.edition,api,run,busy,writable,render,
    download:(name,pdf)=>download(name,pdfBlob(pdf))});
}

function ProjectIndex({state,pick,locked}){
  const metadata=state.metadata||[];
  return h(R.Fragment,null,
    h("div",{className:"flex flex-wrap items-center gap-2"},button("PDF",()=>pick("paper"),locked,PlusSvg,false,"添加工程 PDF"),
      h("span",{className:"text-xs text-muted-foreground"},"已索引 "+state.papers.length+" 份文献")),
    metadata.length>0&&h("details",null,
      h("summary",null,"书目记录（"+metadata.length+"）"),
      metadata.map((item,i)=>h("p",{key:i},item.title+(item.doi?" · "+item.doi:"")))));
}

async function readPaperPage(api,item,page,box,quote){
  const {pdf}=await api("source-pdf",{sha:item.sha});
  let mark={page,box,pageOnly:!box,seq:Date.now()};
  if(quote&&!box)mark=await pdfMark(pdf,{page,text:quote})||mark;
  return {pdf,edition:{key:"local:"+item.sha,sha:item.sha},label:item.path+" · PDF 第 "+page+" 页",mark};
}

function ProjectLiterature({m,search}){
  const {state,run,api,pick,show,locked}=m;
  const {query,setQuery,found,setFound,choice,setChoice}=search;
  const active=R.useRef(false);
  R.useLayoutEffect(()=>{active.current=true;return ()=>{active.current=false;};},[]);
  async function openPage(item,page,box,quote){
    const view=await readPaperPage(api,item,page,box,quote);
    if(active.current)show(view);
  }
  async function choose(hit){
    setChoice(hit);
    await openPage(hit,hit.page,hit.box,hit.quote);
  }
  return h("section",{"aria-label":"文献检索",className:"space-y-2"},
    h(ProjectIndex,{state,pick,locked}),
    h("form",{className:"flex items-center gap-2",onSubmit:e=>{e.preventDefault();run(async()=>{setChoice(null);setFound(await api("paper-search",{query}));});}},
      h("input",{className:"min-w-0 flex-1 rounded-xl border bg-background px-2.5 py-1 text-sm","aria-label":"文献检索词",placeholder:"检索工程 PDF 原文段落",value:query,onChange:e=>setQuery(e.target.value)}),
      h(Button,{type:"submit",size:"sm",disabled:locked||!query.trim()},"检索")),
    found&&h("div",{className:"my-2 max-h-48 space-y-1.5 overflow-auto"},!found.hits.length&&h("p",{className:"text-xs text-muted-foreground"},"未找到匹配原文"),
      found.hits.map(hit=>h("button",{type:"button",key:hit.sha+":"+hit.page+":"+hit.offset,className:"block w-full rounded-xl border bg-card/50 p-2 text-left text-xs hover:bg-muted/60",
        onClick:()=>run(()=>choose(hit)),disabled:locked,"aria-pressed":choice===hit},h("strong",null,hit.path+" · PDF 第 "+hit.page+" 页"),h("p",{className:"mt-0.5 line-clamp-3"},hit.quote),h("small",{className:"text-muted-foreground"},confidenceLabel(hit)))),
      found.truncated&&h("p",{className:"text-xs text-muted-foreground"},"显示前 100 条结果")),
    h(ScanReceipts,{items:state.scans,open:(item,page,box)=>run(()=>openPage(item,page,box))}),
    choice&&button("插入所选引文",()=>run(()=>insertCitation(m,choice,active)),locked));
}

function saveResource(result){
  const file=new Blob([JSON.stringify(result,null,2)+"\n"],{type:"application/json"});
  download(result.resource.replace(":","-")+".json",file);
}
function DatasetResult({data}){
  return data&&h("div",null,h("table",{className:"w-full text-left text-xs"},h("caption",null,data.dataset),
    h("thead",null,h("tr",null,data.columns.map(c=>h("th",{key:c},c)))),
    h("tbody",null,data.rows.map(row=>h("tr",{key:row[0]},row.map((v,i)=>h("td",{key:i},v)))))),
    button("下载结果",()=>saveResource(data),false));
}
function AudioResult({batch}){
  return h("div",{"data-resource":batch.resource},h("strong",null,batch.engine),
    batch.clips.map((c,i)=>h("div",{key:i},h("p",null,batch.paths[i]+" · "+c.text),c.turns&&h(SpeakerTurns,{clip:c}))),
    batch.resource&&button("下载结果",()=>saveResource(batch),false));
}
function SpeakerTurns({clip}){
  return h("div",{"aria-label":"说话人时间段"},clip.turns.map((t,i)=>h("p",{key:i},
    "说话人 "+t.speaker+" · "+t.start.toFixed(2)+"–"+t.end.toFixed(2)+" s")));
}
function AudioControls({pick,clips,setClips,locked,transcribe,diarize,batches}){
  return h("div",{className:"space-y-1.5"},button("添加 WAV 录音",()=>pick("audio"),locked||clips.length>=4),
    button("批量转录",transcribe,locked||!clips.length),
    diarize&&button("转录并区分说话人",diarize,locked||!clips.length),
    clips.map(c=>h("button",{type:"button",key:c.path,onClick:()=>setClips(clips.filter(x=>x!==c))},c.path+" × ")),
    batches.map(b=>h(AudioResult,{key:b.id,batch:b})));
}
function Resources({api,run,pick,clips,setClips,batches,data,refresh,locked,initial}){
  const entry={"whisper":"data:whisper","faster-whisper":"software:faster-whisper","seaborn-data":"data:seaborn-data"}[initial]||initial;
  const dataset=entry==="data:seaborn-data";
  const visible=entry?batches.filter(b=>b.resource===entry):batches;
  async function query(){await api("research-dataset");await refresh();}
  async function audio(route="resource-audio"){
    if(entry)await api(route,{resource:entry,items:clips});
    else await api("batch-audio",{items:clips});
    setClips([]);await refresh();
  }
  return h("details",{open:initial?true:undefined},h("summary",null,"科研资源"),
    (!entry||dataset)&&h("div",null,button("查询 Iris 数据库",()=>run(query),locked),h(DatasetResult,{data})),
    !dataset&&h(AudioControls,{pick,clips,setClips,locked,transcribe:()=>run(audio),
      diarize:()=>run(()=>audio("diarize-audio")),batches:visible}));
}

function draftWithCitation(source,kind,snippet){
  const end=kind==="tex"?source.lastIndexOf("\\end{document}"):-1;
  const offset=end<0?source.length:end;
  return source.slice(0,offset)+"\n"+snippet+"\n"+source.slice(offset);
}

function selectSource(m,name){
  m.files.select(name);m.setCompare(null);m.setReveal(null);m.setLine(1);
}
function revealError(m,issue){
  if(!issue?.line)return;
  m.files.select(issue.file||m.files.entry);m.setCompare(null);
  m.setReveal({line:issue.line,seq:Date.now()});
}
function restoreDraft(m,value){
  m.auto.timers.clear();m.setConflict(null);m.setDraft(value);m.edit(value.source);m.files.restore(value.package);m.setReveal(null);m.setCompare(null);
}
async function restoreDesk(m){
  const value=await m.refresh();
  if(!m.alive.current)return;
  restoreDraft(m,value);
  if(value.lastPdf)await m.seeBuild(value.lastPdf);
  if(value.pendingBuild&&m.writable&&m.alive.current){
    m.auto.builds.saved(value.pendingBuild);
    launchBuild(m,value.pendingBuild,m.auto.builds,false,"resume-draft");
  }
}
async function operate(m,fn,saving){
  if(m.gate.current)return;
  m.gate.current=true;m.setSaving(saving);m.lock(true);
  if(!saving){m.fail("");m.tell("");}
  try{await fn();}catch(e){if(m.alive.current)m.fail(e.message);}
  finally{m.gate.current=false;if(m.alive.current){m.lock(false);m.setSaving(false);}}
}
function useManuscript(props){
  const [state,setState]=R.useState(null),[draft,setDraft]=R.useState(null),[text,edit]=R.useState(""),[status,tell]=R.useState(""),
    [picker,pick]=R.useState(""),[clips,setClips]=R.useState([]),[view,show]=R.useState({}),
    [busy,lock]=R.useState(true),[error,fail]=R.useState(""),[compare,setCompare]=R.useState(null),
    [old,setOld]=R.useState(""),[line,setLine]=R.useState(1),[reveal,setReveal]=R.useState(null),
    [pane,setPane]=R.useState(()=>props.initialResources?"literature":"editor");
  const [running,setRunning]=R.useState(0),[conflict,setConflict]=R.useState(null);
  const [saving,setSaving]=R.useState(false),readSeq=R.useRef({issued:0,applied:0});
  const {kind,request,project,chat}=props,files=useFiles(kind),alive=R.useRef(true),gate=R.useRef(false);
  const m={...props,state,setState,draft,setDraft,text,edit,conflict,setConflict,status,tell,picker,pick,clips,setClips,view,show,busy,lock,error,fail,
    compare,setCompare,old,setOld,line,setLine,reveal,setReveal,pane,setPane,files,alive,gate,saving,setSaving,running,setRunning,present:show,writable:project.role!=="reader"};
  m.api=(path,args={})=>request(path,{project:project.id,chat,...args});
  m.refresh=async(valid=()=>true)=>{
    const reads=readSeq.current,seq=++reads.issued,value=await m.api("research-desk",{kind});
    if(alive.current&&valid()&&seq>reads.applied){reads.applied=seq;setState(prior=>recordAvailable(value,prior?.lastPdf||0));}
    return value;
  };
  m.seeBuild=rev=>{m.auto.builds.inspect();return openBuiltVersion(m,rev);};
  m.run=(fn,saving=false)=>operate(m,fn,saving);
  m.auto=useCompileOptions(m,commitManuscript);
  m.show=value=>{m.auto.builds.inspect();show(value);if(props.embedded&&value?.pdf&&pane==="literature")setPane("pdf");};
  R.useEffect(()=>{
    alive.current=true;
    restoreDesk(m).catch(e=>{if(alive.current)fail(e.message);}).finally(()=>{if(alive.current)lock(false);});
    return ()=>{alive.current=false;};
  },[]);
  m.labels=useLabels(m,revealError);
  m.inlineBridge=useMonacoInlineEditBridge();
  m.bib=useBibtex(m,m.labels.keys);
  m.bundleClean=R.useMemo(()=>JSON.stringify(m.files.bundle)===JSON.stringify(m.state?.package??null),[m.files.bundle,m.state?.package]);
  return m;
}
async function openBuiltVersion(m,rev){
  const result=await m.api("saved-build",{kind:m.kind,rev});
  if(!result.ok)throw Error("v"+rev+" 编译失败 · "+result.error.message);
  if(m.alive.current)m.show(preview(rev,result.pdf));
}
function preview(rev,pdf){return {pdf,rev,label:"编译结果 · v"+rev};}
function draftStatus(m){
  const locked=m.busy||!m.writable;
  if(!m.state||!m.draft)return {clean:false,locked,issue:null};
  const bundleEq=m.bundleClean!==undefined?m.bundleClean:JSON.stringify(m.files.bundle)===JSON.stringify(m.state.package??null);
  const clean=!m.draft.workspaceDirty&&m.draft.rev===m.state.rev&&m.state.source===m.text&&bundleEq;
  return {clean,locked,issue:clean?m.state.error:null};
}
async function saveVersion(m,queue=false){
  const bundle=m.files.bundle,workspace=m.draft.workspace;
  const content=bundle?{source:m.text,package:bundle,workspace}:workspace?{source:m.text,workspace}:m.text;
  let version;
  try{version=m.kind==="tex"&&!bundle?await saveSource(m,queue):await m.api(queue?"save-auto-draft":"save-draft",{kind:m.kind,base:m.draft.rev,content});}
  catch(error){
    const current=await m.refresh();
    if(error.code==="file_changed")m.setConflict({current,proposed:m.text});
    throw error;
  }
  m.setDraft({rev:version.rev,source:m.text,package:bundle,workspace:version.workspace});
  await refreshVersion(m,version.rev);m.setCompare(null);m.tell("已保存 v"+version.rev);return version.rev;
}
async function refreshVersion(m,rev){
  const next=await m.refresh();
  if(next.rev!==rev)throw Error("工程文稿已有 v"+next.rev+"，请核对并重新加载");
}
function recordAvailable(state,rev){
  if(!state||rev>state.rev||rev<=(state.lastPdf||0))return state;
  return {...state,lastPdf:rev};
}
async function runCompiler(m,rev,route){
  m.setRunning(n=>n+1);
  try{
    const result=await m.api(route,{kind:m.kind,rev});
    if(result.ok&&m.alive.current)m.setState(state=>recordAvailable(state,rev));
    return result;
  }finally{if(m.alive.current)m.setRunning(n=>n-1);}
}
async function receiveBuild(m,rev,result,current,display,untouched=()=>true){
  if(!m.alive.current)return;
  const state=await m.refresh(current);
  if(!m.alive.current||!current()||state.rev!==rev||!display())return;
  if(result.ok){m.present(preview(rev,result.pdf));m.tell(result.engine+" · v"+rev);if(m.embedded&&m.pane==="editor")m.setPane("pdf");}
  else {if(untouched())revealError(m,result.error);m.tell("编译失败 · v"+rev);}
}
function needsBuild(state,rev,mode,enabled){
  if(explicitBuild(mode))return true;
  if(mode==="save")return false;
  if(!enabled&&state.pendingBuild!==rev)return false;
  return state.lastPdf!==rev&&!(state.rev===rev&&state.error);
}
function explicitBuild(mode){return mode==="manual"||mode==="clean";}
async function commitManuscript(m,mode,enabled,builds){
  m.fail("");
  const rev=draftStatus(m).clean&&m.draft.rev?m.draft.rev:await saveVersion(m,enabled||explicitBuild(mode));
  if(!m.alive.current)return;
  builds.saved(rev);
  if(!needsBuild(m.state,rev,mode,enabled))return;
  launchBuild(m,rev,builds,explicitBuild(mode),mode==="clean"?"clean-draft":"compile-draft");
}
function launchBuild(m,rev,builds,manual,route){
  const edit=m.auto.lastEdit.current;
  builds.compile(rev,manual,{
    start:n=>{m.tell("正在编译 · v"+n);return runCompiler(m,n,route);},
    finish:(...args)=>receiveBuild(m,...args,()=>m.auto.lastEdit.current===edit),
    fail:(n,error)=>{if(m.alive.current)m.fail("v"+n+" · "+error.message);}
  });
}
async function selectedFile(m,item){
  const mode=m.picker;m.pick("");
  if(mode==="audio"){
    if(!m.clips.some(c=>c.path===item.path))m.setClips([...m.clips,item]);
    return;
  }
  if(mode==="paper"){
    const paper=await m.api("index-paper",{item});await m.refresh();m.tell(paper.title+" · "+paper.pages+" 页");return;
  }
  const value=await m.api("import-draft",{item,kind:mode});m.setCompare(null);m.setReveal(null);
  if(mode==="bib"){m.bib.setEdit({base:value.rev,workspace:value.workspace,source:value.source});m.tell("已读取 "+item.path);return;}
  if(mode.endsWith("-member")){m.files.add(value);m.tell("已加入 "+item.path);return;}
  m.setDraft({...m.draft,rev:value.rev,workspace:value.workspace,workspaceDirty:true});
  m.files.main(item.path);
  m.edit(value.source);m.tell("已导入 "+item.path);
}
async function insertCitation(m,hit,active){
  const {sha,page,start,quote}=hit,kind=m.kind;
  const ref=await m.api("paper-citation",{sha,page,start,quote,kind});
  if(!active.current)return;
  m.edit(draftWithCitation(m.text,kind,ref.snippet));selectSource(m,m.files.entry);m.tell("已插入 "+ref.reference);
  if(m.embedded)m.setPane("editor");
}
async function syncSource(m,point){
  const pos=await m.api("manuscript-sync",{rev:m.view.rev,point:typeof point==="number"?{file:m.files.active,line:point}:point});
  if(pos.Line){m.setLine(pos.Line);revealError(m,{file:pos.file,line:pos.Line});m.tell("PDF 对应源码第 "+pos.Line+" 行");if(m.embedded&&m.pane==="pdf")m.setPane("editor");}
  else {m.show({...m.view,mark:{page:pos.Page,y:pos.y,h:pos.H,seq:Date.now()}});m.tell("源码第 "+point+" 行 → PDF 第 "+pos.Page+" 页");if(m.embedded&&m.pane==="editor")m.setPane("pdf");}
}
function ManuscriptHeader(m){
  const dirty=!!m.state&&!m.clean;
  return h("header",{className:"flex flex-wrap items-center gap-2"},
    !m.embedded&&h("h2",{className:"mr-auto font-medium"},"文献与文稿"),
    m.embedded&&h(Tabs,{value:m.pane,onValueChange:v=>{if(v)m.setPane(v);},className:"mr-auto"},
      h(TabsList,{variant:"default"},
        h(TabsTrigger,{value:"editor","aria-label":"文稿源码",title:"文稿源码",className:"gap-1 px-2 text-xs"},h(CodeSvg,{className:"size-3.5"}),"源码"),
        h(TabsTrigger,{value:"pdf","aria-label":"PDF 预览",title:"PDF 预览",className:"gap-1 px-2 text-xs"},h(EyeSvg,{className:"size-3.5"}),"PDF"),
        h(TabsTrigger,{value:"split","aria-label":"双栏对照",title:"源码与 PDF 双栏对照",className:"gap-1 px-2 text-xs"},h(ColumnsSvg,{className:"size-3.5"}),"对照"),
        h(TabsTrigger,{value:"literature","aria-label":"文献与引文",title:"文献检索与引文库",className:"gap-1 px-2 text-xs"},h(BookSvg,{className:"size-3.5"}),"文献"))),
    h(Select,{value:m.kind||"tex",disabled:m.busy||!m.clean||!!m.bib.edit,onValueChange:v=>{if(v!==null)m.changeKind(v);}},
      h(SelectTrigger,{size:"sm","aria-label":"文稿格式",className:"h-7.5 rounded-full px-2.5 text-xs"},
        h(SelectValue,null,v=>KIND_LABELS[v]||"LaTeX")),
      h(SelectContent,{align:"end"},
        h(SelectItem,{value:"tex"},"LaTeX"),
        h(SelectItem,{value:"typ"},"Typst"))),
    dirty&&button("放弃本次编辑",()=>restoreDraft(m,m.state),m.busy,UndoSvg,true,"放弃本次编辑"),
    !m.embedded&&m.close&&button("关闭文稿",m.close,m.busy||dirty||!!m.bib.edit));
}
function SourceToolbar(m){
  const text=isText(m.files.active);
  return h("div",{className:"flex flex-wrap items-center gap-1.5"},
    button("导入",()=>m.pick(m.kind),m.locked||!m.clean,FolderSvg,false,"导入工程文稿"),
    button("附件",()=>m.pick(m.kind+"-member"),m.locked,PlusSvg,false,"添加文稿文件"),
    h(FileSelect,{files:m.files,disabled:m.busy,select:name=>selectSource(m,name)}),
    button("保存文稿",()=>m.auto.save(false),m.locked,SaveSvg,true,"保存文稿"),
    h(Button,{type:"button",size:"sm","aria-label":"编译 PDF",title:"保存并编译学术 PDF",className:"h-7 gap-1 rounded-full px-2.5 text-xs",onClick:()=>m.auto.save(true),disabled:m.locked},h(PlaySvg,{className:"size-3.5"}),h("span",null,"PDF")),
    h(CompileOptions,{options:m.auto,disabled:m.locked,latex:m.kind==="tex",compiling:m.running>0}),
    m.kind==="tex"&&/\.tex$/i.test(m.files.active)&&button("标签跳转",m.labels.jump,m.busy||!!m.compare,TargetSvg,true,"标签跳转"),
    button(text?"下载源文":"下载文件",()=>downloadSource(m,text),m.busy,DownloadSvg,true,text?"下载源文":"下载文件"),
    h("span",{className:"ml-auto text-xs text-muted-foreground tabular-nums"},versionLabel(m)));
}
function versionLabel(m){
  if(m.state.workspaceMissing)return "原文件已移动 · 请重新选择文稿";
  const wsPrefix=m.state.workspaceFile?m.state.workspaceFile+" · ":"";
  if(m.draft.rev!==m.state.rev)return wsPrefix+"v"+m.draft.rev+" · 工程最新 v"+m.state.rev;
  return wsPrefix+"v"+m.draft.rev+(m.clean?"":" · 已修改");
}
function currentSource(m){return m.files.active===m.files.entry?m.text:m.files.bundle.files[m.files.active];}
function downloadSource(m,text){
  const value=currentSource(m),blob=text?new Blob([value],{type:"text/plain;charset=utf-8"}):new Blob([decodeBase64Bytes(value)]);
  download(m.files.active.split("/").pop(),blob);
}
function HistoryControls(m){
  const history=m.state.versions.filter(v=>v<m.state.rev);
  if(!history.length||!isText(m.files.active))return null;
  const base=String(Number(m.old)||history[0]);
  async function toggle(){m.setCompare(m.compare?null:await m.api("draft-diff",{kind:m.kind,old:Number(base),new:m.state.rev}));}
  return h("div",{className:"flex flex-wrap items-center gap-1.5"},
    h(Select,{value:base,onValueChange:v=>{if(v!==null){m.setOld(v);m.setCompare(null);}}},
      h(SelectTrigger,{size:"sm","aria-label":"对照版本",className:"h-7.5 rounded-full px-2.5 text-xs"},
        h(SelectValue,null,v=>"v"+v)),
      h(SelectContent,null,history.map(v=>h(SelectItem,{value:String(v),key:v},"v"+v)))),
    button(m.compare?"源文":"差异",()=>m.run(toggle),m.busy||!m.clean,m.compare?CodeSvg:DiffSvg,false,m.compare?"返回源文":"查看版本差异"),
    button("PDF",()=>m.run(()=>m.seeBuild(Number(base))),m.busy,EyeSvg,false,"打开此版 PDF"));
}
function Diagnostic(m){
  const issue=m.issue;
  if(!issue)return null;
  return h("button",{type:"button",role:"alert",className:"text-left text-xs text-destructive",onClick:()=>revealError(m,issue)},
    (issue.file?issue.file+" · ":"")+(issue.line?"第 "+issue.line+" 行 · ":"")+issue.message);
}
function sourceMarkers(m){
  if(!m.issue?.line)return [];
  return (m.issue.file||m.files.entry)===m.files.active?[{...m.issue,severity:"error"}]:[];
}
function editSource(m,value){
  const next=value??"";
  if(next===currentSource(m))return;
  const update=m.files.entry===m.files.active?m.edit:m.files.change;
  update(next);m.auto.changed();
}
function SourceEditor(m){
  const path=m.files.active;
  if(!isText(path))return h("p",{className:"p-3 text-sm"},path+" · 版本附件");
  if(m.compare)return h(GitDiffEditor,{...versionText(m.compare,path,"main."+m.kind),fileName:path,sideBySide:false,hideUnchanged:false});
  const main=path===m.files.entry;
  return h(CodeEditor,{key:path,fileName:path,value:currentSource(m),onChange:value=>editSource(m,value),readOnly:!m.writable||(m.busy&&!m.saving),
    baseline:main?m.draft.source:m.draft.package?.files[path],markers:sourceMarkers(m),reveal:m.reveal,
    onMount:(inst,api)=>{m.inlineBridge?.mount?.(inst,api);if(m.kind==="tex"&&path.toLowerCase().endsWith(".tex"))m.labels.mount(inst,api);},
    onSave:()=>m.auto.save(false),onCursorChange:p=>m.setLine(p.lineNumber)});
}
function PreviewPanel(m){
  const {view,state,api,run,busy,writable}=m;
  const linked=m.kind==="tex"&&m.clean&&view.rev===state.rev&&!!view.rev;
  const forward=linked&&m.files.active.toLowerCase().endsWith(".tex");
  return h("section",{className:"flex min-h-0 min-w-0 flex-1 flex-col gap-2","aria-label":"PDF 预览"},
    h("div",{className:"flex flex-wrap items-center gap-1.5"},
      state.lastPdf&&button("最新版",()=>run(()=>m.seeBuild(state.lastPdf)),busy,EyeSvg,false,"最新编译 PDF"),
      view.rev&&button("下载 PDF",()=>download("manuscript-v"+view.rev+".pdf",pdfBlob(view.pdf)),busy,DownloadSvg,true,"下载 PDF"),
      forward&&h(SyncControls,m),
      view.label&&h("span",{className:"ml-auto truncate text-xs text-muted-foreground"},view.label)),
    h(DocumentPreview,{view,api,run,busy,writable,inverse:linked?p=>run(()=>syncSource(m,[p.page,p.x,p.y])):undefined}));
}
function SyncControls(m){
  return h(R.Fragment,null,
    h("input",{type:"number",min:1,"aria-label":"源码行",className:"w-16 rounded-lg border px-2 py-0.5 text-xs tabular-nums",value:m.line,onChange:e=>m.setLine(Number(e.target.value))}),
    button("定位到 PDF",()=>m.run(()=>syncSource(m,m.line)),m.busy,TargetSvg,true,"定位到 PDF"));
}
function LiteratureDrawer(m){
  const [query,setQuery]=R.useState(""),[found,setFound]=R.useState(null),[choice,setChoice]=R.useState(null);
  if(m.embedded&&m.pane!=="literature")return null;
  const search={query,setQuery,found,setFound,choice,setChoice};
  const {state,run,api,pick,show,locked,clips,setClips,refresh}=m;
  return h(m.embedded?"div":"aside",m.embedded
    ?{className:"min-h-0 flex-1 space-y-3 overflow-y-auto pr-1 text-sm"}
    :{className:"space-y-3 overflow-y-auto border-r pr-3 text-sm",style:{width:"25%",minWidth:"13rem"}},
    m.kind==="tex"&&m.writable&&h(DocumentDevices,m),
    h(Proposal,{m,adopt:async()=>restoreDraft(m,await m.refresh())}),
    m.kind==="tex"&&h(ProjectBibtex,m),
    h(PublicLiterature,{api,show,run,busy:locked&&m.writable,writable:m.writable}),
    h(ProjectLiterature,{m,search}),
    h(Resources,{api,run,pick,clips,setClips,batches:state.batches,data:state.dataset,refresh,locked,initial:m.initialResources}));
}
function EditorColumn(m){
  const {state}=m;
  return h("main",{className:"flex min-h-0 min-w-0 flex-1 flex-col gap-2"},
    h(SourceToolbar,m),
    h(Conflict,m),
    h(CleanHistory,{runs:state.cleanRuns}),
    h(HistoryControls,m),
    h(LabelIssues,{issues:m.labels.issues,open:spot=>revealError(m,spot)}),
    m.bib.warning&&h("p",{role:"alert"},m.bib.warning),
    h(Diagnostic,m),
    InlineSelectionEditBar&&!m.compare&&isText(m.files.active)&&h(InlineSelectionEditBar,{
      projectId:m.project.id,
      chatId:m.chat||"",
      filePath:(m.files.active===m.files.entry&&m.state?.workspaceFile)||m.files.active,
      value:currentSource(m),
      monacoBridge:m.inlineBridge,
      diagnostic:m.issue?.message||"",
      writable:m.writable&&!m.locked,
      request:m.request,
      onChangeValue:val=>editSource(m,val),
    }),
    h("div",{className:"relative min-h-0 flex-1 overflow-hidden rounded-xl border"},h(SourceEditor,m)));
}
function DocumentPane(m){
  if(m.pane==="literature")return null;
  if(m.pane==="pdf")return h(PreviewPanel,m);
  if(m.pane==="split")return h("div",{className:"grid min-h-0 min-w-0 flex-1 grid-cols-1 gap-2.5 lg:grid-cols-2"},
    h(EditorColumn,m),h(PreviewPanel,m));
  return h(EditorColumn,m);
}
function DeskColumns(m){
  const drawer=h(LiteratureDrawer,{...m,key:m.project.role});
  if(m.embedded)return h(R.Fragment,null,drawer,h(DocumentPane,m));
  return h("div",{className:"flex min-h-0 flex-1 gap-3"},drawer,h(EditorColumn,m),h(PreviewPanel,m));
}
function Manuscript(props){
  const desk=useManuscript(props),m={...desk,...draftStatus(desk)};
  const inner=h(R.Fragment,null,
    h(ManuscriptHeader,m),
    m.error&&h("p",{role:"alert"},m.error),
    m.status&&h("p",{role:"status",className:"text-xs text-muted-foreground"},m.status),
    m.state&&m.draft&&h(DeskColumns,m),
    m.picker&&h(MemberPicker,{project:m.project,projects:[m.project],request:m.request,mode:m.picker,close:()=>m.pick(""),onResource:item=>m.run(()=>selectedFile(m,item))}));
  if(props.embedded){
    return h("section",{"aria-label":"文献与文稿",className:"flex h-full min-h-0 min-w-0 flex-1 flex-col gap-2 p-3 text-foreground"},inner);
  }
  return h("dialog",{ref:openDialog,onCancel:e=>{if(m.busy||!m.clean||m.bib.edit)e.preventDefault();else m.close?.();},"aria-label":"文献与文稿",
    className:"m-auto flex flex-col gap-2 rounded-2xl border bg-background p-4 text-foreground shadow-xl",style:{width:"95vw",maxWidth:"95vw",height:"93vh"}},inner);
}

export function ResearchDesk(props){
  const [kind,setKind]=R.useState("tex");
  return h(Manuscript,{...props,key:JSON.stringify([props.project.id,props.chat,kind]),kind,changeKind:setKind});
}
