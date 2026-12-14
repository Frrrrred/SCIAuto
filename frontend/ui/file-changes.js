import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import {t as FileIcon} from "./CheckListIcon-BvuMuQeM.js";
import {ToolCard} from "./sciauto-actions.js";
import {EditDialog,DiffRows,SemanticDiffSummary} from "./sciauto-edit-conflict.js";
import {InlineCommentComposer} from "./sciauto-review-comments.js";
import {reviewKey,useFileReview,ReviewHunks,ReviewNotice} from "./sciauto-split-diff-reviewer.js";
import {MemberPicker} from "./sciauto-member-picker.js";
import {EyeSvg,CheckSvg,HunkCheckSvg,CommentPinSvg} from "./sciauto-icons.js";
const R=react(),h=R.createElement;
const button=(label,click,disabled=false,IconSvg=null,ariaLabel="")=>h(Button,{
  type:"button",
  size:"sm",
  variant:"outline",
  onClick:click,
  disabled,
  "aria-label":ariaLabel||label,
  title:ariaLabel||label,
  className:"h-7 gap-1.5 rounded-full px-2.5 text-xs font-medium",
},IconSvg&&h(IconSvg,{className:"size-3.5 shrink-0"}),h("span",null,label));
const endpoints={before:"修改前",after:"修改后"};

export function EditFile({project,chat,request,close,saved}){
  const [file,select]=R.useState(null),[error,fail]=R.useState("");
  const scope={project:project.id,chat};
  async function pick(item){
    try{const result=await request("edit-source",{...scope,item});select({...result,item});fail("")}
    catch(e){fail(e.message)}
  }
  if(file)return h(EditDialog,{file,scope,request,close,saved});
  return h(R.Fragment,null,h(MemberPicker,{project,projects:[project],request,mode:"file",onResource:pick,close,errorMessage:error}));
}

function versionTitle(side,status){
  return status!=="done"&&side==="after"?"拟写版本":endpoints[side];
}

function useVersions({scope,row,request,open},data,hunkMode){
  const [change,setChange]=R.useState(null);
  const [pair,setPair]=R.useState(null);
  const [error,fail]=R.useState("");
  const {project,chat}=scope;
  const event=row.id;
  const preview=R.useRef(null);
  R.useLayoutEffect(()=>()=>preview.current?.abort(),[]);
  const version=(side,signal)=>request("edit-version",{project,chat,event,side},signal);
  R.useEffect(()=>{
    if(hunkMode)return;
    const owner=new AbortController();
    const {signal}=owner;
    setChange(null);
    fail("");
    version("diff",signal).then(d=>{if(!signal.aborted)setChange(d);})
      .catch(e=>{if(!signal.aborted)fail(e.message);});
    return ()=>owner.abort();
  },[project,chat,event,request,hunkMode]);

  const svg=data?.semantic?.kind==="svg", base=data?.baseSha, proposed=data?.proposedSha;
  R.useEffect(()=>{
    if(!svg)return;
    const owner=new AbortController();
    const {signal}=owner;
    Promise.all(["before","proposal"].map(side=>version(side,signal))).then(([a,b])=>{
      if(signal.aborted)return;
      if(a.sha!==base||b.sha!==proposed)throw Error("SVG 审阅版本已改变，请刷新");
      setPair({before:a.text,after:b.text});
    }).catch(e=>{if(!signal.aborted)fail(e.message);});
    return ()=>owner.abort();
  },[project,chat,event,svg,base,proposed,request]);

  async function show(side){
    preview.current?.abort();
    preview.current=new AbortController();
    const {signal}=preview.current;
    fail("");
    try{
      const file=await version(side,signal);
      if(signal.aborted)return;
      const expected=side==="before"?row.oldsha:row.newsha;
      if(typeof file?.text!=="string"||!expected||file.sha!==expected)throw Error("文件版本不符，请刷新");
      const label=row.path+" · "+versionTitle(side,row.status);
      open({id:event+"-"+side,name:label,label,icon:FileIcon,text:file.text,sha:file.sha});
    }catch(e){if(!signal.aborted)fail(e.message);}
  }
  return {change,pair,error,show};
}

function ReviewComments({scope,row,request,side,sourceSha,target,choose,onCommentSaved}){
  const event=row.id;
  return h(R.Fragment,null,
    /\.(svg|csv|tsv|ipynb)$/i.test(row.path)&&h(ReviewSurface,{key:side,scope,event,side,request,choose,sourceSha}),
    target&&h(InlineCommentComposer,{
      key:JSON.stringify([scope.project,scope.chat,event,side,target]),
      project:scope.project,chat:scope.chat,targetPath:row.path,
      modality:target.modality||(/\.(tex|typ)$/i.test(row.path)?"manuscript_tex":"code_hunk"),
      anchor:target.anchor||{event,side,line:1,sourceSha},
      quote:target.quote,request,
      onSaved:comment=>{choose(null);onCommentSaved?.(comment);},onCancel:()=>choose(null),
    }));
}

function VersionControls({row,hunkMode,toggle,versions,review,choose,writable}){
  const {show}=versions,{operation,skipped}=review;
  const blocked=!!(operation.busy||skipped.length||!versions.change);
  return h("div",{className:"mt-1.5 flex flex-wrap gap-1.5"},
    button("改前",()=>show("before"),false,EyeSvg,"打开修改前"),
    button(row.status!=="done"?"拟写":"改后",()=>show("after"),false,EyeSvg,"打开"+versionTitle("after",row.status)),
    button(hunkMode?"整篇视图":"逐块审阅",toggle,operation.busy,HunkCheckSvg,"切换逐块 Hunk 审阅"),
    writable&&button("批注",()=>choose({quote:row.path}),operation.busy,CommentPinSvg,"添加文件审阅批注"),
    !hunkMode&&operation.pending&&h(R.Fragment,null,
      h("span",null,skipped.length?"存在已跳过的差异块，请在逐块审阅中确认。":"应用会写入整份提议。"),
      button("应用",()=>{if(!blocked)operation.write();},blocked,CheckSvg,"核对并继续保存")));
}

