import "./sciauto-i18n.js";
import {downloadFile} from "./sciauto-downloads.js";
import {r as SettingsBody,s as SettingsTitle,t as SettingsDialog,o as DialogHeader} from "./dialog-BEGGaoOE.js";
import {useDesktop} from "./sciauto-preferences.js";
import {Completion} from "./sciauto-completion.js";
import {Actions,ToolCard} from "./sciauto-actions.js";
import {t as FileIcon} from "./CheckListIcon-BvuMuQeM.js";
import {HomeEditor,draftTarget} from "./sciauto-home.js";
import { n as react } from "./sciauto-jsx-runtime.js";
import { createRoot } from "./sciauto-react.js";
import { Workbench } from "./sciauto-presenters.js";
import { ChatComposer, Reply, LinkTransport } from "./sciauto-conversation.js";
import {p as Provider,h as Trigger,g as useSidebar} from "./sidebar-dwq0w3K0.js";
import {Shell} from "./sciauto-shell.js";
import {SearchDialog,TaskEdit,SessionTabs,Archives} from "./sciauto-navigation.js";
import {SubagentSwimlanesPanel} from "./sciauto-subagents.js";
import {ChatInstructions,flushInstructions,quitFromWindow} from "./sciauto-agent-instructions.js";
import {StudioWorkspace,StudioToggleBar,CompactSources,resolveStudioIntent} from "./sciauto-studio-workspace.js";
import * as eventStreamMod from "./sciauto-event-stream.js";
import * as proseCraftMod from "./sciauto-prose-craft.js";
import * as studioPrimitivesMod from "./studio-primitives.js";
import * as hudMod from "./sciauto-live-execution-hud.js";
import * as genArtMod from "./sciauto-generative-artifacts.js";
import * as iconsMod from "./sciauto-icons.js";
import {GitForkSvg,BookSvg,TerminalSvg,ChartSvg,DiffSvg,ExternalSvg,AttachmentFormatIcon,PlusSvg} from "./sciauto-icons.js";
import {GoalCard} from "./sciauto-goals.js";
import {FileChangeCard,EditFile} from "./sciauto-file-changes.js";
import {ToolPermissions} from "./sciauto-tool-permissions.js";
import { r as Tips } from "./tooltip-uef2cZUf.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { n as useTheme,t as ThemeProvider } from "./dist-DGyarwtF.js";
import {
  t as Conversation,
  n as ConversationContent,
  i as ScrollButton,
  r as ScrollAnchor,
  a as ResizeAnchor,
} from "./conversation-DiC2BMct.js";
const React = react(),
  h = React.createElement;
const safeLazy = loader => typeof React.lazy === "function" ? React.lazy(loader) : () => null;
const safeMemo = Comp => typeof React.memo === "function" ? React.memo(Comp) : Comp;
const renderLazy = (node, fallback = null) => React.Suspense ? h(React.Suspense, {fallback}, node) : node;
const subscribeEvents = eventStreamMod.subscribeEvents || (() => () => {});
const PreferencesPanel = safeLazy(() => import("./sciauto-general.js").then(m => ({default:m.PreferencesPanel})));
const Tickets = safeLazy(() => import("./sciauto-tickets.js").then(m => ({default:m.Tickets})));
const Hosts = safeLazy(() => import("./sciauto-hosts.js").then(m => ({default:m.Hosts})));
const AgentDialog = safeLazy(() => import("./sciauto-agent.js").then(m => ({default:m.AgentDialog})));
const ProjectSettings = safeLazy(() => import("./sciauto-subagents.js").then(m => ({default:m.ProjectSettings})));
const SideChatDrawer = safeLazy(() => import("./sciauto-side-chat.js").then(m => ({default:m.SideChatDrawer})));
const ProcessMonitorModal = safeLazy(() => import("./sciauto-process-monitor.js").then(m => ({default:m.ProcessMonitorModal})));
const TerminalDrawer = safeLazy(() => import("./sciauto-terminal-drawer.js").then(m => ({default:m.TerminalDrawer})));
const MemberPicker = safeLazy(() => import("./sciauto-member-picker.js").then(m => ({default:m.MemberPicker})));
const Laboratory = safeLazy(() => import("./sciauto-lab.js").then(m => ({default:m.Laboratory})));
const Images = safeLazy(() => import("./sciauto-images.js").then(m => ({default:m.Images})));
const ProjectNotebook = safeLazy(() => import("./sciauto-notebook.js").then(m => ({default:m.ProjectNotebook})));
const MissionAndAutomationsHub = safeLazy(() => import("./sciauto-mission-and-automations.js").then(m => ({default:m.MissionAndAutomationsHub})));
const MemoStudioWorkspace = safeMemo(StudioWorkspace);
const CollapsibleThinkingCard = proseCraftMod.CollapsibleThinkingCard || null;
const LiveExecutionHud = hudMod.LiveExecutionHud || null;
const humanizeToolName = hudMod.humanizeToolName || ((n, f) => f || n || "读取工程信息");
const MermaidDiagramCard = genArtMod.MermaidDiagramCard || null;
const CarouselCard = genArtMod.CarouselCard || null;
const SandboxedGenerativeWidget = genArtMod.SandboxedGenerativeWidget || null;
const ArtifactInlineCard = genArtMod.ArtifactInlineCard || null;
const extractTurnArtifacts = genArtMod.extractTurnArtifacts || (() => []);
const ShieldCheckIcon = iconsMod.ShieldCheckSvg || (() => null);
function ProcessMonitorTrigger({onClick}){
  return h(Button,{type:"button",variant:"ghost",size:"sm","data-process-monitor-trigger":"true","aria-label":"后台进程与环境体检 (/doctor)","data-sciauto-tip":"查看 7 类后台进程池与 /doctor 环境健康体检",onClick,className:"h-7 gap-1.5 rounded-full px-2.5 text-xs font-medium"},
    h(ShieldCheckIcon,{className:"size-3.5 shrink-0 text-teal-500"}),
    h("span",{className:"max-md:hidden"},"进程与体检"));
}

function RouteStatus({failure, retry}) {
  return h("div",{className:"p-6",role:failure?"alert":"status","data-sciauto-route-state":failure?"error":"loading"},
    failure || "正在加载工作区…",
    failure && h("button",{type:"button",className:"ml-3 underline",onClick:retry},"重试"));
}

class ViewBoundary extends React.Component {
  state = {failed:false};
  static getDerivedStateFromError() { return {failed:true}; }
  componentDidCatch(error, info) {
    console.error("SCIAuto view error", error?.name, error?.message, info?.componentStack);
  }
  render() {
    return this.state.failed
      ? h(RouteStatus,{failure:"工作台界面加载失败。",retry:()=>location.reload()})
      : this.props.children;
  }
}

