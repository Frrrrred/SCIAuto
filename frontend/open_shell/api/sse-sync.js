// Coalesced SSE event synchronizer (prevents 4x RPC storms on rapid turn/tool ticks).
import { draftKey } from "../store/draft-store.js";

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

async function refreshPermissions(scope, session) {
  const {project,chat,store}=scope;
  const details=await readPreview(scope,"conversation",{project,chat});
  if (!scope.selected() || store.getSnapshot().session!==session || details?.id!==chat ||
      details.project!==project || details.stopId!==session.stopId || !details.toolPermissions) return;
  store.patch({session:{...session,toolPermissions:details.toolPermissions}});
}

function showChatPreview(scope, session, sent, data) {
  const {project,chat,store,loader} = scope;
  if (session?.id !== chat || session.project !== project) return;
  if (previewRetired(data,session.stopId)) {
    // A stopped or unknown job can still have an active status. Fail closed
    // before any slower history read, including when the stop grant changes.
    if (!session.preview && !session.stopId) return;
    if (sent) updateEntry(scope,sent,{retired:true});
    store.patch({session:{...session,active:data.active,stopId:null,preview:null}});
    return loader.loadSession(project,chat);
  }
  if (!data.preview) return;
  const next={...session,active:data.active,stopId:data.stopId,preview:data.preview};
  store.patch({session:next});
  const waiting=permissionPhase(data.preview.steps)==="waiting";
  const hasRequest=session.toolPermissions?.calls?.some(r=>r.job===data.stopId && r.status==="pending");
  if (data.stopId && waiting!==Boolean(hasRequest)) return refreshPermissions(scope,next);
}

function ownsPreview(scope, owner, sent, session) {
  return scope.selected() && owner === scope.loader.current && sent === scope.entry() &&
    scope.store.getSnapshot().session === session;
}

// A tick is an invalidation. Fetch the scoped public preview, not the model catalog.
async function refreshPreview(scope) {
  const {store,loader,project,chat,entry} = scope;
  const {session} = store.getSnapshot(), sent = entry(), owner = loader.current;
  if (sent?.retired || sent?.kind==="goal") return;
  const current = () => ownsPreview(scope,owner,sent,session);
  if (!sent && activeGoal(session)) return refreshGoal(scope,current);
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

async function refreshGoal(scope,current) {
  const {project,chat,store}=scope;
  const data=await readPreview(scope,"conversation",{project,chat});
  if (!current() || data?.project!==project || data.id!==chat || !Array.isArray(data.goals)) return;
  const session=store.getSnapshot().session;
  if (session?.project!==project || session?.id!==chat) return;
  store.patch({session:{...session,goals:data.goals,toolPermissions:data.toolPermissions ?? session.toolPermissions}});
}

function needsPreview(scope) {
  const sent = scope.entry();
  if (sent && sent.kind!=="supplement") return !sent.retired && !sent.kind;
  const {session} = scope.store.getSnapshot();
  return Boolean(session?.stopId || session?.preview || activeGoal(session));
}

function previewSchedule(scope) {
  const {selected,store} = scope;
  let timer, reading = false, dirty = false;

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

  async function read() {
    clearTimeout(timer);
    timer = null;
    if (!selected()) return;
    if (reading) { dirty = true; return; }
    if (globalThis.document?.visibilityState === "hidden") return schedule();
    reading = true;
    try { await refreshPreview(scope); }
    catch { /* A transient preview failure must not reject or replay a send. */ }
    finally {
      reading = false;
      if (dirty) { dirty=false; void read(); }
      else schedule();
    }
  }
  const stop = store.subscribe(schedule);
  const visible=()=>{if(needsPreview(scope)) void read();};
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
    if (!chat && preview?.entry()) return preview.read();
    const handoff = events.findLast(isHandoff);
    const next = handoff && automaticTarget(handoff, project, chat, followSource());
    if (next) return navigateProject(project, next);
    if (topics.size === 1 && topics.has("rail") && events.every(ev => ev.chat)) return loader.loadRail(project, chat);
    if (!chat) return loader.open(project);
    return Promise.all([loader.loadOverview(project), loader.loadSession(project, chat)]);
  });
  const unsubscribe = subscribe({project, chat}, event => {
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
