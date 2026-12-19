// Clean-room MIT Governance & Connectivity Suite for SCIAuto Open Shell (/settings):
// 1. Three-Layer Instructions Editor (Host AGENTS.md, Project, Session) + Rule Hit Inspector
// 2. Visual Topology Tiles + Collapsible Drawers for MCP Connectors & SSH Hosts
import { n as react } from "./sciauto-jsx-runtime.js";
import { AccessibleTabs } from "../components/tabs.js";
import { rulePanelKey, ruleSource, useRules } from "../store/rule-editor.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { LayersSvg, ShieldCheckSvg, PlusSvg, SaveSvg, PlugMcpSvg, ServerNodeSvg, RefreshSvg,
  TrashSvg, CloseXSvg, ActivityPulseSvg } from "./sciauto-icons.js";
import { EmptyStateGraphic } from "../components/visual-graphics.js";
import { ProjectPathPickerField } from "../components/member-picker-field.js";
import { EcosystemHubPanel } from "../../ui/ecosystem-manager.js";
import { DynamicMcpBench, readCatalogue } from "../../ui/dynamic-mcp.js";
import { ConnectionDrawer, SshHostForm, dropSshHost, emptyHost, filled, putSshHost, validHost, sshLabel, sshDraft } from "./connection-fields.js";

const React = react(),
  h = React.createElement;

export function ThreeLayerInstructionsPanel(props) {
  const pid=props.project?.id || "",cid=props.session?.id || "";
  const key=rulePanelKey(props);
  return h(RuleEditor,{...props,key,pid,cid});
}

