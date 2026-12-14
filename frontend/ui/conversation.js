import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { t as Icon } from "./HugeiconsIcon-DCG0XTol.js";
import { t as ArrowUp } from "./ArrowUp02Icon-DdXzxfyQ.js";
import { t as Menu, h as Trigger, r as Content, c as RadioGroup, l as RadioItem } from "./dropdown-menu-Dargi7P8.js";
import { i as Streamdown } from "./chunk-BO2N2NFS-qeCpb_RQ.js";
/* ORIGINAL_MATH_PLUGIN_IMPORT */

import {EditorField,AttachmentChips,NativeFiles,AddMenu,uploadValues,fileDrop,useSkills,selectedSkills} from "./sciauto-home.js";
import {MemberPicker} from "./sciauto-member-picker.js";
import * as sessionMenuMod from "./sciauto-session-menu.js";
import { ChatState, readSessionReviewerMode, writeSessionReviewerMode } from "./sciauto-chat-state.js";
import * as agentInstructionsMod from "./sciauto-agent-instructions.js";
import * as contextMeterMod from "./sciauto-context-meter.js";
import * as toolPermsMod from "./sciauto-tool-permissions.js";
import * as proseCraftMod from "./sciauto-prose-craft.js";
import * as modelPickerMod from "./sciauto-model-picker.js";
import {HomeMenus} from "./sciauto-home-menus.js";
import {i as TipTrigger,n as TipBody,t as Tip} from "./tooltip-uef2cZUf.js";

const React = react(), h = React.createElement;
const SessionMenu = sessionMenuMod.SessionMenu, clusterPrompt = sessionMenuMod.clusterPrompt || (x => x);
const ChatInstructions = agentInstructionsMod.ChatInstructions || (() => null);
const ContextMicroRing = contextMeterMod.ContextMicroRing || (() => null);
const ToolPermissions = toolPermsMod.ToolPermissions || (() => null);
const StudioModelPicker = modelPickerMod.StudioModelPicker || (() => null);
const markdownClasses = "" /* ORIGINAL_MARKDOWN_CLASSES */;
export const LinkTransport=React.createContext(null);
const controls = {table: false, mermaid: false, code: {copy: true, download: false}};