const desktopEvents=new BroadcastChannel("sciauto-desktop");
const entryURL=new URL(location.href);
if(entryURL.searchParams.has("desktop")){
  sessionStorage.setItem("sciauto.desktop",entryURL.searchParams.get("desktop"));
  entryURL.searchParams.delete("desktop");
  history.replaceState(history.state,"",entryURL.pathname+entryURL.search+entryURL.hash);
}
const trayKey=sessionStorage.getItem("sciauto.desktop");
const launchKey = location.hash.slice(1);
if (launchKey) {
  sessionStorage.setItem("sciauto.window", launchKey);
  history.replaceState(history.state, "", location.pathname+location.search);
}
let conversationReads=new Map();
function orderedConversation(scope, read){
  const epoch=conversationReads,key=JSON.stringify([scope.project,scope.chat]);
  const entry={};
  epoch.set(key,entry);
  entry.result=Promise.resolve().then(read).then(value=>settle(value),error=>settle(undefined,error));
  function settle(value,error){
    if(epoch!==conversationReads)throw new DOMException("会话已切换","AbortError");
    const latest=epoch.get(key);
    if(!latest)throw new DOMException("会话已刷新","AbortError");
    if(latest!==entry)return latest.result;
    if(error)throw error;
    return value;
  }
  return entry.result;
}
function request(action, data = {}, signal) {
  return action==="conversation"?orderedConversation(data,()=>fetchAction(action,data,signal)):fetchAction(action,data,signal);
}
async function fetchAction(action, data, signal) {
  if(["start-task","start-home-turn","send-turn","send"].includes(action))await flushInstructions(request,data.project,data.chat);
  const response = await fetch("/local/" + action, {
    method: "POST",
    cache: "no-store",
    signal,
    headers: {
      "Content-Type": "application/json",
      Authorization:
        "Bearer " + (sessionStorage.getItem("sciauto.window") || ""),
    },
    body: JSON.stringify(data),
  });
  if(response.ok && ["host-download","host-office-pdf"].includes(action)){
    const filename=response.headers.get("Content-Disposition").split("filename*=UTF-8''")[1];
    return {name:decodeURIComponent(filename),blob:await response.blob()};
  }
  const result = await response.json().catch(error=>{throw Object.assign(error,{status:response.status});});
  if (!response.ok) throw Object.assign(new Error(result.error || "本机操作失败"),{status:response.status,code:result.code});
  return result;
}
const projectURL = (id) => "/project/" + id;
const chatURL = (project, id) => projectURL(project) + "/chat/" + id;
const chatName = chat => chat.title || "未命名任务";
function route() {
  const [, , project, , chat] = location.pathname.split("/");
  return location.pathname.startsWith("/project/") ? {project,chat} : {page:location.pathname === "/" ? "/chat" : location.pathname,
    featureProject:new URLSearchParams(location.search).get("project")};
}
function go(url,state=null) {
  if(location.pathname+location.search===url)return;
  history.pushState(state, "", url);
  window.dispatchEvent(new PopStateEvent("popstate"));
}
function HostReceipt({project}){
  const opened=history.state?.hostWorker;
  if(opened?.project!==project.id)return null;
  const result=opened.worker;
  const label=result.state==="verified"?"从主机页打开时，受限 Worker 已读取 "+result.version+"，进程已退出。":"从主机页打开时，已切换为本机直读工作模式。";
  return h("p",{role:"status","data-worker":result.state,className:"mb-3 text-sm text-muted-foreground"},label);
}
function Sessions({ project, create }) {
  const [rawScope,select]=React.useState("all"),[query,search]=React.useState("");
  const scope=rawScope==="attention"?"attention":"all";
  const shown=project.chats.filter(chat=>(scope!=="attention"||chat.active||chat.unread)&&chat.title.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()));
  return h(
    "section",
    { className: "mt-10" },
    h(HostReceipt,{project}),
    h(
      "header",
      { className: "flex min-h-8 flex-wrap items-center gap-2.5" },
      h("h2", { className: "text-sm font-medium" }, "任务"),
      h(ProjectNotebook,{key:project.id,project:project.id,request}),
      !!project.chats.length && h("div",{className:"flex flex-wrap items-center gap-1"},
        [["all","全部"],["attention","需关注"]].map(([id,label])=>h(Button,{key:id,variant:scope===id?"secondary":"ghost",size:"sm","aria-pressed":scope===id,onClick:()=>select(id)},label)),
        h("input",{"aria-label":"搜索项目任务",placeholder:"搜索任务",value:query,onChange:e=>search(e.target.value),className:"rounded-xl border bg-background px-2.5 py-1 text-sm"})),
      project.role !== "reader" &&
        h(
          Button,
          { variant: "ghost", size: "sm", "aria-label": "新建会话", "data-sciauto-tip": "新建研究会话", className: "h-7 gap-1 rounded-full px-2.5 text-xs", onClick: create },
          h(PlusSvg, { className: "size-3.5" }),
          h("span", null, "新建"),
        ),
    ),
    shown.length
      ? h(
          "ul",
          { className: "-mx-3 mt-3 flex flex-col" },
          shown.map((c) =>
            h(
              "li",
              { key: c.id, className: "group/task relative" },
              h(
                Button,
                {
                  variant: "ghost",
                  className:
                    "h-10 w-full justify-start gap-2.5 rounded-full px-3 font-normal",
                  onClick: () => go(chatURL(project.id, c.id)),
                },
                chatName(c),
              ),
            ),
          ),
        )
      : h(
          "p",
          {
            className:
              "mt-3 rounded-2xl border border-dashed px-6 py-10 text-center text-sm text-muted-foreground",
          },
          project.chats.length?"没有匹配的任务":"暂无会话",
        ),
  );
}
function restoreScroll(scroller,anchor){
  const el=scroller.current?.scrollRef.current;
  if(!el || !anchor.current)return;
  el.scrollTop=anchor.current.top+el.scrollHeight-anchor.current.height;
  anchor.current=null;
}
function useHistoryWindow(session){
  const [count,expand]=React.useState(36),scroller=React.useRef(null),anchor=React.useRef(null);
  const start=Math.max(0,session.messages.length-count);
  React.useEffect(()=>{
    const api=scroller.current,el=api?.scrollRef.current;
    if(!el || !start)return;
    const load=()=>{
      if(el.scrollTop>32 || anchor.current)return;
      anchor.current={height:el.scrollHeight,top:el.scrollTop};
      api.stopScroll();
      expand(old=>old+36);
    };
    el.addEventListener("scroll",load);
    return ()=>el.removeEventListener("scroll",load);
  },[start]);
  React.useLayoutEffect(()=>restoreScroll(scroller,anchor),[count]);
  return {scroller,start};
}
function ForkTurn({session,turn}){
  const intent=React.useRef(null),[busy,setBusy]=React.useState(false),[error,fail]=React.useState("");
  async function fork(){
    intent.current??=crypto.randomUUID().replaceAll("-","");
    setBusy(true);fail("");
    try{
      const branch=await request("fork-turn",{project:session.project,chat:session.id,intent:intent.current,turn});
      go(chatURL(branch.project,branch.id));
    }catch(problem){fail(problem.message);}
    finally{setBusy(false);}
  }
  return h(React.Fragment,null,h(Button,{type:"button",size:"icon-sm",variant:"ghost","aria-label":"从此轮分叉","data-sciauto-tip":"从此轮回复分叉新会话",className:"size-7 rounded-full p-0",disabled:busy,onClick:fork},h(GitForkSvg,{className:"size-3.5"})),
    error&&h("span",{role:"alert"},error));
}
function NotebookTool({tool,project,chat,job,open,openStudio}){
  const data=JSON.parse(tool.value),[error,fail]=React.useState("");
  async function load(download){
    try{
      const file=await request("research-notebook",{project,chat,job,name:data.notebook});
      if(!download){open({id:job+"-"+file.name,name:file.name,label:file.name,icon:FileIcon,text:file.content});return;}
      await downloadFile(file.name,new Blob([file.content],{type:"application/x-ipynb+json"}));
    }catch(problem){fail(problem.message);}
  }
  return h(ToolCard,{icon:FileIcon,label:"科研 Notebook"},
    h("p",null,`行数 ${data.rows}，合计 ${data.sum}，均值 ${data.mean}`),
    h("div",{className:"mt-1.5 flex flex-wrap gap-1.5"},
      h(Button,{size:"sm",variant:"outline",onClick:()=>openStudio?openStudio({kind:"notebook",subview:"cells"}):load(false)},"在右侧工作区打开"),
      h(Button,{size:"sm",variant:"ghost",onClick:()=>load(false)},"预览源码"),
      h(Button,{size:"sm",variant:"ghost",onClick:()=>load(true)},"下载 Notebook")),
    error&&h("p",{role:"alert"},error));
}
const agentTools={sciauto_send_artifact:"发送版本产物",sciauto_open_artifact:"打开收到的版本",sciauto_artifact_feedback:"发送版本反馈"};
const r7ToolLabels={
  sciauto_list_files:"浏览工程目录",
  sciauto_read_file:"读取工程文件",
  sciauto_write_file:"写入工程文件",
  sciauto_edit_file:"编辑工程文件",
  sciauto_run_python:"执行 Python 科研分析",
  sciauto_run_r:"执行 R 统计计算",
  sciauto_run_command:"执行受控终端命令",
  sciauto_notebook_cell:"运行 Notebook 单元",
  sciauto_literature_search:"多源文献检索",
  sciauto_literature_read:"读取开放获取文献原文",
  sciauto_cli_factory:"科研 CLI",
  bound_scientific_cli:"工程绑定的科研 CLI",
  sciauto_compile_manuscript:"编译学术文稿 (PDF)",
  sciauto_delegate_subagent:"委派主从子智能体",
  sciauto_delegate_parallel:"并发执行异构只读评审/子智能体",
  sciauto_harness_manage:"管理 SCIAutoHarness 分层计划与审批",
  sciauto_persistent_notebook_cell:"运行持久 Jupyter 内核单元与 Widget",
  sciauto_excel_precision_audit:"Excel IEEE-754 全精度与公式核查",
  sciauto_drawio_diagram:"生成可编辑 draw.io 科研架构/路线图",
  sciauto_panel_redraw:"双面板/框选批注代码驱动重绘",
  sciauto_idea_challenger:"选题近邻查重、独立反证与 MVE 设计",
  sciauto_specialist_review:"科研专家并行审查",
  sciauto_export_repro_bundle:"导出并校验 evidence.v2.zip 复现包",
  sciauto_rigor_repro_audit:"生成仓库复现/探索审计包 (repro_outputs)",
  sciauto_literature_ingest:"文献去重入库 ResearchDesk 与引文对齐",
  sciauto_verify_references:"逐条核验参考文献与 DOI 真伪",
  sciauto_humanize_prose:"学术文本自然化润色（锁定数值引文）",
  sciauto_export_ppt:"导出对象级可编辑学术汇报课件 (.pptx)",
  sciauto_export_patent:"导出中国发明专利技术交底书 (.docx)",
  sciauto_zotero_sync:"联动本机 Zotero 文献库检索与导出",
  sciauto_peer_review_response:"生成审稿意见逐点回复函 (nature-response)",
  sciauto_publication_figure_kit:"数模/Nature 图表模板与排版字数审计",
  sciauto_biomed_registry_query:"受控检索 PubMed/ClinicalTrials/bioRxiv/openFDA",
  sciauto_paper2agent:"Paper2Agent 论文与代码转工具工坊",
  sciauto_quality_gate:"UB-mode 代码质量门（CRAP/重复度/种子）",
  sciauto_plan_update:"更新当前会话研究计划",
  sciauto_memory_store:"写入双轨受监督科研记忆",
  sciauto_memory_recall:"检索工程语义记忆与只读 RufloCodex 经验",
  sciauto_handoff_pack:"生成跨会话科研交接单",
  sciauto_slurm_job:"Slurm 集群门禁预检与断点续训作业",
  sciauto_browser_research:"学术网页提取与人机验证安全移交",
  sciauto_activate_toolpack:"按需装载专业科研工具包",
  sciauto_ask_question:"结构化科研决策提问",
  sciauto_search_attachment_chunks:"按需分块检索大附件",
};

function AskQuestionInlineCard({tool,onAnswer,disabled=false}){
  let parsed=null;
  try{parsed=JSON.parse(tool.value);}catch{parsed=null;}
  const questions=Array.isArray(parsed?.questions)?parsed.questions:[];
  const [picks,setPicks]=React.useState({});
  if(!questions.length)return h("pre",{className:"whitespace-pre-wrap text-xs"},tool.value);
  function toggleOpt(qid,opt,multi){
    setPicks(prev=>{
      const cur=prev[qid]||[];
      if(!multi)return {...prev,[qid]:[opt]};
      return {...prev,[qid]:cur.includes(opt)?cur.filter(x=>x!==opt):[...cur,opt]};
    });
  }
  const complete=questions.every(q=>picks[q.id]?.length);
  function submitChoices(){if(complete&&onAnswer)onAnswer(picks);}
  return h("div",{"data-ask-question-card":"true",className:"space-y-2.5 rounded-xl border border-border/60 bg-background/80 p-3 text-xs"},
    questions.map(q=>h("div",{key:q.id,className:"space-y-1.5"},
      h("strong",{className:"block font-medium text-foreground"},q.question+(q.isMultiSelect?"（可多选）":"")),
      h("div",{className:"flex flex-wrap gap-1.5"},
        (q.options||[]).map(opt=>{
          const selected=(picks[q.id]||[]).includes(opt);
          const isRec=String(opt).startsWith("(Recommended)");
          return h("button",{
            key:opt,
            type:"button",
            "aria-pressed":selected,
            onClick:()=>toggleOpt(q.id,opt,q.isMultiSelect),
            className:selected
              ? "rounded-full border border-teal-500 bg-teal-500/15 px-2.5 py-1 text-xs font-medium text-teal-700 dark:text-teal-300"
              : (isRec?"rounded-full border border-amber-500/40 bg-amber-500/10 px-2.5 py-1 text-xs text-foreground":"rounded-full border bg-card px-2.5 py-1 text-xs text-muted-foreground hover:text-foreground"),
          },opt);
        })))),
    onAnswer&&h("div",{className:"flex justify-end pt-1"},
      h(Button,{type:"button",size:"sm",variant:"secondary",disabled:disabled||!complete,onClick:submitChoices,className:"h-7 rounded-full px-3 text-xs"},"提交所选答案")));
}

function PlanProceedInlineCard({onProceed,onRevise}){
  return h("div",{"data-plan-proceed-card":"true",className:"mt-2 flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs"},
    h("span",{className:"font-medium text-foreground"},"只读规划方案已生成（未修改任何工程文件）"),
    h("div",{className:"flex items-center gap-1.5"},
      h(Button,{type:"button",size:"sm",variant:"secondary","aria-label":"批准并执行计划 (Proceed)",onClick:onProceed,className:"h-7 rounded-full px-3 text-xs"},"批准并执行 (Proceed)"),
      h(Button,{type:"button",size:"sm",variant:"outline","aria-label":"补充修订意见",onClick:onRevise,className:"h-7 rounded-full px-2.5 text-xs"},"补充修订")));
}

