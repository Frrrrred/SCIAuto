import {n as react, t as jsx} from "./sciauto-jsx-runtime.js";
import {i as ee, o as k, r as A, t as te} from "./empty-CSRLAyuh.js";
import {a as DialogFooter, i as je, o as DialogHeader, r as Me, s as Ne, t as Pe} from "./dialog-BEGGaoOE.js";
import * as _studioPrim from "./studio-primitives.js";
import {ImageTemplateLibrary as gh} from "./sciauto-templates.js";
import {thumbnail as Ae} from "./sciauto-thumbnails.js";
import {t as U} from "./spinner-B9rM7y48.js";
import {t as Textarea} from "./textarea-f9WIZiKA.js";
import {t as Button} from "./sciauto-button-primitive.js";
import {t as Icon} from "./HugeiconsIcon-DCG0XTol.js";
import {t as Arrow} from "./ArrowUp02Icon-DdXzxfyQ.js";
import {t as Menu,h as Trigger,r as MenuBody,f as Sub,m as SubTrigger,p as SubBody,c as Group,l as Radio,a as MenuItem} from "./dropdown-menu-Dargi7P8.js";
import {ImageGallery,useGallery} from "./sciauto-gallery.js";
import {VectorImages} from "./sciauto-vectors.js";
import {useReferences,ReferencePicker,DraftReferences} from "./sciauto-image-references.js";
import {ensureDefaultProjectOnce} from "./sciauto-home.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
const Y=react(), X=jsx(), h=Y.createElement;
const ke=()=>"图像模板", _s=()=>"挑一张模板作为起点，提示词会填进输入框，改好再生成。";
const Os=()=>"还没有图像", zs=()=>"在下方描述一张图并生成，或从模板挑一张作为起点。";
/* ORIGINAL_EMPTY */
/* ORIGINAL_TEMPLATE_DIALOG */

const MODE_TABS=[
  ["vector","科研矢量图 (SVG)"],
  ["raster","位图概念图 (PNG)"],
];

function pickImageModelSlug(cand){
  const list=Array.isArray(cand?.models)?cand.models:[];
  const img=list.find(m=>/image|flux|dall|sdxl|kolors|cogview/i.test(String(m?.slug||"")));
  return img?.slug||"";
}

export function Images({projects,initialProject,request}){
  const first=projects.find(p=>p.id===initialProject)?.id || projects[0]?.id || "";
  const [project,setProject]=Y.useState(first);
  const [ensured,setEnsured]=Y.useState(null);
  const [mode,setMode]=Y.useState(()=>new URLSearchParams(location.search).get("mode")==="vector"?"vector":"raster");

  Y.useEffect(()=>{
    let live=true;
    if(project)return;
    if(projects.length>0){
      select(projects[0].id);
      return;
    }
    ensureDefaultProjectOnce(request).then(created=>{
      if(live&&created?.id){
        setEnsured(created);
        select(created.id);
      }
    }).catch(()=>{});
    return ()=>{live=false;};
  },[projects.length]);

  const allProjects=ensured&&!projects.some(p=>p.id===ensured.id)?[ensured,...projects]:projects;

  function select(id){
    setProject(id);
    setLocation(id,mode);
  }
  function changeMode(next){
    setMode(next);
    setLocation(project,next);
  }
  function setLocation(id,value){
    const url=new URL(location.href);if(id)url.searchParams.set("project",id);else url.searchParams.delete("project");
    if(value==="vector")url.searchParams.set("mode",value);else url.searchParams.delete("mode");
    history.replaceState(null,"",url);
  }

  return h("div",{className:"flex h-full min-h-0 flex-1 flex-col"},
    h("header",{"data-image-studio-header":"true",className:"sciauto-workspace-header flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2 text-xs"},
      h("div",{className:"flex items-center gap-2"},
        h("strong",{className:"text-sm font-semibold text-foreground"},"图像与矢量工作室"),
        allProjects.length>0&&h(StudioSelect,{
          "aria-label":"图像工程",
          value:project||allProjects[0]?.id||"",
          onChange:e=>{if(e.target.value)select(e.target.value);},
          className:"max-w-48 text-xs",
        },allProjects.map(p=>h("option",{key:p.id,value:p.id},p.title)))),
      h("div",{role:"tablist","aria-label":"创作模式",className:"sciauto-segmented"},
        MODE_TABS.map(([id,lbl])=>h("button",{
          key:id,
          type:"button",
          role:"tab",
          "aria-selected":mode===id,
          "data-active":String(mode===id),
          onClick:()=>changeMode(id),
          className:"sciauto-segmented-btn",
        },lbl)))),
    mode==="vector"
      ? h(VectorImages,{key:project||"default",project,request})
      : h(ProjectImages,{key:project||"default",project,request}));
}