function LinkDetails({href,title,children}){
  const request=React.useContext(LinkTransport),[data,set]=React.useState(null);
  React.useEffect(()=>{
    const abort=new AbortController();
    request?.("link-preview",{url:href},abort.signal).then(result=>{if(!abort.signal.aborted)set(result);}).catch(()=>{});
    return ()=>abort.abort();
  },[request,href]);
  return h("span",{"aria-label":"链接预览",className:"block w-72 break-words"},
    data?.image&&h("img",{alt:"",src:data.image,className:"mb-1 w-full rounded-md"}),
    h("strong",{className:"block"},data?.title||title||children),
    data?.description&&h("span",{className:"block"},data.description),h("span",{className:"block opacity-70"},href));
}
function MarkdownAnchor({href,title,children}){
  const anchor=h("a",{href,title,target:"_blank",rel:"noopener noreferrer"},children);
  if(!/^https?:\/\//i.test(href||""))return anchor;
  return h(Tip,null,h(TipTrigger,{render:anchor},children),
    h(TipBody,{className:"w-80"},h(LinkDetails,{href,title},children)));
}
const markdownParts={a:MarkdownAnchor};
const streamdownPlugins = null /* ORIGINAL_STREAMDOWN_PLUGINS */;
export function Reply({text,streaming=false}) {
  return h(Streamdown, {mode: streaming?"streaming":"static", skipHtml: true, parseIncompleteMarkdown: streaming,
    ...(streamdownPlugins ? { plugins: streamdownPlugins } : {}),
    className: markdownClasses, controls, components:markdownParts}, text);
}

export function Models({items, model, label, icon, disabled, reload, choose}) {
  const button = h(Button, {
    type: "button", variant: "ghost", disabled, "aria-label": "选择模型",
    className: "h-7.5 min-w-0 shrink gap-1.5 px-2.5 text-[13px] font-medium text-muted-foreground transition-none",
  }, ...(icon?[icon]:[]), h("span", {className: "truncate"}, label || "选择模型"));
  return h(Menu, {onOpenChange: open => { if (open) reload(); }},
    h(Trigger, {render: button, disabled}),
    h(Content, {align: "start", side: "top", className: "w-auto"},
      h(RadioGroup, {value: model || "", onValueChange: choose},
        items.map(item => h(RadioItem, {key: item.id, value: item.id}, item.label))),
      !items.length && h("span", {className: "px-2 py-1.5 text-sm"}, "暂无可选模型")));
}

function useAttachments(chat, project, request){
  const key="sciauto.files."+project.id+"."+chat.session.id;
  const [files,setFiles]=React.useState(()=>{try{return JSON.parse(globalThis.sessionStorage?.getItem(key)||"null") || [];}catch{return [];}});
  const [picker,show]=React.useState(false), input=React.useRef(null);
  function save(next){try{globalThis.sessionStorage?.setItem(key,JSON.stringify(next));}catch{}setFiles(next);}
  function append(list){
    const next=[...files,...list];
    if(next.length>12)throw Error("每次最多可添加 12 个附件");
    save(next);
  }
  async function upload(list){
    try{
      chat.pending="正在解析科研附件…";
      chat.notify();
      append(await uploadValues(list,{request,project:project.id}));
      chat.notice="";
    }catch(e){chat.notice=e.message;}
    finally{chat.pending="";chat.notify();}
  }
  function picked(id,row){if(id===project.id)append([row]);show(false);}
  return {files,picker,show,input,upload,picked,clear:()=>save([]),remove:index=>save(files.filter((_,i)=>i!==index))};
}

function canSubmitTurn(chat,draft,attachmentCount){
  if(chat.canSteerActive && draft.trim())return true;
  if(chat.disabled)return false;
  if(chat.available(draft))return true;
  return attachmentCount>0 && chat.modelPublished;
}

function submitButton(chat,draft,attachmentCount){
  if(chat.session.stopId||chat.runningGoal){
    return h("div",{className:"inline-flex items-center gap-1"},
      chat.canSteerActive&&draft.trim()&&h(Button,{type:"submit",size:"sm",variant:"secondary","aria-label":"排队纠偏","data-sciauto-tip":"回车或点击将指令加入下一轮纠偏队列",className:"h-7 rounded-full px-2.5 text-xs"},"排队纠偏"),
      h(Button,{type:"button",size:"icon","aria-label":"停止回复","data-sciauto-tip":"停止回复",className:"size-7",disabled:chat.stopping,onClick:()=>chat.cancelTurn()},"■"));
  }
  return h(Button,{type:"submit",size:"icon",className:"size-7 transition-none",disabled:!canSubmitTurn(chat,draft,attachmentCount),"aria-label":"发送","data-sciauto-tip":"发送"},
    h(Icon,{icon:ArrowUp,strokeWidth:2,className:"size-4"}));
}

function dropEvents(chat,attachments){
  return {onDragOver:e=>{if(!chat.disabled && e.dataTransfer.types.includes("Files"))e.preventDefault();},
    onDrop:e=>fileDrop(e,chat.disabled?null:attachments.upload)};
}
function reportedTokens(telem) {
  if (!telem?.inputReportedRounds && !telem?.outputReportedRounds) return "本进程尚未观测到会话 Token 用量";
  const input = telem.inputReportedRounds ? telem.inputTokens : "未报告";
  const output = telem.outputReportedRounds ? telem.outputTokens : "未报告";
  const missing = telem.incompleteUsageRounds ? `，${telem.incompleteUsageRounds} 轮报告不完整` : "";
  return `本进程已报告 Token 合计 ${telem.totalTokens}（输入 ${input}，输出 ${output}${missing}）`;
}

export function ChatComposer({initial, project, reader, request, draft="", onDraft, onSent, onHistory, onData, onResearch, onNotebook, onEditFile, tasks=[], host, reviewerMode: controlledReviewerMode, onReviewerModeChange}) {
  const [, changed] = React.useReducer(() => ({}), null);
  const [chat] = React.useState(() => new ChatState(initial, reader, request, changed, onHistory));
  const [editingInstructions,showInstructions]=React.useState(false);
  const [showingPermDetails,setShowingPermDetails]=React.useState(false);
  const [localReviewerMode, setLocalReviewerMode] = React.useState(() => readSessionReviewerMode(project.id, initial.id));
  const reviewerOverride = controlledReviewerMode !== undefined ? controlledReviewerMode : localReviewerMode;
  const persistedReviewerMode = initial.reviewerPolicy?.model || initial.reviewerPolicy?.mode || "auto";
  const effectiveDisplayMode = reviewerOverride || persistedReviewerMode;
  chat.reviewerMode = reviewerOverride;
  chat.setReviewerMode = (nextMode) => {
    const cleaned = writeSessionReviewerMode(project.id, initial.id, nextMode);
    setLocalReviewerMode(cleaned);
    onReviewerModeChange?.(cleaned);
  };
  const editor=React.useRef(null),form=React.useRef(null),attachments=useAttachments(chat,project,request);
  const autoConfigured=React.useRef(false);

  React.useEffect(() => { chat.start(); return () => chat.stop(); }, [chat]);

  // Auto-select recommended model and research mode on fresh empty conversation
  React.useEffect(() => {
    if (reader || autoConfigured.current || !chat.catalog.items.length || chat.disabled) return;
    if (!chat.session.model) {
      autoConfigured.current = true;
      const modelObj = chat.catalog.items.find(m => m.id === chat.catalog.recommended);
      if (!modelObj) return;
      chat.chooseStage("balanced").then(() => {
        if (chat.session.model === modelObj.id && !chat.session.options) {
          const effort = modelObj.supportsEffort !== false ? "high" : "default";
          return chat.configure({ mode: "research", effort });
        }
      });
    } else if (!chat.session.options && !initial.messages?.length) {
      autoConfigured.current = true;
      const modelObj = chat.catalog.items.find(m => m.id === chat.session.model);
      const effort = modelObj?.supportsEffort !== false ? "high" : "default";
      Promise.resolve(chat.configure({ mode: "research", effort })).catch(() => {});
    }
  }, [chat.catalog.version, chat.session.model, reader]);

  const skills=useSkills(request,project.id,message=>{chat.notice=message;chat.notify();});
  const skillKey="sciauto.selected-skills."+project.id+"."+initial.id;
  function remembered(){try{return JSON.parse(globalThis.sessionStorage?.getItem(skillKey)||"{}");}catch{return {};}}
  function remember(row){
    if(row.kind==="skill")try{globalThis.sessionStorage?.setItem(skillKey,JSON.stringify({...remembered(),[row.slug]:row.stamp}));}catch{}
  }
  const reviewer = chat.catalog.version || chat.catalog.error ? chat.catalog.reviewerModel : chat.session.reviewerModel;
  const effectiveReviewerId = effectiveDisplayMode === "off" ? "" : (effectiveDisplayMode !== "auto" ? effectiveDisplayMode : reviewer);
  const reviewerLabel = chat.catalog.items.find(row => row.id === effectiveReviewerId)?.label || effectiveReviewerId;

  function submit(event){
    event.preventDefault();
    const baseDraft = draft.trim() ? draft : (attachments.files.length ? "请阅读并分析所附科研文件，给出关键发现与建议。" : draft);
    const effectiveDraft = clusterPrompt(baseDraft, chat.clusterMode && !chat.canSteerActive);
    const cleanAttachments = attachments.files.map(f => f.ticket
      ? f
      : (f.stagedPath
        ? { name: f.name, stagedPath: f.stagedPath, stagedReceipt: f.stagedReceipt, size: f.size, sha256: f.sha256, kind: f.kind, text: f.text }
        : { name: f.name, text: f.text }));
    const isAgentGoal = /^\/goal(?:\s|$)/i.test(effectiveDraft.trim()) && !/^\/goal\s+(?:联合科研|clear|stop|off|reset|none|cancel)/i.test(effectiveDraft.trim());
    const files=[...cleanAttachments,...selectedSkills(remembered(),baseDraft),...(isAgentGoal?[{agentWorkflow:true}]:[])];
    chat.send(effectiveDraft,()=>{editor.current?.clear();attachments.clear();try{globalThis.sessionStorage?.removeItem(skillKey);}catch{}onSent?.(draft);},files);
  }
  const otherTasks=tasks.filter(t=>t.id!==initial.id);
  const inputLocked = chat.disabled && !chat.canSteerActive;
  const field={
    disabled:inputLocked,
    tasks:otherTasks,
    skills,
    request,
    project:project.id,
    chat:initial.id,
    placeholder:chat.canSteerActive?"模型推理中：直接输入并按回车即可排队下一轮纠偏要求…":undefined,
    members:{upload:attachments.upload},
  };
  const telem = chat.session?.telemetry || initial?.telemetry || null;
  const activeModelObj = chat.catalog.items.find(m => m.id === chat.session.model);
  const applyPermPreset = async (preset) => {
    const permData = chat.session?.toolPermissions;
    if (reader || !permData || !request) return;
    const scope = { project: project.id, chat: chat.session.id };
    try {
      if (preset === "inherit") {
        for (const tool of Object.keys(permData.tools || {})) {
          const rev = permData.policies?.[tool]?.revision ?? 0;
          const rec = await request("tool-policy", { ...scope, tool, mode: "project", revision: rev });
          chat.policyReceipt(scope, rec);
        }
      } else {
        const receipt = await request("lab-resources", {
          project: scope.project,
          op: "r16-permission-preset",
          args: { chat: scope.chat, preset, expected: permData.policyVersion },
        });
        chat.policyReceipt(scope, receipt);
      }
    } catch (err) {
      if (err?.code === "tool_policy_changed") {
        await chat.read();
        chat.notify();
      } else {
        chat.notice = err?.message || "更新工具执行权限失败";
        chat.notify();
      }
    }
  };
  const permissionControl = !reader && chat.session?.toolPermissions ? {
    session: chat.session,
    onSelectPreset: applyPermPreset,
    onOpenDetails: () => setShowingPermDetails(v => !v),
  } : null;

  return h(React.Fragment,null,
    chat.status && h("p",{role:"status",className:"px-3 py-1 text-sm text-muted-foreground"},chat.status),
    showingPermDetails && !reader && h("div",{"data-session-permission-details":"true",className:"mb-2 rounded-2xl border bg-popover p-3 text-xs shadow-sm"},
      h("div",{className:"mb-2 flex items-center justify-between border-b pb-1.5"},
        h("strong",{className:"font-medium text-foreground"},"细粒度工具执行权限与护栏记录"),
        h("button",{type:"button","aria-label":"关闭细粒度权限面板",onClick:()=>setShowingPermDetails(false),className:"sciauto-icon-action"},"×")),
      h(ToolPermissions,{session:chat.session,request,writable:!reader,update:onHistory,inlineOnly:false})),
    h("form",{ref:form,className:"relative w-full rounded-3xl border bg-chat-input py-1 shadow-sm",onSubmit:submit,
      ...dropEvents(chat,attachments)},
      h(AttachmentChips,{files:attachments.files,disabled:chat.disabled,remove:attachments.remove}),
      h(NativeFiles,{input:attachments.input,disabled:chat.disabled,upload:attachments.upload}),
      h("div",{inert:inputLocked || undefined,"aria-label":"会话草稿"},h(EditorField,{editor,form,draft,onDraft,state:field,remember})),
      h("div",{className:"flex flex-nowrap items-center justify-between gap-3 px-2.5 pb-1"},
        h("div",{className:"flex min-w-0 flex-1 flex-nowrap items-center gap-1.5 overflow-x-auto no-scrollbar"},
          h(HomeMenus,{tasks:otherTasks,skills,host,pick:row=>{remember(row);editor.current.insertMention(row);}},menus=>
            h(AddMenu,{menus,research:onResearch,notebook:onNotebook,editFile:onEditFile,locked:chat.disabled,upload:()=>attachments.input.current.click(),member:()=>attachments.show("file"),dataFigure:()=>attachments.show("data")})),
          !reader && h(StudioModelPicker,{
            items:chat.catalog.items,
            capabilities:chat.catalog.capabilities,
            recommendations:chat.catalog.recommendations,
            activeModelId:chat.session.model||"",
            activeLabel:activeModelObj?.label||chat.session.label||"",
            routingStage:chat.session.routingStage||(chat.session.model?"locked":"balanced"),
            writable:!reader,
            disabled:chat.disabled,
            projectId:project.id,
            request,
            onChooseModel:id=>chat.choose(id),
            onChooseStage:st=>st==="locked"?(chat.session.model&&chat.choose(chat.session.model)):chat.chooseStage(st),
            onReloadModels:()=>chat.models(),
          }),
          h(SessionMenu,{
            chat,
            onInstructions:()=>showInstructions(true),
            onCompact:()=>chat.send("/compact",()=>{}),
            permissionControl,
          })),
        h("div",{className:"flex shrink-0 flex-nowrap items-center gap-1.5"},
          !reader && h(ContextMicroRing,{
            project:project.id,
            chatId:chat.session.id,
            modelId:chat.session.model,sampleRevision:JSON.stringify([chat.session.stopId,chat.session.telemetry?.lastJob,chat.session.toolEventStream?.generation]),
            messages:chat.session.messages || initial.messages || [],
            telemetry:telem,
            telemetrySummary:reportedTokens(telem),
            windowLabel:activeModelObj?.window || "",
            onCompact:()=>chat.send("/compact",()=>{}),
            request,
            disabled:chat.disabled,
          }),
          !reader && h("button",{
            type:"button",
            "data-composer-sidechat-trigger":"true",
            "data-sciauto-tip":"打开旁路快问抽屉 (/btw)",
            onClick:()=>{if(typeof window!=="undefined")window.dispatchEvent(new CustomEvent("sciauto-open-side-chat",{detail:{project:project.id,chat:initial.id}}));},
            className:"sciauto-composer-pill inline-flex h-7 shrink-0 items-center rounded-full px-2.5 text-xs text-muted-foreground hover:bg-muted/70 hover:text-foreground",
          },"/btw"),
          submitButton(chat,draft,attachments.files.length)))),
    editingInstructions&&h(ChatInstructions,{project:project.id,chat:initial.id,request,close:()=>showInstructions(false)}),
    attachments.picker && h(MemberPicker,{project,projects:[project],request,mode:attachments.picker,done:attachments.picked,
      onData:row=>{attachments.show(false);onData?.(row);},close:()=>attachments.show(false)}));
}