function LiveStepFocusBanner({preview,planSteps=[]}){
  if(!preview||(preview.step==null&&!preview.focus&&!preview.activeTool))return null;
  if(LiveExecutionHud){
    return h(LiveExecutionHud,{preview,planSteps,streaming:true});
  }
  const stepLabel=preview.step!=null?`Step ${preview.step}${preview.maxSteps?`/${preview.maxSteps}`:""}`:"流式执行中";
  const focusLabel=humanizeToolName(preview.activeTool,preview.focus)||"正在汇总工具观测与推理结果…";
  return h("div",{"data-live-step-focus":"true",role:"status",className:"flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-sky-500/35 bg-sky-500/10 px-3 py-1.5 text-xs"},
    h("div",{className:"flex min-w-0 items-center gap-2"},
      h("span",{className:"rounded-full bg-sky-500/20 px-2 py-0.5 font-mono text-[11px] font-semibold text-sky-700 dark:text-sky-300 tabular-nums"},stepLabel),
      h("span",{className:"truncate font-medium text-foreground"},focusLabel)),
    preview.elapsedMs!=null&&h("span",{className:"font-mono text-[11px] text-muted-foreground tabular-nums"},`${(Number(preview.elapsedMs)/1000).toFixed(1)}s`));
}
function AgentMessages({rows}){
  if(!rows?.length)return null;
  return h("details",{"aria-label":"代理消息与产物",className:"my-1 text-sm"},
    h("summary",null,`代理消息与产物（${rows.length}）`),
    rows.map(row=>h("div",{key:row.event,"data-agent-event":row.event,"data-version":row.version,className:"my-2 break-all"},
      h("strong",null,agentTools[row.kind]+" · "+row.name),
      h("p",null,row.senderName+" → "+row.recipientName),h("p",null,"版本 "+row.version.slice(0,8)),row.note&&h("p",null,row.note))));
}
function FullToolOutputDetails({rawLength,parsed}){
  const [expanded,setExpanded]=React.useState(false);
  return h("details",{"data-full-tool-output":"true",className:"pt-0.5 text-[11px] text-muted-foreground",onToggle:e=>setExpanded(Boolean(e.currentTarget?.open))},
    h("summary",{className:"cursor-pointer select-none underline hover:text-foreground"},`展开完整输出记录（${rawLength} 字符）`),
    expanded&&h("pre",{className:"mt-1 max-h-96 overflow-auto whitespace-pre-wrap rounded-lg border bg-background/80 p-2 font-mono text-[11px] text-foreground"},JSON.stringify(parsed,null,2)));
}
function summarizeR7Tool(tool,project,openStudio,uiDescriptor=null){
  const rawStr=String(tool.value??"");
  let parsed=null;
  try{parsed=JSON.parse(tool.value);}catch{parsed=null;}
  if(!parsed||typeof parsed!=="object"){
    return h("div",{className:"space-y-1.5 text-xs"},
      h("pre",{className:"max-h-56 overflow-auto whitespace-pre-wrap font-mono text-xs"},rawStr.length>1400?rawStr.slice(0,1400)+"…":rawStr),
      uiDescriptor?.studioTab&&openStudio&&h(Button,{onClick:()=>openStudio({kind:"tool",toolName:tool.name,uiDescriptor})},"在右侧查看"),
      rawStr.length>1400&&h("details",{className:"text-[11px] text-muted-foreground"},
        h("summary",{className:"cursor-pointer underline"},"查看完整输出（"+rawStr.length+" 字符）"),
        h("pre",{className:"mt-1 max-h-96 overflow-auto whitespace-pre-wrap rounded-lg border bg-background/80 p-2 font-mono text-[11px]"},rawStr)));
  }
  const actions=[];
  if (["sciauto_cli_factory","bound_scientific_cli"].includes(tool.name) && parsed.ok && !parsed.actionId && !parsed.schemas) {
    actions.push(h("p",{key:"cli-preview"},"包装器预览 · 尚无执行回执"));
  }
  if(tool.name==="sciauto_activate_toolpack"){
    const pack=parsed.activatedPack||parsed.pack||(Array.isArray(parsed.packs)?parsed.packs.join("、"):"");
    actions.push(h("p",{key:"tp-sum"},`已按需挂载工具包：${pack||"专业工具集"}${parsed.addedTools?.length?`（新增 ${parsed.addedTools.length} 项工具）`:""}`));
    if(openStudio){
      actions.push(h(Button,{key:"tp-open",size:"sm",variant:"outline","aria-label":"在脉络栏查看工具状态",className:"h-7 gap-1 rounded-full px-2.5 text-xs",onClick:()=>openStudio({kind:"context",toolName:tool.name})},h("span",null,"查看脉络")));
    }
  }
  if(uiDescriptor?.studioTab&&openStudio&&!["sciauto_plan_update","sciauto_compile_manuscript","sciauto_run_python","sciauto_run_r","sciauto_notebook_cell","sciauto_write_file","sciauto_edit_file","sciauto_activate_toolpack"].includes(tool.name)){
    actions.push(h(Button,{key:"desc-open",size:"sm",variant:"outline",className:"h-7 gap-1 rounded-full px-2.5 text-xs",onClick:()=>openStudio({kind:"tool",toolName:tool.name,path:parsed.path,uiDescriptor})},h("span",null,"在右侧查看")));
  }
  if(tool.name==="sciauto_quality_gate"&&parsed.scan){
    const t=parsed.unitTests;
    actions.push(h("p",{key:"ub-run"},"扫描 "+parsed.scan.scannedFiles+"/"+parsed.scan.eligibleFiles+
      " 个文件 · "+(t?"执行 "+(t.executed??"未知")+"，通过 "+(t.passedCount??"未知")+"，跳过 "+(t.skipped??"未知"):"未运行测试")+
      " · "+(parsed.passedGate?"已通过":"未通过验收")));
  }
  if(tool.name==="sciauto_plan_update"&&parsed.plan){
    const sum=parsed.plan.summary||{total:0,completed:0};
    actions.push(h("p",{key:"plan-sum"},`计划「${parsed.plan.title||"当前会话研究计划"}」· 已完成 ${sum.completed||0}/${sum.total||0} 步（r${parsed.plan.revision||1}）`));
    if(openStudio){
      actions.push(h(Button,{key:"plan-open",size:"sm",variant:"outline","aria-label":"在脉络栏查看计划",className:"h-7 gap-1 rounded-full px-2.5 text-xs",onClick:()=>openStudio({kind:"context",section:"plan"})},h("span",null,"在脉络栏查看")));
    }
  }
  if(tool.name==="sciauto_compile_manuscript"&&openStudio){
    actions.push(h(Button,{key:"ms",size:"sm",variant:"outline","aria-label":"在右侧打开文稿与 PDF","data-sciauto-tip":"在右侧打开文稿与 PDF",className:"h-7 gap-1 rounded-full px-2.5 text-xs",onClick:()=>openStudio({kind:"manuscript",toolName:tool.name,path:parsed.path})},h(BookSvg,{className:"size-3.5"}),h("span",null,"文稿")));
  }else if(["sciauto_run_python","sciauto_run_r","sciauto_notebook_cell"].includes(tool.name)&&openStudio){
    actions.push(h(Button,{key:"nb",size:"sm",variant:"outline","aria-label":"在右侧查看 Notebook","data-sciauto-tip":"在右侧查看 Notebook",className:"h-7 gap-1 rounded-full px-2.5 text-xs",onClick:()=>openStudio({kind:"notebook",toolName:tool.name})},h(TerminalSvg,{className:"size-3.5"}),h("span",null,"Notebook")));
    if(parsed.figures?.length){
      actions.push(h(Button,{key:"fig",size:"sm",variant:"outline","aria-label":"打开生成图件","data-sciauto-tip":"打开生成图件",className:"h-7 gap-1 rounded-full px-2.5 text-xs",onClick:()=>openStudio({kind:"figure",figureId:parsed.figures[0].id})},h(ChartSvg,{className:"size-3.5"}),h("span",null,"图件")));
    }
  }else if(["sciauto_write_file","sciauto_edit_file"].includes(tool.name)&&openStudio){
    actions.push(h(Button,{key:"chg",size:"sm",variant:"outline","aria-label":"在右侧核对文件变更","data-sciauto-tip":"在右侧核对文件变更",className:"h-7 gap-1 rounded-full px-2.5 text-xs",onClick:()=>openStudio({kind:"file-change",path:parsed.path})},h(DiffSvg,{className:"size-3.5"}),h("span",null,"变更")));
  }else if(tool.name==="sciauto_delegate_subagent"){
    const childChat=parsed.chat||parsed.delegateId;
    const childProj=parsed.project||project;
    if(childProj&&childChat){
      actions.push(h(Button,{key:"sub",size:"sm",variant:"outline","aria-label":"打开子会话","data-sciauto-tip":"打开委派子会话",className:"h-7 gap-1 rounded-full px-2.5 text-xs",onClick:()=>go(chatURL(childProj,childChat))},h(ExternalSvg,{className:"size-3.5"}),h("span",null,"子会话")));
    }
  }
  if(parsed.output && parsed.actionId && parsed.status==="verified" && openStudio)
    actions.push(h(Button,{key:"artifact",size:"sm",variant:"outline",onClick:()=>openStudio({kind:"manuscript",path:parsed.output})},"打开本次产物"));
  const summaryLines=[];
  if(parsed.path)summaryLines.push("路径："+parsed.path);
  if(parsed.pdfPath)summaryLines.push(`输出 PDF：${parsed.pdfPath}（${(parsed.kind||"").toUpperCase()}）`);
  else if(parsed.engine&&parsed.rev!=null)summaryLines.push(`引擎：${parsed.engine} · 版本 v${parsed.rev}`);
  if(Array.isArray(parsed.papers))summaryLines.push(`检出 ${parsed.papers.length} 篇文献`+(parsed.query?`（${parsed.query}）`:""));
  const fileList=parsed.items||parsed.entries;
  if(Array.isArray(fileList))summaryLines.push(`共 ${fileList.length} 项文件或目录`);
  if(parsed.role&&parsed.summary)summaryLines.push(`[${parsed.role}] ${String(parsed.summary).slice(0,360)}`);
  if(parsed.actionId) {
    summaryLines.push("操作 "+parsed.actionId+" · "+parsed.status);
    if(parsed.producer) summaryLines.push("执行角色 "+parsed.producer.role+" · "+parsed.producer.image);
    if(parsed.output) summaryLines.push("产物 "+parsed.output+" · "+parsed.pages+" 页 · SHA-256 "+parsed.sha256);
  }
  if(parsed.stdout)summaryLines.push(String(parsed.stdout).trim().slice(0,480));
  if(parsed.error)summaryLines.push("错误："+(typeof parsed.error==="string"?parsed.error:JSON.stringify(parsed.error)));
  return h("div",{className:"space-y-1.5 text-xs"},
    summaryLines.length?summaryLines.map((line,idx)=>h("p",{key:idx,className:"whitespace-pre-wrap font-mono"},line)):
      h("pre",{className:"max-h-48 overflow-auto whitespace-pre-wrap font-mono"},JSON.stringify(parsed,null,2)),
    rawStr.length>480&&h(FullToolOutputDetails,{rawLength:rawStr.length,parsed}),
    actions.length>0&&h("div",{className:"flex flex-wrap gap-1.5 pt-1"},actions));
}
export function TurnTool({tool,project,chat,job,open,openStudio,toolDescriptors,onInsertPrompt}){
  const desc=tool?.uiDescriptor||toolDescriptors?.[tool?.name]||Object.entries(toolDescriptors||{}).find(([key])=>key.endsWith("*")&&tool?.name?.startsWith(key.slice(0,-1)))?.[1]||null;
  if(tool.name==="sciauto_ask_question")return h(ToolCard,{icon:FileIcon,label:r7ToolLabels.sciauto_ask_question},h(AskQuestionInlineCard,{tool,onInsertPrompt}));
  if(agentTools[tool.name])return h(ToolCard,{icon:FileIcon,label:agentTools[tool.name]},h("pre",{className:"whitespace-pre-wrap text-xs"},tool.value));
  if(tool.name==="sciauto_column_notebook")return h(NotebookTool,{tool,project,chat,job,open,openStudio});
  if(tool.name==="sciauto_mcp_summary")return h(ToolCard,{icon:FileIcon,label:"本机科研连接器"},h("pre",{className:"whitespace-pre-wrap text-xs"},tool.value));
  if(tool.name==="sciauto_read_attachment")return h(ToolCard,{icon:FileIcon,label:"读取所选附件"},h("pre",{className:"whitespace-pre-wrap text-xs"},tool.value));
  if(tool.name==="sciauto_csv_summary"){
    const result=JSON.parse(tool.value);
    const show=(id,name,detail)=>open({id:result.figure+"-"+id,name,label:name,icon:FileIcon,...detail});
    return h(ToolCard,{icon:FileIcon,label:"CSV 列统计"},
      h("p",null,result.attachment+" · "+result.column),
      h("p",null,`行数 ${result.rows}，合计 ${result.sum}，均值 ${result.mean}，范围 ${result.min} 至 ${result.max}`),
      h("div",{className:"mt-1 flex flex-wrap gap-1.5"},
        h(Button,{size:"sm",variant:"outline",onClick:()=>openStudio?openStudio({kind:"figure",figureId:result.figure}):show("plot","行序点图.svg",{project,figure:result.figure})},"打开图表"),
        h(Button,{size:"sm",variant:"outline",onClick:()=>show("data","统计结果.json",{text:JSON.stringify(result,null,2)})},"查看计算记录")));
  }
  if(r7ToolLabels[tool.name]||desc)return h(ToolCard,{icon:FileIcon,label:r7ToolLabels[tool.name]||humanizeToolName(tool.name,desc?.label)},summarizeR7Tool(tool,project,openStudio,desc));
  if(String(tool.name||"").startsWith("mcp__"))return h(ToolCard,{icon:FileIcon,label:`动态 MCP 工具 · ${tool.name.slice(5).replace("__"," / ")}`},summarizeR7Tool(tool,project,openStudio,{studioTab:"changes",subview:"preview"}));
  if(String(tool.name||"").startsWith("p2a_"))return h(ToolCard,{icon:FileIcon,label:`Paper2Agent 工具 · ${tool.name.slice(4).replaceAll("_"," ")}`},summarizeR7Tool(tool,project,openStudio,{studioTab:"harness"}));
  return h(ToolCard,{icon:FileIcon,label:humanizeToolName(tool.name)},h("pre",{className:"whitespace-pre-wrap text-xs"},tool.value));
}
function MessageActions({partial,role,last,content,createdAt,branch}){
  if(partial)return null;
  return h(Actions,{text:content,role,createdAt,visibility:last?"always":"hover",
    end:branch,className:role==="user"?"justify-end":undefined});
}
function TurnGenerativeExtras({msg,session,openStudio}){
  if(msg.role==="user"||!msg.content)return null;
  const text=String(msg.content||"");
  const curTheme=typeof document!=="undefined"&&document.documentElement?.classList?.contains("light")?"light":"dark";
  const carousels=[];
  const carouselRe=/````carousel([^\n]*)\n([\s\S]*?)````/gi;
  let cm;
  while((cm=carouselRe.exec(text))!==null){
    const tm=(cm[1]||"").match(/(?:title|name)=["']([^"']+)["']/i);
    const slides=cm[2].split(/<!--\s*slide\s*-->/i).map(s=>s.trim()).filter(Boolean);
    if(slides.length)carousels.push({title:tm?.[1]||"多帧实验对照",slides});
  }
  const mermaids=[];
  const widgets=[];
  const widgetAliases=new Set(["generative-ui","genui","generative_ui","html-widget","sciauto-ui"]);
  const fenceRe=/```(generative-ui|genui|generative_ui|html-widget|sciauto-ui|html|mermaid)([^\n]*)\n([\s\S]*?)```/gi;
  let fm;
  while((fm=fenceRe.exec(text))!==null){
    const lang=fm[1].toLowerCase();
    const tm=(fm[2]||"").match(/(?:title|name|path)=["']([^"']+)["']/i);
    const body=fm[3].trim();
    if(!body)continue;
    if(lang==="mermaid"){
      mermaids.push({title:tm?.[1]||"科研架构流程图",code:body});
    }else if(widgetAliases.has(lang)||(lang==="html"&&(tm||/<(div|canvas|svg|input|button|script|style)\b/i.test(body)))){
      widgets.push({title:tm?.[1]||"交互式科研小组件",html:body});
    }
  }
  const allArts=extractTurnArtifacts(session?.messages||[msg]);
  const msgArts=msg.turn?allArts.filter(a=>a.versions?.some(v=>v.turn===msg.turn)):extractTurnArtifacts([msg]);
  if(!carousels.length&&!mermaids.length&&!widgets.length&&!msgArts.length)return null;
  const openArt=(art)=>openStudio?.({kind:"artifact",artifact:allArts.find(a=>a.id===art?.id)||art});
  return h("div",{className:"mt-2 space-y-2"},
    carousels.map((c,i)=>CarouselCard&&h(CarouselCard,{key:"car-"+i,title:c.title,slides:c.slides})),
    mermaids.map((m,i)=>MermaidDiagramCard&&h(MermaidDiagramCard,{key:"mmd-"+i,title:m.title,code:m.code,onOpenArtifact:openStudio?openArt:null})),
    widgets.map((w,i)=>SandboxedGenerativeWidget&&h(SandboxedGenerativeWidget,{key:"wid-"+i,title:w.title,html:w.html,theme:curTheme,onOpenArtifact:openStudio?openArt:null})),
    openStudio&&msgArts.map((a,i)=>ArtifactInlineCard&&h(ArtifactInlineCard,{key:"art-"+i,artifact:a,onOpen:openArt})));
}

