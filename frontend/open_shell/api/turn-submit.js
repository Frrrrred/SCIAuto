// Command router & turn submission service for SCIAuto Open Workbench.
import { initializeResearchFiles, makeIntent, stageAttachments } from "./rpc-client.js";
import { teamDraft,teamPayload } from "./team-options.js";
import { connectorControls,consumeConnector } from "./turn-connector.js";
import { draftKey } from "../store/draft-store.js";
import { navigateWorkspace } from "../router/spa-router.js";
import { catalogModel, effortForModel, reconcileEffortForModel } from "../../ui/chat-state.mjs";

const RESPONSE_STYLE_ALIASES = {
  concise: "concise",
  rigorous: "rigorous",
  formal_sci: "rigorous",
  reviewer: "reviewer",
  feynman: "feynman",
  explanatory: "feynman",
};

export function resolveActiveResponseStyle(explicitStyle = null) {
  if (typeof explicitStyle === "string" && explicitStyle.trim()) {
    return RESPONSE_STYLE_ALIASES[explicitStyle.trim().toLowerCase()] || "";
  }
  try {
    const craftRaw = globalThis.localStorage?.getItem?.("sciauto.prose.craft");
    if (craftRaw) {
      const parsed = JSON.parse(craftRaw);
      const st = String(parsed?.style || "").trim().toLowerCase();
      if (RESPONSE_STYLE_ALIASES[st]) return RESPONSE_STYLE_ALIASES[st];
    }
    const legacy = String(globalThis.localStorage?.getItem?.("sciauto.responseStyle") || "").trim().toLowerCase();
    return RESPONSE_STYLE_ALIASES[legacy] || "";
  } catch {
    return "";
  }
}

function localCommand(raw, cid) {
  if (/^\/vibe-init(?:\s|$)/i.test(raw)) return "/vibe-init";
  if (/^\/permissions(?:\s|$)/.test(raw)) return "/permissions";
  if (/^\/btw(?:\s|$)/.test(raw)) return "/btw";
  if (raw === "/compact" && !cid) return null;
  return Object.hasOwn(commands, raw) ? raw : null;
}

export function readOnlyPrompt(text) {
  const command = localCommand(text.trim());
  return Boolean(command && !["/vibe-init", "/permissions", "/clear"].includes(command));
}

function isSupplement(session, decision) {
  return session?.active && session.stopId && !decision;
}

export function requiresModelCatalog(text, session, decision = null) {
  return !localCommand(text.trim(), session?.id) && !isSupplement(session, decision);
}

async function newChatId(request,project) {
  const created = await request("new-chat", { project });
  if (created?.ok === false || !hasReceiptId(created) || created.project !== project)
    throw Error("无法确认新会话，请核对工程会话列表。");
  return created.id;
}

export async function createConversation(store,request,project,follow,ownsSelection) {
  const state=store.getSnapshot();
  if (!project || state.creatingChat) return;
  if (!ownsSelection()) return;
  store.patch({creatingChat:true,errorBanner:""});
  try {
    const id=await newChatId(request,project);
    if (ownsSelection()) await follow(project,id);
  } catch (err) {
    if (ownsSelection()) store.patch({errorBanner:err?.message || "新建对话失败"});
  } finally {
    store.patch({creatingChat:false});
  }
}

export function sendModel(session, catalog, homeModel = "") {
  const id = session?.model || homeModel || catalog?.recommended;
  return id && catalog?.items?.some((item) => item.id === id) ? id : "";
}

async function confirmChoice(ctx,model) {
  const {curPid:project,curCid:chat,catalog,req,ownsSelection}=ctx;
  const selection={project,chat,model,version:catalog.version};
  const saved=await req("choose",selection);
  if (saved?.model!==model) throw Error("未确认切换到所选模型，请刷新模型列表。");
  const options=saved.options || ctx.session.options || {};
  const {value}=effortForModel(catalogModel(catalog,model),options.effort);
  if (options.effort && options.effort!==value && ownsSelection()) {
    const updated=await req("options",{...selection,options:{...options,effort:value}});
    if (updated?.options?.effort!==value || (updated.model && updated.model!==model))
      throw Error("模型已变更，请重新核对推理强度。");
    return {...saved,options:updated.options};
  }
  return saved;
}

function publishChoice(ctx,saved,choice) {
  const current=ctx.store.getSnapshot().session;
  if (current?.id!==ctx.curCid) return;
  const session={...current,model:saved.model,options:saved.options || current.options,routingStage:saved.routingStage};
  const noticeBanner=current.messages?.length ? {tone:"ok",text:"已切换模型，后续回复将使用新模型。"} : null;
  ctx.store.patch({...choice,session,noticeBanner});
}