function ProviderConfigDialog({open,onOpenChange,status,request,onUpdated}){
  const [baseUrl,setBaseUrl]=Y.useState(status?.baseUrl||"https://api.openai.com");
  const [model,setModel]=Y.useState(status?.model||"");
  const [apiKey,setApiKey]=Y.useState("");
  const [admitRoute,setAdmitRoute]=Y.useState(status?.admitRoute!==false);
  const [busy,setBusy]=Y.useState(false);
  const [error,setError]=Y.useState("");

  Y.useEffect(()=>{
    if(open){
      setBaseUrl(status?.baseUrl||"https://api.openai.com");
      setModel(status?.model||"");
      setApiKey("");
      setAdmitRoute(status?.admitRoute!==false);
      setError("");
    }
  },[open,status?.baseUrl,status?.model,status?.admitRoute]);

  const hubCandidates=Array.isArray(status?.hubCandidates)?status.hubCandidates:[];

  async function bindHub(cand){
    setBusy(true);setError("");
    try{
      const preferredModel=model.trim()||pickImageModelSlug(cand);
      const next=await request("image-provider",{op:"use-hub",fields:{providerId:cand.id,model:preferredModel,admitRoute:true}});
      onUpdated(next);
      onOpenChange(false);
    }catch(err){setError(err.message);}
    finally{setBusy(false);}
  }

  async function save(e){
    e.preventDefault();
    setBusy(true);setError("");
    try{
      const next=await request("image-provider",{op:"save",fields:{baseUrl,model,admitRoute,...(apiKey.trim()?{apiKey:apiKey.trim()}:{})}});
      onUpdated(next);
      onOpenChange(false);
    }catch(err){setError(err.message);}
    finally{setBusy(false);}
  }
  async function updateStored(op){
    setBusy(true);setError("");
    try{
      const next=await request("image-provider",{op,fields:{}});
      onUpdated(next);
      onOpenChange(false);
    }catch(err){setError(err.message);}
    finally{setBusy(false);}
  }

  return h(Pe,{open,onOpenChange},
    h(Me,{className:"sm:max-w-md"},
      h(DialogHeader,null,
        h(Ne,null,"生图渠道与服务端点配置"),
        h(je,null,"支持一键复用模型网关中已接入的 OpenAI 兼容渠道，或填写独立兼容 Images API (/v1/images/generations) 的服务端点与密钥。")),
      hubCandidates.length>0&&h("div",{className:"space-y-1.5 rounded-xl border bg-muted/30 p-2.5 text-xs"},
        h("div",{className:"font-medium text-foreground"},"已接入模型网关兼容渠道（免重复输密钥）"),
        hubCandidates.map(cand=>h("div",{key:cand.id,className:"flex items-center justify-between gap-2 rounded-lg border bg-background px-2.5 py-1.5"},
          h("div",{className:"min-w-0 flex-1"},
            h("div",{className:"truncate font-medium text-foreground"},cand.name),
            h("div",{className:"truncate font-mono text-[11px] text-muted-foreground"},`${cand.baseUrl}${cand.apiKeyMasked?` · ${cand.apiKeyMasked}`:""}`)),
          h(Button,{type:"button",size:"sm",variant:status?.hubProviderId===cand.id?"secondary":"outline",disabled:busy,className:"rounded-full text-xs",onClick:()=>bindHub(cand)},
            status?.hubProviderId===cand.id?"当前已绑定":"一键选用")))),
      h("form",{onSubmit:save,className:"space-y-3"},
        h("label",{className:"block space-y-1 text-xs"},
          h("span",{className:"text-muted-foreground"},"Base URL"),
          h("input",{required:true,value:baseUrl,onChange:e=>setBaseUrl(e.target.value),placeholder:"https://api.openai.com",
            className:"w-full rounded-xl border bg-background px-3 py-1.5 text-sm"})),
        h("label",{className:"block space-y-1 text-xs"},
          h("span",{className:"text-muted-foreground"},"生图模型标识"),
          h("input",{value:model,onChange:e=>setModel(e.target.value),placeholder:"例如 gpt-image-1 / flux-1-dev",
            className:"w-full rounded-xl border bg-background px-3 py-1.5 text-sm"})),
        h("label",{className:"block space-y-1 text-xs"},
          h("span",{className:"text-muted-foreground"},status?.configured?"API Key（留空保持当前已保存密钥）":"API Key"),
          h("input",{type:"password",required:!status?.configured,value:apiKey,onChange:e=>setApiKey(e.target.value),placeholder:status?.configured?"已安全保存（输入新密钥可覆盖）":"sk-...",
            className:"w-full rounded-xl border bg-background px-3 py-1.5 font-mono text-sm"})),
        h("label",{className:"flex items-center gap-2 text-xs text-muted-foreground"},
          h("input",{type:"checkbox",checked:admitRoute,onChange:e=>setAdmitRoute(e.target.checked)}),
          h("span",null,"确认启用此自定义生图渠道与型号用于当前课题图像生成")),
        error&&h("p",{role:"alert",className:"text-xs text-destructive"},error),
        h(DialogFooter,{className:"pt-2"},
          status?.migrationRequired&&h(Button,{type:"button",disabled:busy,onClick:()=>updateStored("migrate")},"完成已有密钥迁移"),
          (status?.source==="saved"||status?.migrationRequired)&&h(Button,{type:"button",variant:"ghost",disabled:busy,onClick:()=>updateStored("clear")},"清除已存凭据"),
          h(Button,{type:"button",variant:"ghost",disabled:busy,onClick:()=>onOpenChange(false)},"取消"),
          h(Button,{type:"submit",disabled:busy||(!status?.configured&&!apiKey.trim())},busy?"正在保存…":"保存配置")))));
}

