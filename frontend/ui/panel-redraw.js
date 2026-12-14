import {downloadFile,decodeBase64Bytes} from "./sciauto-downloads.js";
import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import {LinkTransport} from "./sciauto-conversation.js";
import {RestartSvg,PackageZipSvg,CropBoxSvg,SparklesSvg} from "./sciauto-icons.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
const R=react(),h=R.createElement;
const labelIds=["A-x","A-y","B-x","B-y"];

function rect(a,b){
  return {x:Math.min(a.x,b.x),y:Math.min(a.y,b.y),width:Math.abs(a.x-b.x),height:Math.abs(a.y-b.y)};
}

function contains(box,[x,y]){
  return x>=box.x&&x<=box.x+box.width&&y>=box.y&&y<=box.y+box.height;
}

function selectObject(svg,box,locations,isLegend){
  const entries=locations?Object.entries(locations):labelIds.flatMap(id=>{
    const node=svg.querySelector("#"+id);
    return node?[[id,["x","y"].map(k=>Number(node.getAttribute(k)))]]:[];
  });
  const hits=entries.filter(([,point])=>contains(box,point));
  if(hits.length!==1)throw Error(isLegend?"请只圈选一个图例条目":"请完整圈选一个面板的轴标题");
  return hits[0][0];
}

function interval(from,to,low,high){
  if(from===to)return from>=low&&from<=high?[0,1]:[1,0];
  const a=(low-from)/(to-from),b=(high-from)/(to-from);
  return [Math.min(a,b),Math.max(a,b)];
}

function segmentHits(a,b,box){
  const [x1,x2]=interval(a[0],b[0],box.x,box.x+box.width);
  const [y1,y2]=interval(a[1],b[1],box.y,box.y+box.height);
  return Math.max(0,x1,y1)<=Math.min(1,x2,y2);
}

function selectCurve(curves,box){
  const hits=Object.entries(curves).filter(([,points])=>points.slice(1).some((b,i)=>segmentHits(points[i],b,box)));
  if(hits.length!==1)throw Error("请只圈选一条曲线");
  return hits[0][0];
}

function chartPoint(svg,event){
  const p=new DOMPoint(event.clientX,event.clientY).matrixTransform(svg.getScreenCTM().inverse());
  const box=svg.viewBox.baseVal;
  return {x:Math.max(box.x,Math.min(box.x+box.width,p.x)),y:Math.max(box.y,Math.min(box.y+box.height,p.y))};
}

function gestures(svg,draw,selected,fail,hit){
  let start=null,at=null;
  function down(event){
    if(event.button!==0||!svg.closest(".svg-editor")?.contains(event.target))return;
    event.stopImmediatePropagation();event.preventDefault();
    start=chartPoint(svg,event);at={x:event.clientX,y:event.clientY};
    svg.closest(".svg-editor").setPointerCapture(event.pointerId);
  }
  function move(event){
    if(!start)return;
    event.stopImmediatePropagation();
    draw(rect(at,{x:event.clientX,y:event.clientY}));
  }
  function up(event){
    if(!start)return;
    event.stopImmediatePropagation();
    const box=rect(start,chartPoint(svg,event));
    start=null;draw(null);
    try{selected(hit(box),box);}catch(e){fail(e.message);}
  }
  function cancel(){start=null;draw(null);}
  const handlers={pointerdown:down,pointermove:move,pointerup:up,pointercancel:cancel};
  for(const [name,fn] of Object.entries(handlers))window.addEventListener(name,fn,true);
  return ()=>{for(const [name,fn] of Object.entries(handlers))window.removeEventListener(name,fn,true);};
}

function selectionTest(mode,svg,record){
  if(mode==="curve")return box=>selectCurve(record.curveTargets,box);
  if(mode==="region")return box=>{
    if(box.width<=5.12||box.height<=2.08)throw Error("圈选范围过小");
    return Object.entries(record.regionBounds).filter(([, [lo,hi]])=>Math.max(box.x,lo)<Math.min(box.x+box.width,hi)).map(([id])=>id);
  };
  const legend=mode==="legend";
  return box=>selectObject(svg,box,legend?record.legendTargets:record.axisTargets,legend);
}

