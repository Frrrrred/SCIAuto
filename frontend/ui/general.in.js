import {n as react,t as jsx} from "./sciauto-jsx-runtime.js";
import {a as E,i as ae,n as D,r as oe,t as se} from "./select-D0WNNTAV.js";
import {t as Switch} from "./switch-jWxphAdJ.js";
import {tr,names,locales,isExperimentalLocale} from "./sciauto-i18n.js";
import {t as Button} from "./sciauto-button-primitive.js";
import * as modelPickerMod from "./sciauto-model-picker.js";
const R=react(),h=R.createElement,X=jsx(),captions=/* CAPTIONS */;
const ModelProviderManagerPanel=modelPickerMod.ModelProviderManagerPanel||(()=>null);
/* ROWS */
function caption(key){return captions[key][["zh-CN","en","zh-TW","ja","ko","de","es","fr","pt-BR","ru"].indexOf(document.documentElement.lang)];}
function items(values,keys){return values.split(" ").map((value,i)=>({value,label:caption(keys.split(" ")[i])}));}
function DownloadDirectory({state,change}){
  return h($,{title:caption("Uy"),hint:state.path||tr("浏览器默认下载目录")},
    h("div",{className:"flex shrink-0 gap-2"},
      state.path&&h(Button,{variant:"ghost",size:"sm",onClick:()=>change("reset")},caption("db")),
      h(Button,{variant:"outline",size:"sm",onClick:()=>change("choose")},caption("eb"))));
}
export function General({appearance,desk,change}){
  const [busy,lock]=R.useState(false),[error,fail]=R.useState("");
  async function save(fn){lock(true);fail("");try{await fn();}catch(e){fail(e.message);}finally{lock(false);}}
  const select=(label,hint,data,value,onChange,width)=>h($,{title:tr(label),hint:tr(hint)},h(eM,{label:tr(label),items:data,value,onValueChange:v=>save(()=>onChange(v)),triggerWidth:width}));
  if(!appearance.state||!desk)return null;
  const expLang=typeof isExperimentalLocale==="function"&&isExperimentalLocale(document.documentElement.lang);
  return h("fieldset",{disabled:busy,className:"min-w-72 divide-y divide-border/50"},
    select(caption("wn"),caption("Ei"),items("system light dark","rr Fn Kn"),appearance.state.theme,appearance.change),
    select("语言",expLang?caption("Li")+" · Experimental partial translation":caption("Li"),locales.map(value=>({value,label:names[value]})),document.documentElement.lang,v=>change("locale",v),"w-48"),
    h($,{title:tr(`上下文 ≥${desk.hardWatermarkPct??82}% 全自动开启净窗续跑`),hint:tr(`软水位 ${desk.softWatermarkPct??75}% 静默刷新 Process.md；开启后达到硬水位 ${desk.hardWatermarkPct??82}% 自动在步边界切净窗续跑`)},
      h(Switch,{"aria-label":tr("上下文硬水位全自动开启净窗续跑"),checked:Boolean(desk.autoHandoff),onCheckedChange:v=>save(()=>change("autoHandoff",Boolean(v)))})),
    select("Process.md 软预警水位 (%)","达到该占比时步间后台自动维护精简交接单 Process.md",[60,65,70,75,80].filter(v=>v<(desk.hardWatermarkPct??82)).map(v=>({value:String(v),label:`${v}%`})),String(desk.softWatermarkPct??75),v=>change("softWatermarkPct",Number(v)),"w-28"),
    select("净窗接力硬临界水位 (%)","达到该占比时在工具步安全边界结算并就绪净窗续跑会话",[75,80,82,85,90].filter(v=>v>(desk.softWatermarkPct??75)).map(v=>({value:String(v),label:`${v}%`})),String(desk.hardWatermarkPct??82),v=>change("hardWatermarkPct",Number(v)),"w-28"),
    h($,{title:caption("gm"),hint:caption("Dm")},h(Switch,{"aria-label":caption("gm"),checked:desk.notifications&&globalThis.Notification?.permission==="granted",onCheckedChange:v=>save(()=>change("notifications",v))})),
    select(caption("Ym"),caption("oh"),items("off marimba chime ding blip bell harp chord crystal bubble double","_h Xh Oh zh sg vg kg Bg Zg c_ y_"),desk.sound,v=>change("sound",v)),
    h(DownloadDirectory,{state:desk.folder,change:op=>save(()=>change("folder",op))}),error&&h("p",{role:"alert"},error));
}

function LoginStartup({state,tray,change}){
  const [busy,lock]=R.useState(false),[error,fail]=R.useState("");
  if(!state)return null;
  const hints={
    available:caption("Hv"),
    "requires-approval":tr("请在 Windows 的启动应用设置中允许 SCIAuto"),
    conflict:tr("已有同名启动登记，请检查所属安装"),
    unavailable:tr("请从已安装的 SCIAuto 打开此设置")
  };
  async function toggle(value){
    lock(true);fail("");
    try{await change("startup",value);}catch(problem){fail(problem.message);}finally{lock(false);}
  }
  return h("div",{className:"divide-y divide-border/50"},
    h($,{title:caption("jv"),hint:hints[state.status]},h(Switch,{"aria-label":caption("jv"),
      checked:state.enabled,disabled:busy||state.status!=="available",onCheckedChange:toggle})),
    state.registered&&!state.enabled&&h(Button,{variant:"outline",disabled:busy,onClick:()=>toggle(false)},tr("移除本安装的启动登记")),
    tray?.available&&h($,{title:caption("xy"),hint:caption("My")},h(Switch,{"aria-label":caption("xy"),
      checked:tray.enabled,onCheckedChange:value=>change("tray",value).catch(problem=>fail(problem.message))})),
    error&&h("p",{role:"alert"},error));
}

export function PreferencesPanel(props){
  const [section,select]=R.useState(props.initialSection==="models"?1:0);
  const sections=[tr("常规设置"),tr("模型服务 · 套餐"),caption("bv"),tr("工单")];
  return h("div",{className:"flex min-h-72 gap-4",style:{maxHeight:"min(74vh, 540px)"}},
    h("nav",{className:"flex w-28 shrink-0 flex-col gap-1 border-r p-1 sm:w-44"},
      ...sections.map((title,i)=>h(Button,{key:title,variant:section===i?"secondary":"ghost",
        "data-pref-tab":i===1?"models":undefined,
        className:"justify-start","aria-pressed":section===i,onClick:()=>select(i)},title))),
    h("section",{className:"min-w-0 flex-1 overflow-y-auto pr-1",style:{maxHeight:"min(72vh, 520px)",overflowY:"auto"}},h("h3",{className:"mb-2 font-medium"},sections[section]),
      [
        h(General,props),
        h(ModelProviderManagerPanel,{request:props.request,projectId:props.project?.id||"",writable:props.project?.role!=="reader"}),
        h(LoginStartup,{state:props.desk?.startup,tray:props.desk?.tray,change:props.change}),
        props.tickets,
      ][section]));
}