function promptKey(event,disabled,submit){
  if(event.key==="Enter" && !event.shiftKey && !event.nativeEvent.isComposing && !disabled){event.preventDefault();submit();}
}
function submitDisabled(locked,prompt,refs){
  return locked || !(prompt.trim() || refs.items.length) || prompt.length>8192;
}
const quantities=[1,2,3,4], ratios=["auto","1:1","16:9","9:16"], qualities=["auto","high","medium","low"];
const ratioLabel=value=>value==="auto"?"Auto":value;
const qualityLabel=value=>({auto:"自动 Auto",high:"高清 High",medium:"均衡 Medium",low:"快速 Low"}[value]||"自动 Auto");
function readComposer(){
  try{return JSON.parse(localStorage.getItem("image-composer"))||{};}catch{return {};}
}
function saveComposer(change){
  try{localStorage.setItem("image-composer",JSON.stringify({...readComposer(),...change}));}catch{}
}
function initialFormat(){
  const prefs=readComposer(),requested=prefs.aspectRatio,reqQuality=prefs.quality;
  return {count:quantities.includes(prefs.count)?prefs.count:1,
    ratio:ratios.includes(requested)?requested:"auto",
    quality:qualities.includes(reqQuality)?reqQuality:"auto",
    warning:requested!=null&&!ratios.includes(requested)?"不支持已保存的比例 "+String(requested).slice(0,32)+"，已恢复 Auto。":""};
}
function useFormat(){
  const [format,setFormat]=Y.useState(initialFormat);
  function choose(change){
    saveComposer(change);
    setFormat(current=>({count:change.count??current.count,ratio:change.aspectRatio??current.ratio,quality:change.quality??current.quality,warning:""}));
  }
  return [format,choose];
}
function FormatSubmenu({name,value,choices,label,select}){
  return h(Sub,null,h(SubTrigger,{"aria-label":name,className:"whitespace-nowrap"},name,h("span",{className:"ml-auto pl-4 tabular-nums"},label(value))),
    h(SubBody,{sideOffset:6},h(Group,{value:String(value),onValueChange:select},
      choices.map(n=>h(Radio,{key:n,value:String(n),className:"whitespace-nowrap tabular-nums"},label(n))))));
}
function GenerationOptionsMenu({format,change,disabled,providerStatus,onQualityChange,onSelectHub,onOpenConfig}){
  const {count,ratio}=format;
  const quality=providerStatus?.quality||"auto";
  const ready=providerStatus?.dispatchStatus==="admitted";
  const channelLabel=ready&&providerStatus?.model
    ? providerStatus.model
    : (providerStatus?.configured&&providerStatus?.source==="saved")
      ? `${providerStatus.model||"已配端点"} (待准入)`
      : "未配置渠道";
  const summary=["生成选项",channelLabel,ratio!=="auto"&&ratio,quality!=="auto"&&quality.toUpperCase(),count>1&&`x${count}`].filter(Boolean).join(" · ");
  const hubCandidates=Array.isArray(providerStatus?.hubCandidates)?providerStatus.hubCandidates:[];

  return h(Menu,null,
    h(Trigger,{render:h(Button,{variant:"ghost",size:"sm",disabled,"aria-label":"生成选项","data-image-gen-options-trigger":"true",className:"sciauto-model-pill-trigger"},summary)}),
    h(MenuBody,{align:"start",side:"top",className:"w-64"},
      hubCandidates.length>0&&h(Sub,null,
        h(SubTrigger,{"aria-label":"复用模型网关渠道",className:"whitespace-nowrap"},"网关渠道复用",
          h("span",{className:"ml-auto max-w-28 truncate pl-3 text-xs text-muted-foreground"},
            hubCandidates.find(c=>c.id===providerStatus?.hubProviderId)?.name||`${hubCandidates.length} 个可用`)),
        h(SubBody,{sideOffset:6},
          hubCandidates.map(cand=>{
            const imgSlug=pickImageModelSlug(cand);
            return h(MenuItem,{
              key:cand.id,
              onClick:()=>onSelectHub?.(cand),
            },`${cand.name}${imgSlug?` · ${imgSlug}`:""}`);
          }))),
      h(FormatSubmenu,{name:"画幅比例",value:ratio,choices:ratios,label:ratioLabel,select:v=>change({aspectRatio:v})}),
      h(FormatSubmenu,{name:"API 画质",value:quality,choices:qualities,label:qualityLabel,select:v=>onQualityChange?.(v)}),
      h(FormatSubmenu,{name:"生成张数",value:count,choices:quantities,label:n=>n+" 张",select:v=>change({count:Number(v)})}),
      h(MenuItem,{onClick:()=>onOpenConfig?.()},providerStatus?.configured?"管理生图渠道与密钥…":"配置生图渠道与密钥…")));
}