function Changes(props){
  const {row,scope,request,writable,onInsertPrompt,onCommentSaved}=props;
  const [hunkMode,setMode]=R.useState(true), [target,choose]=R.useState(null);
  const options={...scope,row,request,writable,onInsertPrompt,onCommentSaved};
  const review=useFileReview({...options,refresh:props.refresh});
  const {data}=review.pages;
  const versions=useVersions(props,data,hunkMode);
  const side=!hunkMode&&row.status==="done"?"final":"proposal";
  const sourceSha=side==="final"?row.newsha:data?.proposedSha;
  const toggle=()=>{choose(null);setMode(v=>!v);};
  return h("section",{"aria-label":"文件变更内容"},
    h(ReviewNotice,{operation:review.operation}),
    row.status==="done"&&h("p",null,hunkMode?"原提议 · 各块写入结果":"实际写入版本"),
    data?.semantic&&h(SemanticDiffSummary,{semantic:data.semantic,beforeSvg:versions.pair?.before,afterSvg:versions.pair?.after}),
    hunkMode?h(ReviewHunks,{...options,review,legacy:true}):h(DiffRows,{change:versions.change}),
    writable&&sourceSha&&h(ReviewComments,{scope,row,request,side,sourceSha,target,choose,onCommentSaved}),
    h(VersionControls,{row,hunkMode,toggle,versions,review,choose,writable}),
    versions.error&&h("p",{role:"alert"},versions.error));
}

export function FileChangeCard(props){
  const {row}=props;
  return h("article",{"aria-label":"文件差异卡","data-file-change":row.id,"data-file-path":row.path},
    h(ToolCard,{icon:FileIcon,label:row.path+" · "+({pending:"保存待核对",conflict:"版本冲突，未写入",done:"已应用"}[row.status]||"状态未知")},h(Changes,{...props,key:reviewKey(props.scope.project,props.scope.chat,row)})));
}

function ReviewSurface({scope,event,side,request,choose,sourceSha}){
  const [start,go]=R.useState(0),[column,goCol]=R.useState(0),[state,set]=R.useState(null),[failure,fail]=R.useState("");
  const startPoint=R.useRef(null);
  R.useEffect(()=>{
    let active=true;
    set(null);fail("");
    request("lab-resources",{project:scope.project,op:"r12-hunk-diff",args:{chat:scope.chat,event,surface:true,start,column,side}})
      .then(v=>{
        if(!active)return;
        if(v?.sourceSha!==sourceSha||v.side!==side)throw Error("批注位置与当前版本不符");
        set(v);
      }).catch(e=>{if(active)fail(e.message);});
    return ()=>{active=false;};
  },[scope.project,scope.chat,event,start,column,side,sourceSha,request]);
  if(failure)return h("p",{role:"alert"},failure);
  if(!state)return h("p",{role:"status"},"正在读取原提议");
  const select=(anchor,quote)=>choose({modality:state.kind,anchor:{event,side:state.side,sourceSha:state.sourceSha,...anchor},quote});
  if(state.kind==="svg_bbox"){
    const [x,y,w,height]=state.viewBox;
    const point=e=>{
      const svg=e.currentTarget,p=new DOMPoint(e.clientX,e.clientY).matrixTransform(svg.getScreenCTM().inverse());
      return [Math.max(x,Math.min(x+w,p.x)),Math.max(y,Math.min(y+height,p.y))];
    };
    return h("svg",{viewBox:state.viewBox.join(" "),"aria-label":"在原图上拖动框选批注区域",
      style:{width:"100%",maxHeight:"24rem",touchAction:"none",cursor:"crosshair"},
      onPointerDown:e=>{startPoint.current=point(e);e.currentTarget.setPointerCapture(e.pointerId);},
      onPointerCancel:()=>{startPoint.current=null;},onPointerUp:e=>{
        if(!startPoint.current)return;
        const [a,b]=startPoint.current,[c,d]=point(e);startPoint.current=null;
        if(a!==c&&b!==d)select({bbox:[Math.min(a,c),Math.min(b,d),Math.max(a,c),Math.max(b,d)]},"选定图像区域");
      }},h("image",{href:state.image,x,y,width:w,height}));
  }
  return h("section",{"aria-label":"原版本批注定位"},
    state.kind==="table_cell"?h("div",{style:{overflow:"auto"}},h("table",null,h("tbody",null,
       state.rows.map((cells,r)=>h("tr",{key:r},cells.map((value,c)=>h("td",{key:c},
         h("button",{type:"button",title:"批注第 "+(start+r+1)+" 行第 "+(column+c+1)+" 列",onClick:()=>select({row:start+r,column:column+c},value)},value||"∅"))))))))
    :state.rows.map(cell=>h("button",{key:cell.index,type:"button",onClick:()=>select({index:cell.index},cell.source)},
       "单元 "+(cell.index+1)+" "+cell.source)),
    state.kind==="table_cell"&&button("前 16 列",()=>goCol(Math.max(0,column-16)),column===0),
    state.kind==="table_cell"&&button("后 16 列",()=>goCol(column+16),!state.moreColumns),
    button("前 24 行",()=>go(Math.max(0,start-24)),start===0),button("后 24 行",()=>go(start+24),!state.more));
}
