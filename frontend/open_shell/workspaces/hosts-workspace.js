// Hosts, file browser, SSH profiles and terminal workstation (/hosts).
// Zero hardcoded fake host names, zero raw JSON.stringify dumps.
import { n as react } from "./sciauto-jsx-runtime.js";
import { WorkspaceHeader } from "../components/tabs.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { HostTerminal } from "./sciauto-terminal.js";
import {
  ServerNodeSvg,
  FolderSvg,
  PlusSvg,
  CloseXSvg,
  TrashSvg,
  RefreshSvg,
  DownloadSvg,
  CopyCloneSvg,
  ActivityPulseSvg,
  ExternalSvg,
  AttachmentFormatIcon,
} from "./sciauto-icons.js";
import { readDirectories, observedPath, reconcileSelection } from "../../ui/host-watch.mjs";
import { QuotaObservation } from "../../ui/quota-observation.js";
import { DownloadPanel, useProjectDownloads } from "../components/project-downloads.js";
import { openProjectFolder } from "../api/workbench-loader.js";
import { ModalDialog } from "../components/modal-dialog.js";
import { isScientificPreviewFile, ScientificFileViewer } from "../components/science-viewers-open.js";
import { RemoteWorkflow } from "./remote-workflow.js";
import { supportedHostKey, verifyHostFile } from "./ssh-host-proof.js";
import { SshHostForm, dropSshHost, emptyHost, putSshHost, validHost, sshLabel, sshDraft } from "./connection-fields.js";

const React = react(),
  h = React.createElement;