function stripMountedGenerativeFences(rawText=""){
  return String(rawText||"")
    .replace(/````carousel[^\n]*\n[\s\S]*?````/gi,"")
    .replace(/```(?:generative-ui|genui|generative_ui|html-widget|sciauto-ui|mermaid)[^\n]*\n[\s\S]*?```/gi,"")
    .replace(/\n{3,}/g,"\n\n")
    .trim();
}

function MessageRow({msg,project,chat,session,open,openStudio,last,partial,position,branch,onProceedPlan,onInsertPrompt}){
  const user=msg.role==="user";
  const decision=!user&&!partial&&last&&onProceedPlan&&msg.turn===session?.turnDecision?.sourceJob?session.turnDecision:null;
  const showPlanProceed=decision?.kind==="proceed";
  const replyText=!user&&!partial?stripMountedGenerativeFences(msg.content):msg.content;
  return h("article",{"data-role":msg.role,"data-state":partial?"streaming":"committed",className:"group min-w-0"},
    !user&&msg.thinking&&(CollapsibleThinkingCard
      ? h(CollapsibleThinkingCard,{thinking:msg.thinking,elapsedMs:msg.elapsedMs,streaming:Boolean(partial)})
      : h("details",{"data-thinking-block":"true",className:"text-xs text-muted-foreground"},
          h("summary",{className:"font-medium"},"推理思考过程"),
          h("pre",{className:"mt-1 max-h-48 overflow-auto whitespace-pre-wrap font-mono text-[11px] leading-relaxed"},msg.thinking))),
    (user||replyText)&&h("div",{className:user?"ml-auto w-fit max-w-full rounded-2xl bg-muted px-4 py-2 whitespace-pre-wrap":"min-w-0"},
      user?msg.content:h(Reply,{text:replyText,streaming:partial})),
    !user&&!partial&&h(TurnGenerativeExtras,{msg,session,openStudio}),
    decision?.kind==="answer"&&h(AskQuestionInlineCard,{key:decision.digest,tool:{value:JSON.stringify(decision)},onAnswer:answers=>onProceedPlan(decision,answers)}),
    showPlanProceed&&h(PlanProceedInlineCard,{onProceed:()=>onProceedPlan(decision),onRevise:()=>onInsertPrompt?.("针对上述规划方案，请补充修订：")}),
    !user&&openStudio&&String(msg.content||"").includes("右栏「驾驭与契约」")&&h(Button,{type:"button",size:"sm",variant:"outline","aria-label":"审阅科研契约",onClick:()=>openStudio({kind:"harness"})},"审阅科研契约"),
    msg.files?.length>0&&h("div",{className:"mt-1.5 flex flex-wrap justify-end gap-1.5"},
      msg.files.map((file,i)=>h(Button,{key:i,variant:"outline",size:"sm","data-sciauto-tip":`预览附件 ${file.name}`,className:"h-7 gap-1.5 rounded-full px-2.5 text-xs",
        onClick:()=>{
          if(/\.(tex|typ|bib)$/i.test(file.name||"")&&openStudio){openStudio({kind:"attachment",name:file.name});return;}
          if(/\.ipynb$/i.test(file.name||"")&&openStudio){openStudio({kind:"attachment",name:file.name});return;}
          open({...file,project,path:file.stagedPath||file.path||file.name,id:position+"-"+i,label:file.name,icon:FileIcon});
        }},h(AttachmentFormatIcon,{name:file.name}),h("span",null,file.name)))),
    h(CompactSources,{instructionSources:msg.instructionSources,skillSources:msg.skillSources,toolLoad:msg.toolLoad,memorySources:msg.memorySources}),
    msg.tool && h(MemoTurnTool,{toolDescriptors:session?.toolDescriptors,tool:msg.tool,project,open,openStudio,onInsertPrompt}),
    msg.tools?.map((tool,index)=>h(MemoTurnTool,{key:index,toolDescriptors:session?.toolDescriptors,tool,project,chat,job:msg.turn,open,openStudio,onInsertPrompt})),
    h(MessageActions,{partial,last,role:msg.role,content:msg.content,createdAt:msg.createdAt,branch}));
}
const MemoTurnTool=safeMemo(TurnTool);
const MemoMessageRow=safeMemo(MessageRow);
function CompactHistory({session,open}){
  const info=session.compaction;
  if(!info)return null;
  const originals=new Map(session.messages.map((msg,i)=>[msg.turn,i]));
  function source(turn,index){
    const position=originals.get(turn);
    if(position===undefined)return null;
    const rows=session.messages.slice(Math.max(0,position-1),position+1);
    const text=`在追问中输入 @turn:${turn} 可让模型重读原轮次。\n\n`+JSON.stringify(rows,null,2);
    const label=`压缩前原轮次 ${index+1}`;
    return h(Button,{key:turn,size:"sm",variant:"ghost",onClick:()=>open({id:turn+"-source",name:label,label,icon:FileIcon,text})},label);
  }
  return h("details",{"data-compact":true,className:"text-xs text-muted-foreground"},
    h("summary",null,`已压缩 ${info.turns.length} 轮上下文 · ${info.beforeBytes} → ${info.afterBytes} 字节`),
    info.needsRefresh&&h("p",{role:"status"},"旧版摘要待重新压缩，当前请求读取原始历史。"),
    info.turns.map(source));
}
export function SessionChangesSummary({changes,scope,request,open,openStudio,refresh,writable}){
  const [inlineOpen,setInlineOpen]=React.useState(false);
  if(!Array.isArray(changes)||changes.length===0)return null;
  const total=changes.length;
  const labels={pending:"待审阅",conflict:"冲突，未写入",done:"已应用",unknown:"状态未知"};
  const counts={pending:0,conflict:0,done:0,unknown:0};
  for(const row of changes)counts[Object.hasOwn(counts,row?.status)?row.status:"unknown"]++;
  const previewPaths=changes.slice(0,3).map(r=>r?.path).filter(Boolean);
  const extraCount=Math.max(0,total-previewPaths.length);
  return h("section",{"data-session-changes-summary":"true","aria-label":"本会话文件变更摘要",className:"rounded-xl border border-border/60 bg-muted/20 px-3 py-2 text-xs"},
    h("div",{className:"flex flex-wrap items-center justify-between gap-2"},
      h("div",{className:"flex min-w-0 flex-wrap items-center gap-1.5"},
        h(DiffSvg,{className:"size-3.5 shrink-0 text-muted-foreground"}),
        h("span",{className:"font-medium text-foreground tabular-nums"},`本会话共 ${total} 处文件变更`),
        Object.entries(counts).filter(([,n])=>n>0).map(([key,n])=>
          h("span",{key,"data-change-status":key,className:"rounded-full border px-2 py-0.5 text-xs"},n+" 处"+labels[key])),
        previewPaths.map(p=>h("code",{key:p,className:"max-w-40 truncate rounded bg-background/80 px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground"},p)),
        extraCount>0&&h("span",{className:"text-[11px] text-muted-foreground tabular-nums"},`+${extraCount}`)),
      h("div",{className:"flex shrink-0 items-center gap-1.5"},
        openStudio&&h(Button,{type:"button",size:"sm",variant:"outline","aria-label":"在工作区逐块审阅变更",className:"h-7 gap-1 rounded-full px-2.5 text-xs",onClick:()=>openStudio({kind:"file-change",path:changes[0]?.path})},h(DiffSvg,{className:"size-3.5"}),h("span",null,"在工作区审阅")),
        h(Button,{type:"button",size:"sm",variant:"ghost","aria-expanded":inlineOpen,className:"h-7 rounded-full px-2.5 text-xs text-muted-foreground",onClick:()=>setInlineOpen(v=>!v)},inlineOpen?"收起内联":"展开内联"))),
    inlineOpen&&h("div",{className:"mt-2 space-y-2 border-t border-border/50 pt-2"},
      changes.map(row=>h(FileChangeCard,{key:row.id,row,scope,request,open,refresh,writable}))));
}
function Messages({session,open,openStudio,canFork,refresh,onProceedPlan,onInsertPrompt}){
  const {scroller,start}=useHistoryWindow(session),rows=session.messages.slice(start);
  const streaming=session.preview?[{role:"user",content:session.preview.prompt},{role:"assistant",content:session.preview.text||"",thinking:session.preview.thinking}]:[];
  return h(Conversation,{"data-chat":session.id,contextRef:scroller,className:"@container/chat min-h-0",initial:"instant",resize:"smooth"},
    h(ConversationContent,{scrollClassName:"scroll-fade-y",className:"mx-auto w-full max-w-2xl gap-6 px-4 py-6"},
      rows.map((msg,i)=>h(MemoMessageRow,{key:start+i,position:start+i,msg,project:session.project,chat:session.id,session,open,openStudio,onProceedPlan,onInsertPrompt,last:i===rows.length-1 && !streaming.length,
        branch:canFork&&msg.turn&&h(ForkTurn,{session,turn:msg.turn})})),
      session.preview && h(LiveStepFocusBanner,{preview:session.preview}),
      streaming.map(msg=>h(MemoMessageRow,{key:msg.role,msg,session,open,openStudio,partial:true})),
      h(CompactHistory,{session,open}),
      h(AgentMessages,{rows:session.agentMessages}),
      session.goals?.map(goal=>h(GoalCard,{key:goal.id,goal,session,canWrite:canFork,request})),
      h(SubagentSwimlanesPanel,{project:session.project,chat:session.id,request,writable:canFork,compactWhenIdle:true}),
      h(SessionChangesSummary,{changes:session.fileChanges,scope:{project:session.project,chat:session.id},request,open,openStudio,refresh,writable:canFork})),
    h(ScrollButton,{"aria-label":"滚动到底部"}),h(ResizeAnchor),h(ScrollAnchor));
}
const MemoMessages=safeMemo(Messages);
function usePreview(onOpenPreview){
  const [state,set]=React.useState({tabs:[],active:null});
  function keep(ids,preferred){
    set(s=>{
      const tabs=s.tabs.filter(f=>ids.includes(f.id));
      return {tabs,active:ids.includes(preferred)?preferred:tabs.at(-1)?.id};
    });
  }
  function open(file){
    set(s=>({active:file.id,tabs:s.tabs.some(f=>f.id===file.id)?s.tabs:[...s.tabs,file]}));
    onOpenPreview?.(file);
  }
  return {...state,open,keep,activate:id=>set(s=>({...s,active:id})),
    close:id=>keep(state.tabs.map(f=>f.id).filter(k=>k!==id),state.active)};
}
function FeatureView({page,nav,go,onUse,featureProject,preferences,onSummaryChange}) {
  if(page==="/lab")return h(Laboratory,{projects:nav.projects,initialProject:featureProject,request,onUse});
  if(page==="/images")return h(Images,{projects:nav.projects,initialProject:featureProject,request});
  if(page==="/hosts")return h("div",{"data-sciauto-hosts-view":"true",className:"flex min-h-0 min-w-0 flex-1 flex-col"},h(Hosts,{nav,request,go,preferences}));
  if(["/mission-control","/inbox","/automations"].includes(page)){
    const initSec=page==="/inbox"?"inbox":page==="/automations"?"automations":"all";
    const activeProj=nav.projects.find(p=>p.id===featureProject)||nav.projects[0]||null;
    return h("div",{className:"min-h-0 flex-1 overflow-y-auto"},h(MissionAndAutomationsHub,{
      project:activeProj,
      projects:nav.projects,
      initialSection:initSec,
      request,
      onSummaryChange,
      onOpenSession:(pid,cid)=>go(cid?chatURL(pid,cid):projectURL(pid)),
    }));
  }
  return null;
}
const pageNames={"/hosts":"主机","/lab":"实验室","/images":"图像生成","/mission-control":"总控与自动化","/inbox":"待办收件箱","/automations":"定时自动化"};