function RuleEditor({ project, pid, cid, session, windowDrafts, request, writable = true, onMutated, onDirty }) {
  const [layer,setLayer] = React.useState(pid && !project.personal ? "project" : "host");
  const editor = {request,windowDrafts,project,session,writable,onMutated};
  const host = useRules(editor,"agent-file",{});
  const projectRules = useRules(editor,"project-instructions",pid && !project.personal && {project:pid});
  const chatFile = useRules(editor,"chat-instructions",pid && cid && {project:pid,chat:cid});
  const current = {host,project:projectRules,chat:chatFile}[layer];
  const [probePath, setProbePath] = React.useState("");
  const [ruleHits, setRuleHits] = React.useState(null);
  const [busy, setBusy] = React.useState(false);
  const [banner, setBanner] = React.useState(null);
  const dirty = host.dirty || projectRules.dirty || chatFile.dirty;
  React.useLayoutEffect(()=>{ onDirty?.(dirty); }, [dirty,onDirty]);
  const noScope=layer==="project" ? !pid || project.personal : layer==="chat" && (!pid || !cid);
  const loaded=!!current.version;
  const canInspect=!!(pid && request && !busy && !dirty && (project.personal || projectRules.version)
    && host.version && (!cid || chatFile.version));
  const inspection=React.useRef(0);
  async function inspectEffectiveRules(e) {
    e?.preventDefault?.();
    if (!canInspect) return;
    const revision=++inspection.current;
    setBusy(true);
    setRuleHits(null);
    setBanner(null);
    try {
      const res = await request("lab-resources", {
        project: pid,
        op: "r12-rules-inspect",
        args: {
          chat: cid,
          targetPaths: probePath.trim() ? [probePath.trim()] : [],
        },
      });
      if (!Array.isArray(res?.hits)) throw Error("未收到完整规则来源，请重试");
      if (revision===inspection.current) setRuleHits(res);
    } catch (err) {
      if (revision===inspection.current) setBanner({ tone: "error", text: err?.message || "透视生效指令规则失败" });
    } finally {
      setBusy(false);
    }
  }

  return h(
    "div",
    { "data-instructions-panel": "true", className: "space-y-3 text-xs" },
    h(Banner,{value:banner}),
    h(
      "section",
      { className: "sciauto-rail-card space-y-2.5" },
      h(
        "div",
        { className: "flex flex-wrap items-center justify-between gap-2" },
        h(
          "div",
          { className: "flex items-center gap-2" },
          h("span", { className: "sciauto-icon-badge" }, h(LayersSvg, { className: "size-3.5" })),
          h("strong", { className: "text-foreground" }, "规则配置"),
        ),
        h(
          "div",
          { className: "flex flex-wrap items-center gap-1.5" },
          loaded && (!current.editable || current.dirty) && h("span",{role:"status",className:"text-muted-foreground"},current.editable?"未保存":"只读"),
          h(AccessibleTabs, {
            label:"选择指令层级", segmented:true, activeId:layer, onSelect:setLayer,
            items:[["host","全局"],["project","项目"],["chat","对话"]],
          }),
          h(
            Button,
            { size: "sm", variant: "default", disabled: busy || current.busy || !current.editable || !current.dirty, onClick: current.save, className: "rounded-full gap-1" },
            h(SaveSvg, { className: "size-3" }),
            "保存",
          ),
        ),
      ),
      h(Banner,{value:current.banner}),
      layer==="project" && !noScope && h("p",{className:"text-muted-foreground"},
        "仅写入 .sciauto/AGENTS.md。根目录的 AGENTS.md 和 SCIAuto.md 独立生效。"),
      noScope ? h("p",{className:"text-muted-foreground"},layer==="project"
        ? project?.personal?"个人空间使用全局规则。":"请先选择项目。" : "请先在左侧选择会话。")
        : !loaded ? current.banner
          ? h(Button,{size:"sm",variant:"outline",onClick:()=>current.read()},"重新读取")
          : h("p",{role:"status",className:"text-muted-foreground"},request?"正在读取规则…":"规则服务不可用")
        : h("textarea", {
            "aria-label": "三层科研指令编辑框",
            rows: 10,
            disabled: busy || current.busy || !current.editable,
            value: current.content,
            onChange: (e) => {
              current.change(e.target.value);
              setRuleHits(null);
              setBanner(null);
            },
            placeholder: "# 项目规则\n- 统计检验需附上效应量与置信区间…",
            className: "w-full font-mono text-xs leading-relaxed",
          }),
      current.dirty && h(Button,{size:"sm",variant:"ghost",disabled:current.busy,
        onClick:()=>current.read(true)},"放弃草稿并重读"),
    ),
    pid &&
      h(
        "form",
        { onSubmit: inspectEffectiveRules, className: "sciauto-omni-bar" },
        h("span", { className: "sciauto-icon-badge" }, h(ShieldCheckSvg, { className: "size-3.5" })),
        h(
          "div",
          { className: "min-w-0 flex-1" },
          h(ProjectPathPickerField, {
            project,
            request,
            mode: "file",
            ariaLabel: "测试规则命中文件路径",
            value: probePath,
            onChange: value=>{inspection.current++;setProbePath(value);setRuleHits(null);setBanner(null);},
            placeholder: "选择或输入工程文件路径检测生效规则…",
          }),
        ),
        h(Button, { type: "submit", size: "sm", variant: "secondary", disabled: !canInspect, className: "rounded-full" }, busy?"检测中…":"检测"),
      ),
    dirty && h("p",{className:"text-muted-foreground"},"保存所有已修改的规则后可检测生效范围。"),
    ruleHits &&
      h(
        "div",
        { className: "space-y-2 rounded-xl border p-2.5 text-xs" },
        h(
          "div",
          { className: "flex items-center justify-between" },
          h("strong", { className: "text-foreground" }, `命中生效规则 (${(ruleHits.hits || []).length})`),
          h("span", { className: "sciauto-chip font-mono" }, `最近可确认发送 ${(ruleHits.sentHits || []).length} 条`),
        ),
        h("p",{className:"text-muted-foreground"},"格式冲突时，会话优先于项目，项目优先于全局。"),
        ruleHits.sentHits?.length>0 && h("details",{className:"sciauto-disclosure"},
          h("summary",{className:"cursor-pointer text-muted-foreground"},"最近可确认发送的规则来源"),
          ruleHits.sentHits.map((hit,i)=>h("p",{key:i,className:"break-all font-mono"},ruleSource(hit)))),
        (ruleHits.hits || []).length > 0
          ? h(
              "ul",
              { className: "space-y-1" },
              (ruleHits.hits || []).map((hit, idx) =>
                h(
                  "li",
                  { key: hit.id || hit.source || idx, className: "flex flex-wrap items-center justify-between gap-2 rounded-lg border px-2.5 py-1.5" },
                  h("span", { className: "break-all font-medium text-foreground" }, ruleSource(hit) || hit.title || hit.source || hit.layer || `规则 #${idx + 1}`),
                  h("code", { className: "break-all font-mono text-[10px] text-muted-foreground" }, [hit.scope, hit.triggerReason || hit.glob].filter(Boolean).join(" · ") || "全局生效"),
                ),
              ),
            )
          : h("p", { className: "text-[11px] text-muted-foreground" }, "当前目标路径未触发特定文件级规则。"),
      ),
  );
}

