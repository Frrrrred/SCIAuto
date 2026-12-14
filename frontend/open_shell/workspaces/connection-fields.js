import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { PlusSvg } from "./sciauto-icons.js";

const h = react().createElement;
export const filled = value => typeof value === "string" && !!value.trim();
const validPort = port => Number.isInteger(port) && port >= 1 && port <= 65535;
export const validHost = row => [row?.alias,row?.version,row?.user,row?.hostName].every(filled) && validPort(row.port);

export function ConnectionDrawer({form,setForm,busy,fields,last,onSubmit,label}) {
  function input([key,name,placeholder,attrs={}],tail=false) {
    return h("input",{key,"aria-label":name,placeholder,required:!tail,disabled:busy,value:form[key],
      onChange:e=>setForm({...form,[key]:e.target.value}),
      className:(tail?"min-w-0 flex-1":"w-full")+" font-mono text-xs",...attrs});
  }
  return h("form",{className:"sciauto-drawer-card space-y-2",onSubmit},
    h("div",{className:"sciauto-form-grid"},fields.map(field=>input(field))),
    h("div",{className:"flex items-center gap-1.5"},input(last,true),
      h(Button,{type:"submit",size:"sm",variant:"default",disabled:busy,className:"rounded-full gap-1"},
        h(PlusSvg,{className:"size-3"}),label)));
}

export const emptyHost = {alias:"",user:"",hostName:"",port:"22",note:""};
const hostFields = [
  ["alias","SSH 主机别名","别名 (gpu-cluster-01)"],["user","SSH 用户名","用户名 (researcher)"],
  ["hostName","SSH 主机地址","域名或 IP (hpc.edu)"],["port","SSH 端口","22",{type:"number",min:1,max:65535}],
];

function profile(form) {
  const fields=Object.fromEntries(Object.entries(form).map(([key,v])=>[key,v.trim()]));
  fields.port=Number(fields.port);
  fields.note=fields.note.replace(/\s+/g," ");
  if (!validPort(fields.port)) throw Error("端口应为 1 至 65535 的整数");
  if (![fields.alias,fields.user,fields.hostName].every(filled)) throw Error("请填写主机别名、用户名和地址");
  return fields;
}

export async function putSshHost(request,form) {
  const fields=profile(form);
  const ack=await request("put-ssh",{version:null,fields});
  if (!validHost(ack) || Object.keys(fields).some(key=>ack[key]!==fields[key]))
    throw Error("主机保存回执不符，请刷新核对");
  return ack;
}

export async function dropSshHost(request,{alias,version}) {
  const ack=await request("drop-ssh",{alias,version});
  if (ack?.removed!==true) throw Error("主机移除回执不完整，无法确认主机已移除，请刷新核对");
}

export function SshHostForm(props) {
  return h(ConnectionDrawer,{...props,label:"保存",fields:hostFields,last:["note","SSH 备注","算力规格（选填）"]});
}
