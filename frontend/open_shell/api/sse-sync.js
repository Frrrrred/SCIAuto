// Coalesced SSE event synchronizer (prevents 4x RPC storms on rapid turn/tool ticks).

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
    if (event?.topic === "handoff" || event?.topic === "session-handoff") {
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