function ProjectImages({project,request}){
  const [open,setOpen]=Y.useState(false);
  const [configOpen,setConfigOpen]=Y.useState(false);
  const [providerStatus,setProviderStatus]=Y.useState(null);
  const [qualityError,setQualityError]=Y.useState("");
  const draftKey="sciauto.image.draft."+project;
  const [prompt,setPrompt]=Y.useState(()=>sessionStorage.getItem(draftKey) || "");
  const trigger=Y.useRef(null);
  const [format,choose]=useFormat();
  const gallery=useGallery(project,request);
  const refs=useReferences();

  Y.useEffect(()=>{
    let live=true;
    request("image-provider",{op:"status",fields:{}}).then(s=>{if(live)setProviderStatus(s);}).catch(()=>{});
    return ()=>{live=false;};
  },[request]);

  function update(value){
    setPrompt(value);
    sessionStorage.setItem(draftKey,value);
  }
  async function submit(){
    if(await gallery.generate(prompt,refs.items,format.count,format.ratio)){update("");refs.clear();}
  }
  const locked=!gallery.writable || gallery.sending;
  const disabled=submitDisabled(locked,prompt,refs)||providerStatus?.dispatchStatus!=="admitted";
  const unconfigured=providerStatus&&providerStatus.dispatchStatus!=="admitted";

  return h("section",{className:"relative flex h-full min-h-0 flex-1 flex-col"},
    qualityError&&h("p",{role:"alert",className:"px-4 py-1 text-xs text-destructive"},qualityError),
    h("div",{className:"flex min-h-0 flex-1 overflow-y-auto px-4"},
      gallery.items.length ? h(ImageGallery,{project,request,gallery,onReuse:update}) : h(Lh)),
    h("div",{className:"mx-auto w-full max-w-2xl space-y-1.5 px-4 pb-3"},
      unconfigured&&h("p",{role:"status",className:"px-3 py-1 text-xs text-muted-foreground"},
        providerStatus?.hubCandidates?.length
          ? "提示：在下方「生成选项」中可一键选用已接入的模型网关兼容渠道，或切换顶部「科研矢量图 (SVG)」直接绘制。"
          : "提示：在下方「生成选项」中完成生图渠道配置与准入确认后即可发送，或切换顶部「科研矢量图 (SVG)」直接绘制。"),
      format.warning && h("p",{role:"status",className:"px-3 py-1 text-xs text-muted-foreground"},format.warning),
      gallery.notice && h("p",{role:"status",className:"px-3 py-1 text-xs text-muted-foreground"},gallery.notice),
      h("div",{className:"relative isolate w-full rounded-3xl border bg-chat-input py-1 shadow-sm"},
        h(DraftReferences,{draft:refs,disabled:locked}),
        h(Textarea,{rows:2,value:prompt,readOnly:gallery.sending,maxLength:8192,onPaste:locked?undefined:refs.paste,onChange:e=>update(e.target.value),"aria-label":"提示词",
          onKeyDown:e=>promptKey(e,disabled,submit),
          placeholder:"描述科研插图：图文摘要、期刊封面、细胞与分子机制场景…",
          className:"max-h-40 min-h-14 border-transparent bg-transparent px-4 py-2 leading-relaxed shadow-none focus-visible:ring-0"}),
        h("div",{className:"flex flex-nowrap items-center justify-between gap-2 px-3 pb-1"},
          h("div",{className:"flex min-w-0 items-center gap-1.5"},
            h(GenerationOptionsMenu,{
              format,
              change:choose,
              disabled:locked,
              providerStatus,
              onQualityChange:q=>{
                setQualityError("");
                request("image-provider",{op:"set-quality",fields:{quality:q}}).then(s=>{if(s)setProviderStatus(s);}).catch(e=>setQualityError(e.message));
              },
              onSelectHub:cand=>{
                setQualityError("");
                request("image-provider",{op:"use-hub",fields:{providerId:cand.id,model:pickImageModelSlug(cand),admitRoute:true}})
                  .then(s=>{if(s)setProviderStatus(s);})
                  .catch(e=>setQualityError(e.message));
              },
              onOpenConfig:()=>setConfigOpen(true),
            }),
            h(ReferencePicker,{draft:refs,disabled:locked}),
            h(Button,{ref:trigger,variant:"ghost",size:"sm",className:"sciauto-model-pill-trigger",onClick:()=>setOpen(true)},"模板")),
          h(Button,{size:"icon",className:"size-7 shrink-0 rounded-full",disabled,onClick:submit,"aria-label":"生成"},h(Icon,{icon:Arrow,strokeWidth:2}))))),
    h(_h,{open,onOpenChange:setOpen,onPick:update,finalFocus:trigger}),
    h(ProviderConfigDialog,{open:configOpen,onOpenChange:setConfigOpen,status:providerStatus,request,onUpdated:setProviderStatus}));
}
