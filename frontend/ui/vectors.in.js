import {downloadFile} from "./sciauto-downloads.js";
import {recommendedModelId} from "./chat-state.mjs";
import {SvgEditor as qh} from "./SvgEditor-BGpeHitJ.js";
import {n as react,t as jsx} from "./sciauto-jsx-runtime.js";
import {i as je,r as Me,s as Ne,t as Pe} from "./dialog-BEGGaoOE.js";
import {a as Fe,i as Ie,l as Le,n as Re,o as ze,r as Be,s as Ve,t as He} from "./alert-dialog-CCkBhhO-.js";
import {t as O} from "./sciauto-button-primitive.js";
import {t as U} from "./spinner-B9rM7y48.js";
import {t as Textarea} from "./textarea-f9WIZiKA.js";
import {ImageDetail,ImageTile} from "./sciauto-gallery.js";
import {PanelEditor} from "./sciauto-panel-redraw.js";
import {useRead} from "./sciauto-use-read.js";
import {ensureDefaultProjectOnce} from "./sciauto-home.js";
const Y=react(),X=jsx(),el=Y.createElement;
const rm=()=>"矢量编辑器",Ud=()=>"导出 SVG",ye=()=>"保存",ve=()=>"关闭",ih=()=>"无法编辑这个图形";
const mm=()=>"放弃未保存的修改？",Tm=()=>"返回编辑器可继续保存。",qm=()=>"继续编辑",Im=()=>"放弃修改";

const VECTOR_STARTERS=[
  ["实验流程","绘制单细胞转录组实验技术路线：组织解离与质控 → 文库构建与测序 → 降维聚类注释 → 差异通路富集验证"],
  ["机制通路","绘制纳米递送体系跨膜释放、激活下游免疫信号通路并诱导肿瘤细胞凋亡的科研机制示意图"],
  ["算法架构","绘制多模态预训练编码器、交叉注意力融合模块与可解释性预测头的深度学习架构框图"],
];

function exportSVG(text){
  return downloadFile("SCIAuto.svg",new Blob([text],{type:"image/svg+xml"}));
}

export function Edit(props){
  return (props.image.codeChat||props.image.scienceChat)?el(PanelEditor,{...props,Window:VectorWindow}):el(VectorWindow,props);
}

function VectorWindow({image:e,write,onSave,onOpenChange:t,addon}){
  const [r,i]=Y.useState(e.svg),[a,o]=Y.useState(e.svg),[s,c]=Y.useState(false),[l,u]=Y.useState(false);
  const [error,tell]=Y.useState(""),[saving,setSaving]=Y.useState(false);
  const n={isPending:saving},f=write&&r!==a;
  function p(open){if(!open&&!saving){if(f)u(true);else t(false);}}
  async function m(){
    if(!f||saving)return;
    setSaving(true);tell("");
    try{await onSave(r);o(r);}catch(err){tell(err.message);}finally{setSaving(false);}
  }
  const h=()=>exportSVG(r);
  /* ORIGINAL_EDITOR_WINDOW */
}