export async function chooseComposerModel(ctx,model) {
  const {writable,ownsSelection,canUseCatalog,lock,store,curPid,curCid}=ctx;
  if (!writable || lock.current || !canUseCatalog() || !ctx.catalog?.items?.some(item=>item.id===model)) return false;
  const choice={homeModel:model,effortSelection:null};
  if (!curCid) { store.patch(choice); return true; }
  let confirmed=false;
  lock.current=true;
  store.patch({switchingModel:lock,errorBanner:"",noticeBanner:null});
  try {
    const saved=await confirmChoice(ctx,model);
    if (ownsSelection()) { publishChoice(ctx,saved,choice); confirmed=true; }
  } catch (error) {
    if (ownsSelection()) store.patch({errorBanner:error?.message || "切换模型失败"});
  } finally {
    try { if (ownsSelection()) await ctx.loadSession(curPid,curCid); }
    finally {
      lock.current=false;
      if (store.getSnapshot().switchingModel===lock) store.patch({switchingModel:false});
    }
  }
  return confirmed && ownsSelection() && store.getSnapshot().session?.model===model;
}

// Home changes stay local. Existing chats publish only acknowledged options for this selection.
export async function saveSessionOptions(ctx,change,local){
  const {writable,ownsSelection,curPid,curCid,session,store,lock}=ctx;
  if(!writable||!ownsSelection()||lock.current)return;
  const needsSave=curPid&&curCid&&session?.model&&Object.entries(change).some(([key,value])=>
    (session.options?.[key]??(key==="mode"?"research":undefined))!==value);
  if(!needsSave)return store.patch(local);
  if(!ctx.canUseCatalog())return store.patch({errorBanner:"模型目录已改变，请刷新后重试"});
  const options={...session.options,...change};
  lock.current=true;
  try{
    const saved=await ctx.req("options",{project:curPid,chat:curCid,version:ctx.catalog.version,model:session.model,options});
    if(!ownsSelection())return;
    if(Object.entries(options).some(([key,value])=>saved?.options?.[key]!==value))throw Error("会话选项未获确认，请重新加载");
    store.patch(local);
    await ctx.loadSession(curPid,curCid);
  }catch(error){
    if(ownsSelection())store.patch({errorBanner:error?.message||"会话选项保存失败"});
  }finally{lock.current=false;}
}

export function supportsModelEffort(catalog,id){
  return effortForModel(catalogModel(catalog,id)).levels.length>0;
}

export function composerEffort({session,catalog,homeModel,effortSelection:choice,activeProject}){
  if(session?.model)return session.options?.effort;
  if(choice && choice.version===catalog?.version && choice.model===sendModel(session,catalog,homeModel)
      && choice.project===(activeProject?.id||"") && choice.chat===(session?.id||""))return choice.value;
}

export function changeComposerEffort(ctx,homeModel,value){
  if(!ctx.canUseCatalog())return;
  const model=sendModel(ctx.session,ctx.catalog,homeModel);
  const {levels}=effortForModel(catalogModel(ctx.catalog,model));
  if(!levels.length || (value!=="default" && !levels.includes(value)))return;
  const effortSelection={project:ctx.curPid,chat:ctx.curCid,version:ctx.catalog.version,model,value};
  return saveSessionOptions(ctx,{effort:value},{effortSelection});
}

export const REVIEWER_UNAVAILABLE = "指定审校模型不可用或目录已改变，请重新选择。";

export function resolveReviewerModel(selectedModel, catalog, reviewerModel = "", agentMode = "single", selection = null) {
  const items = Array.isArray(catalog?.items) ? catalog.items : [];
  if (reviewerModel) {
    if (selection && (selection.version !== catalog?.version || selection.model !== reviewerModel)) return null;
    return reviewerModel !== selectedModel && items.some(item => item.id === reviewerModel) ? reviewerModel : null;
  }
  if (agentMode === "dual") {
    const primaryVendor = String(selectedModel || "").split(/[-/:]/)[0].toLowerCase();
    const diffVendor = items.find(
      (item) => item.id && item.id !== selectedModel && String(item.id).split(/[-/:]/)[0].toLowerCase() !== primaryVendor,
    );
    if (diffVendor) return diffVendor.id;
    const diffModel = items.find((item) => item.id && item.id !== selectedModel);
    if (diffModel) return diffModel.id;
  }
  return null;
}

export async function changePermissionPreset(req, store, project, session, preset, ownsSelection) {
  const expected = session?.toolPermissions?.policyVersion;
  if (!session?.id || !expected) throw Error("请先打开会话并加载当前工具权限。");
  const receipt = await req("lab-resources", {
    project, op: "r16-permission-preset", args: { chat: session.id, preset, expected },
  });
  if (receipt?.preset !== preset || !receipt.policyVersion) throw Error("无法确认工具权限，请刷新会话。");
  if (!ownsSelection()) return;
  store.patch(({ session: current }) => {
    if (current?.id !== session.id || current.toolPermissions?.policyVersion !== expected) return;
    return { session: { ...current, toolPermissions: receipt }, permPreset: receipt.preset, errorBanner: "" };
  });
}

function sameTurn(state, target) {
  const { activeProject, session } = state;
  return target && session?.active && activeProject?.id === target.project &&
    session.id === target.chat && session.stopId === target.job;
}