const complete = tools => Array.isArray(tools) && tools.every(filled);
const notice = text => ({tone:"ok",text});
const failure = text => ({tone:"error",text});

// The lease covers an RPC scope. A synchronous lock also guards two clicks before the next render.
function useCard(initial, scope) {
  const [state,set] = React.useState(initial);
  const lease = React.useMemo(()=>({}),scope);
  React.useLayoutEffect(()=>{
    lease.live=true;
    return ()=>{lease.live=false;};
  },[lease]);
  const s = {...state,lease,busy:!!lease.pending};
  s.update = patch => {
    if (lease.live) set(old=>({...old,...patch}));
  };
  lease.latest = s;
  return s;
}

async function run(s,task) {
  const {lease} = s;
  if (!lease.live || lease.latest !== s || lease.pending) return;
  lease.pending = true;
  s.update({banner:null});
  let patch;
  try {
    patch = await task();
  } catch (err) {
    patch = {banner:failure(err?.message || "操作未完成，请重试")};
  } finally {
    lease.pending = false;
    s.update(patch);
  }
}

function Action({title,label=title,icon,click,disabled,danger=false,active}) {
  return h("button",{type:"button","aria-label":label,"data-sciauto-tip":title,
    "data-active":active==null?undefined:String(active),disabled,onClick:click,
    className:"sciauto-icon-action"+(danger?" sciauto-icon-action-danger":"")},
    h(icon,{className:"size-3.5"}));
}

function Banner({value}) {
  if (!value) return null;
  const error = value.tone==="error";
  return h("p",{role:error?"alert":"status",className:"rounded-lg px-3 py-1.5 "+(error?"sciauto-banner-error":"sciauto-banner-ok")},value.text);
}

function Card({s,kind,title,icon,count,add,refresh,form,children,closeForm}) {
  const open = !!(s.open && form);
  const emptyForm = count===0 && form && !open;
  return h("section",{["data-"+kind+"-topology-card"]:"true",tabIndex:-1,className:"sciauto-rail-card space-y-2.5"},
    h("div",{className:"flex items-center justify-between gap-2"},
      h("div",{className:"flex items-center gap-2"},
        h("span",{className:"sciauto-icon-badge"},h(icon,{className:"size-3.5"})),
        h("strong",{className:"text-foreground"},title),h("span",{className:"sciauto-chip font-mono tabular-nums"},String(count))),
      h("div",{className:"flex items-center gap-1"},
        refresh && h(Action,{title:"刷新 "+title,icon:RefreshSvg,disabled:s.busy,click:refresh}),
        form && !emptyForm && h(Action,{title:open?"收起 "+title+"表单":add,icon:open?CloseXSvg:PlusSvg,
          disabled:s.busy,active:open,click:()=>s.update(open && closeForm ? closeForm : {open:!open})}))),
    h(Banner,{value:s.banner}),open && form,children,
    emptyForm && h("div",{className:"flex justify-center"},h(Button,{size:"sm",variant:"outline",disabled:s.busy,
      onClick:()=>s.update({open:true})},add)));
}

function drawerProps(s,save) {
  return {form:s.form,busy:s.busy,setForm:form=>s.update({form}),
    onSubmit:e=>{e.preventDefault();run(s,()=>save(s));}};
}

