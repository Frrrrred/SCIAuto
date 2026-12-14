import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import {CodeEditor} from "./CodeEditor-Xd16dZwI.js";
import {DiffBody} from "./sciauto-original-diff.js";
import {HunkCheckSvg,HunkRejectSvg,CommentPinSvg,OnionSkinSvg} from "./sciauto-icons.js";
import * as inlineEditMod from "./sciauto-inline-selection-edit.js";
const R=react(),h=R.createElement;
const InlineSelectionEditBar=inlineEditMod.InlineSelectionEditBar||null,useMonacoInlineEditBridge=inlineEditMod.useMonacoInlineEditBridge||(()=>null);
const button=(label,click,disabled=false)=>h(Button,{key:label,type:"button",size:"sm",variant:"outline",onClick:click,disabled},label);
const openDialog=node=>{if(node&&!node.open)node.showModal();};

export function SemanticDiffSummary({semantic,beforeSvg="",afterSvg=""}){
  const [onion,setOnion]=R.useState(false),[alpha,setAlpha]=R.useState(55);
  if(!semantic||semantic.kind==="text")return null;
  if(semantic.parseError){
    return h("section",{"aria-label":"语义差异降级提示","data-semantic-diff":semantic.kind,className:"my-2 rounded-xl border bg-card/50 p-2.5 text-xs text-muted-foreground"},
      `语义解析提示（已降级为纯文本对比）：${semantic.parseError}`);
  }
  if(semantic.kind==="svg"){
    return h("section",{"aria-label":"矢量图语义差异","data-semantic-diff":"svg",className:"my-2 space-y-2 rounded-xl border bg-card/50 p-2.5 text-xs"},
      h("div",{className:"flex flex-wrap items-center justify-between gap-2"},
        h("strong",null,"SVG 语义对比 · viewBox "+(semantic.viewBoxBefore||"默认")+" → "+(semantic.viewBoxAfter||"默认")),
        (beforeSvg&&afterSvg)&&h(Button,{type:"button",size:"sm",variant:onion?"secondary":"outline",className:"h-6 gap-1 rounded-full px-2 text-[11px]","aria-label":onion?"并排视图":"叠片透视",onClick:()=>setOnion(v=>!v)},
          h(OnionSkinSvg,{className:"size-3"}),h("span",null,onion?"并排视图":"叠片透视"))),
      h("div",{className:"flex flex-wrap gap-1.5 text-[11px] text-muted-foreground"},
        h("span",null,semantic.geometryChanged?"图元或属性已变化":"图元及属性相同"),
        ...Object.keys({...semantic.elementCountsBefore,...semantic.elementCountsAfter}).filter(t=>semantic.elementCountsBefore?.[t]!==semantic.elementCountsAfter?.[t]).map(t=>
          h("code",{key:t},t+" "+(semantic.elementCountsBefore?.[t]||0)+" → "+(semantic.elementCountsAfter?.[t]||0))),
        semantic.addedLabels?.length>0&&h("span",{className:"rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-emerald-400"},"+标签: "+semantic.addedLabels.slice(0,4).join("、")),
        semantic.removedLabels?.length>0&&h("span",{className:"rounded-full border border-rose-500/30 bg-rose-500/10 px-2 py-0.5 text-rose-400"},"-标签: "+semantic.removedLabels.slice(0,4).join("、"))),
      !onion&&beforeSvg&&afterSvg&&h("div",{className:"grid grid-cols-2"},
        ...[beforeSvg,afterSvg].map((v,i)=>h("img",{key:i,alt:i?"修改后 SVG":"修改前 SVG",src:"data:image/svg+xml;charset=utf-8,"+encodeURIComponent(v)}))),
      onion&&beforeSvg&&afterSvg&&h("div",{className:"space-y-1.5"},
        h("label",{className:"flex items-center gap-2 text-[11px]"},"叠片透明度 "+alpha+"%",
          h("input",{type:"range",min:0,max:100,value:alpha,onChange:e=>setAlpha(Number(e.target.value))})),
        h("div",{className:"relative overflow-hidden rounded-lg border bg-background p-2",style:{minHeight:"8rem"}},
          h("img",{alt:"修改前 SVG",src:"data:image/svg+xml;charset=utf-8,"+encodeURIComponent(beforeSvg),className:"max-h-56 max-w-full"}),
          h("img",{alt:"修改后 SVG",src:"data:image/svg+xml;charset=utf-8,"+encodeURIComponent(afterSvg),className:"pointer-events-none absolute inset-2 max-h-56 max-w-full",style:{opacity:alpha/100}}))));
  }
  if(semantic.kind==="tabular"){
    const deltaEntries=Object.entries(semantic.numericDeltas||{});
    return h("section",{"aria-label":"数据表语义差异","data-semantic-diff":"tabular",className:"my-2 space-y-1.5 rounded-xl border bg-card/50 p-2.5 text-xs"},
      h("strong",null,`数据表对比 · 行数 ${semantic.rowsBefore} → ${semantic.rowsAfter}`),
      h("div",{className:"flex flex-wrap gap-1.5 text-[11px]"},
        semantic.addedColumns?.length>0&&h("span",{className:"rounded-full border border-emerald-500/30 px-2 py-0.5 text-emerald-400"},"新增列: "+semantic.addedColumns.join(", ")),
        semantic.removedColumns?.length>0&&h("span",{className:"rounded-full border border-rose-500/30 px-2 py-0.5 text-rose-400"},"移除列: "+semantic.removedColumns.join(", ")),
        deltaEntries.map(([col,d])=>h("code",{key:col,className:"rounded border bg-background px-1.5 py-0.5 font-mono tabular-nums"},
          `${col} 均值 ${d.meanBefore} → ${d.meanAfter} (Δ${d.deltaMean>=0?"+":""}${d.deltaMean})`))));
  }
  return null;
}