export function stopPhase(state) {
  if (state.session?.active === "unknown") return "unknown";
  // A stop can retire the job token while the backend still reports an active
  // job. Without that token a supplement would become a new prompt.
  if (typeof state.session?.active === "string" && state.session.active && !state.session.stopId &&
      state.activeProject?.role !== "reader") return "unconfirmed";
  const turn = state.stoppingTurns?.find(item => sameTurn(state, item));
  return turn?.requested ? "requested" : turn ? "pending" : "";
}

export function canReleaseTurn({activeProject,session}) {
  if (!session?.id || !activeProject?.id || session.project !== activeProject.id) return false;
  return session.active === "unknown" && !session.stopId && ["owner","editor"].includes(activeProject.role) &&
    hasId(session.unconfirmedJob);
}

function acceptRelease(reply, target, drafts) {
  if (reply?.released !== true || reply.ok === false || Object.keys(target).some(k => reply[k] !== target[k]))
    throw Error("未确认解除本地占用，请刷新任务状态。");
  // Only the server knows which reservation belonged to this job. Never clear a newer draft.
  if (reply.homeIntent) drafts.finishIntent(target.project,"",reply.homeIntent);
  if (reply.turnIntent) drafts.finishIntent(target.project,target.chat,reply.turnIntent);
}

function canRefreshRelease(live, target) {
  // A turn event can have retired the session before the response.
  return live?.project === target.project && live.id === target.chat &&
    (!live.active || live.unconfirmedJob === target.job);
}

function reportReleaseError(store, target, error) {
  const {session} = store.getSnapshot();
  if (!canRefreshRelease(session, target) || session.unconfirmedJob !== target.job) return;
  store.patch({errorBanner:error?.message || "未确认解除本地占用，请刷新任务状态。"});
}

export async function releaseUnconfirmedTurn({store,req,session,draftStore,ownsSelection,refresh}) {
  const state = store.getSnapshot();
  if (!ownsSelection() || state.session !== session || !canReleaseTurn(state)) return;
  const {project,id:chat,unconfirmedJob:job} = session;
  const target = {project,chat,job};
  const key = draftKey(project,chat);
  if (state.sendingKeys.includes(key)) return;
  store.patch({sendingKeys:[...state.sendingKeys,key],errorBanner:""});
  try {
    const reply = await req("release-unconfirmed-turn",target);
    acceptRelease(reply, target, draftStore);
    if (ownsSelection() && canRefreshRelease(store.getSnapshot().session, target)) await refresh();
  } catch (error) {
    if (ownsSelection()) reportReleaseError(store, target, error);
  } finally {
    store.patch(({sendingKeys}) => ({sendingKeys:sendingKeys.filter(k=>k!==key)}));
  }
}

export async function stopTurn({ store, req, ownsSelection, writable, session, curPid, curCid, loadSession }) {
  const target = { project: curPid, chat: curCid, job: session?.stopId };
  const current = () => ownsSelection() && sameTurn(store.getSnapshot(), target);
  if (!writable || !curPid || !curCid || !target.job || !current() || stopPhase(store.getSnapshot())) return;
  store.patch(s => ({ stoppingTurns: [...(s.stoppingTurns || []), target], errorBanner: "" }));
  try {
    const reply = await req("stop-turn", target);
    if (!current()) return;
    if (reply?.ok === false || reply?.requested !== true ||
        Object.keys(target).some(k => Object.hasOwn(reply,k) && reply[k] !== target[k])) throw Error();
    // The server accepted a stop request. Only a conversation read confirms completion.
    await loadSession(curPid, curCid);
    if (current()) store.patch(s => ({
      stoppingTurns: s.stoppingTurns.map(item => item === target ? { ...target, requested:true } : item),
    }));
  } catch {
    if (current()) store.patch({ errorBanner: "未确认停止，请核对任务状态后再决定是否重试。草稿和附件已保留。" });
  } finally {
    store.patch(s => ({ stoppingTurns: s.stoppingTurns.filter(turn => turn !== target) }));
  }
}

export async function dispatchWorkbenchPrompt(input) {
  const { curPid, curCid, store, ownsSelection = () => true } = input;
  const raw = input.rawText.trim();
  const key = draftKey(curPid, curCid);
  const pending = store.getSnapshot ? store.getSnapshot().sendingKeys : [];
  if (!raw || !curPid || pending.includes(key)) return;
  const submitted = draftCleanup(input, raw);
  store.patch({ sendingKeys: [...pending, key], errorBanner: "" });
  try {
    await dispatch({ ...input, ownsSelection, submitted }, raw, submitted.clear);
  } catch (err) {
    if (ownsSelection()) store.patch({ errorBanner: err?.message || "提交请求未成功" });
  } finally {
    submitted.release?.();
    store.patch(({ sendingKeys, outgoing }) => {
      const next = { ...outgoing };
      delete next[key];
      return { sendingKeys: sendingKeys.filter(k => k !== key), outgoing: next };
    });
  }
}

function openManuscript({ store }) {
  store.patch(s => ({ routeState: { ...s.routeState, surface: "/manuscript" } }));
  navigateWorkspace("/manuscript", store);
}