function parseArgs(raw) {
  const value = raw.trim();
  if (!value) return [];
  if (!value.startsWith("[") && !/["']/.test(value)) return value.split(/\s+/);
  let args;
  try {args=JSON.parse(value);} catch {throw Error("含引号或空格的参数请使用 JSON 字符串数组");}
  if (!complete(args)) throw Error("启动参数应为 JSON 字符串数组");
  return args;
}

function connectorEntry(form) {
  const name=form.name.trim(), command=form.command.trim();
  if (!name || !command) throw Error("请填写连接器名称与启动命令");
  return {name,config:{type:"stdio",command,args:parseArgs(form.args)}};
}

function matchesEntry(row,entry) {
  const cfg = row?.config;
  return filled(row?.version) && row.name===entry.name && cfg?.type==="stdio" &&
    cfg.command===entry.config.command && JSON.stringify(cfg.args)===JSON.stringify(entry.config.args);
}

async function reloadConnectors(s,ack,message) {
  if (!s.lease.live) return;
  try {
    await s.refresh?.();
    const banner = ack.cleanupPending ? failure(message+"，仍需清理旧记录") : notice(message);
    return {banner};
  } catch (err) {
    return {banner:failure(message+"，目录刷新失败，请重试刷新")};
  }
}

async function register(s) {
  const entry=connectorEntry(s.form);
  const ack=await s.request("put-connector",{project:s.pid,version:null,entry});
  if (!matchesEntry(ack,entry)) throw Error("登记回执与连接器配置不符，请刷新核对");
  s.update({open:false,form:emptyConnector});
  return reloadConnectors(s,ack,"已登记 MCP 连接器 "+entry.name);
}

async function removeConnector(s,{name,version}) {
  const ack=await s.request("drop-connector",{project:s.pid,name,version});
  if (ack?.removed!==true) throw Error("无法确认连接器已移除，请刷新核对");
  return reloadConnectors(s,ack,"已移除连接器 "+name);
}

async function probe(s,{name,version}) {
  const revision=(s.probeRevisions?.[version] || 0)+1;
  s.update({probed:{...s.probed,[version]:null},probeRevisions:{...s.probeRevisions,[version]:revision}});
  const result=await s.request("lab-resources",{project:s.pid || "",op:"r15-mcp-tools",args:{name,version}});
  readCatalogue(result,{name,version});
  const refreshed=await reloadConnectors(s,result,name+" 已就绪，共 "+result.tools.length+" 项工具");
  return {...refreshed,probed:{...s.probed,[version]:result.tools}};
}

function catalogueLabel(catalogue,tools) {
  if (tools) return tools.length+" tools";
  if (catalogue?.status==="stale") return "stale";
  if (tools===null) return "未核验";
  return catalogue?.status || "idle";
}

function Catalogue({row,tools}) {
  const ready = !!tools;
  return h("div",{className:"flex min-w-0 items-center gap-2"},
    h("span",{className:"sciauto-led "+(ready?"sciauto-led-ok":"sciauto-led-idle")}),
    h("code",{className:"truncate font-mono font-semibold text-foreground"},row.name),
    h("span",{className:"sciauto-chip font-mono tabular-nums"},catalogueLabel(row.catalogue,tools)));
}

function catalogueTools(s,row) {
  if (!s.canProbe) return;
  const tools=s.probed[row.version];
  if (tools!==undefined) return tools;
  const catalog=row.catalogue, stored=catalog?.lastComplete?.tools;
  if (catalog?.status==="complete" && complete(stored)) return stored;
}

function Connector({s,row}) {
  const tools = catalogueTools(s,row);
  const disabled = s.busy || !filled(row.version);
  return h("li",{"data-connector-registration":row.name,tabIndex:-1,className:"space-y-1.5"},
    h("div",{className:"sciauto-topo-tile"},
      h(Catalogue,{row,tools}),
      h("div",{className:"flex shrink-0 items-center gap-1"},
        s.canProbe && h(Action,{label:"探测工具清单 "+row.name,title:"探测 MCP 工具清单",
          icon:RefreshSvg,disabled,click:()=>run(s,()=>probe(s,row))}),
        s.canWrite && h(Action,{label:"移除连接器 "+row.name,title:"移除连接器",
          icon:TrashSvg,disabled,danger:true,click:()=>run(s,()=>removeConnector(s,row))}))),
    tools?.length>0 && h("div",{className:"flex max-h-28 flex-wrap gap-1 overflow-auto px-1"},
      tools.map(name=>h("code",{key:name,className:"sciauto-chip font-mono text-[10px]"},name))));
}

function ConnectorTools({s,items}) {
  const [open,toggle]=React.useState(false);
  function schedule(task,version) {
    return run(s,async()=>{
      const next=await task();
      if(!version || !next) return;
      return {probed:{...s.probed,[version]:next.schemas?.map(entry=>entry.name) ?? null}};
    });
  }
  return h(React.Fragment,null,
    h(Button,{size:"sm",variant:"outline","aria-expanded":open,disabled:s.busy,onClick:()=>toggle(v=>!v)},"动态 MCP 工具调试台"),
    open && h(DynamicMcpBench,{project:s.pid,request:s.request,items,schedule,disabled:s.busy,probeRevisions:s.probeRevisions}));
}

const emptyConnector = {name:"",command:"",args:""};
function ConnectorCard({pid,request,connectors,connectorStatus,canWrite,canProbe,refresh}) {
  const revision=JSON.stringify(connectors.map(c=>[c.name,c.version,["failed","stale"].includes(c.catalogue?.status)]));
  const s=useCard({form:emptyConnector,probed:{}},[request,canWrite,canProbe,revision]);
  React.useLayoutEffect(()=>{s.update({probed:{},banner:null});},[s.lease]);
  Object.assign(s,{pid,request,canWrite,canProbe,refresh});
  const form=canWrite && h(ConnectionDrawer,{...drawerProps(s,register),label:"登记",
    fields:[["name","新连接器名称","名称 (如 zotero-local)"],["command","连接器启动命令","命令 (python / npx)"]],
    last:["args","连接器启动参数",'参数（含空格时使用 ["a b","c"]）']});
  return h(Card,{s,form,kind:"mcp",title:"MCP 连接器",icon:PlugMcpSvg,add:"新增 MCP 连接器",count:connectorStatus?"—":connectors.length,refresh},
    connectorStatus ? h("p",{role:"status"},connectorStatus)
      : connectors.length ? h("ul",{className:"space-y-1.5"},connectors.map(row=>h(Connector,{key:row.name,s,row})))
      : !s.open && h(EmptyStateGraphic,{kind:"memory",title:"暂无连接器"}),
    canProbe && canWrite && !connectorStatus && connectors.length>0 &&
      h(ConnectorTools,{key:pid,s,items:connectors}));
}

function hostInventory(data) {
  const items=data?.items;
  if (!Array.isArray(items) || !items.every(validHost) || new Set(items.map(h=>h.alias)).size!==items.length)
    throw Error("主机清单不完整，请刷新");
  return items;
}

async function loadHosts(s,ack="",verify=()=>true) {
  if (!s.lease.live) return;
  try {
    const items=hostInventory(await s.request("ssh-hosts",{}));
    if (!verify(items)) throw Error("主机清单与变更回执不一致");
    return {items,active:null,banner:ack?notice(ack):null};
  } catch (err) {
    return {items:null,active:null,banner:failure([ack,err.message || "读取主机清单失败"].filter(Boolean).join("，"))};
  }
}

async function saveHost(s) {
  const ack=await putSshHost(s.request,s.form);
  const result=await loadHosts(s,"已保存 SSH 主机 "+ack.alias,items=>items.some(row=>row.version===ack.version && row.alias===ack.alias));
  return {...result,form:emptyHost,open:false};
}

async function removeHost(s,{alias,version}) {
  await dropSshHost(s.request,{alias,version});
  return loadHosts(s,"已移除主机 "+alias,items=>!items.some(row=>row.version===version));
}

async function identify(s,{alias,version}) {
  s.update({active:null});
  const ack=await s.request("ssh-identity",{alias,version,password:""});
  if (ack?.confirmation) throw Error("首次连接请前往「SSH 主机」的「认证测试」，选择可信主机公钥或 known_hosts 文件验证身份。");
  if (ack?.version!==version || ack.alias!==alias || !filled(ack.host))
    throw Error("连通回执不符，请刷新核对");
  return {active:version,banner:notice(alias+" 连通正常（"+ack.host+"）")};
}

function Host({s,row}) {
  return h("li",{className:"sciauto-topo-tile"},
    h("div",{className:"flex min-w-0 flex-wrap items-center gap-1.5"},
      h("span",{className:"sciauto-led "+(s.active===row.version?"sciauto-led-ok":"sciauto-led-idle")}),
      h("code",{className:"font-mono font-semibold text-foreground"},row.alias),
      h("code",{className:"break-all font-mono text-[11px] text-muted-foreground"},sshLabel(row)),
      row.proxyJump && h("span",{className:"break-all text-xs text-muted-foreground"},"经 "+row.proxyJump),
      row.note && h("span",{className:"sciauto-chip text-[10px]"},row.note)),
    s.writable && h("div",{className:"flex shrink-0 items-center gap-1"},
      h(Action,{label:"测试连通 "+row.alias,title:"测试 SSH 连通性",icon:ActivityPulseSvg,disabled:s.busy,click:()=>run(s,()=>identify(s,row))}),
      h(Button,{size:"sm",variant:"ghost","aria-label":"编辑 SSH 主机 "+row.alias,disabled:s.busy||s.open,
        onClick:()=>s.update({open:true,form:sshDraft(row),banner:null})},"编辑"),
      h(Action,{label:"移除主机 "+row.alias,title:"移除 SSH 主机",icon:TrashSvg,disabled:s.busy,danger:true,click:()=>run(s,()=>removeHost(s,row))})));
}

function HostList({s}) {
  if (!s.items) return s.busy && h("p",{role:"status"},"正在读取主机清单…");
  if (!s.items.length) return !s.open && h(EmptyStateGraphic,{kind:"files",title:"暂无远程主机"});
  return h("ul",{className:"space-y-1.5"},s.items.map(row=>h(Host,{key:row.alias,s,row})));
}

function HostCard({request,writable,pid,chat}) {
  const s=useCard({form:emptyHost},[request,writable,chat]);
  Object.assign(s,{request,writable,pid,chat});
  const refresh=()=>run(s,()=>loadHosts(s));
  React.useLayoutEffect(()=>{
    s.update({items:null,banner:null});
    if (request) refresh();
  },[s.lease]);
  const form=writable && h(SshHostForm,drawerProps(s,saveHost));
  return h(Card,{s,form,kind:"ssh",title:"SSH 主机",icon:ServerNodeSvg,add:"新增 SSH 算力主机",
    closeForm:s.form.version ? {open:false,form:emptyHost,banner:null} : null,
    count:s.items?.length ?? "—",refresh:request && refresh},h(HostList,{s}));
}

function ConnectionImports({reveal,...props}) {
  const [loaded,setLoaded]=React.useState(!!reveal);
  const panel=React.useRef(null);
  React.useEffect(()=>{
    if (!reveal || !panel.current) return;
    setLoaded(true);
    panel.current.open=true;
    panel.current.querySelector?.("summary")?.focus?.({preventScroll:true});
    panel.current.scrollIntoView?.({block:"start"});
  },[reveal]);
  return h("details",{ref:panel,className:"sciauto-rail-card space-y-3",
    onToggle:e=>{if (e.currentTarget.open) setLoaded(true);}},
    h("summary",{className:"cursor-pointer font-medium"},"批量导入与导出 · 技能、插件和 MCP 连接器"),
    loaded && h(EcosystemHubPanel,{...props,initialZone:reveal==="discover"?"discover":"manual"}));
}

export function ConnectorsAndRemoteComputePanel({project,session,connectors,request,writable=true,
    canWrite=writable,canProbe=writable,connectorStatus,onRefreshConnectors,destination,onArrive,onManageHosts,revealImports}) {
  const pid=project?.id || null;
  const enabled=!!(writable && request);
  const panel=React.useRef(null);
  React.useLayoutEffect(()=>{
    if (!destination) return;
    const rows=panel.current?.querySelectorAll?.("[data-connector-registration]") || [];
    const row=Array.from(rows).find(el=>el.getAttribute("data-connector-registration")===destination.name);
    const target=row || panel.current?.querySelector?.("[data-"+destination.kind+"-topology-card]");
    target?.focus?.({preventScroll:true});
    target?.scrollIntoView?.({block:"center"});
    onArrive?.(null);
  },[destination,onArrive]);
  return h("div",{key:pid,ref:panel,"data-connectors-ssh-panel":"true",className:"space-y-3 text-xs"},
    h("div",{className:onManageHosts?"space-y-3":"sciauto-bento-2"},
      h(ConnectorCard,{pid,request,connectors:connectors || [],connectorStatus,canWrite:enabled && canWrite,
        canProbe:enabled && canProbe,refresh:onRefreshConnectors}),
      !onManageHosts && h(HostCard,{request,writable:enabled,pid,chat:session?.id})),
    h(ConnectionImports,{key:pid,reveal:revealImports,project,request,connectors,writable:enabled && canWrite,onMutated:onRefreshConnectors}),
    onManageHosts && h(Button,{size:"sm",variant:"outline",onClick:onManageHosts},
      h(ServerNodeSvg,{className:"size-3.5"}),"管理 SSH 主机"));
}
