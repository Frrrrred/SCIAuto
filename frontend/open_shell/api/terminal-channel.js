// A terminal connection has one sequence counter. Once a command's outcome is
// uncertain, only an explicit reconnect can resume input. Never replay a command.
export function openTerminalChannel(invoke, sessionId) {
  let connection, sequence, closed = false;
  let tail = Promise.resolve().then(() => invoke("terminal-attach", {session: sessionId})).then(lease => {
    if (!lease?.connection) throw Error("未取得终端连接，请重新同步");
    connection = lease.connection;
    sequence = Number(lease.sequence) || 0;
  });

  function enqueue(task) {
    if (!closed) tail = tail.then(() => closed ? undefined : task(connection));
    return tail;
  }

  return {
    sessionId,
    read: cursor => enqueue(session => invoke("terminal-read", {session, cursor})),
    resize: (cols, rows) => enqueue(session => invoke("terminal-resize", {session, cols, rows})),
    write: input => enqueue(async session => {
      const next = sequence + 1;
      const ack = await invoke("terminal-write", {session, sequence: next, input});
      if (ack?.sequence !== next) throw Error("终端未确认输入，请检查输出并重新同步");
      sequence = next;
      return true;
    }),
    close() {
      if (!closed) {
        closed = true;
        // Let the request already on the wire finish before invalidating its lease.
        tail = tail.catch(() => {}).then(() => {
          if (connection) return invoke("terminal-detach", {connection});
        });
      }
      return tail;
    },
  };
}

// Panels in one window use the same request function. A second view waits for an
// explicit transfer or for the current view to leave. Never share a write queue.
const workspaces = new WeakMap();

function selectView(group, view, restart = false) {
  const previous = group.active;
  if (previous === view && !restart) return;
  if (previous?.stop) {
    group.idle = previous.stop().catch(() => {});
    previous.stop = null;
  }
  if (previous !== view && group.views.has(previous)) previous.wait();
  group.active = view;
  if (view) group.idle.then(() => {
    if (group.active === view && !view.stop) view.stop = view.start();
  });
}

export function watchTerminal(request, key, start, wait, forget) {
  let sessions = workspaces.get(request);
  if (!sessions) workspaces.set(request, sessions = new Map());
  let group = sessions.get(key);
  if (!group) sessions.set(key, group = {views:new Set(), idle:Promise.resolve()});
  const view = {start, wait, forget};
  group.views.add(view);
  if (!group.active) selectView(group, view);
  else wait();
  return {
    reconnect() {
      if (group.active === view) selectView(group,view,true);
    },
    take() {
      if (group.views.has(view)) selectView(group, view);
    },
    release() {
      group.views.delete(view);
      if (group.active === view) selectView(group, group.views.values().next().value);
      if (!group.views.size) group.idle.then(() => {
        if (!group.views.size && sessions.get(key) === group) sessions.delete(key);
      });
    },
  };
}

// A confirmed close invalidates every local view before any of them can attach again.
export function forgetTerminal(request,key) {
  const group = workspaces.get(request)?.get(key);
  if (!group) return;
  const views = [...group.views];
  group.views.clear();
  selectView(group, undefined);
  for (const view of views) view.forget();
}