function useLocation(open,info) {
  const [selection,select]=React.useState(route);
  React.useEffect(()=>{
    function sync(){open(null);select(route());}
    function shortcut(e){
      if((e.ctrlKey||e.metaKey) && e.key.toLowerCase()==="k"){e.preventDefault();open("搜索");}
    }
    window.addEventListener("popstate",sync);
    window.addEventListener("keydown",shortcut);
    window.addEventListener("sciauto-project-info",info);
    return ()=>{
      window.removeEventListener("popstate",sync);
      window.removeEventListener("keydown",shortcut);
      window.removeEventListener("sciauto-project-info",info);
    };
  },[]);
  return [selection,()=>select(route())];
}
async function loadRoute(selection, signal) {
  const nav=await request("navigation",{query:""},signal);
  if (!Array.isArray(nav?.projects) || !Array.isArray(nav?.tasks))
    throw new Error("主机返回的导航数据不完整。");
  const project=selection.project && await request("open",{project:selection.project},signal);
  const session=selection.chat && await request("conversation",{project:selection.project,chat:selection.chat},signal);
  return {nav,project,session,ready:true};
}
async function listenForTray(signal,wait,quit,pause=ms=>new Promise(done=>setTimeout(done,ms))){
  let delay=150,ack=0;
  while(!signal.aborted){
    try{
      const event=await wait(ack);
      if(signal.aborted)return;
      delay=150;
      if(event.action==="quit" && (event.id==null||event.id!==ack)){
        await quit();
        if(event.id!=null)ack=event.id;
      }
    }catch(error){
      if(signal.aborted||error.name==="AbortError"||[401,403].includes(error.status))return;
      await pause(delay);
      delay=Math.min(2500,delay*2);
    }
  }
}
function updateConversation(last,session){
  if(last.session?.id!==session.id||last.project?.id!==session.project)return last;
  const tasks=last.nav.tasks.map(t=>t.id===session.id && t.project===session.project ? {...t,title:session.title}:t);
  return {...last,session,nav:{...last.nav,tasks}};
}
function useView(selection,fail) {
  const [view,setView]=React.useState({nav:{projects:[],tasks:[],host:""}});
  React.useEffect(()=>{
    const controller=new AbortController();
    const {signal}=controller;
    conversationReads=new Map();
    fail("");
    setView(last=>({nav:last.nav}));
    loadRoute(selection,signal).then(value=>{if(!signal.aborted)setView(value);})
      .catch(e=>{if(!signal.aborted)setView(last=>({nav:last.nav,failure:e.message || "工作区读取失败。"}));});
    return ()=>controller.abort();
  },[selection]);
  return [view,(session,partial)=>{
    if(partial||session.accessLost)conversationReads.delete(JSON.stringify([session.project,session.id]));
    setView(last=>{
      if(last.session?.id!==session.id||last.project?.id!==session.project)return last;
      return partial?{...last,session:{...last.session,...partial}}:updateConversation(last,session);
    });
  }];
}
function TopBar({model,session}) {
  const {open,isMobile}=useSidebar();
  const title=globalThis.sciautoText(pageNames[model.selection.page]) || model.project?.title || "SCIAuto";
  const studioOpen=model.studio?.open&&model.studio.sessionId===session?.id;
  const gitActive=studioOpen&&model.studio.activeTab==="changes"&&model.studio.intent?.subview==="git";
  return h(React.Fragment,null,(!open || isMobile) && h(Trigger,{"aria-label":"开合侧栏"}),
    model.selection.page==="/hosts" && h("div",{id:"sciauto-host-toolbar",className:"flex min-w-0 flex-1 items-center gap-1"}),
    !session && model.selection.page!=="/hosts" && (title !== "SCIAuto" || !open || isMobile) && h("span",{className:"max-w-56 truncate text-sm font-medium"},title),
    h(SessionTabs,{tasks:model.nav.tasks,current:session?.id,go}),
    session&&!session.accessLost&&h(StudioToggleBar,{
      open:!!studioOpen,
      activeTab:model.studio?.activeTab||"manuscript",
      changeCount:session.fileChanges?.length||0,
      figureCount:session.dataFigures?.length||0,
      gitActive,
      onToggle:()=>model.toggleStudio(session),
      onOpenTab:payload=>model.openStudio(session,payload),
    }),
    session&&!session.accessLost&&h(Button,{
      type:"button",
      variant:model.terminalOpen?"secondary":"ghost",
      size:"icon-sm",
      "aria-label":"底部终端抽屉 (Ctrl+`)",
      "data-sciauto-tip":"开关底部多标签终端抽屉 (Ctrl+`)",
      onClick:model.toggleTerminal,
      className:"size-7 rounded-full p-0",
    },h(TerminalSvg,{className:"size-4"})),
    h(ProcessMonitorTrigger,{onClick:()=>model.openDoctor()}),
    h(Button,{variant:"ghost",size:"icon","aria-label":"应用菜单",className:session?"":"ml-auto",onClick:()=>model.show("application")},"⋯"));
}
function JoinResults({session,writable,update}){
  const [busy,lock]=React.useState(false),[error,fail]=React.useState("");
  const held=React.useRef(null),join=session.join,scope={project:session.project,chat:session.id};
  const targets=session.delegates.map(child=>({child:child.id,job:child.job}));
  const pending=join?.status==="pending",ready=session.delegates.every(child=>child.status==="done");
  const changed=JSON.stringify(targets)!==JSON.stringify(join?.sources);
  async function collect(action){
    if(busy)return;
    lock(true);fail("");
    try{
      let state=join;
      if(!pending){
        held.current??=crypto.randomUUID().replaceAll("-","");
        state=await request("start-join",{...scope,intent:held.current,targets});
        held.current=null;
      }
      do{
        state=await request("advance-join",{...scope,intent:state.intent,offset:state.completed,cancel:action==="cancel"});
      }while(action==="all"&&state.status==="pending");
      update(await request("conversation",scope));
    }catch(problem){fail(problem.message);}finally{lock(false);}
  }
  return h("section",{"aria-label":"子任务汇合",className:"my-1"},
    join&&h("span",{role:"status"},join.status==="cancelled"?"汇合已取消":`已汇合 ${join.completed}/${join.total}`),
    join?.status==="done"&&h("details",null,h("summary",null,"查看汇合终稿"),h("pre",{className:"whitespace-pre-wrap"},join.summary)),
    writable&&(pending||ready&&(changed||join?.status!=="done"))&&h(React.Fragment,null,
      h(Button,{size:"sm",variant:"ghost",disabled:busy,onClick:()=>collect("one")},"汇合下一项"),
      h(Button,{size:"sm",variant:"ghost",disabled:busy,onClick:()=>collect("all")},pending?"继续汇合全部":"汇合全部子任务"),
      pending&&h(Button,{size:"sm",variant:"ghost",disabled:busy,onClick:()=>collect("cancel")},"取消汇合")),
    error&&h("p",{role:"alert"},error));
}
function Supplements({session,writable,update}){
  const [busy,lock]=React.useState(false),[error,fail]=React.useState("");
  const notes=session.supplements||[],scope={project:session.project,chat:session.id};
  const active=writable&&session.stopId&&["research","delegate","plan"].includes(session.options?.mode);
  if(!notes.length)return null;
  async function withdraw(note){
    if(busy)return;
    lock(true);fail("");
    try{
      await request("withdraw-supplement",{...scope,job:note.job,intent:note.intent});
      update(await request("conversation",scope));
    }catch(problem){fail(problem.message);}finally{lock(false);}
  }
  const state={waiting:"待下一轮注入",bound:"已绑定模型请求",withdrawn:"已撤回",unused:"任务已结束，本条未使用"};
  return h("section",{"aria-label":"任务补充",className:"mb-1.5 flex flex-wrap items-center gap-1.5 text-xs"},
    notes.map(n=>h("span",{key:n.intent,className:"inline-flex items-center gap-1.5 rounded-full border bg-muted/40 px-2.5 py-0.5 text-foreground/90"},
      h("span",{className:"max-w-64 truncate"},n.text),
      h("span",{className:"text-[10px] text-muted-foreground"},state[n.state]||n.state),
      active&&n.state==="waiting"&&h("button",{type:"button",disabled:busy,onClick:()=>withdraw(n),className:"text-[11px] underline hover:text-destructive"},"撤回"))),
    error&&h("p",{role:"alert"},error));
}

async function requestCleanWindow(pending,project,chat,note,job,retryPublication=false){
  const scope=JSON.stringify([project,chat,job,note]);
  if(pending.current?.scope!==scope)pending.current={scope,intent:crypto.randomUUID().replaceAll("-","")};
  const args={action:"clean-window",chat,job,retryPublication,intent:pending.current.intent,note};
  const res=await request("lab-resources",{project,op:"r16-handoff",args});
  if(!res?.id||res.id===chat||res.project!==project||(res.sourceChat&&res.sourceChat!==chat))
    throw Error("未能核实交接结果，请重试");
  pending.current=null;
  return res;
}