export function HunkReviewList({hunks=[],selectedIds,onToggleHunk,onCommentHunk,completed=false}){
  const [limits,setLimits]=R.useState({});
  if(!hunks.length)return null;
  const chosen=new Set(selectedIds||[]);
  return h("div",{"aria-label":"逐块差异审阅","data-hunk-review-list":"true",className:"my-2 space-y-2"},
    hunks.map(hk=>{
      const accepted=chosen.has(hk.id),lim=limits[hk.id]||120;
      return h("div",{
        key:hk.id,
        tabIndex:0,
        "data-hunk-id":hk.id,
        onKeyDown:e=>{
          if(e.altKey&&e.key.toLowerCase()==="a"){e.preventDefault();if(!accepted)onToggleHunk?.(hk.id,true);}
          if(e.altKey&&e.key.toLowerCase()==="r"){e.preventDefault();if(accepted)onToggleHunk?.(hk.id,false);}
          if(e.altKey&&e.key.toLowerCase()==="c"){e.preventDefault();onCommentHunk?.(hk);}
        },
        className:`rounded-xl border p-2 text-xs ${accepted?"border-teal-500/40 bg-teal-500/5":"border-border bg-card/40"}`,
      },
      h("div",{className:"mb-1.5 flex flex-wrap items-center justify-between gap-2"},
        h("code",{className:"font-mono text-[11px] text-muted-foreground"},`${hk.header} (+${hk.added} / -${hk.removed})`),
        h("div",{className:"flex items-center gap-1"},
          onToggleHunk?h(Button,{type:"button",size:"sm",variant:accepted?"secondary":"outline","aria-label":"接受此差异块",title:"快捷键 Alt+A",className:"h-6 gap-1 rounded-full px-2 text-[11px]",onClick:()=>onToggleHunk?.(hk.id,!accepted)},
            h(accepted?HunkCheckSvg:HunkRejectSvg,{className:"size-3"}),h("span",null,accepted?"已选此块":"跳过此块")):h("span",null,completed?(accepted?"已写入":"已跳过"):"只读"),
          onCommentHunk&&h(Button,{type:"button",size:"icon-sm",variant:"ghost","aria-label":"批注此差异块",title:"批注此差异块 (Alt+C)",className:"size-6 rounded-full p-0",onClick:()=>onCommentHunk(hk)},
            h(CommentPinSvg,{className:"size-3"})))),
      h(DiffBody,{lines:hk.lines.slice(0,lim)}),
      hk.lines.length>lim&&h("div",{className:"mt-1.5"},button(`显示更多行（剩余 ${hk.lines.length-lim} 行）`,()=>setLimits(m=>({...m,[hk.id]:lim+160})))));
    }));
}

export function DiffRows({change}){
  const [limit,more]=R.useState(160);
  if(!change)return null;
  return h(R.Fragment,null,
    h("p",{"data-diff-count":true},(change.paged?"当前差异块 · ":"")+"新增 "+change.added+" 行，删除 "+change.removed+" 行"),
    h(DiffBody,{lines:change.lines.slice(0,limit)}),
    change.lines.length>limit&&button("显示更多行",()=>more(n=>n+160)));
}

function Comparison({review,draft}){
  const pane=(name,text)=>h("div",{className:"min-w-0"},h("h3",{className:"font-medium"},name),
    h("pre",{"aria-label":name,className:"mt-1 overflow-auto whitespace-pre-wrap break-words rounded border p-2"},text));
  return h("section",{"aria-label":"文件冲突对照",className:"min-h-0 flex-1 space-y-3 overflow-auto"},
    h("p",{role:"alert"},review.replaced?"此路径的文件已被替换，请核对新文件与草稿。":"磁盘内容已改变，请核对当前版本与草稿。"),
    h("div",{className:"grid gap-3 md:grid-cols-2"},pane("当前磁盘版本",review.text),pane("我的草稿",draft)),
    h(DiffRows,{key:review.sha,change:review.diff}));
}