export async function stageDraftFiles({req,store,curPid,attachmentKey,writable,ownsSelection,setStagedFiles}, files=[]) {
  if (!curPid || !files.length || !writable || !ownsSelection()) return;
  // Two batches in one draft can finish in either order. Each owns its own pending marker.
  const batch={key:attachmentKey};
  store.patch(({stagingBatches})=>({stagingBatches:[...stagingBatches,batch]}));
  try {
    const {uploaded,failed}=await stageAttachments(req,curPid,files);
    if (failed.length && ownsSelection()) store.patch({errorBanner:"以下附件未确认，请核对后补传 "+failed.join("、")});
    if (uploaded.length) setStagedFiles((prev) => [...prev, ...uploaded]);
  } finally {
    store.patch(({stagingBatches})=>({stagingBatches:stagingBatches.filter(item=>item!==batch)}));
  }
}

function removeSubmittedFiles({ setStagedFiles, stagedFiles }) {
  setStagedFiles(files => files.filter(file => !stagedFiles.includes(file)));
}

const hasId = id => typeof id === "string" && id.trim() !== "";
const hasReceiptId = result => hasId(result?.id);

function confirmsSupplement(result, { job, intent, text }) {
  return Array.isArray(result?.supplements) && result.supplements.some(note =>
    note?.job === job && note.intent === intent && note.text === text && ["waiting", "bound"].includes(note.state));
}

// Only {} proves there is no reservation. A failed read never authorizes a write.
function unreserved(result) {
  return result !== null && typeof result === "object" && !Array.isArray(result) && !Object.keys(result).length;
}

const mayHaveCommitted = error => error instanceof TypeError || error instanceof SyntaxError || error?.status >= 500;

const homeReceipt = {
  status:"home-status", ack:"ack-home-turn", label:"首发任务",
  pending: ({activeProject},chat) => activeProject?.pendingHome?.find(item => item.id === chat),
};
const turnReceipt = {
  status:"turn-status", ack:"ack-turn", label:"消息",
  pending: ({session}) => session?.pendingTurn,
};

async function acknowledge(store, req, { project, id, intent }, type) {
  const reply = await req(type.ack, {project, chat:id, intent});
  if (reply?.acknowledged !== true) throw Error("无法确认回执，稍后可再次核对。");
  const view = store.getSnapshot(), {activeProject,session} = view;
  if (type === homeReceipt) {
    if (activeProject?.id !== project) return;
    const item = type.pending(view, id);
    if (item?.intent === intent)
      store.patch({activeProject:{...activeProject,pendingHome:activeProject.pendingHome.filter(p => p !== item)}});
  } else if (ownsReceipt(view,{project,chat:id,intent},type)) {
    store.patch({session:{...session,pendingTurn:null}});
  }
}

const receiptStates = new Map(Object.entries({
  done:"已完成", complete:"已完成", running:"目标执行中", failed:"执行失败", stopped:"已停止",
  queued:"已登记，等待执行", armed:"准备执行", sent:"已发送", unknown:"状态待确认", paused:"已暂停", blocked:"受阻",
  ready:"已创建，等待启动", resume:"已中断，等待恢复",
}));

export const taskStatusLabel = status => receiptStates.get(status) || "状态待确认";
const terminal = status => ["done","failed","stopped"].includes(status);
const unconfirmed = status => ["queued","armed","sent","unknown"].includes(status);

function validateReceipt(receipt, body, type) {
  verifyEcho(receipt, body);
  const status = receipt?.status;
  const known = type === homeReceipt ? receiptStates.has(status) : terminal(status) || unconfirmed(status);
  if (!known || receipt.project !== body.project || receipt.id !== body.chat || receipt.intent !== body.intent)
    throw Error("无法核实原任务，已保留待核对记录。请重新打开工程。");
}

function ownsReceipt(view, {project, chat, intent}, type, cleared = false) {
  const {activeProject,session} = view;
  if (!project || activeProject?.id !== project || session?.id !== chat || session.project !== project) return false;
  const item = type.pending(view, chat);
  return item ? item.id === chat && item.intent === intent : cleared;
}

export function checkPendingHome(store, req, item) {
  return checkPending(store, req, item, homeReceipt);
}

export function checkPendingTurn(store, req, item, drafts, loadSession) {
  return checkPending(store, req, item, turnReceipt, drafts, loadSession);
}

async function checkPending(store, req, item, type, drafts, loadSession) {
  const view = store.getSnapshot();
  if (type.pending(view, item.id) !== item) return;
  const body = {project:view.activeProject?.id, chat:item.id, intent:item.intent};
  const current = cleared => ownsReceipt(store.getSnapshot(), body, type, cleared);
  if (!current()) return;
  try {
    const receipt = await req(type.status, body);
    if (!current()) return;
    validateReceipt(receipt, body, type);
    await settleReceipt(store, req, current, type, receipt, drafts, loadSession);
  } catch (error) {
    if (current()) store.patch({ errorBanner:error?.message || "回执核对失败，请稍后重试。" });
  }
}