function HandoffThresholdBanner({project,session,autoHandoffEnabled,softWatermarkPct=75,hardWatermarkPct=82,writable,onLaunched}){
  const [busy,setBusy]=React.useState(false);
  const [handoffError,setHandoffError]=React.useState("");
  const pendingHandoff=React.useRef(null);
  const ready=session.handoffPublication==="published";
  const retryPublication=session.handoffPublication?.startsWith("error:")===true;
  const sample=session.contextSample;
  const softRatio=(session.handoffPolicy?.softWatermarkPct ?? softWatermarkPct)/100;
  const hardRatio=(session.handoffPolicy?.hardWatermarkPct ?? hardWatermarkPct)/100;
  const utilRatio=sample?.model===session.model && Number.isFinite(sample.utilizationPct)?sample.utilizationPct/100:null;
  const overSoft=writable && session.options?.mode!=="plan" && utilRatio!==null && utilRatio>=softRatio;
  const overHard=overSoft && utilRatio>=hardRatio;
  const effectiveAutoHandoff=session.handoffPolicy?.autoHandoff ?? autoHandoffEnabled ?? Boolean(session.autoHandoffEnabled);

  async function launchCleanWindow(note=""){
    if(busy||!project?.id||!session?.id)return;
    setBusy(true);
    try{
      setHandoffError("");
      const res=await requestCleanWindow(pendingHandoff,project.id,session.id,note,sample?.job,retryPublication);
      onLaunched?.(res);
    }catch(error){
      setHandoffError(error.message);
    }finally{setBusy(false);}
  }

  if(session.handoffTargetChat)return h("div",{role:"status"}, "续作状态 · "+(session.continuationStatus || "手动交接")+" "+(session.continuationJobId || ""),h(Button,{onClick:()=>onLaunched?.({id:session.handoffTargetChat})},"打开交接会话"));
  if(!overSoft)return null;
  const pct=Math.round(utilRatio*100);
  const softDisp=Math.round(softRatio*100),hardDisp=Math.round(hardRatio*100);
  return h("div",{"data-handoff-banner":"true",role:"status",className:overHard?"mx-4 mt-2 flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-rose-500/40 bg-rose-500/10 px-3.5 py-2 text-xs":"mx-4 mt-2 flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-amber-500/40 bg-amber-500/10 px-3.5 py-2 text-xs"},
    handoffError&&h("span",{role:"alert"},handoffError),
    h("span",{className:"font-medium text-foreground"},overHard?`上下文已达硬临界水位 ${pct}%（硬水位 ${hardDisp}%）· ${ready?"Process.md 已同步就绪":session.handoffPublication||"交接待发布"}`:`上下文已达软预警水位 ${pct}%（软水位 ${softDisp}% / 硬水位 ${hardDisp}%）· 后台已静默刷新 Process.md`),
    h(Button,{type:"button",size:"sm",variant:"secondary",disabled:busy||(!ready&&!retryPublication&&overHard),onClick:()=>launchCleanWindow(""),className:"h-7 rounded-full px-3 text-xs"},busy?"正在创建净窗…":retryPublication?"重试发布并开启净窗":"一键开启净窗并携带 Process.md 续跑"));
}
function useContainerMetrics(ref){
  const [metrics,setMetrics]=React.useState(()=>({
    viewportWidth:typeof window!=="undefined"?window.innerWidth:1280,
    containerWidth:typeof window!=="undefined"?Math.max(480,window.innerWidth-240):1040,
  }));
  React.useEffect(()=>{
    function update(){
      const vw=window.innerWidth;
      const cw=ref.current?.clientWidth || vw;
      setMetrics({viewportWidth:vw,containerWidth:cw});
    }
    update();
    window.addEventListener("resize",update);
    let ro=null;
    if(typeof ResizeObserver!=="undefined"&&ref.current){
      ro=new ResizeObserver(update);
      ro.observe(ref.current);
    }
    return ()=>{window.removeEventListener("resize",update);ro?.disconnect();};
  },[]);
  return metrics;
}
const _draftCache=new Map(),_draftSubs=new Map();
function readStoredDraft(scope,fallback=""){
  if(_draftCache.has(scope))return _draftCache.get(scope);
  try{
    const raw=globalThis.sessionStorage?.getItem("sciauto.draft."+scope);
    if(raw!==null&&raw!==undefined)return raw;
  }catch{}
  return fallback;
}
function writeStoredDraft(scope,value){
  _draftCache.set(scope,value);
  try{globalThis.sessionStorage?.setItem("sciauto.draft."+scope,value);}catch{}
  for(const fn of _draftSubs.get(scope)||[])fn(value);
}
function clearStoredDraftIfMatches(scope,expected){
  if(readStoredDraft(scope)!==expected)return;
  _draftCache.set(scope,"");
  try{globalThis.sessionStorage?.removeItem("sciauto.draft."+scope);}catch{}
  for(const fn of _draftSubs.get(scope)||[])fn("");
}
function appendStoredDraft(scope,snippet){
  const cur=readStoredDraft(scope);
  writeStoredDraft(scope,cur.trim()?cur+"\n"+snippet:snippet);
}
function useScopedDraft(scope,fallback=""){
  const [val,setVal]=React.useState(()=>readStoredDraft(scope,fallback));
  React.useEffect(()=>{
    setVal(readStoredDraft(scope,fallback));
    let set=_draftSubs.get(scope);
    if(!set){set=new Set();_draftSubs.set(scope,set);}
    set.add(setVal);
    return ()=>{set.delete(setVal);if(!set.size)_draftSubs.delete(scope);};
  },[scope,fallback]);
  const onDraft=React.useCallback(next=>writeStoredDraft(scope,next),[scope]);
  return {draft:val,onDraft};
}
function SessionComposerSlot({scope,fallback="",...props}){
  const draft=useScopedDraft(scope,fallback);
  return h(ChatComposer,{...draft,...props});
}
function HomeComposerSlot({scope,...props}){
  const draft=useScopedDraft(scope,"");
  return h(HomeEditor,{...draft,...props});
}
function SessionView({host,project,session,autoHandoffEnabled,softWatermarkPct,hardWatermarkPct,updateHistory,studio,openStudio,closeStudio,setStudioTab,setStudioWidth,setRailWidth,terminalOpen,terminalHeight,toggleTerminal,setTerminalHeight}) {
  const [editing,openEditor]=React.useState(false);
  const [plotSource,selectPlotSource]=React.useState(null);
  const [pickingData,setPickingData]=React.useState(false);
  const containerRef=React.useRef(null);
  const {viewportWidth,containerWidth}=useContainerMetrics(containerRef);
  const id=session.id;
  const fallbackDraft=session.assignment&&!session.messages.length?session.assignment.objective:"";
  const [reviewerMode,setReviewerMode]=React.useState(()=>{
    try{
      const raw=globalThis.sessionStorage?.getItem("sciauto.reviewer."+project.id+"."+id);
      return !raw||raw==="inherit"?null:raw;
    }catch{return null;}
  });
  const [descriptors,setDescriptors]=React.useState({});
  React.useEffect(()=>{
    let live=true;
    request("lab-resources",{project:project.id,op:"r15-bootstrap",args:{}}).then(value=>{if(live)setDescriptors(value.toolUiDescriptors||{});}).catch(()=>{if(live)setDescriptors({});});
    return ()=>{live=false;};
  },[project.id,session.toolEventStream?.head]);
  const preview=usePreview(file=>{
    if(file?.figure)openStudio(session,{kind:"figure",figureId:file.figure});
    else openStudio(session,{kind:"preview",name:file?.name});
  });
  const last=session.messages.findLast(m=>m.role==="assistant")?.turn;
  React.useEffect(()=>{
    if(last&&project.role!=="reader")request("seen",{project:project.id,chat:id,turn:last}).catch(()=>{});
  },[project.id,id,last,project.role]);
  React.useEffect(()=>{
    if(history.state?.research){
      openStudio(session,{kind:"manuscript",resource:typeof history.state.research==="string"?history.state.research:null});
      history.replaceState({...history.state,research:false},"");
    }
  },[id]);
  const clear=React.useCallback(text=>clearStoredDraftIfMatches(id,text),[id]);
  const link=(targetId,label)=>h("a",{key:targetId,href:chatURL(project.id,targetId),className:"mr-3 underline"},label);
  const related=session.assignment||session.delegates?.length;
  const studioOpen=Boolean(studio.open&&studio.sessionId===id&&!session.accessLost);
  const reloadFiles=React.useCallback(async()=>{updateHistory(await request("conversation",{project:project.id,chat:id}));},[project.id,id,updateHistory]);
  const handleOpenStudio=React.useCallback(payload=>openStudio(session,payload),[openStudio,session]);
  const insertIntoDraft=React.useMemo(()=>project.role==="reader"?undefined:text=>appendStoredDraft(id,text),[project.role,id]);
  const sessionWithDesc=React.useMemo(()=>({...session,toolDescriptors:descriptors}),[session,descriptors]);
  const [decisionError,setDecisionError]=React.useState("");
  const decisionBusy=React.useRef(false);
  const proceedPlanNow=React.useCallback(async(decision,answers)=>{
    if(project.role==="reader"||decisionBusy.current)return;
    decisionBusy.current=true;
    setDecisionError("");
    try{
      const cat=await request("models",{project:project.id,chat:id});
      const {questions,...identity}=decision;
      const prompt=answers?questions.map(q=>q.question+"："+answers[q.id].join("、")).join("\n"):"批准本次只读规划，请按已审阅方案执行。";
      const response=await request("send-turn",{project:project.id,chat:id,version:cat.version,model:session.model,
        intent:crypto.randomUUID().replaceAll("-",""),prompt,options:session.options,files:[],
        decision:answers?{...identity,answers}:identity});
      if(response?.notice)setDecisionError(response.notice);
      await reloadFiles();
    }catch(error){
      setDecisionError(String(error?.message||error));
      await reloadFiles();
    }finally{decisionBusy.current=false;}
  },[project.role,project.id,id,session.model,session.options,reloadFiles]);

  return h("div",{ref:containerRef,className:"flex min-h-0 min-w-0 flex-1"},
    h("div",{className:"flex min-h-0 min-w-0 flex-1 flex-col"},
      decisionError&&h("p",{role:"alert",className:"px-4 text-sm"},decisionError),
      h(HandoffThresholdBanner,{
        project,
        session,
        autoHandoffEnabled,
        softWatermarkPct,
        hardWatermarkPct,
        writable:project.role!=="reader",
        onLaunched:res=>{
          if(res.bootstrapPrompt)writeStoredDraft(res.id,res.bootstrapPrompt);
          go(chatURL(res.project,res.id));
        },
      }),
      !!related&&h("nav",{"aria-label":"关联研究任务",className:"px-4 py-1 text-sm"},
        session.assignment&&link(session.assignment.parent,session.assignment.name+" · 返回父会话"),
        session.delegates?.map(row=>link(row.id,row.name+" · "+row.objective)),
        !!session.delegates?.length&&h(JoinResults,{session,writable:project.role!=="reader",update:updateHistory})),
      h(MemoMessages,{key:id,session:sessionWithDesc,open:preview.open,openStudio:handleOpenStudio,canFork:project.role!=="reader",refresh:reloadFiles,onProceedPlan:project.role!=="reader"?proceedPlanNow:undefined,onInsertPrompt:insertIntoDraft}),
      h("div",{className:"mx-auto w-full max-w-2xl shrink-0 px-4 pb-3"},
        h(ToolPermissions,{key:id+"-tools",session,request,writable:project.role!=="reader",update:updateHistory,inlineOnly:true}),
        h(Supplements,{key:id+"-notes",session,writable:project.role!=="reader",update:updateHistory}),
        editing && h(EditFile,{project,chat:id,request,close:()=>openEditor(false),saved:reloadFiles}),
        pickingData && renderLazy(h(MemberPicker,{project,projects:[project],request,mode:"data",onData:row=>{setPickingData(false);selectPlotSource(row);openStudio(session,{kind:"data-plot",item:row});},close:()=>setPickingData(false)})),
        h(SessionComposerSlot,{
          scope:id,
          fallback:fallbackDraft,
          project,
          host,
          onResearch:()=>openStudio(session,{kind:"manuscript"}),
          onNotebook:()=>openStudio(session,{kind:"notebook",subview:"cells"}),
          onEditFile:project.role==="reader"?undefined:()=>openEditor(true),
          tasks:project.chats,
          key:id,
          initial:session,
          reader:project.role==="reader",
          request,
          onHistory:updateHistory,
          onSent:clear,
          reviewerMode,
          onReviewerModeChange:setReviewerMode,
          onData:row=>{selectPlotSource(row);openStudio(session,{kind:"data-plot",item:row});},
        })),
      Boolean(terminalOpen)&&renderLazy(h(TerminalDrawer,{open:true,heightPx:terminalHeight,request,onToggle:toggleTerminal,onHeightChange:setTerminalHeight}))),
    studioOpen&&h(MemoStudioWorkspace,{
      open:true,
      activeTab:studio.activeTab,
      widthPct:studio.widthPct,
      railWidthPx:studio.railWidthPx,
      viewportWidth,
      containerWidth,
      intent:studio.intent,
      project,
      session,
      reviewerMode,
      preview,
      plotSource,
      clearPlotSource:()=>selectPlotSource(null),
      onPickData:project.role==="reader"?undefined:()=>setPickingData(true),
      onEditFile:project.role==="reader"?undefined:()=>openEditor(true),
      onInsertPrompt:insertIntoDraft,
      request,
      onTabChange:setStudioTab,
      onClose:closeStudio,
      onCloseGit:closeStudio,
      onWidthChange:setStudioWidth,
      onRailWidthChange:setRailWidth,
      onRefresh:reloadFiles,
    }));
}
function sessionDraft(scope){
  return {draft:readStoredDraft(scope,""),onDraft:value=>writeStoredDraft(scope,value)};
}
async function researchChat(project,origin){
  const state=await request("open",{project});
  const selected=project===origin&&new URLSearchParams(location.search).get("chat");
  if(selected){
    const chat=state.chats.find(row=>row.id===selected);
    if(!chat)throw Error("来源会话已不可用，请重新选择");
    return chat;
  }
  return state.chats[0]||request("new-chat",{project});
}
async function useLabSkill(item,origin){
  const {project,skill,stamp}=item;
  const options=await request("draft-skills",{project});
  if(!options.items.some(row=>row.slug===skill&&row.stamp===stamp))return "技能已停用或版本已改变，请重新打开。";
  const chat=await researchChat(project,origin);
  const key="sciauto.selected-skills."+project+"."+chat.id;
  const prior=JSON.parse(sessionStorage.getItem(key)||"{}");
  sessionStorage.setItem(key,JSON.stringify({...prior,[skill]:stamp}));
  const draft=sessionDraft(chat.id),mention="@["+"skill:"+skill+"|"+skill+"]";
  if(!draft.draft.includes(mention))draft.onDraft((draft.draft+" "+mention+" ").trimStart());
  go(chatURL(project,chat.id));return "";
}
function Content({model,view,updateHistory}) {
  const {project,session}=view;
  const editor=React.useRef(null),[folderSignal,folderAction]=React.useReducer(n=>n+1,0);
  const scope=session?.id || project?.id || "home";
  if(pageNames[model.selection.page])return h(FeatureView,{preferences:()=>model.show("preferences"),page:model.selection.page,nav:model.nav,go,featureProject:model.selection.featureProject,onSummaryChange:s=>model.setInboxCount?.(Number(s?.inboxCount)||0),
    onUse:async text=>{
      const origin=model.selection.featureProject;
      if(text?.skill)return useLabSkill(text,origin);
      if(text?.research){
        const launched=await request("lab-resources",{project:origin||"",op:"launch",args:text});
        if(launched.draft)writeStoredDraft(launched.chat,launched.draft);
        go(chatURL(launched.project,launched.chat));return "";
      }
      if(origin&&!model.nav.projects.some(p=>p.id===origin))return "来源工程已经不可访问，无法插入案例。";
      if(origin&&draftTarget(origin)!==origin)return "草稿的发送目标与来源工程不同。请返回该工程核对发送目标，再插入案例。";
      const target=sessionDraft(origin||"home");
      if(target.draft!==text&&!target.draft.startsWith(text+"\n"))target.onDraft(target.draft.trim()?text+"\n"+target.draft:text);
      go(origin?projectURL(origin):"/");
    }});
  if(session)return h(SessionView,{
    key:session.id,
    studio:model.studio,
    openStudio:model.openStudio,
    closeStudio:model.closeStudio,
    setStudioTab:model.setStudioTab,
    setStudioWidth:model.setStudioWidth,
    setRailWidth:model.setRailWidth,
    terminalOpen:model.terminalOpen,
    terminalHeight:model.terminalHeight,
    toggleTerminal:model.toggleTerminal,
    setTerminalHeight:model.setTerminalHeight,
    host:model.nav.host,
    project,
    session,
    autoHandoffEnabled:model.desktop?.state?.autoHandoff,
    softWatermarkPct:model.desktop?.state?.softWatermarkPct??75,
    hardWatermarkPct:model.desktop?.state?.hardWatermarkPct??82,
    updateHistory,
  });
  return h(Workbench,{key:scope,model,project,composer:h(HomeComposerSlot,{scope,project,nav:model.nav,request,editor,folderSignal,
      openChat:chat=>go(chatURL(chat.project,chat.id))}),
    insertPrompt:text=>{editor.current?.insertText(text);editor.current?.focus();},
    pickFolder:folderAction,sessions:p=>h(Sessions,{project:p,create:model.newChat})});
}
function CreateProject({fail}) {
  const [name,setName]=React.useState("");
  async function create(e){
    e.preventDefault();
    try{const project=await request("create",{name});go(projectURL(project.id));}
    catch(error){fail(error.message);}
  }
  return h("form",{onSubmit:create,className:"space-y-3"},
    h("label",{className:"block space-y-1.5 text-sm"},
      h("span",null,"项目名称"),
      h("input",{autoFocus:true,required:true,value:name,onChange:e=>setName(e.target.value),
        className:"block w-full rounded-xl border bg-background px-3 py-2 text-sm"})),
    h("div",{className:"flex justify-end"},h(Button,{type:"submit"},"创建")));
}
function ProjectPicker({model}) {
  if(!model.nav.projects.length)return h(Button,{onClick:model.create},"新建项目");
  return h("div",{className:"flex flex-col gap-1.5"},model.nav.projects.map(p=>h(Button,{key:p.id,variant:"ghost",className:"justify-start",onClick:()=>go(projectURL(p.id))},p.title)));
}
async function quitDesktop(model,fail){
  try{
    await quitFromWindow(request);desktopEvents.postMessage("closed");
    sessionStorage.removeItem("sciauto.window");model.show("closing");
  }catch(error){
    fail(error.message);
    if(Object.hasOwn(error,"project"))model.reviewDraft(error.project,error.chat);
  }
}
function ApplicationMenu({model,fail}){
  return h("div",{className:"flex flex-col gap-1"},
    h(Button,{variant:"ghost",className:"justify-start",onClick:()=>model.show("archives")},"已归档"),
    h(Button,{variant:"ghost",className:"justify-start",onClick:()=>model.show("preferences")},"常规设置"),
    trayKey&&model.desktop.state?.tray?.enabled&&h(Button,{variant:"ghost",className:"justify-start",onClick:async()=>{
      try{await request("tray-hide",{key:trayKey,path:location.pathname});model.show(null);}
      catch(error){fail(error.message);}
    }},"收起到托盘"),
    h(Button,{variant:"ghost",className:"justify-start text-destructive hover:text-destructive",onClick:()=>quitDesktop(model,fail)},"退出 SCIAuto"));
}
function LocalDialog({kind,model,detail,fail,reload,error,close}) {
  if(kind==="preferences")return h(SettingsDialog,{open:true,onOpenChange:open=>{if(!open)close();}},
    h(SettingsBody,{className:"sm:max-w-[780px]"},h(SettingsTitle,null,globalThis.sciautoText("设置")),
      renderLazy(h(PreferencesPanel,{appearance:model.appearance,desk:model.desktop.state,change:model.desktop.change,
        request,project:model.project,initialSection:detail?.section||"",
        tickets:renderLazy(h(Tickets,{project:route().project,projects:model.nav.projects,request}))}))));
  const titles={archives:"已归档",application:"应用菜单",new:"新建科研工程",edit:"编辑任务",info:"工程目录",choose:"选择工程"};
  const views={
    archives:()=>h(Archives,{request,changed:reload}),
    application:()=>h(ApplicationMenu,{model,fail}),
    new:()=>h(CreateProject,{fail}),
    edit:()=>h(TaskEdit,{task:detail,request,archive:()=>model.archive(detail.project,detail.id),done:()=>{close();reload();}}),
    info:()=>h("p",{className:"font-mono text-xs break-all"},(detail || model.project)?.workdir),
    choose:()=>h(ProjectPicker,{model}),
  };
  return h(SettingsDialog,{open:true,onOpenChange:open=>{if(!open)close();}},
    h(SettingsBody,{className:kind==="application"?"sm:max-w-xs":"sm:max-w-md"},
      h(DialogHeader,null,h(SettingsTitle,null,titles[kind]||"工作台")),
      views[kind](),
      error && h("p",{role:"alert"},error)));
}
function ClosingDialog(){
  return h(SettingsDialog,{open:true,onOpenChange:()=>{}},
    h(SettingsBody,{showCloseButton:false,className:"sm:max-w-sm"},
      h(DialogHeader,null,h(SettingsTitle,null,"SCIAuto 已退出")),
      h("p",{className:"text-sm text-muted-foreground"},"已请求退出后台服务，现在可以安全关闭此浏览器标签页。")));
}
function projectDialog(props,close){
  const project=props.detail||props.model.project;
  if(!project||project.personal)return h(LocalDialog,{...props,close});
  return renderLazy(h(ProjectSettings,{project,model:props.model,close,section:props.kind==="project-draft"?"instructions":"info"}));
}
function Dialogs(props){
  const {kind,model,detail}=props;
  const close=()=>{model.show(null);window.dispatchEvent(new Event("sciauto-settings-closed"));};
  const views={
    closing:()=>h(ClosingDialog),
    "搜索":()=>h(SearchDialog,{go:url=>{close();go(url);},request,close}),
    "智能体":()=>renderLazy(h(AgentDialog,{model,close})),
    "chat-draft":()=>h(ChatInstructions,{...detail,request,close}),
    "project-section":()=>renderLazy(h(ProjectSettings,{project:detail.project,model,close,section:detail.section})),
    info:()=>projectDialog(props,close),
    "project-draft":()=>projectDialog(props,close)
  };
  const render=views[kind];
  return render?render():h(LocalDialog,{...props,close});
}
function useAppearance(){
  const {setTheme}=useTheme();
  const [state,set]=React.useState(null),seq=React.useRef(0),lastLoadedAt=React.useRef(0);
  async function load(){
    lastLoadedAt.current=Date.now();
    const id=++seq.current,stored=await request("appearance");
    if(id===seq.current){set(stored);setTheme(stored.theme);globalThis.window?.sciautoDesktop?.setThemeSource?.(stored.theme);}
  }
  React.useEffect(()=>{
    const refresh=()=>load().catch(()=>{}),onFocus=()=>{if(Date.now()-lastLoadedAt.current>=15000)refresh();},onMessage=event=>{if(event.data==="appearance")refresh();};
    refresh();window.addEventListener("focus",onFocus);desktopEvents.addEventListener("message",onMessage);
    return ()=>{seq.current++;window.removeEventListener("focus",onFocus);desktopEvents.removeEventListener("message",onMessage);};
  },[]);
  async function change(theme){
    try{globalThis.window?.sciautoDesktop?.setThemeSource?.(theme);await request("set-appearance",{theme,version:state.version});desktopEvents.postMessage("appearance");}
    finally{await load();}
  }
  return {state,change,load};
}
async function createConversation(project,fail){
  try{
    const chat=project ? await request("new-chat",{project:project.id}) : await request("personal-chat");
    go(chatURL(chat.project,chat.id));
  }catch(e){fail(e.message);}
}
function reviewInstructionDraft(id,chat,projects,open){
  if(chat)return open("chat-draft",{project:id,chat});
  if(!id)return open("智能体",null);
  const project=projects.find(item=>item.id===id);
  if(project)open("project-draft",project);
}
function archiveFromSidebar(selection,show,reload,fail){
  return async(project,chat)=>{
    try{
      await request("archive",{project,chat,archived:true});show(null);
      if(selection.project===project && (!chat || chat===selection.chat))go(chat?projectURL(project):"/");
      else reload();
    }catch(e){fail(e.message);}
  };
}
function featureURL(url,project,chat){
  if(!["/images","/lab","/mission-control","/inbox","/automations"].includes(url)||!project||project.personal)return url;
  return url+"?project="+project.id+(url==="/lab"&&chat?"&chat="+encodeURIComponent(chat):"");
}
// A refresh in progress needs at most one follow-up, even if several revisions arrive.
function watchSnapshots(filter, read, apply, initial=false) {
  const controller=new AbortController(), {signal}=controller;
  let busy=false, dirty=false;
  async function refresh() {
    if(signal.aborted)return;
    if(busy){dirty=true;return;}
    busy=true;
    try{
      do {
        dirty=false;
        const result=await read(signal).catch(()=>null);
        if(result&&!signal.aborted)apply(result);
      } while(dirty&&!signal.aborted);
    } finally {busy=false;}
  }
  const unsubscribe=subscribeEvents(filter,refresh);
  if(initial)void refresh();
  return ()=>{controller.abort();unsubscribe?.();};
}

