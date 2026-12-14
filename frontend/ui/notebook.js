import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import {t as Dialog,r as DialogContent,o as DialogHeader,s as DialogTitle} from "./dialog-BEGGaoOE.js";
import {visibleOutputs,WidgetGroup,WidgetRecord} from "./sciauto-notebook-widgets.js";
import {ImagePicker,ImageOutputs} from "./sciauto-notebook-images.js";
import {PlaySvg,PlayAllSvg,StopSvg,RestartSvg,SaveSvg,PlusSvg,TerminalSvg} from "./sciauto-icons.js";
import * as eventStreamMod from "./sciauto-event-stream.js";
import * as inlineEditMod from "./sciauto-inline-selection-edit.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect=_studioPrim.StudioSelect||_studioPrim.t;
const subscribeEvents=eventStreamMod.subscribeEvents||(()=>()=>{});
const InlineSelectionEditBar=inlineEditMod.InlineSelectionEditBar||null;
const R=react(),h=R.createElement;
const button=(label,click,disabled=false,IconSvg=null,iconOnly=false,ariaLabel="")=>h(Button,{
  type:"button",
  size:iconOnly?"icon-sm":"sm",
  variant:"outline",
  onClick:click,
  disabled,
  "aria-label":ariaLabel||label,
  "data-sciauto-tip":ariaLabel||label,
  className:iconOnly?"size-7 shrink-0 rounded-full p-0":"h-7 shrink-0 gap-1.5 rounded-full px-2.5 text-xs font-medium",
},IconSvg&&h(IconSvg,{className:"size-3.5 shrink-0"}),!iconOnly&&h("span",null,label));
const id=()=>crypto.randomUUID().replaceAll("-","");
function outputText(row){
  if(row.output_type==="error")return row.ename+" · "+row.evalue+"\n"+row.traceback.join("\n");
  if(row.data?.["image/png"])return "";
  return row.text??row.data?.["text/plain"]??"";
}
function Cell({cell,index,value,change,execute,remove,disabled,epoch,widget,saveImage,project,request}){
  const cellRef=R.useRef(null);
  const dirty=value!==cell.source;
  const out=dirty?"已编辑，等待运行":visibleOutputs(cell).map(outputText).join("");
  return h("section",{"data-cell":cell.id,className:"my-2.5 space-y-2 rounded-2xl border bg-card/40 p-3"},
    h("div",{className:"flex items-center justify-between gap-2"},
      h("strong",{className:"font-mono text-xs tabular-nums text-muted-foreground"},"单元 "+(index+1)+" · In ["+(dirty?"*":cell.execution_count??" ")+"]"),
      button("移除单元",remove,disabled),button("运行单元",execute,disabled,PlaySvg,true,"运行单元")),
    InlineSelectionEditBar&&h(InlineSelectionEditBar,{
      projectId:project||"",
      filePath:`cell_${index+1}.py`,
      value,
      textareaRef:cellRef,
      writable:!disabled,
      request,
      onChangeValue:change,
    }),
    h("textarea",{ref:el=>{cellRef.current=el;},"aria-label":"单元 "+(index+1)+" 代码",value,onChange:e=>change(e.target.value),disabled,
      spellCheck:false,rows:Math.min(10,Math.max(3,value.split("\n").length)),
      className:"w-full rounded-xl border bg-background p-2.5 font-mono text-xs leading-relaxed"}),
    out&&h("pre",{"aria-label":"单元输出",className:"max-h-60 overflow-auto rounded-xl bg-muted/40 p-2.5 font-mono text-xs whitespace-pre-wrap break-all"},out),
    !dirty&&h(ImageOutputs,{cell,locked:disabled,save:saveImage}),
    !dirty&&h(WidgetGroup,{cell,epoch,disabled,change:widget}));
}
function Records({events}){
  if(!events?.length)return null;
  return h("details",{className:"mt-2 text-xs text-muted-foreground"},h("summary",null,"执行记录（最近 "+events.length+" 条）"),
    h("ol",{"aria-label":"Notebook 执行记录",className:"mt-1.5 space-y-1.5"},events.map(row=>
      h("li",{key:row.id,"data-event":row.id,"data-state":row.result.status,"data-epoch":row.epoch,"data-count":row.result.count??"",
        className:"rounded-xl border bg-card/30 p-2 text-xs"},h("p",{className:"tabular-nums"},(row.cell?"单元 "+row.cell:"重启内核")+" · "+row.result.status+
        " · "+row.started+(row.ended?" → "+row.ended:"")),h("p",{className:"font-mono text-[11px]"},"内核 "+row.epoch),
        h("pre",{className:"mt-1 whitespace-pre-wrap font-mono text-[11px]"},row.source),h("pre",{className:"whitespace-pre-wrap font-mono text-[11px]"},row.result.message??row.result.outputs?.map(outputText).join("")),
        h(WidgetRecord,{result:row.result}),row.result.truncated&&h("p",null,"输出已截断")))));
}
function useBook(project,request){
  const [book,setBook]=R.useState(null),[error,fail]=R.useState("");
  const seq=R.useRef(0);
  const call=(op,args={})=>request("notebook",{project,op,args});
  async function observe(){
    const ticket=++seq.current;
    try{const state=await call("open");if(ticket===seq.current)setBook(state);}
    catch(e){if(ticket===seq.current)fail(e.message);}
  }
  function accept(state){seq.current++;setBook(state);}
  R.useEffect(()=>{
    observe();
    const unsub=project?subscribeEvents({topics:["notebook","turn","files"],project},observe):null;
    return ()=>{seq.current++;unsub?.();};
  },[project]);
  return {book,error,fail,call,observe,accept,project,request};
}
function useRefresh(observe,busy,active){
  R.useEffect(()=>{
    if(!busy&&!active)return;
    const timer=setInterval(observe,500);
    return ()=>clearInterval(timer);
  },[busy,active]);
}
async function persistEdits(call,book,drafts){
  let state=book;
  for(const cell of book.cells){
    const code=drafts[cell.id];
    if(code!==undefined&&code!==cell.source)
      state=await call("edit",{revision:state.revision,cell:cell.id,code});
  }
  return state;
}
async function runCells(call,state,cells,fail){
  for(const cell of cells){
    state=await call("run",{revision:state.revision,cell:cell.id,intent:id()});
    const result=state.events[0].result;
    if(result.widgetWarning||result.status==="unconfirmed")fail(result.widgetWarning||result.message);
    if(result.status!=="ok")break;
  }
  return state;
}
function useActions(view){
  const {call,book,accept,observe,fail}=view;
  const [drafts,setDrafts]=R.useState({}),[busy,setBusy]=R.useState(false),[saved,setSaved]=R.useState("");
  const working=R.useRef(false);
  useRefresh(observe,busy,book?.active);
  async function apply(operation){
    if(working.current)return;
    working.current=true;setBusy(true);fail("");setSaved("");
    try{
      const base=await persistEdits(call,book,drafts);
      accept(await operation(base));setDrafts({});
    }catch(e){fail(e.message);await observe();}
    finally{working.current=false;setBusy(false);}
  }
  async function save(base,op="save",args={}){
    const state=await call(op,{revision:base.revision,...args});
    setSaved(state.file);return state;
  }
  async function stop(){
    try{await call("stop",{intent:book.active});}
    catch(e){fail(e.message);}
  }
  function change(key,text){setSaved("");setDrafts(d=>({...d,[key]:text}));}
  function widget(cell,epoch,model,value){
    return apply(async base=>{
      const result=await call("widget",{revision:base.revision,cell,epoch,model,value,intent:id()});
      const latest=result.events[0].result;
      if(latest.status!=="ok")fail(latest.message||"控件回调报错，请查看执行记录");
      return result;
    });
  }
  const addCode=code=>apply(base=>call("add",{revision:base.revision,code}));
  const loadFile=path=>{if(path)return apply(()=>call("load-file",{path}));};
  return {project:view.project,request:view.request,addCode,loadFile,saveImage:(cell,index)=>apply(base=>save(base,"save-png",{cell,index})),busy,saved,drafts,change,stop,widget,run:cells=>apply(base=>runCells(call,base,cells,fail)),
    remove:cell=>apply(base=>call("delete",{revision:base.revision,cell})),save:()=>apply(save),add:()=>addCode(""),
    restart:()=>apply(base=>call("restart",{revision:base.revision}))};
}
function Toolbar({actions,book,locked}){
  const files=Array.isArray(book?.ipynbFiles)?book.ipynbFiles:[];
  return h("div",{className:"flex flex-wrap items-center gap-1.5"},
    (files.length>0||book?.activeFile)&&StudioSelect&&h(StudioSelect,{
      "data-nb-file-picker":"true",
      "aria-label":"选择工程笔记本文件",
      value:book?.activeFile||"",
      disabled:locked,
      onChange:e=>{if(e.target.value)actions.loadFile(e.target.value);},
      className:"font-mono text-xs",
    },!book?.activeFile&&h("option",{value:""},"选择工程 .ipynb 文件…"),...files.map(fp=>h("option",{key:fp,value:fp},fp))),
    button("单元",actions.add,locked,PlusSvg,false,"新增单元"),
    h(ImagePicker,{actions,locked}),
    button("全部",()=>actions.run(book.cells),locked||!book.cells.length,PlayAllSvg,false,"顺序运行全部"),
    button("停止单元",actions.stop,!book.executing||!book.active,StopSvg,true,"停止单元"),
    button("重启内核",actions.restart,locked,RestartSvg,true,"重启内核"),
    button("保存 Notebook",actions.save,locked,SaveSvg,true,"保存 Notebook"));
}
function Workspace({book,actions,locked}){
  const status=book.executing?"单元执行中":locked?"处理中":"就绪";
  return h(R.Fragment,null,
    h(Toolbar,{actions,book,locked}),
    h("p",{role:"status","data-epoch":book.epoch,className:"text-xs text-muted-foreground tabular-nums"},"Python 3 内核 · "+status),
    book.pendingCount>0&&h("p",{role:"status"},"待同步科研单元 "+book.pendingCount+" 个；移除已有单元即可导入原执行结果。"),
    book.cells.map((cell,index)=>h(Cell,{key:cell.id,cell,index,epoch:book.epoch,widget:actions.widget,saveImage:actions.saveImage,disabled:locked,value:actions.drafts[cell.id]??cell.source,
      project:actions.project,request:actions.request,
      remove:()=>actions.remove(cell.id),change:text=>actions.change(cell.id,text),execute:()=>actions.run([cell])})),
    h(Records,{events:book.events}));
}