async function settleReceipt(store, req, current, type, receipt, drafts, loadSession) {
  const {project,id,intent,status} = receipt;
  const final = !unconfirmed(status);
  if (final) {
    await acknowledge(store, req, receipt, type);
    drafts?.finishIntent(project, id, intent);
    // Supersede any older conversation read that still contains this receipt.
    if (loadSession && current(true)) await loadSession(project, id);
  }
  if (!current(final)) return;
  const tone = ["done","complete","running"].includes(status) ? "ok" : "warn";
  const text = type.label + receiptStates.get(status) + "。本次核对未重新发送。";
  store.patch({noticeBanner:{tone,text}, errorBanner:""});
}

async function trackedReceipt({ req, ownsSelection }, action, body, retry, type) {
  const { project, intent, chat } = body;
  const lookup = async () => req(type.status, chat ? {project,chat,intent} : {project,intent});
  if (retry) {
    const found = await lookup();
    if (!unreserved(found) || !ownsSelection()) return found;
  }
  try {
    return await req(action, body);
  } catch (error) {
    if (!mayHaveCommitted(error)) throw error;
    const found = await lookup().catch(() => null);
    if (!hasReceiptId(found)) throw error;
    return found;
  }
}

function selectedSource({ stagedFiles = [], stagedFolder }) {
  const source = stagedFiles[0]?.ref;
  if (stagedFolder || stagedFiles.length > 1 || (stagedFiles.length && !source?.stagedReceipt))
    throw Error("初始化目录时可添加一个本地 TeX、Bib 文件或论文源码包。");
  return source;
}

async function initializeProject(input, topic) {
  const { curPid, activeProject, req, store, ownsSelection } = input;
  const source = selectedSource(input);
  const text = await initializeResearchFiles(req, curPid, topic || activeProject?.title, source);
  if (source) removeSubmittedFiles(input);
  if (ownsSelection()) store.patch({ rightCollapsed: false, rightTab: "files", noticeBanner: { tone: "ok", text } });
}

async function compactSession({ req, curPid, curCid, ownsSelection, loadSession, store }) {
  const { beforeBytes, afterBytes } = await req("compact-chat", { project: curPid, chat: curCid }) || {};
  if (!Number.isSafeInteger(beforeBytes) || !Number.isSafeInteger(afterBytes) || afterBytes < 0 || beforeBytes <= afterBytes)
    throw Error("无法确认上下文压缩结果，请刷新会话。");
  if (ownsSelection()) await loadSession(curPid, curCid);
  if (ownsSelection()) store.patch({ noticeBanner: { tone: "ok", text: `上下文压缩完成，节省 ${beforeBytes - afterBytes} 字节` } });
}

export function openRewind({ store, curPid, curCid }, turn = "") {
  store.patch({ rightCollapsed:false, rightTab:"files", rewindTarget:{ project:curPid, chat:curCid, turn } });
}

const commands = {
  "/doctor": ({ store }) => {
    store.patch(s => ({routeState:{...s.routeState,surface:"/settings",subSection:"environment"}}));
    navigateWorkspace("/settings/environment", store);
  },
  "/terminal": ({ store }) => store.patch(s => ({ termOpen: !s.termOpen })),
  "/rewind": input => openRewind(input),
  "/handoff": ({ store }) => store.patch({ rightCollapsed: false, rightTab: "context" }),
  "/btw": ({ store }, sideChatSeed) => store.patch({ sideChatSeed, sideChatOpen: true }),
  "/humanize": openManuscript,
  "/rebuttal": openManuscript,
  "/vibe-init": initializeProject,
  "/compact": compactSession,
  async "/clear"({ req, curPid, ownsSelection, followProject }) {
    const id = await newChatId(req, curPid);
    if (ownsSelection()) await followProject(curPid, id);
  },
  "/permissions"({ req, store, curPid, session, ownsSelection }, preset) {
    if (!["ask", "auto_edit", "sandbox_auto"].includes(preset)) throw Error("请选择 ask、auto_edit 或 sandbox_auto。");
    return changePermissionPreset(req, store, curPid, session, preset, ownsSelection);
  },
};

export function revealPendingDraft(store, key) {
  store.patch(({outgoing}) => {
    const entry = outgoing?.[key];
    if (entry?.hideDraft) return {outgoing:{...outgoing,[key]:{...entry,hideDraft:false}}};
  });
}

function draftCleanup(input, raw) {
  const { draftStore, curPid, curCid, overrideText, decisionPayload } = input;
  const original = draftStore?.getDraft?.(curPid, curCid);
  if (overrideText !== null || decisionPayload || original?.trim() !== raw) return { clear() {} };
  return watchSubmittedDraft(input,original);
}

