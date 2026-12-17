// Coalesced SSE event synchronizer (prevents 4x RPC storms on rapid turn/tool ticks).
import { draftKey } from "../store/draft-store.js";
import { projectWithTask, sameTaskState } from "../store/task-state.js";

const isHandoff = ev => ev?.topic === "handoff" || ev?.topic === "session-handoff";

function automaticTarget(event, project, chat, session) {
  // Manual handoffs are broadcast to every window. Only the initiating one
  // should navigate, using its RPC receipt. An automatic relay carries a job.
  if (!session || session.project !== project || session.id !== chat ||
      event.project !== project || event.chat !== chat) return;
  const {sourceChat, job, targetChat, nextChatId} = event.payload || {};
  const latest = session.stopId || (!session.active && session.messages?.at(-1)?.turn);
  if (!job || job !== latest || sourceChat !== chat) return;
  if (targetChat && nextChatId && targetChat !== nextChatId) return;
  const next = targetChat ?? nextChatId;
  if (typeof next === "string" && next.trim() && next !== chat) return next;
}

// The timeout and cancellation scope never include the submission itself.
async function readPreview(scope, action, body) {
  const {request,signal,loader,store,chat} = scope;
  const session=store.getSnapshot().session, sent=scope.entry(), owner=loader.current;
  const controller = new AbortController();
  const cancel = () => controller.abort();
  signal.addEventListener("abort",cancel,{once:true});
  const timeout = setTimeout(cancel, 4500);
  try {
    return await request(action,body,controller.signal);
  } catch (error) {
    if ([401,403].includes(error?.status) && ownsPreview(scope,owner,sent,session)) {
      if (sent) updateEntry(scope,sent,{preview:null,retired:true,reservedChat:null});
      if (chat && session?.id===chat && session.project===scope.project)
        store.patch({session:null});
    }
    throw error;
  } finally {
    clearTimeout(timeout);
    signal.removeEventListener("abort",cancel);
  }
}

async function reservedChat(scope, sent) {
  if (!sent || sent.reservedChat) return sent?.reservedChat;
  // Only this window's own receipt can bind a home preview to a chat.
  const result = await readPreview(scope,"home-status",{project:scope.project,intent:sent.intent});
  if (result?.intent === sent.intent && result.project === scope.project &&
      typeof result.id === "string" && result.id.trim()) return result.id;
}

function updateEntry({store,key}, sent, patch) {
  store.patch(({outgoing})=>({outgoing:{...outgoing,[key]:{...sent,...patch}}}));
}

function previewRetired(data, stopId) {
  if (stopId && stopId !== data.stopId) return true;
  return !data.active || data.active === "unknown" || (!data.preview && !data.stopId);
}

function showHomePreview(scope, sent, data) {
  if (previewRetired(data,sent.stopId) || data.preview?.prompt !== sent.prompt) {
    if (sent.preview || data.active === "unknown")
      updateEntry(scope,sent,{preview:null,retired:true});
    return;
  }
  updateEntry(scope,sent,{reservedChat:data.id,stopId:data.stopId,preview:data.preview});
}

function permissionPhase(steps) {
  return steps?.findLast?.(s=>s.status==="waiting" || s.status==="running")?.status;
}

function updateSession(store,session,data,patch={}) {
  const activeProject=store.getSnapshot().activeProject;
  if (data.taskState) session.taskState=data.taskState;
  else if (data.active!==undefined && session.taskState?.raw!==data.active) delete session.taskState;
  const project=projectWithTask(activeProject,session);
  store.patch({...patch,session,...(activeProject!==project && {activeProject:project})});
}

function showChatPreview(scope, session, sent, data) {
  const {project,chat,store,loader} = scope;
  if (session?.id !== chat || session.project !== project) return;
  const changed=data.taskState && !sameTaskState(data.taskState,session.taskState);
  if (previewRetired(data,session.stopId)) {
    // A stopped or unknown job can still have an active status. Fail closed
    // before any slower history read, including when the stop grant changes.
    if (!session.preview && !session.stopId && !changed) return;
    if (sent) updateEntry(scope,sent,{retired:true});
    updateSession(store,{...session,active:data.active,stopId:null,preview:null},data);
    return loader.loadSession(project,chat);
  }
  if (!data.preview && !changed) return;
  const next={...session,active:data.active,stopId:data.stopId,preview:data.preview};
  updateSession(store,next,data);
  const waiting=permissionPhase(data.preview?.steps)==="waiting";
  const hasRequest=session.toolPermissions?.calls?.some(r=>r.job===data.stopId && r.status==="pending");
  if (data.stopId && waiting!==Boolean(hasRequest)) return refreshProgress(scope,next);
}

