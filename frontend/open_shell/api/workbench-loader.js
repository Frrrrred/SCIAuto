// Own all reads for one project/chat selection, including dependent model and rail requests.
export function createWorkbenchLoader(client, store, drafts) {
  let current = null;
  let pending;
  let landing;
  const matches = (pid, cid) => current?.pid === pid && (cid === undefined || current.cid === cid);

  // The editor is available before project verification. These keys must never authorize RPCs.
  function draftOwner() {
    if (landing && matches(landing.pid, landing.cid)) return { pid: "", cid: "" };
    if (current) return current;
    const { activeProject, session, routeState } = store.getSnapshot();
    if (activeProject) return { pid: activeProject.id, cid: session?.id || "" };
    return { pid: routeState.projectId || "", cid: routeState.chatId || "" };
  }

  function clearedRail() {
    return { railSnap: null, attentionQueue: { totalCount: 0, items: [] }, sealedPaths: [] };
  }

  async function loadOverview(pid) {
    if (!matches(pid)) return;
    const { stale, data } = await client.scopedRead("overview", read => Promise.all([
      read("process-monitor", { project: pid }).catch(() => null),
      read("mission-control", { project: pid, op: "snapshot", args: {} }).catch(() => null),
    ]));
    if (stale || !matches(pid)) return;
    const [monitor, mission] = data;
    store.patch(({procSummary}) => ({
      ...(monitor && { procSummary: {
        totalActive: monitor.totalActive ?? null,
        safeMode: monitor.safeMode ?? procSummary.safeMode,
      }}),
      ...(mission?.ok && { inboxCount: Number(mission.summary?.inboxCount) || 0 }),
    }));
  }

  async function loadRail(pid, cid) {
    if (!matches(pid, cid)) return;
    const owner = current;
    const args = { project: pid, op: "r18-front" };
    const { stale, data } = await client.scopedRead("rail", read => Promise.all([
      read("lab-resources", { project: pid, op: "r14-context-rail", args: { action: "snapshot", chat: cid } }).catch(() => null),
      read("lab-resources", { ...args, args: { action: "blind-vault", vaultOp: "status" } }).catch(() => null),
      read("lab-resources", { ...args, args: { action: "attention-queue", chat: cid } }).catch(() => null),
    ]));
    if (stale || owner !== current) return;
    const [railSnap, vault, attention] = data;
    store.patch({
      ...(railSnap && { railSnap }),
      ...(Array.isArray(vault?.lockedPaths) && { sealedPaths: vault.lockedPaths }),
      ...(attention?.ok && Array.isArray(attention.items) && { attentionQueue: attention }),
    });
  }

  async function loadCatalog(owner) {
    const { pid, cid } = owner;
    try {
      const { stale, data } = await client.scopedRequest("catalog", cid ? "models" : "draft-models",
        cid ? { project: pid, chat: cid } : { project: pid });
      if (stale || owner !== current) return;
      if (!data?.version || !Array.isArray(data.items)) throw new Error("模型目录无效");
      store.patch({ catalog: data });
    } catch {
      if (owner === current) store.patch({ catalog: { error: true } });
    }
  }

  function retryCatalog() {
    const catalog = store.getSnapshot().catalog;
    if (!current || !catalog) return;
    store.patch({ catalog: null, errorBanner: "" });
    if (catalog.retry === "project") return loadProject(current);
    if (catalog.afterRewind) return refreshAfterRewind(current.pid, current.cid).catch(() => {});
    if (catalog.retry === "session") return loadSession(current.pid, current.cid);
    return loadCatalog(current);
  }

  async function loadSession(pid, cid, afterRewind = false) {
    if (!cid || !matches(pid, cid)) return;
    const owner = current;
    client.abortScope("catalog");
    client.abortScope("rail");
    if (store.getSnapshot().catalog) store.patch({ catalog: null });
    try {
      const { stale, data } = await client.scopedRead("session", read => Promise.all([
        read("conversation", { project:pid, chat:cid }),
        afterRewind && read("open", { project:pid }),
      ]));
      if (stale || owner !== current) return;
      const [session, project] = data;
      if (session?.id !== cid || (session.project && session.project !== pid)) throw new Error("读取的会话与当前选择不符");
      if (afterRewind && (project?.id !== pid || !project.chats?.some(c => c.id === cid)))
        throw Error("回退后的工程与当前会话不符");
      const rawPreset = session.toolPermissions?.preset;
      store.patch({ session, permPreset: rawPreset || "inherit", ...(afterRewind && { activeProject:project }) });
      await Promise.all([loadCatalog(owner), loadRail(pid, cid)]);
    } catch (err) {
      if (current === owner) {
        client.abortScope("rail");
        if (afterRewind) {
          store.patch({ ...clearedRail(), catalog:{ error:true, retry:"session", afterRewind:true },
            errorBanner:"已回退，当前仍显示旧内容，请重新刷新会话。" });
          throw err;
        }
        store.patch({ session: null, ...clearedRail(), catalog: { error: true, retry: "session" }, errorBanner: err?.message || "读取会话详情失败" });
      }
    }
  }

  function refreshAfterRewind(pid, cid) {
    if (!matches(pid, cid)) return;
    client.abortScope("project");
    store.patch({ errorBanner:"", ...clearedRail() });
    return loadSession(pid, cid, true);
  }

  async function loadProject(owner) {
    const { pid } = owner;
    try {
      const { stale, data: opened } = await client.scopedRequest("project", "open", { project: pid });
      if (stale || current !== owner) return;
      if (opened?.id !== pid || !Array.isArray(opened.chats)) throw Error("读取的工程与当前选择不符");
      const cid = opened.chats?.some(c => c.id === owner.cid) ? owner.cid : opened.chats?.[0]?.id || "";
      const route=store.getSnapshot().routeState;
      if (route?.workflowId && route.projectId===pid && route.chatId!==cid)
        throw Error("未找到该流程的原会话，请返回总控刷新任务。");
      const { pid: draftPid, cid: draftCid } = draftOwner();
      if (!draftPid) landing = null;
      owner.cid = cid;
      if (!draftCid) drafts.claimHomeDraft(draftPid, pid, cid);
      const changed = store.getSnapshot().activeProject?.id !== pid;
      store.patch({ activeProject: opened,
        ...(changed && { session: null, ...clearedRail(), watermarks: null, watermarksProject: null }),
        ...(!cid && { session: null }) });
      if (cid) await loadSession(pid, cid);
      else await Promise.all([loadCatalog(owner), loadRail(pid, "")]);
    } catch (err) {
      if (current === owner) store.patch({ activeProject: null, session: null, ...clearedRail(), catalog: { error: true, retry: "project" }, errorBanner: err?.message || "打开科研工程失败" });
    }
  }

  function open(pid, cid = "", sessionOnly = false) {
    client.abortAll();
    if (!current && drafts.getDraft("", "")) landing = { pid, cid };
    current = { pid, cid };
    const { activeProject: project, session } = store.getSnapshot();
    const keepSession = project?.id === pid && session?.id === cid;
    store.patch({ catalog: null, switchingModel:false, errorBanner: "", ...clearedRail(),
      ...(project?.id !== pid && { activeProject: null, procSummary: { totalActive: 0, safeMode: false }, inboxCount: 0 }),
      ...(!keepSession && { session: null, permPreset: "inherit", sideChatContextFile: "",
        sideChatOpen: false, sideChatSeed: "", manuscriptVerified: false, noticeBanner: null }) });
    pending = sessionOnly && project?.id === pid && project.chats?.some(c => c.id === cid)
      ? loadSession(pid, cid) : loadProject(current);
    return pending;
  }

  return { open, retryCatalog, refreshAfterRewind, loadRail, loadSession, loadOverview, matches, get current() { return current; }, get pending() { return pending; },
    get draftProjectId() { return draftOwner().pid; },
    get draftChatId() { return draftOwner().cid; },
    dispose() { current = null; client.abortAll(); } };
}