function formatBytes(sz) {
  const n = Number(sz);
  if (!Number.isFinite(n) || n < 0) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1048576) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1048576).toFixed(1)} MB`;
}

function authenticated(profile,res) {
  return res?.version===profile.version && res.alias===profile.alias && typeof res.host==="string" && res.host;
}

function checkedOffer(host,result) {
  const c=result.confirmation;
  if (result.alias!==host.alias || result.version!==host.version ||
      c.hostName!==host.hostName || c.port!==host.port || !/^SHA256:[A-Za-z0-9+/]{43}$/.test(c.fingerprint) ||
      !supportedHostKey(c.algorithm))
    throw Error("主机身份回执不符，请重新核对主机。");
  return c;
}

async function confirmHost(request,{alias,version},fingerprint) {
  const saved=await request("ssh-confirm-host",{alias,version,fingerprint});
  if (saved?.alias!==alias || saved.version!==version || saved.fingerprint!==fingerprint)
    throw Error("无法确认主机公钥已保存，请重新测试连通。");
}

function useVerification({hostItem,request,onVerified}) {
  const [secret,setSecret]=React.useState("");
  const [state,set]=React.useState({});
  const guard=React.useRef({live:false,busy:false}).current;
  React.useLayoutEffect(()=>{guard.live=true;return ()=>{guard.live=false;};},[]);
  async function verifyAuth(e,approved=false) {
    e.preventDefault();
    if (!guard.live || guard.busy || !!state.offer!==approved) return;
    guard.busy=true;
    set({busy:true});
    try {
      const {alias,version}=hostItem;
      if (approved) {
        await confirmHost(request,hostItem,state.offer.fingerprint);
        if (!guard.live) return;
      }
      const result=await request("ssh-identity",{alias,version,password:secret});
      if (!guard.live) return;
      if (result?.confirmation && !approved) {
        set({offer:checkedOffer(hostItem,result)});
        return;
      }
      if (!authenticated(hostItem,result)) throw Error("主机连通回执不符");
      set({result});
      onVerified(hostItem,secret,result);
      setSecret("");
    } catch (ex) {
      if (guard.live) set({err:ex.message || "主机连通测试失败"});
    } finally {
      guard.busy=false;
    }
  }
  return {...state,secret,setSecret,verifyAuth,accept:e=>verifyAuth(e,true)};
}

function HostKeyReview({offer,accept,onClose}) {
  const sequence=React.useRef(0);
  const [review,setReview]=React.useState({});
  React.useLayoutEffect(()=>()=>{sequence.current++;},[offer]);
  async function select(event) {
    const current=++sequence.current, file=event.target.files?.[0];
    event.target.value="";
    setReview({busy:true});
    try {
      const kind=await verifyHostFile(offer,file);
      if (sequence.current===current) setReview({current,kind,offer});
    } catch (error) {
      if (sequence.current===current) setReview({error:error.message});
    }
  }
  const matched=()=>review.offer===offer && review.current===sequence.current;
  function approve(event) {
    if (!matched()) return;
    sequence.current++;
    accept(event);
  }
  return h("div",{className:"space-y-3 text-xs","data-ssh-host-review":"true"},
    h("p",null,"首次连接请使用管理员通过独立渠道提供的主机公钥，或已验证的 known_hosts 文件。"),
    h("div",{className:"rounded-xl border p-3 space-y-1.5"},
      h("strong",null,(offer.hostName.includes(":")?"["+offer.hostName+"]":offer.hostName)+":"+offer.port),
      h("p",{className:"text-muted-foreground"},offer.algorithm)),
    h("label",{className:"sciauto-field text-xs"},"主机公钥 (.pub) 或 known_hosts",
      h("input",{type:"file",className:"w-full text-xs","aria-label":"可信主机公钥或 known_hosts 文件",onChange:select})),
    h("p",{className:"text-muted-foreground"},"文件仅在本机校验，不上传。请勿选择个人私钥。确认后将记住此地址和端口的公钥。"),
    review.busy && h("p",{role:"status"},"正在本机校验主机公钥…"),
    review.error && h("p",{role:"alert",className:"sciauto-banner-error"},review.error),
    matched() && h("p",{role:"status",className:"sciauto-banner-ok"},review.kind==="public"?
      "公钥匹配。请确认此公钥由管理员为上方地址和端口提供。":"主机地址、端口和公钥匹配。"),
    h("div",{className:"flex justify-end gap-2"},
      h(Button,{type:"button",size:"sm",variant:"ghost",onClick:onClose},"取消"),
      h(Button,{type:"button",size:"sm",variant:"default",disabled:!matched(),onClick:approve},"确认主机并连接")));
}

function SshPasswordAuthModal(props) {
  const {hostItem,onClose}=props;
  const {busy,err,result,secret,setSecret,verifyAuth,offer,accept}=useVerification(props);
  return h(
    ModalDialog,
    {
      open: true,
      title: offer ? "验证主机身份" : `SSH 主机认证与连通测试 · ${hostItem.alias}`,
      subtitle: sshLabel(hostItem)+(hostItem.proxyJump?" · 经 "+hostItem.proxyJump:""),
      maxWidth: "30rem",
      dataAttr: "data-ssh-auth-modal",
      onClose,
    },
    offer ? h(HostKeyReview,{offer,accept,onClose}) : h(
      "form",
      { onSubmit: verifyAuth, className: "space-y-3 text-xs" },
      err && h("p", { role: "alert", className: "rounded-lg px-2.5 py-1.5 sciauto-banner-error" }, err),
      result &&
        h(
          "div",
          { role: "status", className: "space-y-1 rounded-xl border p-2.5 sciauto-banner-ok" },
          h("strong", { className: "block" }, `✓ ${hostItem.alias} 认证与连通正常`),
          h("span",{className:"font-mono text-[11px]"},"主机标识 "+result.host),
        ),
      !result && hostItem.identityName && h("p",null,"使用工作台运行环境中的 ~/.ssh/"+hostItem.identityName+"。加密密钥需预先由 SSH Agent 解锁。"),
      !result && !hostItem.identityName && h(
        "label",
        { className: "sciauto-field" },
        h("span", null, "登录密码仅用于当前会话。使用免密公钥时留空。"),
        h("input", {
          type: "password",
          disabled:busy,
          "aria-label": "SSH 密码或私钥口令",
          value: secret,
          onChange: (e) => setSecret(e.target.value),
          placeholder: "免密配置可直接点击「测试连通」…",
          className: "w-full font-mono text-xs",
        }),
      ),
      h(
        "div",
        { className: "flex justify-end gap-2" },
        h(Button, { type: "button", size: "sm", variant: "ghost", onClick: onClose }, "关闭"),
        result && h(Button,{type:"button",size:"sm",variant:"default",onClick:()=>{
          onClose();
          props.openTerminal(hostItem);
        }},"进入终端"),
        !result && h(Button, { type: "submit", size: "sm", variant: "default", disabled: busy, className: "rounded-full" }, busy ? "连接中…" : "测试连通"),
      ),
    ),
  );
}

function hostSnapshot(prev,quota,ssh) {
  const hosts=ssh.value?.items;
  const sshHosts=Array.isArray(hosts) && hosts.every(validHost) ? hosts : null;
  return {selectedAlias:prev.selectedAlias,quota:quota.value,quotaFailed:quota.status==="rejected",
    sshHosts:sshHosts || [],hostError:sshHosts ? "" : (ssh.reason?.message || "主机目录回执不完整"),
    client:ssh.value?.client,auth:retainVerified(prev.auth,sshHosts || [])};
}

function useHostTelemetry(pid,request,cid,writable) {
  const [data,publish]=React.useState({sshHosts:[],auth:{},loading:true});
  React.useLayoutEffect(()=>{publish(old=>({...old,auth:{},selectedAlias:null}));},[cid,writable]);
  const generation=React.useRef(0);
  const loadHostTelemetry=React.useCallback(async (hostsOnly=false)=>{
    if (!request) return;
    const seq=++generation.current;
    publish(old=>({...old,loading:true}));
    const [quota,ssh]=await Promise.allSettled([
      hostsOnly ? null : request("lab-resources",{project:pid,op:"r12-quota-ledger",args:{}}),
      request("ssh-hosts",{}),
    ]);
    if (generation.current!==seq) return;
    publish(prev=>hostSnapshot(prev,hostsOnly ? {value:prev.quota,status:prev.quotaFailed?"rejected":"fulfilled"} : quota,ssh));
    return ssh.value?.client;
  },[pid,request]);
  React.useEffect(()=>{
    loadHostTelemetry();
    return ()=>{++generation.current;};
  },[loadHostTelemetry]);
  function verified(profile,password,result) {
    publish(old=>({...old,selectedAlias:old.selectedAlias || profile.alias,
      auth:{...old.auth,[profile.version]:{password,summary:result.host}}}));
  }
  const available=data.sshHosts.filter(row=>data.auth[row.version]);
  const selected=available.find(row=>row.alias===data.selectedAlias);
  function selectHost(version) {
    const match=available.find(row=>row.version===version);
    if (match) publish(old=>({...old,selectedAlias:match.alias}));
  }
  return {...data,available,selected,selectHost,loadHostTelemetry,verified};
}

function retainVerified(auth,hosts) {
  return Object.fromEntries(hosts.filter(row=>auth[row.version]).map(row=>[row.version,auth[row.version]]));
}

function HostRow({sh,status,disabled,missing,verify,remove,openTerminal,editHost}) {
  return h("li",{className:"sciauto-topo-tile"},
    h("div",{className:"min-w-0 flex-1"},
      h("div",{className:"flex items-center gap-1.5"},
        h("span",{className:"sciauto-led "+(status?"sciauto-led-ok":"sciauto-led-idle")}),
        h("code",{className:"font-mono font-semibold text-foreground"},sh.alias),
        h("span",{className:"truncate font-mono text-[11px] text-muted-foreground"},sshLabel(sh))),
      sh.proxyJump && h("span",{className:"block truncate text-xs text-muted-foreground"},"经 "+sh.proxyJump),
      status && h("span",{className:"block font-mono text-[10px] text-emerald-600"},status.summary)),
    h("div",{className:"flex items-center gap-1"},
      status && h(Button,{size:"sm",variant:"outline","aria-label":"打开 "+sh.alias+" 终端",disabled,
        onClick:()=>openTerminal(sh)},"终端"),
      h(Button,{size:"sm",variant:"outline","data-ssh-auth-trigger":sh.alias,disabled:disabled||missing,
        onClick:()=>verify(sh),className:"rounded-full gap-1"},h(ActivityPulseSvg,{className:"size-3"}),"认证测试"),
      h(Button,{size:"sm",variant:"ghost","aria-label":"编辑 SSH 主机 "+sh.alias,disabled:disabled||!editHost,
        onClick:()=>editHost?.(sh)},"编辑"),
      h("button",{type:"button","aria-label":"移除 SSH 主机 "+sh.alias,disabled,onClick:()=>remove(sh),
        className:"sciauto-icon-action sciauto-icon-action-danger"},h(TrashSvg,{className:"size-3.5"}))));
}

async function writeProfile(request,form,row) {
  if (row) {
    await dropSshHost(request,row);
    return {};
  }
  const {alias,version}=await putSshHost(request,form);
  return {receipt:{alias,version}};
}

// A profile write can outlive the page. Credentials and removal confirmations stay on the page.
function createProfileEditor(scope) {
  const listeners=new Set();
  let state={edit:false,form:emptyHost,saving:"",error:"",revision:0};
  function update(patch) {
    state={...state,...patch};
    listeners.forEach(listener=>listener());
  }
  async function submit(request,expected,row) {
    if (state!==expected) return;
    update({saving:row?"remove":"save",error:""});
    try {
      const patch=await writeProfile(request,state.form,row);
      update({...patch,saving:"",revision:state.revision+1});
    } catch(err) {
      update({saving:"",error:err?.message || "主机操作失败"});
    }
  }
  return {scope,submit,snapshot:()=>state,
    subscribe(fn){listeners.add(fn);return ()=>listeners.delete(fn);},
    show:edit=>{if(!state.saving)update(!edit && state.form.version && !state.receipt ? {edit,form:emptyHost,error:""} : {edit});},
    editHost:row=>{if(!state.saving && !state.edit && !state.receipt)update({edit:true,form:sshDraft(row),error:""});},
    confirm:receipt=>{if(state.receipt===receipt)update({receipt:null,edit:false,form:emptyHost});},
    setForm:form=>{if(!state.saving)update({form,error:"",receipt:null});}};
}

function useHostEditor({view,request,writable,busy,hostState,scope}) {
  const store=React.useMemo(()=>{
    if (!hostState) return createProfileEditor(scope);
    if (hostState.editor?.scope!==scope) hostState.editor=createProfileEditor(scope);
    return hostState.editor;
  },[hostState,scope]);
  const state=React.useSyncExternalStore(store.subscribe,store.snapshot);
  const {edit,form,saving,error,revision,receipt}=state;
  const [profile,verify]=React.useState(null);
  const [pending,remove]=React.useState(null);
  const last=React.useRef(revision);
  React.useLayoutEffect(()=>{
    if (last.current!==revision) {
      last.current=revision;
      remove(null);
      view.loadHostTelemetry(true);
      return;
    }
    if (receipt && !view.loading && view.sshHosts.some(row=>row.alias===receipt.alias && row.version===receipt.version))
      store.confirm(receipt);
  },[revision,receipt,view.loading,view.sshHosts]);
  const disabled=!writable || busy || !!saving;
  const current=React.useRef(null);
  const owner={};
  current.current=disabled ? null : owner;
  React.useLayoutEffect(()=>()=>{current.current=null;},[]);
  function change(row) {
    if (current.current!==owner) return;
    if (!row && receipt) return view.loadHostTelemetry(true);
    return store.submit(request,state,row);
  }
  return {disabled,edit,show:store.show,editHost:store.editHost,form,setForm:store.setForm,profile,verify,pending,remove,error,saving,change,receipt};
}

function HostList({view,editor}) {
  const {verify,remove,disabled}=editor;
  const {sshHosts,hostError,auth}=view;
  if (!sshHosts.length && editor.receipt) return null;
  if (!sshHosts.length && view.loading) return h("p",{role:"status"},"正在读取主机…");
  if (!sshHosts.length) return !hostError && h("p",{className:"py-3 text-center text-muted-foreground"},"尚未配置 SSH 主机。");
  return h("ul",{className:"space-y-1.5"},sshHosts.map(sh=>
    h(HostRow,{key:sh.version,sh,status:auth[sh.version],disabled,missing:view.client?.ready===false,
      editHost:editor.edit || editor.pending || editor.receipt ? null : editor.editHost,
      verify,remove,openTerminal:view.openTerminal})));
}

function ClientSetup({view,request,disabled}) {
  const [state,set]=React.useState({});
  const active=React.useRef(false);
  const offline=view.client?.offline===true;
  if (view.client?.ready!==false)
    return state.done && view.client?.ready && h("p",{role:"status",className:"sciauto-banner-ok"},"SSH 客户端复检通过。");
  async function check(install) {
    if (active.current || disabled || view.loading) return;
    active.current=true;
    set({busy:true});
    try {
      if (install) {
        const ack=await request("ssh-install-client",{});
        if (ack?.ready!==true) throw Error("未能确认安装结果，请重新检测。");
      }
      const client=await view.loadHostTelemetry(true);
      if (client?.ready!==true) throw Error("尚未检测到可用的 SSH 客户端。");
      set({done:true});
    } catch(err) {
      set({error:err.message || "未能补充 SSH 客户端，请重试。"});
    } finally { active.current=false; }
  }
  const busy=disabled || view.loading || !!state.busy;
  return h("div",{className:"rounded-xl border p-3 space-y-2 text-xs","data-ssh-client":"missing"},
    h("strong",null,"缺少 SSH 客户端"),
    h("p",{className:"text-muted-foreground"},offline
      ? "可离线补充微软 OpenSSH 10.4p1 预览版，仅供 SCIAuto 使用，无需管理员权限。"
      : "请在 Windows 设置的「可选功能」中添加 OpenSSH 客户端，然后重新检测。"),
    state.error && h("p",{role:"alert",className:"sciauto-banner-error"},state.error),
    state.busy && h("p",{role:"status"},"正在校验 SSH 客户端…"),
    h("div",{className:"flex flex-wrap gap-2"},
      offline && h(Button,{type:"button",size:"sm",disabled:busy,"data-ssh-install-client":"true",
        onClick:()=>check(true)},"离线补充并复检"),
      h(Button,{type:"button",size:"sm",variant:"outline",disabled:busy,onClick:()=>check(false)},"重新检测")));
}

function profileMessage({error,receipt},{hostError,loading}) {
  if (error || !receipt) return error || hostError;
  if (loading) return "";
  const reason=hostError || "主机清单中没有匹配的版本";
  return "已收到 "+receipt.alias+" 的保存回执，但"+reason+"。请重新读取，无需再次保存。";
}

function HostProfiles(props) {
  const {view,request,writable}=props;
  const panel=React.useRef(null);
  React.useEffect(()=>{
    if (!props.reveal) return;
    panel.current?.focus?.({preventScroll:true});
    panel.current?.scrollIntoView?.({block:"nearest"});
  },[props.reveal]);
  const {sshHosts,hostError}=view;
  const editor=useHostEditor(props);
  const {disabled,edit,show,form,setForm,profile,verify,pending,remove,saving,change,receipt}=editor;
  const message=profileMessage(editor,view);
  const toggle=edit?{icon:CloseXSvg,label:"收起",variant:"secondary"}:{icon:PlusSvg,label:"添加 SSH 主机",variant:"outline"};
  return h("section",{ref:panel,tabIndex:-1,"data-ssh-profiles":"true","aria-label":"SSH 主机",className:"sciauto-rail-card space-y-2.5"},
    h("div",{className:"flex items-center justify-between gap-2"},
      h("div",{className:"flex items-center gap-2"},h(ServerNodeSvg,{className:"size-4 text-muted-foreground"}),
        h("strong",{className:"text-foreground"},"SSH 主机 ("+sshHosts.length+")")),
      h(Button,{size:"sm",variant:toggle.variant,disabled,onClick:()=>show(!edit),className:"rounded-full gap-1"},
        h(toggle.icon,{className:"size-3"}),toggle.label)),
    writable && h(ClientSetup,{view,request,disabled}),
    edit && h(SshHostForm,{form,setForm,busy:disabled,onSubmit:e=>{e.preventDefault();change();}}),
    saving && h("p",{role:"status",className:"text-muted-foreground"},
      saving==="save"?"正在保存 SSH 主机…":"正在移除 SSH 主机…"),
    receipt && view.loading && h("p",{role:"status"},"正在核对 "+receipt.alias+" 的保存结果…"),
    message && h("div",{role:"alert",className:"flex flex-wrap items-center gap-1 sciauto-banner-error"},message,
      (hostError || receipt) && h(Button,{size:"sm",variant:"ghost",disabled:view.loading,onClick:()=>view.loadHostTelemetry(true)},"重新读取主机")),
    pending && h("div",{role:"alertdialog",className:"flex items-center gap-2"},"移除 "+pending.alias+"？",
      h(Button,{size:"sm",variant:"ghost",disabled:!!saving,onClick:()=>remove(null)},"保留"),
      h(Button,{size:"sm",variant:"destructive",disabled,onClick:()=>change(pending)},"确认移除")),
    h(HostList,{view,editor}),
    writable && profile && h(VerifiedDialog,{profile,request,view,verify}));
}

function VerifiedDialog({profile,request,view,verify}) {
  if (!view.sshHosts.some(sh=>sh.version===profile.version)) return null;
  return h(SshPasswordAuthModal,{key:profile.version,hostItem:profile,request,onClose:()=>verify(null),
    onVerified:view.verified,openTerminal:view.openTerminal});
}

// One traversal per visible column set. A manual refresh during a read requests one follow-up.
function useDirectoryWatch(pid, paths, request, publish) {
  const refresh = React.useRef(null);
  const receive = React.useRef(publish);
  receive.current = publish;
  React.useLayoutEffect(() => {
    if (!pid || !request) return;
    const keys = paths.map(path => pid + "/" + path);
    let live = true, running = null, pending = false;
    async function read() {
      do {
        pending = false;
        const listings = await readDirectories(keys, pid, request, () => live);
        if (live) receive.current(listings);
      } while (live && pending);
    }
    function poll() {
      if (!running) running = read().finally(() => { running = null; });
      return running;
    }
    refresh.current = () => {
      pending = true;
      return poll();
    };
    poll();
    const timer = setInterval(poll, 4500);
    return () => {
      live = false;
      refresh.current = null;
      clearInterval(timer);
    };
  }, [pid, paths, request]);
  return () => refresh.current?.();
}

function finderItem(folder, entry) {
  const path = entry.path || (folder ? folder + "/" + entry.name : entry.name);
  return {...entry, path, directory: Boolean(entry.directory || entry.isDir || entry.kind === "directory")};
}

function useHostFinder(pid, request, hostState) {
  const [columnPaths, setColumnPaths] = React.useState(hostState?.columns || [""]);
  React.useLayoutEffect(()=>{
    if (hostState) hostState.columns=columnPaths;
  },[hostState,columnPaths]);
  const [dirMap, setDirMap] = React.useState({});
  const [selectedItem, setSelectedItem] = React.useState(null);
  const [preview, setPreview] = React.useState(null);
  const missing = React.useRef(null);
  const prefix = React.useRef({value:"", time:0});

  function select(item = null) {
    missing.current = null;
    setSelectedItem(item);
    setPreview(item && !item.directory ? item : null);
  }
  function backTo(index) {
    select();
    setColumnPaths(paths => paths.slice(0, index + 1));
  }
  function selectEntryInColumn(index, entry) {
    const item = finderItem(columnPaths[index], entry);
    select(item);
    if (item.directory) setColumnPaths([...columnPaths.slice(0,index+1), item.path]);
    else if (index < columnPaths.length - 1) setColumnPaths(columnPaths.slice(0,index+1));
  }
  function receive(listings) {
    setDirMap(listings);
    const path=selectedItem?.path || columnPaths.at(-1);
    if (!path) return;
    const status = observedPath(listings, pid, path.split("/"));
    reconcileSelection(status, missing, folder => backTo(columnPaths.indexOf(folder)), ({item}) => {
      if (selectedItem && item && item.ticket !== selectedItem.ticket) select();
    });
  }
  const refreshColumns = useDirectoryWatch(pid, columnPaths, request, receive);

  function handleFinderKeyDown(e) {
    const index = columnPaths.length - 1;
    const entries = dirMap[pid + "/" + columnPaths[index]]?.items || [];
    if (e.key === "ArrowLeft" && index > 0) {
      e.preventDefault();
      backTo(index - 1);
      return;
    }
    if (!entries.length) return;
    const current = entries.findIndex(item => item.path === selectedItem?.path);
    if (e.key === "ArrowUp" || e.key === "ArrowDown") {
      e.preventDefault();
      const next = e.key === "ArrowDown" ? Math.min(entries.length - 1, current + 1) : Math.max(0, current - 1);
      selectEntryInColumn(index, entries[next]);
    } else if (e.key === "ArrowRight" && selectedItem?.directory && current >= 0) {
      e.preventDefault();
      selectEntryInColumn(index, selectedItem);
    } else if (e.key?.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
      const time = performance.now();
      const value = ((time - prefix.current.time < 650 ? prefix.current.value : "") + e.key).toLowerCase();
      prefix.current = {value,time};
      const hit = entries.find(it => it.name.toLowerCase().startsWith(value));
      if (hit) selectEntryInColumn(index, hit);
    }
  }
  return {columnPaths, dirMap, selectedItem, preview, closePreview: () => setPreview(null),
    backTo, selectEntryInColumn, handleFinderKeyDown, refreshColumns, clearIfSelected: item => {
      setSelectedItem(current => current === item ? null : current);
      setPreview(current => current === item ? null : current);
    }};
}

function FinderText({pid, item, request}) {
  const [text, setText] = React.useState("正在读取…");
  React.useEffect(() => {
    let active = true;
    request("host-file", {project:pid, item}).then(
      result => { if (active) setText(typeof result?.text === "string" ? result.text : "未收到文件内容，请重试"); },
      error => { if (active) setText(error?.message || "无法预览，请尝试下载"); },
    );
    return () => { active = false; };
  }, [pid, item, request]);
  return h("pre", {className:"sciauto-code-block max-h-60 whitespace-pre-wrap font-mono text-[11px]"}, text);
}

export function HostsAndComputeWorkspace(props) {
  return h(HostSession, {...props, key:JSON.stringify([props.project?.id,props.project?.role])});
}

function HostSession({ project, session, writable = true, request, onNavigateSurface, initialSection, downloads, hostState }) {
  const pid = project?.id || "", cid = session?.id || "";
  const profileScope=JSON.stringify([pid,cid,project?.role,writable]);
  const queue=useProjectDownloads(pid,request,downloads);
  const managing=initialSection==="ssh";
  const [terminal,setTerminal]=React.useState(null);
  const terminalPanel=React.useRef(null);
  React.useEffect(()=>{if (terminal) terminalPanel.current?.scrollIntoView?.({block:"nearest"});},[terminal]);
  const {columnPaths, dirMap, selectedItem, preview, closePreview, backTo, selectEntryInColumn,
    handleFinderKeyDown, refreshColumns, clearIfSelected} = useHostFinder(pid, managing ? null : request, hostState);
  const [clipboard, setClipboard] = React.useState(null); // { mode: "copy" | "cut", item }
  const [inlinePrompt, setInlinePrompt] = React.useState(null); // { op: "new-file" | "new-dir" | "rename", folderPath, item, value }
  // Live host health and SSH state
  const view=useHostTelemetry(pid,request,cid,writable);
  view.openTerminal=host=>setTerminal(old=>({target:host?"ssh:"+host.alias:"__local__",id:(old?.id||0)+1}));
  const {quota,quotaFailed,sshHosts,loadHostTelemetry}=view;
  const [busy, setBusy] = React.useState(false);
  const [banner, setBanner] = React.useState(null);

  const [removing, setRemoving] = React.useState(null);
  const access = React.useRef(null);
  const writing = React.useRef(false);
  React.useLayoutEffect(() => {
    if (!writable) {
      setInlinePrompt(null);
      setRemoving(null);
      setClipboard(null);
      return;
    }
    access.current = {};
    return () => { access.current = null; };
  }, [writable]);

  async function writeFile(change) {
    const permission = access.current;
    if (!permission || !pid || busy || writing.current) return;
    writing.current = true;
    setBusy(true);
    setBanner(null);
    try {
      await change(() => access.current === permission);
      await refreshColumns();
    } catch (err) {
      setBanner({tone:"error", text:err?.message || "文件操作失败"});
    } finally {
      writing.current = false;
      setBusy(false);
    }
  }

  function targetFolder(path) {
    const folder = dirMap[pid + "/" + path]?.folder;
    if (!folder || folder.path !== path || !folder.ticket) throw Error("请等待目录加载完成后重试");
    return folder;
  }

  function submitInlineFileOp(e) {
    e.preventDefault();
    const name = inlinePrompt.value.trim();
    if (!name) return;
    return writeFile(async () => {
      const args = {project:pid, folder:targetFolder(inlinePrompt.folderPath), name};
      if (inlinePrompt.op === "rename") {
        await request("rename-member", {...args, item:inlinePrompt.item});
        clearIfSelected(inlinePrompt.item);
      } else {
        const kind = inlinePrompt.op === "new-dir" ? "directory" : "file";
        await request("create-member", {...args, kind, text:""});
      }
      setInlinePrompt(null);
    });
  }

  function pasteClipboardToFolder(folderPath) {
    return writeFile(async current => {
      const args = {project:pid, folder:targetFolder(folderPath), item:clipboard.item};
      if (clipboard.mode === "cut") {
        await request("move-member", args);
        setClipboard(null);
      } else {
        const {intent} = await request("reserve-copy", {project:pid}) || {};
        if (typeof intent !== "string" || !intent.trim()) throw Error("未取得复制凭据，请重试");
        if (!current()) {
          await request("cancel-copy", {project:pid, intent});
          return;
        }
        await request("copy-member", {...args,intent});
      }
    });
  }

  function removeSelectedItem() {
    if (!removing || removing !== selectedItem) return;
    setRemoving(null);
    return writeFile(async () => {
      await request("delete-member", {project:pid, item:removing});
      clearIfSelected(removing);
    });
  }

  const activeFolderPath = columnPaths.at(-1) || "";

  return h(
    "div",
    { "data-surface": "hosts", className: "sciauto-studio-canvas space-y-3 text-xs" },
    h(WorkspaceHeader, {
      title: managing ? "SSH 主机管理" : "主机与终端", badge: h(QuotaObservation, { record: quota, failed: quotaFailed }),
    },
      h(
        "div",
        { className: "flex flex-wrap items-center gap-1.5" },
        onNavigateSurface && h(Button, {
          size:"sm",variant:"outline",className:"rounded-full gap-1","data-open-environment":"true",
          onClick:()=>onNavigateSurface("/settings/environment"),
        }, h(ActivityPulseSvg,{className:"size-3.5"}),"环境管理"),
        managing && onNavigateSurface && h(Button,{size:"sm",variant:"outline",onClick:()=>onNavigateSurface("/hosts")},"项目文件与终端"),
        !managing && pid &&
          h(
            Button,
            {
              size: "sm",
              variant: "outline",
              onClick: async () => setBanner(await openProjectFolder(request, pid)),
              className: "rounded-full gap-1",
            },
            h(ExternalSvg, { className: "size-3.5" }),
            "打开本地目录",
          ),
        h(
          Button,
          { size: "sm", variant: "ghost", onClick: () => { loadHostTelemetry(); refreshColumns(); }, className: "rounded-full gap-1" },
          h(RefreshSvg, { className: "size-3.5" }),
          "刷新状态",
        ),
      ),
    ),

    banner &&
      h(
        "p",
        {
          role: banner.tone === "error" ? "alert" : "status",
          className: `rounded-lg px-3 py-1.5 ${banner.tone === "error" ? "sciauto-banner-error" : "sciauto-banner-ok"}`,
        },
        banner.text,
      ),

    pid && (!managing || sshHosts.some(sh=>view.auth[sh.version])) && h(DownloadPanel,{queue}),
    !managing && h(
      "section",
      { className: "sciauto-rail-card sciauto-finder-card space-y-2.5" },
      h(
        "div",
        { className: "flex flex-wrap items-center justify-between gap-2" },
        h(
          "div",
          { className: "flex flex-wrap items-center gap-1 font-mono text-[11px]" },
          h(FolderSvg, { className: "size-3.5 text-muted-foreground" }),
          h(
            "button",
            { type: "button", onClick: () => backTo(0), className: "sciauto-file-crumb" },
            project?.title || "未选工程",
          ),
          columnPaths.slice(1).map((colPath, idx) =>
            h(
              React.Fragment,
              { key: colPath },
              h("span", { className: "text-muted-foreground" }, "/"),
              h(
                "button",
                {
                  type: "button",
                  onClick: () => backTo(idx + 1),
                  className: "sciauto-file-crumb",
                },
                colPath.split("/").pop(),
              ),
            ),
          ),
        ),
        pid &&
          writable &&
          h(
            "div",
            { className: "flex flex-wrap items-center gap-1" },
            h(
              Button,
              {
                size: "sm",
                variant: "outline",
                onClick: () => setInlinePrompt({ op: "new-file", folderPath: activeFolderPath, value: "" }),
                className: "rounded-full gap-1",
              },
              h(PlusSvg, { className: "size-3" }),
              "新建文件",
            ),
            h(
              Button,
              {
                size: "sm",
                variant: "outline",
                onClick: () => setInlinePrompt({ op: "new-dir", folderPath: activeFolderPath, value: "" }),
                className: "rounded-full gap-1",
              },
              h(PlusSvg, { className: "size-3" }),
              "新建目录",
            ),
            selectedItem &&
              h(
                Button,
                {
                  size: "sm",
                  variant: "ghost",
                  onClick: () =>
                    setInlinePrompt({
                      op: "rename",
                      folderPath: selectedItem.path.includes("/") ? selectedItem.path.slice(0, selectedItem.path.lastIndexOf("/")) : "",
                      item: selectedItem,
                      value: selectedItem.name,
                    }),
                  className: "rounded-full",
                },
                "重命名",
              ),
            selectedItem &&
              h(
                Button,
                { size: "sm", variant: "ghost", onClick: () => setClipboard({ mode: "copy", item: selectedItem }), className: "rounded-full" },
                "复制",
              ),
            selectedItem &&
              h(
                Button,
                { size: "sm", variant: "ghost", onClick: () => setClipboard({ mode: "cut", item: selectedItem }), className: "rounded-full" },
                "移动",
              ),
            clipboard &&
              h(
                Button,
                { size: "sm", variant: "secondary", onClick: () => pasteClipboardToFolder(activeFolderPath), className: "rounded-full" },
                `粘贴 (${clipboard.item.name})`,
              ),
            selectedItem &&
              h(
                Button,
                { size: "sm", variant: "ghost", "aria-label": "移除 " + selectedItem.path, disabled:busy,
                  onClick: () => setRemoving(selectedItem), className: "rounded-full text-destructive" },
                h(TrashSvg, { className: "size-3" }),
              ),
          ),
      ),
      writable && removing && removing === selectedItem && h(ModalDialog, {
        open:true, title:"从工程中移除？", subtitle:removing.path, maxWidth:"30rem", onClose:() => setRemoving(null),
      },
        h("p", null, "所选内容将移出工作目录，原件保留在工程存储中。"),
        h("div", {className:"flex justify-end gap-2"},
          h(Button, {variant:"ghost", onClick:() => setRemoving(null)}, "取消移除"),
          h(Button, {disabled:busy, onClick:removeSelectedItem, className:"text-destructive"}, "确认移除"))),
      writable && inlinePrompt &&
        h(
          "form",
          { onSubmit: submitInlineFileOp, className: "flex items-center gap-1.5 rounded-xl border p-2" },
          h(
            "span",
            { className: "font-medium text-muted-foreground" },
            inlinePrompt.op === "rename" ? "重命名为：" : inlinePrompt.op === "new-dir" ? "新目录名：" : "新文件名：",
          ),
          h("input", {
            "aria-label": "文件或目录名称输入",
            required: true,
            value: inlinePrompt.value,
            onChange: (e) => setInlinePrompt({ ...inlinePrompt, value: e.target.value }),
            className: "min-w-0 flex-1 font-mono text-xs",
          }),
          h(Button, { type: "submit", size: "sm", variant: "default", disabled: busy, className: "rounded-full" }, "确认"),
          h(Button, { type: "button", size: "sm", variant: "ghost", onClick: () => setInlinePrompt(null) }, "取消"),
        ),
      !pid
        ? h("p", { className: "py-4 text-center text-muted-foreground" }, "请在左侧选择科研项目以启动多栏文件工作站。")
        : h(
            "div",
            {
              tabIndex: 0,
              "data-hosts-finder-columns": "true",
              "aria-label": "多栏工程文件浏览器（支持上下左右方向键与字母快速定位）",
              onKeyDown: handleFinderKeyDown,
              className: "sciauto-finder-columns",
            },
            columnPaths.map((colPath, colIdx) => {
              const listing = dirMap[`${pid}/${colPath}`];
              const items = Array.isArray(listing?.items) ? listing.items : [];
              const nextColPath = columnPaths[colIdx + 1];
              return h(
                "div",
                { key: colPath || "__root__", "data-finder-column": String(colIdx), className: "sciauto-finder-col" },
                h(
                  "div",
                  { className: "border-b px-2.5 py-1.5 font-mono text-[10px] text-muted-foreground" },
                  colPath ? colPath.split("/").pop() : "/ (根目录)",
                ),
                listing?.error
                  ? h("div", { role:"alert",className: "p-2.5 text-destructive" }, listing.error,
                      h(Button,{size:"sm",variant:"ghost",onClick:refreshColumns},"重新读取目录"))
                  : items.length === 0
                    ? h("p", { className: "p-2.5 text-[11px] text-muted-foreground" }, listing ? "空目录" : "加载中…")
                    : h(
                        "ul",
                        { className: "space-y-0.5 p-1" },
                        items.map((it) => {
                          const {directory:isDir, path:fullPath} = finderItem(colPath, it);
                          const isSelected = selectedItem?.path === fullPath || nextColPath === fullPath;
                          return h(
                            "li",
                            { key: it.name },
                            h(
                              "button",
                              {
                                type: "button",
                                "data-active": String(isSelected),
                                onClick: () => selectEntryInColumn(colIdx, it),
                                className: "sciauto-finder-row",
                              },
                              h(
                                "span",
                                { className: "inline-flex min-w-0 flex-1 items-center gap-1.5 truncate" },
                                isDir
                                  ? h(FolderSvg, { className: "size-3.5 shrink-0 text-amber-500" })
                                  : h(AttachmentFormatIcon, { name: it.name, className: "size-3.5 shrink-0 text-muted-foreground" }),
                                h("span", { className: "truncate font-mono text-[11px]" }, it.name),
                              ),
                              isDir
                                ? h("span", { className: "text-muted-foreground" }, "▸")
                                : it.size != null && h("span", { className: "font-mono text-[10px] text-muted-foreground" }, formatBytes(it.size)),
                            ),
                          );
                        }),
                      ),
              );
            }),
            preview &&
              h(
                "div",
                { "data-finder-preview": preview.path, className: "sciauto-finder-preview-pane space-y-2 p-2.5" },
                h(
                  "div",
                  { className: "flex items-center justify-between gap-2 border-b pb-1.5" },
                  h("strong", { className: "truncate font-mono text-[11px]" }, preview.path),
                  h(
                    "div",
                    { className: "flex items-center gap-1" },
                    h(
                      Button,
                      {
                        size: "sm",
                        variant: "ghost",
                        onClick: () => queue.enqueue(preview),
                      },
                      h(DownloadSvg, { className: "size-3" }),
                      "下载",
                    ),
                    h(Button, { size: "sm", variant: "ghost", onClick: closePreview }, "关闭"),
                  ),
                ),
                isScientificPreviewFile(preview.name)
                  ? h(ScientificFileViewer, { key:preview.path, project:pid, file:preview, request })
                  : h(FinderText, { key:preview.path, pid, item:preview, request }),
              ),
          ),
    ),

    h(HostProfiles,{key:profileScope,scope:profileScope,view,request,writable,busy,hostState,reveal:managing}),

    writable && pid && !project.personal && !project.title?.startsWith(".personal-") &&
      h(RemoteWorkflow,{key:profileScope,hosts:view.available,host:view.selected,alias:view.selectedAlias,
        choose:view.selectHost,auth:view.auth,project,request,queue}),
    // Reading the terminal inventory may start a local shell. SSH management alone doesn't need it.
    managing && !terminal ? h(Button,{size:"sm",variant:"outline",disabled:!!view.selectedAlias&&!view.selected,
      onClick:()=>view.openTerminal(view.selected)},"打开终端") : h(
      "section",
      { ref:terminalPanel,className: "sciauto-rail-card space-y-2" },
      h("strong", { className: "block text-foreground" }, "终端"),
      h("div", { style: { minHeight: "19rem" }, className: "flex flex-col" },
        h(HostTerminal,{key:terminal?.id,initialTarget:terminal?.target,auth:view.auth,visible:true,project,sshHosts,request})),
    ),
  );
}