const controls={
  region:{name:"面板",hint:"请拖框圈选面板或局部区域",fields:[["scale","纵轴刻度"],["layout","左右布局"]]},
  axis:{name:"轴标题",hint:"请拖框圈住一个轴标题",fields:[["size","字号"],["label","文字"],["style","字形"]]},
  legend:{name:"图例",hint:"请拖框圈住一个图例条目",fields:[["label","文字"],["position","位置"]]},
  curve:{name:"曲线",hint:"请拖框圈住一条曲线的线段或数据点",fields:[["line","线型"],["color","颜色"],["marker","标记"]]}
};

function useSelection(record){
  const [selecting,arm]=R.useState(false),[overlay,draw]=R.useState(null),[area,pick]=R.useState(null),[error,fail]=R.useState("");
  R.useEffect(()=>{
    if(!selecting)return;
    const svg=document.querySelector("#svgcontent");
    if(!svg){arm(false);fail("图件尚未载入");return;}
    const hit=selectionTest(selecting,svg,record);
    return gestures(svg,draw,(hit,box)=>{
      const candidates=Array.isArray(hit)?hit:[hit];
      pick({target:candidates.length===1?candidates[0]:null,box,candidates});arm(false);fail("");
    },fail,hit);
  },[selecting,record]);
  function toggle(mode){pick(null);fail("");arm(mode===selecting?false:mode);}
  return {selecting,toggle,area,error,overlay,choose:id=>pick({...area,target:id,choice:id})};
}

function AnnotationEntry({area,note,setNote,busy,submit}){
  const type=area?.target?.split("-").pop();
  const {name,fields}=controls[type]||controls.axis;
  const [field,choose]=R.useState(fields[0][0]);
  if(!area?.target)return null;
  return h(R.Fragment,null,
    h("label",null,"修改 ",h(StudioSelect,{"aria-label":name+"修改项",value:field,disabled:busy,onChange:e=>choose(e.target.value)},
      fields.map(([value,text])=>h("option",{key:value,value},text)))),
    h("label",null,"批注 · "+area.target+" ",h("input",{"aria-label":"重绘批注",value:note,maxLength:360,disabled:busy,onChange:e=>setNote(e.target.value)})),
    h(Button,{size:"sm","aria-label":"按批注重绘并保存",title:"按批注重绘并保存",className:"h-7 gap-1 rounded-full px-2.5 text-xs",disabled:busy||!note.trim(),onClick:()=>submit({target:area.target,box:area.box},{field,text:note,...(area.choice?{choice:area.choice}:{})})},h(SparklesSvg,{className:"size-3.5"}),h("span",null,busy?"重绘中":"重绘")));
}

function VersionControls({record,busy,switchTo,replay,exportPackage}){
  return h(R.Fragment,null,
    h("label",null,"图件版本 ",h(StudioSelect,{"aria-label":"图件版本",value:record.version,disabled:busy,onChange:e=>switchTo(e.target.value)},record.versions.map((v,i)=>h("option",{key:v.version,value:v.version},"v"+(i+1)+(v.version===record.head?" · 当前":""))))),
    h("details",null,h("summary",null,"绘图代码"),
      record.algorithm&&h("pre",{"aria-label":"绘图程序"},record.algorithm),
      h("pre",{"aria-label":"当前绘图代码"},record.source)),
    h(Button,{size:"icon-sm",variant:"ghost","aria-label":"按此版源码复算",title:"按此版源码复算",className:"size-7 rounded-full p-0",disabled:busy,onClick:replay},h(RestartSvg,{className:"size-3.5"})),
    h(Button,{size:"sm",variant:"ghost","aria-label":"导出此版复算包",title:"导出此版 .figure 复算包",className:"h-7 gap-1 rounded-full px-2 text-xs",disabled:busy,onClick:exportPackage},h(PackageZipSvg,{className:"size-3.5"}),h("span",null,".figure")));
}

function SelectionControls({select,busy,record}){
  const modes=["axis"];
  if(record.regionBounds)modes.push("region");
  if(Object.keys(record.legendTargets||{}).length)modes.push("legend");
  if(Object.keys(record.curveTargets||{}).length)modes.push("curve");
  return h(R.Fragment,null,modes.map(mode=>h(Button,{key:mode,size:"sm",variant:select.selecting===mode?"secondary":"outline","aria-label":select.selecting===mode?"取消圈选":"圈选"+controls[mode].name,title:controls[mode].hint,className:"h-7 gap-1 rounded-full px-2.5 text-xs",disabled:busy,onClick:()=>select.toggle(mode)},h(CropBoxSvg,{className:"size-3.5"}),h("span",null,select.selecting===mode?"取消":controls[mode].name))),
    select.selecting&&h("span",{role:"status"},controls[select.selecting].hint));
}