export function VectorImages({project,request}){
  const [activeProject,setActiveProject]=Y.useState(project||"");
  const [generation,refresh]=Y.useReducer(n=>n+1,0),[current,edit]=Y.useState(null),[text,set]=Y.useState("");
  const [notice,tell]=Y.useState(""),[busy,lock]=Y.useState(false),intent=Y.useRef(null);
  const [detail,inspect]=Y.useState(null);

  Y.useEffect(()=>{
    if(project){setActiveProject(project);return;}
    let live=true;
    ensureDefaultProjectOnce(request).then(created=>{if(live&&created?.id)setActiveProject(created.id);}).catch(()=>{});
    return ()=>{live=false;};
  },[project,request]);

  const state=useRead(request,"vectors",activeProject?{project:activeProject}:null,generation);
  const draftCatalog=useRead(request,"draft-models",activeProject?{project:activeProject}:null,generation);
  const writable=state.data?!!state.data.canWrite:true;
  const catData=draftCatalog.data||null;
  const activeModelObj=catData?.items?.find(m=>m.id===recommendedModelId(catData))||null;
  const dynamicVectorBadge=activeModelObj?.label?`SVG 绘制 · ${activeModelObj.label}`:"可编辑 SVG 矢量图";

  async function generate(){
    if(!text.trim()||busy)return;
    let target=activeProject;
    if(!target){
      const created=await ensureDefaultProjectOnce(request);
      target=created?.id||"";
      setActiveProject(target);
    }
    if(intent.current?.prompt!==text)intent.current={prompt:text,intent:crypto.randomUUID().replaceAll("-","")};
    lock(true);tell("");
    try{edit(await request("new-vector",{project:target,...intent.current}));intent.current=null;set("");refresh();}
    catch(problem){tell(problem.message);}finally{lock(false);}
  }
  async function loadImage(id){
    const value=await request("vector",{project:activeProject,image:id});
    return {...value,kind:"vector",url:"data:image/svg+xml;charset=utf-8,"+encodeURIComponent(value.svg)};
  }
  async function save(svg){const saved=await request("save-vector",{project:activeProject,image:current.id,version:current.version,svg});edit({...current,...saved});refresh();}
  return el("section",{className:"relative flex min-h-0 flex-1 flex-col"},
    el("div",{className:"flex-1 overflow-auto p-4","aria-label":"工程矢量图"},
      !state.data?.items.length&&el("div",{className:"mx-auto max-w-lg py-12 text-center space-y-3"},
        el("p",{className:"text-sm font-medium text-foreground"},"还没有科研矢量图"),
        el("p",{className:"text-xs text-muted-foreground"},"由已连接的大模型直接绘制出版级可编辑 SVG 示意图（支持双击节点改字、配色与导出），或挑选下方科研起手式："),
        el("div",{className:"flex flex-wrap justify-center gap-1.5 pt-1"},
          VECTOR_STARTERS.map(([label,sample])=>el(O,{key:label,type:"button",variant:"outline",size:"sm",className:"rounded-full text-xs",onClick:()=>set(sample)},label)))),
      el("div",{className:"grid grid-cols-2 gap-3 md:grid-cols-4"},state.data?.items.map(row=>el("article",{key:row.id+row.version},
        el(ImageTile,{label:"查看矢量图 "+row.prompt,identity:row.version,load:()=>loadImage(row.id),onOpen:inspect}),el("p",{className:"mt-1 truncate text-xs text-muted-foreground"},row.prompt)))),
      detail&&el(ImageDetail,{image:detail,onOpenChange:visible=>{if(!visible)inspect(null);},onEdit:()=>{edit(detail);inspect(null);},
        onReuse:()=>{set(detail.prompt);inspect(null);},onDownload:()=>exportSVG(detail.svg)})),
    el("div",{className:"mx-auto w-full max-w-2xl px-4 pb-3 space-y-1.5"},
      (notice||state.error)&&el("p",{role:"alert"},notice||state.error),
      busy&&el("p",{role:"status",className:"flex items-center gap-2 px-2 text-xs text-muted-foreground"},el(U,{className:"size-3.5"}),"正在由大模型绘制并安全校验科研 SVG 矢量图…"),
      el("div",{className:"relative isolate w-full rounded-3xl border bg-chat-input px-3 py-1.5 shadow-sm"},
        el(Textarea,{"aria-label":"矢量图内容",rows:2,
          placeholder:"自然语言描述科研机制图、技术路线或架构框图（生成可编辑 SVG，亦可用 → 分隔流程节点）",
          value:text,maxLength:2048,readOnly:busy,
          onKeyDown:e=>{if(e.key==="Enter"&&!e.shiftKey&&!e.nativeEvent.isComposing&&writable&&!busy&&text.trim()){e.preventDefault();generate();}},
          onChange:event=>set(event.target.value),
          className:"max-h-36 min-h-14 border-transparent bg-transparent px-1 py-1 leading-relaxed shadow-none focus-visible:ring-0"}),
        el("div",{className:"mt-1 flex flex-nowrap items-center justify-between gap-2"},
          el("span",{className:"truncate text-xs text-muted-foreground"},dynamicVectorBadge),
          el(O,{size:"sm",disabled:!writable||busy||!text.trim(),onClick:generate,className:"h-7 shrink-0 rounded-full px-3 text-xs"},busy?"生成中…":"生成矢量图")))),
    current&&el(Edit,{key:current.id,image:current,write:writable,onSave:save,onOpenChange:open=>{if(!open)edit(null);}}));
}