function useSnapshots(selection,view,updateHistory) {
  const [inboxCount,setInboxCount]=React.useState(0);
  const project=selection.project||selection.featureProject||"", chat=view.session?.id;
  React.useEffect(()=>{
    setInboxCount(0);
    return watchSnapshots({topics:["supervision","automations","rail","turn","dag"]},
      signal=>request("mission-control",{project,op:"snapshot",args:{}},signal),
      res=>{if(res.ok)setInboxCount(Number(res.summary?.inboxCount)||0);},true);
  },[project]);
  React.useEffect(()=>{
    if(!chat||view.project?.id!==project||chat!==selection.chat||view.session.accessLost)return;
    return watchSnapshots({topics:["turn","files"],project,chat},
      signal=>request("conversation",{project,chat},signal),updateHistory);
  },[project,chat,selection.chat,view.project?.id,view.session?.accessLost]);
  return {inboxCount,setInboxCount};
}

const STUDIO_WIDTH="sciauto.studio.width";
const RAIL_COLLAPSED="sciauto.rail.collapsed";
const RAIL_WIDTH="sciauto.rail.width";
const TERMINAL_HEIGHT="sciauto.terminal.height";

function preference(key,value) {
  try{
    if(value===undefined)return localStorage.getItem(key);
    if(value===null)localStorage.removeItem(key);
    else localStorage.setItem(key,String(value));
  }catch{return null;}
}

