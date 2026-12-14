// Shared visibility-aware SSE subscriber for `/local/events` monotonic revision updates.

export function parseSseChunk(bufferText) {
  const normalized = String(bufferText || "").replace(/\r\n/g, "\n");
  const blocks = normalized.split("\n\n");
  const rest = blocks.pop() ?? "";
  const events = [];
  for (const block of blocks) {
    if (!block.trim() || block.trimStart().startsWith(":")) continue;
    let id = null;
    let eventName = "message";
    const dataLines = [];
    for (const line of block.split("\n")) {
      if (!line || line.startsWith(":")) continue;
      const colon = line.indexOf(":");
      const field = colon >= 0 ? line.slice(0, colon) : line;
      const rawVal = colon >= 0 ? line.slice(colon + 1).replace(/^ /, "") : "";
      if (field === "id") id = Number(rawVal) || 0;
      else if (field === "event") eventName = rawVal;
      else if (field === "data") dataLines.push(rawVal);
    }
    if (!dataLines.length) continue;
    try {
      const parsed = JSON.parse(dataLines.join("\n"));
      if (parsed && typeof parsed === "object") {
        if (id != null && parsed.seq == null) parsed.seq = id;
        parsed.event = eventName;
        events.push(parsed);
      }
    } catch {
      // ignore malformed frame
    }
  }
  return { events, rest };
}

function matchesFilter(filter, ev) {
  if (!filter || typeof filter !== "object") return true;
  if (ev.topic === "resync") return true;
  if (Array.isArray(filter.topics) && filter.topics.length > 0 && !filter.topics.includes(ev.topic)) {
    return false;
  }
  if (filter.project && ev.project && ev.project !== filter.project) {
    return false;
  }
  if (filter.chat && ev.chat && ev.chat !== filter.chat) {
    return false;
  }
  return true;
}

export function createEventStreamClient(options = {}) {
  const fetchFn = options.fetchImpl || (typeof fetch === "function" ? fetch.bind(globalThis) : null);
  const doc = options.documentRef || (typeof document !== "undefined" ? document : null);
  const getToken =
    options.getToken ||
    (() => {
      try {
        return typeof sessionStorage !== "undefined" ? sessionStorage.getItem("sciauto.window") || "" : "";
      } catch {
        return "";
      }
    });
  const reconnectDelayMs = Math.max(250, Number(options.reconnectDelayMs) || 2000);

  let cursor = 0;
  let generation = "";
  let controller = null;
  let reconnectTimer = null;
  let connecting = false;
  let disposed = false;
  const subscribers = new Set();

  function isHidden() {
    return Boolean(doc && doc.visibilityState === "hidden");
  }

  function stopConnection() {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
    if (controller) {
      controller.abort();
      controller = null;
    }
    connecting = false;
  }

  function dispatch(ev) {
    if(ev.generation)generation=ev.generation;
    if (typeof ev.seq === "number" && (ev.seq > cursor || ev.topic==="resync")) {
      cursor = ev.seq;
    }
    for (const sub of subscribers) {
      if (matchesFilter(sub.filter, ev)) {
        try {
          sub.callback(ev);
        } catch {
          // isolate subscriber errors
        }
      }
    }
  }

  async function connectLoop() {
    if (disposed || connecting || !subscribers.size || !fetchFn || isHidden()) return;
    const token = getToken();
    if (!token) return;
    connecting = true;
    const activeController = new AbortController();
    controller = activeController;
    try {
      const response = await fetchFn(`/local/events?cursor=${encodeURIComponent(String(cursor))}${generation?"&generation="+encodeURIComponent(generation):""}`, {
        method: "GET",
        cache: "no-store",
        signal: activeController.signal,
        headers: {
          Accept: "text/event-stream",
          Authorization: "Bearer " + token,
        },
      });
      if (!response?.ok || !response.body?.getReader) {
        throw new Error("SSE stream unavailable");
      }
      const serverGeneration=response.headers?.get?.("X-SCIAuto-Generation");
      if(!generation&&serverGeneration)generation=serverGeneration;
      const reader = response.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buffer = "";
      while (!activeController.signal.aborted && !disposed) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const { events, rest } = parseSseChunk(buffer);
        buffer = rest;
        if(controller===activeController&&!activeController.signal.aborted)for (const ev of events) dispatch(ev);
      }
    } catch {
      // transient disconnect or visibility pause
    } finally {
      if (controller === activeController) {
        controller = null;
        connecting = false;
      }
      if (!disposed && subscribers.size > 0 && !isHidden()) {
        clearTimeout(reconnectTimer);
        reconnectTimer = setTimeout(() => {
          reconnectTimer = null;
          connectLoop();
        }, reconnectDelayMs);
      }
    }
  }

  function onVisibilityChange() {
    if (isHidden()) {
      stopConnection();
    } else if (subscribers.size > 0) {
      connectLoop();
    }
  }

  if (doc?.addEventListener) {
    doc.addEventListener("visibilitychange", onVisibilityChange);
  }

  return {
    get cursor() {
      return cursor;
    },
    subscribe(filterOrFn, maybeFn) {
      const filter = typeof filterOrFn === "function" ? {} : filterOrFn || {};
      const callback = typeof filterOrFn === "function" ? filterOrFn : maybeFn;
      if (typeof callback !== "function") return () => {};
      const entry = { filter, callback };
      subscribers.add(entry);
      if (!isHidden()) connectLoop();
      return () => {
        subscribers.delete(entry);
        if (!subscribers.size) stopConnection();
      };
    },
    dispose() {
      disposed = true;
      subscribers.clear();
      stopConnection();
      if (doc?.removeEventListener) {
        doc.removeEventListener("visibilitychange", onVisibilityChange);
      }
    },
  };
}

let sharedClient = null;

export function subscribeEvents(filterOrFn, maybeFn) {
  if (typeof window === "undefined" && typeof fetch !== "function") {
    return () => {};
  }
  if (!sharedClient) {
    sharedClient = createEventStreamClient();
  }
  return sharedClient.subscribe(filterOrFn, maybeFn);
}