function ownsPreview(scope, owner, sent, session) {
  return scope.selected() && owner === scope.loader.current && sent === scope.entry() &&
    scope.store.getSnapshot().session === session;
}

// A tick is an invalidation. Fetch the scoped public preview, not the model catalog.
async function refreshPreview(scope,goalTick) {
  const {store,loader,project,chat,entry} = scope;
  const {session} = store.getSnapshot(), sent = entry(), owner = loader.current;
  if (sent?.retired || sent?.kind==="goal") return;
  const current = () => ownsPreview(scope,owner,sent,session);
  if (!sent && (activeGoal(session) || goalTick)) return refreshProgress(scope,session);
  const target = chat || await reservedChat(scope,sent);
  if (!target || !current()) return;
  const data = await readPreview(scope,"turn-preview",{project,chat:target});
  if (!current() || data?.project !== project || data.id !== target) return;
  if (chat) return showChatPreview(scope,session,sent,data);
  showHomePreview(scope,sent,data);
}

function activeGoal(session) {
  return !session?.stopId && session?.goals?.some(g=>g.status==="running");
}

function progressFields(session,data,base) {
  const {revision,latestGoal,toolPermissions}=data;
  if (!["past","latest","permissions"].every(k=>/^[a-f0-9]{64}$/.test(revision?.[k]))) return;
  let goals = data.goals;
  if (goals!==undefined && (!Array.isArray(goals) || latestGoal!==undefined)) return;
  if (goals===undefined) {
    if (base?.past!==revision.past || !Array.isArray(session.goals)) return;
    goals=session.goals;
    if (latestGoal!==undefined) {
      if (!latestGoal?.id || goals.at(-1)?.id!==latestGoal.id) return;
      goals=[...goals.slice(0,-1),latestGoal];
    } else if (base.latest!==revision.latest) return;
  }
  if (toolPermissions===undefined && base?.permissions!==revision.permissions) return;
  if (toolPermissions!==undefined && !Array.isArray(toolPermissions?.calls)) return;
  return {goals,toolPermissions:toolPermissions??session.toolPermissions};
}

async function refreshProgress(scope,session) {
  const {project,chat,store,loader}=scope, owner=loader.current, sent=scope.entry();
  if (!chat || session?.project!==project || session.id!==chat) return;
  const previous=scope.progress;
  const revision=previous && previous.goals===session.goals && previous.toolPermissions===session.toolPermissions
    ? previous.revision : null;
  const data=await readPreview(scope,"conversation-progress",{project,chat,revision});
  if (!ownsPreview(scope,owner,sent,session) || data?.project!==project || data.id!==chat ||
      (data.stopId??null)!==(session.stopId??null)) return;
  const fields=progressFields(session,data,revision);
  // Invalid deltas invalidate only this reader's cursor. The next read requests a scoped snapshot.
  scope.progress=fields && {...fields,revision:data.revision};
  const changed=data.taskState && !sameTaskState(data.taskState,session.taskState);
  if (!fields || (!changed && fields.goals===session.goals && fields.toolPermissions===session.toolPermissions)) return;
  const patch={};
  if (fields.toolPermissions!==session.toolPermissions)
    patch.permPreset=fields.toolPermissions.preset || "inherit";
  updateSession(store,{...session,...fields},data,patch);
}

function needsPreview(scope) {
  const sent = scope.entry();
  if (sent && sent.kind!=="supplement") return !sent.retired && !sent.kind;
  const {session} = scope.store.getSnapshot();
  return Boolean(session?.stopId || session?.preview || activeGoal(session));
}