function defaultRailOpen(chat) {
  return Boolean(chat)&&window.innerWidth>=1120&&preference(RAIL_COLLAPSED)!=="1";
}

function studioScope(project,sessionId) {
  const git=history.state?.gitSession;
  return {project,sessionId:git||sessionId,open:Boolean(git)||defaultRailOpen(sessionId),
    activeTab:git?"changes":"context",intent:git?{kind:"git",tab:"changes",subview:"git",seq:1}:null};
}

function initialStudio(project,chat) {
  const px=Number(preference(RAIL_WIDTH));
  return {...studioScope(project,chat),widthPct:Number(preference(STUDIO_WIDTH))||46,
    railWidthPx:px>=300&&px<=520?px:null};
}

function useStudio({project,chat=""},session) {
  const [studio,setStudio]=React.useState(()=>initialStudio(project,chat));
  React.useEffect(()=>{
    setStudio(prev=>prev.project===project&&prev.sessionId===chat?prev:
      {...prev,...studioScope(project,chat)});
  },[project,chat]);
  function openStudio(target,payload={}) {
    if(!target)return;
    preference(RAIL_COLLAPSED,null);
    setStudio(prev=>{
      const intent=resolveStudioIntent(payload,prev.intent?.seq||0);
      return {...prev,open:true,sessionId:target.id,activeTab:intent.tab,intent};
    });
  }
  function closeStudio() {
    preference(RAIL_COLLAPSED,1);
    setStudio(prev=>({...prev,open:false}));
  }
  function toggleStudio(target) {
    if(!target)return;
    setStudio(prev=>{
      const same=prev.sessionId===target.id, open=!(same&&prev.open);
      preference(RAIL_COLLAPSED,open?null:1);
      return {...prev,open,sessionId:target.id,activeTab:same?prev.activeTab:"context",intent:same?prev.intent:null};
    });
  }
  function resize(key,value,field) {
    preference(key,value);
    setStudio(prev=>({...prev,[field]:value}));
  }
  const gitSession=studio.open&&studio.activeTab==="changes"&&studio.intent?.subview==="git"?studio.sessionId:"";
  return {studio,openStudio,closeStudio,toggleStudio,gitSession,
    toggleGit:id=>{
      if(gitSession===id)closeStudio();
      else if(session?.id===id)openStudio(session,{kind:"git"});
    },
    setStudioTab:activeTab=>setStudio(prev=>({...prev,activeTab})),
    setStudioWidth:pct=>resize(STUDIO_WIDTH,pct,"widthPct"),
    setRailWidth:px=>resize(RAIL_WIDTH,Math.max(300,Math.min(520,Math.round(Number(px)||336))),"railWidthPx")};
}

function desktopKey(e,session,toggleStudio,setTerminalOpen) {
  if(!session||session.accessLost||!(e.ctrlKey||e.metaKey))return;
  if(!e.shiftKey&&!e.altKey&&e.key.toLowerCase()==="b"){
    e.preventDefault();
    toggleStudio(session);
  }else if(e.key==="`"||e.code==="Backquote"){
    e.preventDefault();
    setTerminalOpen(v=>!v);
  }
}

function sideState({project,session},{detail={}}) {
  return {...detail,open:true,route:location.pathname+location.search,project:detail.project||project?.id||"",
    homeTarget:project||session?"":detail.project||"",chat:detail.chat||session?.id||"",question:detail.question||""};
}

function sideDrawer(side,{project,session},setSideChat) {
  if(side.route!==location.pathname+location.search||side.project!==(project?.id||side.homeTarget||"")||
     side.chat!==(session?.id||""))return null;
  return renderLazy(h(SideChatDrawer,{open:true,initialQuestion:side.question,
    project:project||{id:side.project},session:session||{model:side.model||""},request,
    onClose:()=>setSideChat({open:false,question:""}),
    onInsertToMain:session?(txt,pid,cid)=>{
      if(pid===project?.id&&cid===session.id)appendStoredDraft(cid,txt);
    }:undefined}));
}

function desktopShortcut({detail},project,show,fail) {
  const action=detail?.action;
  if(action==="new-task")createConversation(project,fail);
  else if(action==="command-palette")show(k=>k==="搜索"?null:"搜索");
  else if(action==="preferences")show("preferences");
  else if(["close-tab","select-tab-index","cycle-tab"].includes(action))
    window.dispatchEvent(new CustomEvent("sciauto-desktop-tab-action",{detail}));
}

function useHandoff(view,fail) {
  const project=view.project?.id, chat=view.session?.id, pending=React.useRef(null);
  React.useEffect(()=>{
    let busy=false, active=true;
    async function handoff({detail}) {
      const pid=detail?.project||project, cid=detail?.chat||chat;
      if(busy||!pid||!cid)return;
      busy=true;
      try{
        const res=await requestCleanWindow(pending,pid,cid,detail?.note||"");
        if(res.bootstrapPrompt)writeStoredDraft(res.id,res.bootstrapPrompt);
        if(active)go(chatURL(res.project,res.id));
      }catch(e){if(active)fail(e.message);}
      finally{busy=false;}
    }
    window.addEventListener("sciauto-trigger-handoff",handoff);
    return ()=>{active=false;window.removeEventListener("sciauto-trigger-handoff",handoff);};
  },[project,chat]);
}

function useDesktopEvents(view,{toggleStudio,setTerminalOpen,setSideChat,setDoctorOpen,fail,show}) {
  useHandoff(view,fail);
  React.useEffect(()=>{
    const handlers={
      keydown:e=>desktopKey(e,view.session,toggleStudio,setTerminalOpen),
      "sciauto-open-side-chat":e=>setSideChat(sideState(view,e)),
      "sciauto-open-doctor":()=>setDoctorOpen(true),
      "sciauto-toggle-terminal":e=>setTerminalOpen(v=>e.detail?.open??!v),
      "sciauto-new-clean-chat":e=>{
        const id=e.detail?.project||view.project?.id;
        if(id)createConversation({id},fail);
      },
      "sciauto-desktop-shortcut":e=>desktopShortcut(e,view.project,show,fail),
    };
    for(const [event,fn] of Object.entries(handlers))window.addEventListener(event,fn);
    return ()=>{for(const [event,fn] of Object.entries(handlers))window.removeEventListener(event,fn);};
  },[view.project?.id,view.session?.id,view.session?.accessLost]);
}

function useTray(model,selection,fail) {
  const quitTray=React.useRef(null);
  quitTray.current=()=>quitDesktop(model,fail);
  React.useEffect(()=>{
    if(trayKey)request("tray-visit",{key:trayKey,path:location.pathname}).catch(()=>{});
  },[selection]);
  React.useEffect(()=>{
    if(!trayKey)return;
    const controller=new AbortController();
    listenForTray(controller.signal,ack=>request("tray-wait",{key:trayKey,ack},controller.signal),()=>quitTray.current());
    return ()=>controller.abort();
  },[]);
}

function App() {
  const appearance=useAppearance();
  const desktop=useDesktop(request,desktopEvents);
  const [kind,show]=React.useState(null), [detail,setDetail]=React.useState(null);
  const [error,fail]=React.useState("");
  const [sideChat,setSideChat]=React.useState({open:false,question:""});
  const [doctorOpen,setDoctorOpen]=React.useState(false);
  const [terminalOpen,setTerminalOpen]=React.useState(false);
  const [terminalHeight,setTerminalHeight]=React.useState(()=>Number(preference(TERMINAL_HEIGHT))||260);
  React.useEffect(()=>studioPrimitivesMod.mountStudioTooltipSystem?.(),[]);
  React.useEffect(()=>{
    function closed(event){if(event.data==="closed"){sessionStorage.removeItem("sciauto.window");show("closing");}}
    desktopEvents.addEventListener("message",closed);
    return ()=>desktopEvents.removeEventListener("message",closed);
  },[]);
  function open(kind,value){setDetail(value);show(kind);}
  const [selection,reload]=useLocation(show,()=>open("info",null));
  const [view,updateHistory]=useView(selection,fail);
  const createChat=project=>createConversation(project,fail);
  const navigate=url=>go(featureURL(url,view.project,selection.chat));
  const workspace=useStudio(selection,view.session);
  const inbox=useSnapshots(selection,view,updateHistory);
  useDesktopEvents(view,{toggleStudio:workspace.toggleStudio,setTerminalOpen,setSideChat,setDoctorOpen,fail,show});
  const model={
    ...workspace,...inbox,terminalOpen,terminalHeight,
    toggleTerminal:()=>setTerminalOpen(v=>!v),
    setTerminalHeight:px=>{preference(TERMINAL_HEIGHT,px);setTerminalHeight(px);},
    openDoctor:()=>setDoctorOpen(true),
    appearance,
    settings:(project,section)=>open("project-section",{project,section}),
    member:(project,path)=>go("/hosts",{hostPath:["local",project.id,...path.split("/")]}),
    nav:view.nav,
    project:view.project,
    selection,
    request,
    home:()=>go("/"),
    go:navigate,
    newChat:()=>createChat(view.project),
    newProjectChat:createChat,
    create:()=>show("new"),
    async move(kind,item,before){try{await request("move-sidebar",{kind,item,before});reload();}catch(e){fail(e.message);}},
    archive:archiveFromSidebar(selection,show,reload,fail),
    desktop,
    show,
    info:value=>open("info",value),
    edit:value=>open("edit",value),
    reviewDraft:(id,chat)=>reviewInstructionDraft(id,chat,view.nav.projects,open),
  };
  useTray(model,selection,fail);
  return h(Tips,null,h(LinkTransport.Provider,{value:request},h(Provider,null,h(Shell,{model,header:h(TopBar,{model,session:view.session})},
    error && h("p",{role:"alert",className:"px-6 py-3 text-destructive"},error),
    view.ready ? h(ViewBoundary,{key:location.pathname},
      h(React.Suspense,{fallback:h(RouteStatus)},h(Content,{model,view,updateHistory})))
      : h(RouteStatus,{failure:view.failure,retry:reload})),
    desktop.state && h(Completion,{request,state:desktop.state,navigate:go}),
    sideChat.open && sideDrawer(sideChat,view,setSideChat),
    doctorOpen && renderLazy(h(ProcessMonitorModal,{open:true,project:view.project,session:view.session,request,
      writable:view.project?.role !== "reader", onManageModels:()=>open("preferences",{section:"models"}),
      onClose:()=>setDoctorOpen(false)})),
    kind && h(Dialogs,{kind,model,detail,fail,reload,error}))));
}
createRoot(document.getElementById("root")).render(
  h(ViewBoundary,null,h(
    ThemeProvider,
    {
      attribute: "class",
      defaultTheme: "dark",
      enableSystem: true,
      disableTransitionOnChange: true,
      storageKey: "sciauto_theme",
    },
    h(App),
  )),
);
