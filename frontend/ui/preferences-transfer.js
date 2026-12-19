import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { triggerBlobDownload } from "../open_shell/api/rpc-client.js";

const React=react(), h=React.createElement;
const fields={
  locale:{label:"语言",values:"en zh-CN zh-TW ja ko de es fr pt-BR ru".split(" ")},
  sound:{label:"音效",values:"off marimba chime ding blip bell harp chord crystal bubble double".split(" ")},
  notifications:{label:"任务通知",values:[false,true]},
};
const names=Object.keys(fields);
const format="sciauto.preferences", schemaVersion=1;
const invalid="偏好文件无效或版本不支持。请选择 SCIAuto 导出的 JSON 文件（最多 4 KiB）。";
const readError="未能读取个人偏好，请在正式工作台中重新读取。";
const packet=values=>({format,schemaVersion,values});
const pick=(values,keys)=>Object.fromEntries(keys.map(name=>[name,values[name]]));

function supported(values,allowUnsetLocale=false) {
  return Object.entries(values).every(([key,value])=>{
    if (allowUnsetLocale && key==="locale" && value===null) return true;
    return Object.hasOwn(fields,key) && fields[key].values.includes(value);
  });
}

// The personal revision is local to the destination. It never enters a file.
function snapshot(raw) {
  if (!raw || !(raw.version===null || typeof raw.version==="string" && raw.version)) throw Error();
  const values=pick(raw,names);
  if (!supported(values,true)) throw Error();
  return {version:raw.version,values};
}

function fileValues(data) {
  if (data?.format!==format || data.schemaVersion!==schemaVersion || Object.keys(data).length!==3) throw Error();
  return data.values;
}

function parse(text) {
  const values=fileValues(JSON.parse(text));
  if (!values || typeof values!=="object" || Array.isArray(values)) throw Error();
  const count=Object.keys(values).length;
  // All allowed keys and scalar values are colon-free. Extra separators mean duplicate members.
  if (!count || !supported(values) || text.split(":").length!==count+4) throw Error();
  return values;
}

async function readFile(file) {
  if (!/\.json$/i.test(file.name) || !Number.isSafeInteger(file.size) || file.size<1 || file.size>4096) throw Error();
  return parse(await file.text());
}

function downloadNotice({current,selected}) {
  const json=JSON.stringify(packet(pick(current.values,selected)),null,2)+"\n";
  try {
    const blob=new Blob([json],{type:"application/json"});
    if (triggerBlobDownload("SCIAuto-preferences.json",blob))
      return {error:"",message:"已请求下载 SCIAuto-preferences.json，请核对保存位置。"};
  } catch { /* No download receipt. */ }
  return {message:"",error:"未能发起下载，请检查当前窗口是否允许下载。"};
}

function review(current,incoming) {
  const keys=incoming ? Object.keys(incoming) : names.filter(name=>current.values[name]!==null);
  const available=incoming ? keys.filter(name=>incoming[name]!==current.values[name]) : keys;
  // Enabling notifications requires a deliberate choice, even when the source used them.
  const selected=available.filter(name=>name!=="notifications" || !incoming?.notifications);
  return {current,incoming,available,selected};
}

async function apply(request,model) {
  const {current,incoming,selected}=model;
  const changes=pick(incoming,selected);
  const receipt=snapshot(await request("import-preferences",{version:current.version,transfer:packet(changes)}));
  const actual=snapshot(await request("preferences",{}));
  const expected={...current.values,...changes};
  if (!receipt.version || receipt.version===current.version || receipt.version!==actual.version) throw Error();
  if (names.some(name=>expected[name]!==receipt.values[name] || expected[name]!==actual.values[name])) throw Error();
  return {...review(actual),message:"已核对 "+selected.length+" 项偏好。"};
}

function display(value) {
  if (value===null) return "未设置";
  return typeof value==="boolean" ? (value ? "开" : "关") : value;
}

function PreferenceRows({model,busy,toggle}) {
  const {current,incoming,available,selected}=model;
  if (!current) return null;
  const keys=incoming ? Object.keys(incoming) : names;
  return h("div",{className:"flex flex-wrap gap-x-4 gap-y-2"},
    keys.map(name=>h("label",{key:name,className:"flex items-center gap-1.5"},
      h("input",{type:"checkbox","data-preference-field":name,checked:selected.includes(name),
        disabled:busy || !available.includes(name),onChange:event=>toggle(name,event.target.checked)}),
      fields[name].label+" · "+display(current.values[name]),
      incoming && " → "+display(incoming[name]))));
}