function watchSubmittedDraft({ store, draftStore, curPid, curCid }, original) {
  // An edited draft is a new message even when the user eventually types the same text.
  const key = draftKey(curPid,curCid);
  let edited = false;
  const unchanged = () => !edited && draftStore.getDraft(curPid, curCid) === original;
  function onEdit() {
    if (edited || unchanged()) return;
    edited = true;
    revealPendingDraft(store,key);
  }
  return {
    get hideDraft() { return unchanged(); },
    release: draftStore.subscribe?.(onEdit),
    clear() {
      if (!unchanged() || store.getSnapshot().outgoing?.[key]?.hideDraft === false) return;
      edited = true;
      draftStore.clearDraft(curPid, curCid);
    },
  };
}

function reserveIntent({ draftStore, curPid, curCid }, action, body) {
  // Losing a response consumes the grant, not the receipt. Look up the same
  // submission on retry even when the next attempt carries no connector.
  // Only the host sees the authoritative digest including the exact version.
  const files=body.trackReceipt ? body.files?.filter(file=>!file?.researchConnector) : body.files;
  const fingerprint = JSON.stringify([action, { ...body, files, version: undefined }]);
  let retry = true;
  const generate = () => { retry = false; return makeIntent(); };
  const intent = draftStore?.intentFor?.(curPid, curCid, fingerprint, generate) || generate();
  const finish = () => draftStore?.finishIntent?.(curPid, curCid, intent);
  const type = body.trackReceipt ? (body.chat ? turnReceipt : homeReceipt) : null;
  return { request: { ...body, intent }, type, retry, finish };
}

function verifyEcho(result, request) {
  if (!result) return;
  if (result.ok === false) throw Error(result.message || "未确认任务状态，已保留草稿和附件。");
  const expected = { project: request.project, intent: request.intent, chat: request.chat ?? result.id };
  for (const [key, value] of Object.entries(expected)) {
    if (Object.hasOwn(result, key) && result[key] !== value) throw Error("回执与本次提交不符，请核对任务状态。");
  }
}

function outgoingMessage(input, action, request) {
  const entry = { project:input.curPid, chat:input.curCid, intent:request.intent,
    prompt:request.prompt, priorTurn:input.session?.messages?.at(-1)?.turn, hideDraft:Boolean(input.submitted.hideDraft) };
  if (action === "add-supplement")
    return {...entry,kind:"supplement",job:request.job,prompt:request.text};
  if (action === "start-goal" || (action === "start-home-turn" && request.prompt.startsWith("/goal ")))
    return {...entry,kind:"goal",prompt:input.rawText.trim()};
  return entry;
}

function echoSubmission(input, action, request) {
  const key = draftKey(input.curPid, input.curCid);
  const entry = outgoingMessage(input,action,request);
  input.store.patch(({ outgoing }) => ({ outgoing: { ...outgoing, [key]:entry } }));
  return (result, ok) => {
    if (!entry.kind || !ok) return;
    input.store.patch(({outgoing}) => {
      const current = outgoing?.[key];
      if (current?.intent !== entry.intent) return;
      const goal = action === "start-goal" ? result.id : undefined;
      return {outgoing:{...outgoing,[key]:{...current,accepted:true,goal}}};
    });
  };
}

async function submit(input, action, body, accepted) {
  const { request, type, retry, finish } = reserveIntent(input, action, body);
  const confirmEcho = echoSubmission(input, action, request);
  const result = type
    ? await trackedReceipt(input, action, request, retry, type)
    : await input.req(action, request);
  if (type === turnReceipt) validateReceipt(result, request, type);
  else verifyEcho(result, request);
  const ok = accepted(result, request);
  confirmEcho(result, ok);
  if (type && result?.status === "unknown" && result.intent === request.intent &&
      !(type === homeReceipt && request.prompt.startsWith("/goal "))) {
    // Show the verified reservation, without acknowledging it or consuming the user's input.
    if (input.ownsSelection()) {
      const open = type === homeReceipt ? input.followProject : input.loadSession;
      await open(result.project, result.id);
    }
    return null;
  }
  if (ok || ["failed", "stopped"].includes(result?.status)) {
    finish();
    await confirmSubmission(input, type, request, result);
  }
  if (!ok) throw Error(result?.notice || "本轮未确认完成，已保留草稿和附件。请核对任务状态后重试。");
  return result;
}

// A lost acknowledgement leaves a reminder, never a reason to resend.
async function confirmSubmission({store,req,ownsSelection}, type, request, result) {
  if (type && result.intent === request.intent && ownsSelection())
    await acknowledge(store, req, result, type).catch(() => {});
}

function turnOptions({ catalog, curCid, session, effortLevel }, model, isPlan) {
  const info = catalogModel(catalog,model);
  const options = curCid ? {...info?.defaults} : {mode:"research"};
  if (session?.model) Object.assign(options,session.options);
  else if (effortLevel) options.effort=effortLevel;
  else if (!curCid && !Object.hasOwn(info,"effortLevels")) options.effort="high";
  const responseStyle = resolveActiveResponseStyle();
  return {
    ...reconcileEffortForModel(info, options),
    ...(isPlan && { mode: "plan" }),
    ...(responseStyle && { responseStyle }),
  };
}