export function NotebookPanel({project,request,embedded=true,onRequestClose}){
  const view=useBook(project,request),actions=useActions(view);
  const locked=actions.busy||!!view.book?.active;
  const dirty=view.book?.cells.some(c=>actions.drafts[c.id]!==undefined&&actions.drafts[c.id]!==c.source);
  function tryClose(){
    if(locked||dirty){
      view.fail(locked?"请等待运行结束再关闭":"请先保存编辑的单元");
      return false;
    }
    onRequestClose?.();
    return true;
  }
  return h("section",{"aria-label":"工程 Notebook","data-embedded":embedded?"true":"false",className:"flex min-h-0 min-w-0 flex-col gap-2"},
    !embedded&&onRequestClose&&h("div",{className:"flex justify-end"},button("关闭",tryClose,locked)),
    view.error&&h("p",{role:"alert"},view.error),
    actions.saved&&h("p",{"aria-label":"已保存文件",className:"break-all text-xs text-muted-foreground"},"已保存到工程 · "+actions.saved),
    view.book?h(Workspace,{book:view.book,locked,actions}):!view.error&&h("p",{role:"status",className:"text-xs text-muted-foreground"},"正在加载工程 Notebook…"));
}

export function ProjectNotebook({project,request,embedded=false}){
  const [open,setOpen]=R.useState(false);
  if(embedded)return h(NotebookPanel,{project,request,embedded:true});
  return h(R.Fragment,null,
    h(Button,{type:"button",size:"sm",variant:"ghost","aria-label":"工程 Notebook","data-sciauto-tip":"打开工程 Notebook",className:"h-7.5 gap-1.5 rounded-full px-2.5 text-xs",onClick:()=>setOpen(true)},h(TerminalSvg,{className:"size-3.5"}),h("span",null,"Notebook")),
    open&&h(Dialog,{open:true,onOpenChange:next=>{if(!next)setOpen(false);}},
      h(DialogContent,{className:"max-h-[88vh] sm:max-w-3xl overflow-y-auto"},
        h(DialogHeader,null,h(DialogTitle,null,"工程 Notebook")),
        h(NotebookPanel,{project,request,embedded:false,onRequestClose:()=>setOpen(false)}))));
}
