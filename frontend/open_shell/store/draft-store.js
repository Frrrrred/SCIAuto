// Per-(projectId, chatId) isolated unsent draft store.

export function draftKey(projectId, chatId) {
  return `${projectId || "_default_"}::${chatId || "_home_"}`;
}

export function createDraftStore(initial = {}) {
  let map = { ...initial };
  const listeners = new Set();
  const pending = new Map();

  function emit() {
    for (const fn of listeners) fn();
  }

  function setDraft(projectId, chatId, nextValue) {
    const key = draftKey(projectId, chatId);
    const prev = map[key] || "";
    const resolved = typeof nextValue === "function" ? nextValue(prev) : String(nextValue ?? "");
    if (resolved === prev) return;
    map = { ...map };
    if (resolved) map[key] = resolved;
    else delete map[key];
    emit();
  }

  return {
    // Keep the idempotency key in memory until the server confirms a terminal outcome.
    intentFor(projectId, chatId, fingerprint, generate) {
      const key = draftKey(projectId, chatId);
      if (pending.get(key)?.fingerprint !== fingerprint) pending.set(key, { fingerprint, id: generate() });
      return pending.get(key).id;
    },
    finishIntent(projectId, chatId, id) {
      const key = draftKey(projectId, chatId);
      if (pending.get(key)?.id === id) pending.delete(key);
    },
    getDraft(projectId, chatId) {
      return map[draftKey(projectId, chatId)] || "";
    },
    setDraft,
    clearDraft(projectId, chatId) {
      setDraft(projectId, chatId, "");
    },
    // The first session can appear over SSE before its send receipt arrives.
    claimHomeDraft(sourceProject, project, chat, intent) {
      const from = draftKey(sourceProject, ""), to = draftKey(project, chat);
      if (pending.get(from)?.id !== intent || map[to]) return false;
      // A user can clear just the text while the matching attachment is still staged.
      if (!map[from]) return Boolean(intent);
      map = { ...map, [to]: map[from] };
      delete map[from];
      emit();
      return true;
    },
    getSnapshot() {
      return map;
    },
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}