export function agentControls(ctx, state) {
  const {curPid,curCid,writable,ownsSelection,canUseCatalog,session,catalog,store} = ctx;
  const {agentMode,homeModel} = state;
  const scoped = saved => saved && saved.project===curPid && saved.chat===curCid ? saved : null;
  const teamSelection = scoped(state.teamSelection);
  const reviewerSelection = scoped(state.reviewerSelection);
  function onChangeReviewer(model) {
    if (!writable || !ownsSelection() || !canUseCatalog()) return;
    store.patch({reviewerSelection:model ? {
      model,project:curPid,chat:curCid,version:catalog.version,
    } : null, agentMode:model && agentMode==="single" ? "dual" : agentMode});
  }
  function selectTeam(choice) {
    if (!writable || !ownsSelection() || !canUseCatalog()) return;
    const primary = sendModel(session, catalog, homeModel);
    store.patch({teamSelection:choice ? {
      ...choice,primary,project:curPid,chat:curCid,version:catalog.version,
    } : null,reviewerSelection:null});
  }
  function onSelectTeam(analyst, review) {
    selectTeam(analyst ? {analyst,review} : null);
  }
  function onSelectAdaptive(choice) {
    selectTeam(choice ? {mode:"adaptive",...teamDraft(choice)} : null);
  }
  function onChangeAgentMode(nextMode) {
    const mode = nextMode==="plan" ? "plan" : "research";
    return saveSessionOptions(ctx,{mode},current=>({agentMode:nextMode,
      reviewerSelection:nextMode==="dual" ? scoped(current.reviewerSelection) : null,
      teamSelection:nextMode==="multi" ? scoped(current.teamSelection) : null}));
  }
  return {...connectorControls(ctx,state),teamSelection,reviewerSelection,onSelectTeam,onSelectAdaptive,onChangeAgentMode,onChangeReviewer,
    reviewerModel:agentMode==="multi" ? teamSelection?.review||"" : reviewerSelection?.model||""};
}

export const ADAPTIVE_LIMITS = [2,3,4];
export const MAX_EXTRA_MODELS = 8;
function validTeamScope(team,project,chat,catalog,primary) {
  return team.project===project && team.chat===chat && team.version===catalog?.version && team.primary===primary;
}

export function adaptiveWarning(team,project,chat,catalog,primary) {
  if (!validTeamScope(team,project,chat,catalog,primary))
    return "会话、主模型或目录有变化，请重新选择本轮组队范围。";
  const {maxAgents,models}=team;
  if (!ADAPTIVE_LIMITS.includes(maxAgents) || !Array.isArray(models) || models.length>MAX_EXTRA_MODELS)
    return "组队上限无效，请重新选择。";
  const allowed=new Set(catalog?.items?.map(m=>m.id));
  if (!allowed.delete(primary) || !models.every(id=>allowed.delete(id)))
    return "候选模型重复或不可用，请重新选择。";
}

function consumeAdaptive(input,primary,mode,liveTeam) {
  const {teamSelection:team,store,curPid,curCid,catalog}=input;
  if (liveTeam!==team || !input.ownsSelection())
    throw Error("本轮组队授权已失效，请重新选择。");
  if (mode!=="multi") {
    store.patch({teamSelection:null});
    throw Error("自动组队仅适用于多智能体目标，本轮授权已取消。请核对草稿后重新发送。");
  }
  const warning=adaptiveWarning(team,curPid,curCid,catalog,primary);
  if (warning) throw Error(warning);
  const payload=teamPayload(team);
  // Consume before the request. Even a lost acknowledgement may mean work has started.
  store.patch({teamSelection:null});
  return payload;
}

function selectedTeam({teamSelection: team, curPid, curCid, catalog}, primary, reviewer) {
  if (!validTeamScope(team,curPid,curCid,catalog,primary) || !catalog.items.some(m => m.id === team.analyst))
    throw Error("会话或模型渠道已改变，请重新选择分析与审校模型。");
  if (!reviewer || reviewer === team.analyst)
    throw Error("请为审校选择不同于主模型和分析模型的独立渠道。");
  return {mode:"team",analyst:team.analyst,model:reviewer};
}

function turnReviewer(input, model, mode) {
  const {catalog,reviewerModel,agentMode,teamSelection}=input;
  // A dual-mode suggestion is scoped to that turn. A /goal needs an explicit choice
  // before its automatic analysis may send the objective to another model.
  const reviewer = resolveReviewerModel(model, catalog, reviewerModel, mode === "multi" ? mode : agentMode,
    input.reviewerSelection);
  if (mode==="multi" && teamSelection) return selectedTeam(input,model,reviewer);
  if (reviewerModel && !reviewer) throw Error(REVIEWER_UNAVAILABLE);
  return reviewer ? {mode:"model",model:reviewer} : null;
}