function saveIntent(attempt,base,draft){
  const previous=attempt.current;
  if(previous?.base!==base||previous?.draft!==draft)attempt.current={base,draft,id:crypto.randomUUID().replaceAll("-","")};
  return attempt.current.id;
}

function useSave({file,scope,request,saved,close},draft){
  const [busy,setBusy]=R.useState(false),[error,fail]=R.useState(""),[review,compare]=R.useState(null);
  const locked=R.useRef(false),attempt=R.useRef(null);
  const prefix=scope.chat?"edit-":"host-edit-";
  async function showConflict(){
    compare(null);attempt.current=null;
    const current=await request(prefix+"compare",{...scope,path:file.item.path,origin:file.origin,content:draft});
    compare(current);
  }
  async function commit(version,operation="save"){
    try{
      await request(prefix+operation,{...scope,item:version.item,base:version.sha,content:draft,intent:saveIntent(attempt,version.sha,draft)});
    }catch(e){
      if(e.code!=="file_changed")throw e;
      await showConflict();return;
    }
    await saved();close();
  }
  async function run(action){
    if(locked.current)return;
    locked.current=true;setBusy(true);fail("");
    try{await action();}
    catch(e){fail(e.message);}
    finally{locked.current=false;setBusy(false);}
  }
  return {busy,error,review,save:()=>run(()=>commit(file)),stage:()=>run(()=>commit(review||file,"stage")),replace:()=>run(()=>commit(review)),
    keep:()=>run(async()=>{await saved();close();}),back:()=>{compare(null);fail("");}};
}

export function EditDialog(props){
  const {file,close}=props,[draft,setDraft]=R.useState(file.text),state=useSave(props,draft);
  const inlineBridge=useMonacoInlineEditBridge();
  const {review,busy}=state;
  return h("dialog",{ref:openDialog,"aria-label":"编辑工程文件",onCancel:e=>{e.preventDefault();if(!busy)close();},
    className:"m-auto flex flex-col gap-2 rounded-2xl border bg-background p-4 text-foreground",style:{width:"80vw",height:"75vh"}},
    h("h2",null,file.item.path),review?h(Comparison,{review,draft}):h("div",{className:"flex min-h-0 flex-1 flex-col gap-1.5"},
      InlineSelectionEditBar&&h(InlineSelectionEditBar,{
        projectId:props.scope?.project||"",
        chatId:props.scope?.chat||"",
        filePath:file.item.path,
        value:draft,
        monacoBridge:inlineBridge,
        writable:!busy,
        request:props.request,
        onChangeValue:v=>setDraft(v??""),
      }),
      h("div",{className:"min-h-0 flex-1"},
        h(CodeEditor,{fileName:file.item.name,value:draft,baseline:file.text,onChange:v=>setDraft(v??""),onMount:(inst,api)=>inlineBridge?.mount?.(inst,api),onSave:state.save,readOnly:busy}))),
    state.error&&h("p",{role:"alert"},state.error),
    h("footer",{className:"flex flex-wrap justify-end gap-2"},review?[
      button("返回编辑",state.back,busy),button("保留磁盘版本",state.keep,busy),button("以草稿替换此磁盘版本",state.replace,busy),
      props.scope.chat&&button("基于当前版本逐块审阅",state.stage,busy)
    ]:[button("取消",close,busy),props.scope.chat&&button("逐块审阅",state.stage,busy),button("保存到工程",state.save,busy)]));
}

export function HostEdit({project,item,request,opened}){
  const [error,fail]=R.useState("");
  const active=R.useRef(false);
  R.useEffect(()=>{active.current=true;return ()=>{active.current=false;};},[]);
  async function open(){
    try{
      const data=await request("host-edit-source",{project:project.id,item});
      if(active.current)opened({...data,item,project:project.id});
    }catch(e){if(active.current)fail(e.message);}
  }
  return h(R.Fragment,null,button("编辑",open),error&&h("span",{role:"alert"},error));
}

export function HostDraft({file,request,close,reopen}){
  const scope={project:file.project};
  async function refresh(){
    const parent=file.item.path.split("/").slice(0,-1).join("/");
    const {items}=await request("members",{...scope,path:parent});
    const current=items.find(row=>row.path===file.item.path);
    if(!current)throw Error("文件已移出当前目录，请重新选择");
    await reopen(current);
  }
  return h(EditDialog,{file,scope,request,close,saved:refresh});
}
