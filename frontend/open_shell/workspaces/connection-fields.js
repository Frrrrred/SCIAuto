import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { PlusSvg } from "./sciauto-icons.js";

const h = react().createElement;
export const filled = value => typeof value === "string" && !!value.trim();
const validPort = port => Number.isInteger(port) && port >= 1 && port <= 65535;
export const validHost = row => [row?.alias,row?.version,row?.user,row?.hostName].every(filled) && validPort(row.port);
export function sshLabel({user,hostName,port}) {
  return user+"@"+(hostName.includes(":")?"["+hostName+"]":hostName)+":"+port;
}

export function ConnectionDrawer({form,setForm,busy,fields,last,onSubmit,label,children}) {
  function input([key,name,placeholder,attrs={}],tail=false) {
    return h("input",{key,"aria-label":name,placeholder,required:!tail,disabled:busy,value:form[key],
      onChange:e=>setForm({...form,[key]:e.target.value}),
      className:(tail?"min-w-0 flex-1":"w-full")+" font-mono text-xs",...attrs});
  }
  return h("form",{className:"sciauto-drawer-card space-y-2",onSubmit},
    children,
    h("div",{className:"sciauto-form-grid"},fields.map(field=>input(field))),
    h("div",{className:"flex items-center gap-1.5"},input(last,true),
      h(Button,{type:"submit",size:"sm",variant:"default",disabled:busy,className:"rounded-full gap-1"},
        h(PlusSvg,{className:"size-3"}),label)));
}

export const emptyHost = {alias:"",user:"",hostName:"",port:"22",note:""};
export function sshDraft(row) {
  const {alias,version,user,hostName,port,note="",proxyJump="",identityName=""}=row;
  return {alias,version,user,hostName,port:String(port),note,proxyJump,identityName};
}
const hostFields = [
  ["alias","SSH 主机别名","别名 (gpu-01)"],["user","SSH 用户名","用户名 (researcher)"],
  ["hostName","SSH 主机地址","域名或 IP (gpu.example.org)"],["port","SSH 端口","22",{type:"number",min:1,max:65535}],
];

const destination=/^(?:[A-Za-z0-9_][A-Za-z0-9_.+-]{0,127}@)?([A-Za-z0-9][A-Za-z0-9_.-]{0,252}|\[[A-Fa-f0-9:.]+\])(?::([0-9]{1,5}))?$/;

function connectionError() {
  throw Error("请粘贴单个 SSH 地址、登录命令或 Host 配置。仅支持用户、主机、端口、一个跳板和 ~/.ssh/ 内的密钥文件名。");
}

function assign(values,key,value) {
  if (!value || Object.hasOwn(values,key)) connectionError();
  values[key]=value;
}

function parseBlock(text) {
  const keys=new Map([["host","alias"],["hostname","hostName"],["user","user"],["port","port"],
    ["proxyjump","proxyJump"],["identityfile","identity"],["identitiesonly","identitiesOnly"]]);
  const fields={};
  for (const line of text.split(/\r?\n/)) {
    if (!line.trim()) continue;
    const [key,value,...more]=line.trim().split(/\s+/);
    const field=keys.get(key.toLowerCase());
    if (!field || more.length) connectionError();
    assign(fields,field,value);
  }
  if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/.test(fields.alias || "")) connectionError();
  if (fields.identitiesOnly && (!fields.identity || fields.identitiesOnly.toLowerCase()!=="yes")) connectionError();
  delete fields.identitiesOnly;
  return fields;
}