function turnBody(input, model, prompt, mode) {
  const {curPid,catalog,decisionPayload,stagedFiles}=input;
  const liveTeam=input.store.getSnapshot?.().teamSelection;
  const adaptive=input.teamSelection?.mode==="adaptive" || liveTeam?.mode==="adaptive";
  const reviewer=!decisionPayload && adaptive ? consumeAdaptive(input,model,mode,liveTeam) : turnReviewer(input,model,mode);
  return {
    project: curPid, version: catalog.version, model, prompt,
    files: decisionPayload ? [] : stagedFiles.map(file => file.ref),
    ...(reviewer && {reviewer}),
  };
}

function confirmsFirstTurn(result, { project, prompt }) {
  if (!hasReceiptId(result) || result.project !== project) {
    throw Error("未收到当前工程的会话回执，请核对任务状态后重试。");
  }
  return result.status === "done" || (prompt.startsWith("/goal ") && ["running", "complete"].includes(result.status));
}

export function promptMode({ decisionPayload, agentMode }, raw) {
  if (decisionPayload) return { mode: "single", prompt: raw };
  if (raw.startsWith("/plan ")) return { mode: "plan", prompt: raw.slice(6).trim() };
  if (/^\/goal\s/i.test(raw)) return { mode: "multi", prompt: raw.slice(6).trim() };
  return { mode: agentMode, prompt: raw };
}

async function sendPrompt(input, raw, model, connector) {
  const { curCid: chat, stagedFolder: folder, decisionPayload: decision } = input;
  const { mode, prompt } = promptMode(input, raw);
  const isGoal = mode === "multi";
  const common = turnBody(input, model, prompt, mode);
  if (connector) common.files.push(connector);
  if (chat && isGoal) {
    await submit(input, "start-goal", { ...common, chat }, result => hasReceiptId(result) && result.status === "accepted");
    return chat;
  }
  const options = turnOptions(input, model, mode === "plan");
  if (chat) {
    const track = !decision && input.session.pendingTurn === null;
    const receipt = await submit(input, "send-turn", { ...common, chat, options, decision, ...(track && {trackReceipt:true}) },
      result => result?.status === "done");
    return receipt && chat;
  }
  const receipt = await submit(input, "start-home-turn", {
    ...common, prompt: isGoal ? "/goal " + prompt : prompt, folder, options, stage: "locked", trackReceipt:true,
  }, confirmsFirstTurn);
  if (!receipt) return;
  const key=common.reviewer?.mode==="team" ? "teamSelection" : "reviewerSelection";
  if (common.reviewer && input[key] && input.ownsSelection() && input.store.getSnapshot()[key]===input[key]) {
    input.store.patch({[key]:{...input[key],chat:receipt.id}});
  }
  return receipt.id;
}

async function sendSupplement(input, text, clearSubmittedDraft) {
  const { curPid: project, curCid: chat, session } = input;
  if (input.stagedFiles.length || input.stagedFolder) throw Error("补充要求只支持文字，请先移除附件或等待当前任务结束。");
  await submit(input, "add-supplement", { project, chat, job: session.stopId, text }, confirmsSupplement);
  clearSubmittedDraft();
  if (input.ownsSelection()) await input.loadSession(project, chat);
}

function requireCurrentChat(input) {
  const {curPid,curCid,session,decisionPayload,activeProject} = input;
  // Legacy snapshots may omit identifiers. Explicit values must agree with the selection.
  const {id = curCid, project = curPid} = session || {id:null};
  if (id !== curCid || project !== curPid || (activeProject && activeProject.id !== curPid))
    throw Error("会话尚未加载或已经切换，请核对后再发送。");
  if (decisionPayload) return;
  if (session.pendingTurn) throw Error("请先核对当前消息的发送状态，已保留草稿和附件。");
  if (homeReceipt.pending(input, curCid))
    throw Error("请先核对当前会话的首发状态，已保留草稿和附件。");
}

async function dispatch(input, raw, clearSubmittedDraft) {
  const { curCid, session, catalog } = input;
  const command = localCommand(raw, curCid);
  let connector;
  if (input.stagedFiles?.some(file=>file.ref && Object.hasOwn(file.ref,"researchConnector")))
    throw Error("请通过会话选项选择本轮 MCP 连接器。");
  if (input.connectorSelection || input.store.getSnapshot?.().connectorSelection) {
    const mode=command ? "command" : promptMode(input,raw).mode;
    connector=await consumeConnector(input,mode);
  }
  if (command) {
    await commands[command](input, raw.slice(command.length).trim());
    clearSubmittedDraft();
    return;
  }

  if (curCid) requireCurrentChat(input);
  if (isSupplement(session, input.decisionPayload)) return sendSupplement(input, raw, clearSubmittedDraft);

  const model = catalog?.version && sendModel(session, catalog, input.homeModel);
  if (!model) return;
  const chat = await sendPrompt(input, raw, model, connector);
  if (!chat) return;
  clearSubmittedDraft();
  return followSubmittedChat(input, chat);
}

function followSubmittedChat(input, chat) {
  const { curPid, curCid } = input;
  if (!input.decisionPayload) removeSubmittedFiles(input);
  if (!input.ownsSelection()) return;
  if (!curCid) input.draftStore?.claimHomeDraft?.(curPid, curPid, chat);
  return input.followProject(curPid, chat);
}
