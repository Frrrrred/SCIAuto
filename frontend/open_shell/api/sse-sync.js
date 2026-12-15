// Coalesced SSE event synchronizer (prevents 4x RPC storms on rapid turn/tool ticks).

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

export function subscribeSession({ project, chat, loader, subscribe, navigateProject, followSource }) {
  const sync = createCoalescedSseSync(({ events, topics }) => {
    if (!loader.matches(project, chat)) return;
    const handoff = events.findLast(isHandoff);
    const next = handoff && automaticTarget(handoff, project, chat, followSource());
    if (next) return navigateProject(project, next);
    if (topics.size === 1 && topics.has("rail") && events.every(ev => ev.chat)) return loader.loadRail(project, chat);
    if (!chat) return loader.open(project);
    return Promise.all([loader.loadOverview(project), loader.loadSession(project, chat)]);
  });
  const unsubscribe = subscribe({project, chat}, sync.push);
  return () => { sync.dispose(); unsubscribe?.(); };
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