function PanelChoice({area,choose,busy}){
  if(!area||area.candidates.length<2)return null;
  return h("label",null,"选区跨面板，请选择目标 ",
    h(StudioSelect,{"aria-label":"选区目标面板",value:area.target||"",disabled:busy,onChange:e=>choose(e.target.value)},
      h("option",{value:"",disabled:true},"请选择"),area.candidates.map(id=>h("option",{key:id,value:id},id[0]+" 面板"))));
}

function Toolbar({record,writable,busy,switchTo,submit,replay,exportPackage,notice}){
  const select=useSelection(record),[note,setNote]=R.useState("");
  const head=record.version===record.head;
  const overlay=select.overlay,status=select.error||notice;
  return h("section",{"aria-label":"图件代码与版本",className:"flex flex-wrap items-center gap-2 border-b px-3 py-1 text-sm"},
    h(VersionControls,{record,busy,switchTo,replay,exportPackage}),
    writable&&head&&h(SelectionControls,{select,busy,record}),
    h(PanelChoice,{area:select.area,choose:select.choose,busy}),
    h(AnnotationEntry,{key:select.area?.target,area:select.area,note,setNote,busy,submit}),
    record.annotation.note&&h("span",{"aria-label":"已保存的图上批注"},record.annotation.target+" · "+record.annotation.note),
    status&&h("span",{role:"status"},status),
    overlay&&h("div",{style:{position:"fixed",pointerEvents:"none",zIndex:9999,left:overlay.x,top:overlay.y,width:overlay.width,height:overlay.height,border:"2px solid #28668c",background:"#28668c22"}}));
}

function requestIntent(ref,version,area,note){
  const key=JSON.stringify([version,area,note]);
  if(ref.current?.key!==key)ref.current={key,id:crypto.randomUUID().replaceAll("-","")};
  return ref.current.id;
}

function downloadFigurePackage(result){
  const bytes=decodeBase64Bytes(result.base64);
  return downloadFile(result.name,new Blob([bytes],{type:"application/zip"}));
}

function usePanel(image,project,request){
  const [record,show]=R.useState(null),[notice,say]=R.useState(""),[busy,lock]=R.useState(false);
  const kind=image.scienceChat?"science":"panel";
  const intent=R.useRef(null),scope={project,chat:image.codeChat||image.scienceChat,image:image.id};
  async function perform(action){
    lock(true);say("");
    try{say(await action());}catch(e){say(e.message);}finally{lock(false);}
  }
  const switchTo=version=>perform(async()=>{
    show(await request(kind+"-version",{...scope,version}));intent.current=null;
    return "";
  });
  R.useEffect(()=>{switchTo(null);},[project,image.id,image.version]);
  async function submit(area,note){
    if(busy)return;
    const id=requestIntent(intent,record.version,area,note);
    return perform(async()=>{
      show(await request("panel-redraw",{...scope,version:record.version,...area,note,intent:id}));
      return "重绘已保存";
    });
  }
  const replay=()=>perform(async()=>{
    const result=await request(kind+"-replay",{...scope,version:record.version});
    return "复算一致 · "+result.svgSha256.slice(0,12);
  });
  const exportPackage=()=>perform(async()=>{
    downloadFigurePackage(await request("figure-package",{...scope,version:record.version}));
    return "已导出此版复算包";
  });
  return {record,notice,busy,switchTo,submit,replay,exportPackage};
}

function ScienceHistory({state,dirty}){
  const {record,notice}=state;
  return h("section",{"aria-label":"图件代码与版本"},
    record&&h(VersionControls,{...state,busy:state.busy||dirty}),
    record?.recovered&&h("span",null,"历史归档复原"),
    notice&&h("span",{role:"status"},notice));
}

function versionToolbar(state,writable){
  if(state.record)return h(Toolbar,{...state,key:state.record.version,writable});
  return h("span",{role:"status"},state.notice||"正在读取绘图代码…");
}

export function PanelEditor({image,project,request,write,Window,onOpenChange,onSave}){
  const transport=R.useContext(LinkTransport);
  const state=usePanel(image,project??image.codeProject,request??transport);
  const view=state.record||image;
  const windowProps={key:view.version,image:view,onOpenChange};
  if(image.scienceChat)return h(Window,{...windowProps,write:write&&state.record?.version===image.version,
    addon:dirty=>h(ScienceHistory,{state,dirty}),onSave});
  return h(Window,{...windowProps,write:false,addon:versionToolbar(state,write)});
}