function previewSchedule(scope) {
  const {selected,store} = scope;
  let timer, reading = false, dirty = false, goalTick = false;

  function schedule() {
    if (!selected() || reading) return;
    if (!needsPreview(scope)) {
      clearTimeout(timer);
      timer = null;
    } else if (!timer) {
      const {session}=store.getSnapshot();
      timer=setTimeout(read,activeGoal(session) ? 2000 : session?.preview?.text ? 450 : 750);
    }
  }

  async function read(goal=false) {
    clearTimeout(timer);
    timer = null;
    if (!selected()) return;
    goalTick ||= goal;
    if (reading) { dirty = true; return; }
    if (globalThis.document?.visibilityState === "hidden") return schedule();
    reading = true;
    const progress=goalTick;
    goalTick=false;
    try { await refreshPreview(scope,progress); }
    catch { /* A transient preview failure must not reject or replay a send. */ }
    finally {
      reading = false;
      if (dirty) { dirty=false; void read(); }
      else schedule();
    }
  }
  const stop = store.subscribe(schedule);
  const visible=()=>{if(goalTick || needsPreview(scope)) void read();};
  globalThis.document?.addEventListener?.("visibilitychange",visible);
  schedule();
  return { read, dispose(){
    stop(); clearTimeout(timer);
    globalThis.document?.removeEventListener?.("visibilitychange",visible);
  } };
}

function watchPreview({project,chat,loader,store,request}) {
  const key = draftKey(project, chat);
  const controller = new AbortController();
  const selected = () => !controller.signal.aborted && loader.matches(project, chat);
  const entry = () => store.getSnapshot().outgoing?.[key];
  const preview = previewSchedule({project,chat,loader,store,request,key,selected,entry,signal:controller.signal});
  return { read:preview.read, entry, dispose(){ preview.dispose(); controller.abort(); } };
}

export function subscribeSession({ project, chat, loader, subscribe, navigateProject, followSource, store, request }) {
  const preview = store && request && watchPreview({project,chat,loader,store,request});
  const sync = createCoalescedSseSync(({ events, topics }) => {
    if (!loader.matches(project, chat)) return;
    if (topics.size===1 && topics.has("goal-progress") && preview) return preview.read(true);
    if (!chat && preview?.entry()) return preview.read();
    const handoff = events.findLast(isHandoff);
    const next = handoff && automaticTarget(handoff, project, chat, followSource());
    if (next) return navigateProject(project, next);
    if (topics.size === 1 && topics.has("rail") && events.every(ev => ev.chat)) return loader.loadRail(project, chat);
    if (!chat) return loader.open(project);
    return Promise.all([loader.loadOverview(project), loader.loadSession(project, chat)]);
  });
  const unsubscribe = subscribe({project, chat}, event => {
    if (event?.topic==="goal-progress" && (!chat || event.project!==project || event.chat!==chat)) return;
    if (event?.topic !== "turn-preview") return sync.push(event);
    if (event.project === project && (!chat || event.chat === chat)) return preview?.read();
  });
  return () => { preview?.dispose(); sync.dispose(); unsubscribe?.(); };
}

export function createCoalescedSseSync(onFlush, { windowMs = 120 } = {}) {
  let timer = null;
  let queued = [];
  let handoff = null;
  let running = false, disposed = false;

  async function flushNow() {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
    if (disposed || running || !queued.length) return;
    const batch = queued;
    queued = [];
    handoff = null;
    const topics = new Set(batch.map((ev) => ev?.topic || "unknown"));
    running = true;
    try {
      await onFlush({ events: batch, topics, latest: batch.at(-1) });
    } finally {
      running = false;
      if (queued.length && timer === null) void flushNow();
    }
  }

  function push(event) {
    if (disposed) return;
    // A snapshot can rebuild data, but cannot recover a clean-window navigation.
    if (queued.length >= 256) {
      queued = [{topic:"resync"}];
      if (handoff) queued.push(handoff);
    }
    queued.push(event);
    if (isHandoff(event)) {
      handoff = event;
      return flushNow();
    }
    if (!handoff && timer === null) {
      timer = setTimeout(flushNow, Math.max(10, Number(windowMs) || 120));
    }
  }

  function dispose() {
    disposed = true;
    handoff = null;
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
    queued = [];
  }

  return { push, flushNow, dispose };
}
