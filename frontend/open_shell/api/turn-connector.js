// A research connector is an explicit one-turn capability, never a draft attachment.
import { recommendedModelId } from "../../ui/chat-state.mjs";

const INVALID = "本轮 MCP 连接器授权已失效，请重新选择。";
const METHODS = ["http","sse","stdio"];
const valid = value => typeof value === "string" && Boolean(value.trim());

export async function connectorRows(request,project,signal) {
  const directory = await request("connectors",{project},signal);
  if (directory?.canProbe !== true || !Array.isArray(directory.items)) return null;
  return directory.items.filter(item => valid(item?.name) && valid(item.version) &&
    !item.migrationRequired && METHODS.includes(item.config?.type))
    .map(({name,version,config})=>({name,version,type:config.type}));
}

export function sameRegistration(rows,selected) {
  return rows?.some(r=>r.version===selected.version && r.name===selected.name);
}

export function modeWarning(mode) {
  if (mode==="multi" || mode==="plan") return "规划与多智能体目标不使用外部 MCP";
  if (mode==="quick" || mode==="solo") return "切换到单智能体以使用科研工具";
  return "";
}

function toolWarning({session,permPreset,procSummary}) {
  const permissions=session?.toolPermissions;
  if (permissions?.sandboxOnly || [permPreset,permissions?.preset].includes("sandbox_auto"))
    return "容器沙箱已限制联网、技能工具和 MCP";
  if (procSummary?.safeMode) return "安全模式已暂停扩展工具";
  return "";
}

function roleWarning({activeProject}) {
  if (activeProject?.role && activeProject.role!=="owner") return "仅工程所有者可选用外部 MCP";
  return "";
}

function unavailable(state,blocked=toolWarning(state)) {
  const {session,agentMode}=state;
  if (session && (session.active || session.pendingTurn)) return "当前任务结束并核对后可选";
  return blocked || roleWarning(state) || modeWarning(agentMode) || modeWarning(session?.options?.mode);
}

export function connectorHint(draft,mode,{blocked,selected,toolBlock}) {
  if (/@mcp\b/i.test(draft) && !selected)
    return blocked || modeWarning(mode) || "如需外部工具，请在会话选项中选择本轮 MCP";
  if (/@skill\b/i.test(draft)) return toolBlock;
  return "";
}

function currentModel(state) {
  return state.session?.model || state.homeModel || recommendedModelId(state.catalog);
}

export function matchesConnector(state,selection) {
  return state.activeProject?.id===selection.project && (state.session?.id||"")===selection.chat &&
    currentModel(state)===selection.model && !unavailable(state);
}

export function connectorControls(ctx,state) {
  const {curPid:project,curCid:chat,store}=ctx;
  const connectorSelection=state.connectorSelection;
  function onSelectConnector(row) {
    const live=store.getSnapshot();
    if (!ctx.ownsSelection() || live.connectorSelection!==connectorSelection) return;
    if (!row) return store.patch({connectorSelection:null});
    const grant={project,chat,model:currentModel(state),name:row.name,version:row.version};
    if (!ctx.writable || !ctx.canUseCatalog() || !matchesConnector(live,grant)) return;
    store.patch({connectorSelection:grant});
  }
  const toolBlock=toolWarning(state);
  return {connectorSelection,onSelectConnector,toolBlock,connectorBlock:unavailable(state,toolBlock)};
}

function validGrant(input,grant) {
  const state=input.store.getSnapshot();
  return input.ownsSelection() && state.connectorSelection===grant && matchesConnector(state,grant) &&
    input.curPid===grant.project && input.curCid===grant.chat && currentModel(input)===grant.model;
}

function researchMessage({curCid,session},mode) {
  return ["single","dual"].includes(mode) && (!curCid || session?.options?.mode==="research");
}

function checkRequest(input,mode) {
  if (input.decisionPayload || input.overrideText!=null || input.session?.active || !researchMessage(input,mode))
    throw Error("仅普通科研消息可使用本轮 MCP，请重新选择。");
  if (input.stagedFiles.length>=12) throw Error("本轮 MCP 占用一个附件名额，请最多选择 11 个附件。");
}

// Check the exact registered version on send. The host also checks the binding and trust.
export async function consumeConnector(input,mode) {
  const {connectorSelection:grant,store}=input;
  if (!grant || store.getSnapshot().connectorSelection!==grant) throw Error(INVALID);
  const {name,version}=grant;
  try {
    checkRequest(input,mode);
    if (!validGrant(input,grant)) throw Error(INVALID);
    const rows=await connectorRows(input.req,grant.project).catch(()=>null);
    if (!validGrant(input,grant) || !sameRegistration(rows,grant))
      throw Error(INVALID);
    return {researchConnector:{name,version}};
  } finally {
    if (store.getSnapshot().connectorSelection===grant) store.patch({connectorSelection:null});
  }
}