function button(id,label,disabled,onClick,primary=false) {
  return h(Button,{type:"button",size:"sm",variant:primary?"default":"outline",disabled,
    "data-preference-action":id,onClick},label);
}

function ImportActions({model,busy,writable,choose,confirm,cancel}) {
  const input=React.useRef(null);
  if (!writable) return h("span",null,"当前仅可导出。");
  return h(React.Fragment,null,
    h("input",{type:"file",accept:".json,application/json",hidden:true,ref:input,disabled:busy,
      "data-preference-action":"file","aria-label":"选择偏好文件",onChange:event=>{
        const file=event.target.files?.[0];
        event.target.value="";
        if (file) choose(file);
      }}),
    button("choose",model.incoming?"重新选择…":"导入 JSON…",busy,()=>input.current?.click()),
    model.incoming && button("cancel","取消导入",busy,cancel),
    model.incoming && button("confirm","确认导入",busy || !model.selected.length,confirm,true));
}

function guidance({incoming,available}) {
  if (!incoming) return "迁移已保存的偏好。语言和音效的实际效果取决于客户端支持，不会申请系统权限。";
  if (!available.length) return "文件与当前偏好一致，无需导入。";
  return "当前值 → 文件值。只会更改勾选项，开启通知需主动勾选，不会申请系统权限。";
}

function useTransfer(request,writable) {
  const [model,set]=React.useState(null);
  const active=React.useRef(null);
  React.useLayoutEffect(()=>{
    set(null);
    return ()=>{active.current=null;};
  },[request,writable]);

  async function run(job,error) {
    if (active.current) return;
    const token=Symbol();
    active.current=token;
    set({busy:true});
    let next;
    try { next=await job(); }
    catch (cause) { next={error:error(cause)}; }
    if (active.current===token) {
      active.current=null;
      set(next);
    }
  }
  const load=()=>run(async()=>review(snapshot(await request("preferences",{}))),()=>readError);
  function choose(file) {
    if (!writable) return;
    run(async()=>{
      const incoming=await readFile(file).catch(()=>null);
      if (!incoming) return {error:invalid};
      return review(snapshot(await request("preferences",{})),incoming);
    },()=>readError);
  }
  function confirm() {
    if (!writable || !model.selected.length) return;
    run(()=>apply(request,model),cause=>cause?.status===409 ?
      "本机偏好已变化，请重新核对后导入。" : "未能确认导入结果。请重新读取本机偏好，核对后再操作。");
  }
  return {model,set,load,choose,confirm};
}

function TransferEditor({editor,writable}) {
  const {model,set,load,choose,confirm}=editor;
  const {busy,current,incoming}=model;
  function toggle(name,checked) {
    set(old=>({...old,selected:old.available.filter(key=>key===name ? checked : old.selected.includes(key)),message:"",error:""}));
  }
  function download() {
    if (model.selected.length) set({...model,...downloadNotice(model)});
  }
  return h("div",{className:"space-y-2",style:{flexBasis:"100%"},"aria-busy":!!busy},
    h(PreferenceRows,{model,busy,toggle}),
    current && h("p",{className:"text-muted-foreground"},guidance(model)),
    h("div",{className:"flex flex-wrap gap-2"},
      !incoming && button("refresh","重新读取",busy,load),
      current && !incoming && button("export","导出所选",!model.selected.length,download),
      h(ImportActions,{model,busy,writable,choose,confirm,cancel:()=>set(review(current))})),
    busy && h("p",{role:"status"},"正在核对偏好…"),
    model.message && h("p",{role:"status"},model.message),
    model.error && h("p",{role:"alert",className:"sciauto-env-alert"},model.error));
}

export function PreferencesTransfer({request,writable}) {
  const editor=useTransfer(request,writable);
  const {model,set,load}=editor;
  return h("section",{"aria-label":"偏好迁移",className:"sciauto-env-build text-xs"},
    h("div",null,h("strong",null,"偏好迁移"),
      h("p",{className:"text-muted-foreground"},"仅语言、音效和任务通知。排除账户、密钥、路径和自动授权。")),
    !model ? button("open","选择偏好…",!request,load) : button("close","收起",model.busy,()=>set(null)),
    model && h(TransferEditor,{editor,writable}));
}