function parseLogin(text) {
  if (/[\r\n]/.test(text)) connectionError();
  const words=text.split(/[ \t]+/), fields={};
  const command=words[0]==="ssh";
  if (command) words.shift();
  const options={p:"port",J:"proxyJump",i:"identity",l:"user"};
  while (words.length) {
    const word=words.shift();
    const option=command && /^-([pJil])(.*)$/.exec(word);
    if (option) assign(fields,options[option[1]],option[2] || words.shift());
    else assign(fields,"address",word.replace(/^ssh:\/\//,""));
  }
  const parts=(fields.address || "").split("@");
  if (parts.length===2) assign(fields,"user",parts.shift());
  const host=parts[0];
  if (parts.length!==1) connectionError();
  delete fields.address;
  if (/^[0-9A-Fa-f]*:[0-9A-Fa-f:]*:([0-9A-Fa-f:.]*)$/.test(host)) fields.hostName=host;
  else {
    const match=destination.exec(host);
    if (!match) connectionError();
    fields.hostName=match[1].replace(/^\[|\]$/g,"");
    if (match[2]) assign(fields,"port",match[2]);
  }
  return fields;
}

// Parse connection data only. No shell evaluation, OpenSSH Include or implicit connection.
export function parseSshAddress(raw) {
  const text=raw.trim();
  if (!text || text.length>2048) connectionError();
  const fields=/^Host\s/i.test(text)?parseBlock(text):parseLogin(text);
  if (!/^[A-Za-z0-9_][A-Za-z0-9_.+-]{0,127}$/.test(fields.user || "")) connectionError();
  if (fields.hostName?.includes(":")) {
    if (!/^[0-9A-Fa-f:.]+$/.test(fields.hostName) || !URL.canParse("http://["+fields.hostName+"]/")) connectionError();
  } else if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{0,252}$/.test(fields.hostName || "")) connectionError();
  fields.port??="22";
  if (!/^[0-9]{1,5}$/.test(fields.port) || !validPort(Number(fields.port))) connectionError();
  if (fields.proxyJump) {
    const jump=destination.exec(fields.proxyJump);
    if (!jump || fields.proxyJump.toLowerCase()==="none" || !validPort(Number(jump[2] || 22))) connectionError();
  }
  if (fields.identity) {
    const key=/^~\/\.ssh\/([a-zA-Z0-9_][a-zA-Z0-9_.-]{0,126})$/.exec(fields.identity);
    if (!key) connectionError();
    fields.identityName=key[1];
    delete fields.identity;
  }
  return fields;
}

function profile(form) {
  const fields=Object.fromEntries(Object.keys(emptyHost).map(key=>[key,form[key].trim()]));
  for (const key of ["proxyJump","identityName"]) if (filled(form[key])) fields[key]=form[key].trim();
  fields.port=Number(fields.port);
  fields.note=fields.note.replace(/\s+/g," ");
  if (!validPort(fields.port)) throw Error("端口应为 1 至 65535 的整数");
  if (![fields.alias,fields.user,fields.hostName].every(filled)) throw Error("请填写主机别名、用户名和地址");
  return fields;
}

export async function putSshHost(request,form) {
  const fields=profile(form);
  const version=form.version ?? null;
  const ack=await request("put-ssh",{version,fields});
  if (!validHost(ack) || ack.version===version || [...Object.keys(emptyHost),"identityName","proxyJump"].some(key=>ack[key]!==fields[key]))
    throw Error("主机保存回执不符，请刷新核对");
  return ack;
}

export async function dropSshHost(request,{alias,version}) {
  const ack=await request("drop-ssh",{alias,version});
  if (ack?.removed!==true) throw Error("主机移除回执不完整，无法确认主机已移除，请刷新核对");
}

function SshImport({form,setForm,busy}) {
  const input=react().useRef(null), [error,showError]=react().useState("");
  function fill() {
    const text=input.current.value;
    input.current.value="";
    try {
      const parsed=parseSshAddress(text);
      const next={...emptyHost,alias:form.alias,note:form.note,...parsed};
      setForm(form.version ? {...next,alias:form.alias,version:form.version} : next);
      showError("");
    } catch (err) { showError(err.message); }
  }
  return h("div",{className:"space-y-1.5"},
    h("textarea",{ref:input,rows:2,disabled:busy,maxLength:2048,autoComplete:"off",spellCheck:false,
      "aria-label":"粘贴 SSH 连接信息",className:"w-full font-mono text-xs",
      placeholder:"粘贴云平台登录命令、ssh:// 地址或 Host 配置，例如 ssh -p 22022 user@vm.example.org"}),
    h("div",{className:"flex items-center justify-between gap-2 text-xs"},
      h("span",{className:"text-muted-foreground"},"仅提取连接参数。不要粘贴密码、私钥或令牌。"),
      h(Button,{type:"button",size:"sm",variant:"outline",disabled:busy,onClick:fill},"填入表单")),
    error && h("p",{role:"alert",className:"sciauto-banner-error"},error));
}

export function SshHostForm(props) {
  const {form,busy,setForm}=props;
  const fields=form.version ? [[...hostFields[0],{disabled:true}],...hostFields.slice(1)] : hostFields;
  function optional(key,label,example) {
    return h("label",{className:"sciauto-field text-xs"},label,
      h("input",{disabled:busy,"aria-label":label,placeholder:example,value:form[key] || "",
        className:"w-full font-mono text-xs",onChange:e=>setForm({...form,[key]:e.target.value})}));
  }
  return h(ConnectionDrawer,{...props,label:form.version?"保存更改":"保存",fields,last:["note","SSH 备注","用途或规格（选填）"]},
    form.version && h("p",{className:"text-xs text-muted-foreground"},"编辑 "+form.alias+"。保存会断开此主机的终端和远程桌面，请先保存工作。修改后需重新认证，地址或跳板改变时请重新核对远程副本。"),
    h(SshImport,props),
    h("details",{className:"space-y-1.5 text-xs",...(form.proxyJump||form.identityName?{open:true}:{})},
      h("summary",{className:"cursor-pointer"},"跳板机与登录密钥（选填）"),
      optional("proxyJump","SSH 跳板机","user@gateway.example.org:22"),
      optional("identityName","SSH 密钥文件名","cloud.pem"),
      h("p",{className:"text-muted-foreground"},"请使用工作台运行环境中 ~/.ssh/ 下的登录密钥文件名。经跳板连接前，OpenSSH 须已信任两台主机的公钥，跳板需免密。Docker 仅可使用容器内可见的配置。")));
}
