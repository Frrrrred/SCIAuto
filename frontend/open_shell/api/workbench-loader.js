import { draftKey } from "../store/draft-store.js";
import { projectWithTask } from "../store/task-state.js";

export const isVisibleProject = p => p && !p.personal && !p.archived && !String(p.title || "").startsWith(".personal-");

export function inboxSnapshot(summary, coverage) {
  const count = summary?.inboxCount;
  if (!Number.isSafeInteger(count) || count < 0) return {inboxCount:null, inboxCoverage:null};
  return {inboxCount:count, inboxCoverage:typeof coverage?.complete === "boolean" ? coverage : null};
}

function verifyFolderRequest(project, receipt) {
  if (!project || receipt?.project !== project || receipt.requested !== true || receipt.ok === false)
    throw Error("未确认打开项目目录的请求，请检查本机文件管理器。");
}

export async function openProjectFolder(request, project) {
  try {
    const receipt = await request?.("open-project-folder", {project});
    verifyFolderRequest(project, receipt);
    return {tone:"ok", text:"已请求本机文件管理器打开项目目录。"};
  } catch (error) {
    return {tone:"error", text:error?.message || "打开项目目录失败，请检查目录权限。"};
  }
}

function sameScope(a, b) {
  return Boolean(a && b && a.id === b.id && a.project === b.project &&
    a.actor === b.actor && a.generation === b.generation);
}

function liveJob(session) {
  return session?.stopId && ["queued","armed","sent"].includes(session.active);
}

function olderPreview(next, shown) {
  if (!next || !shown || next.prompt !== shown.prompt) return false;
  if (typeof shown.text !== "string" || typeof next.text !== "string") return false;
  if (shown.text === next.text) return shown.elapsedMs > next.elapsedMs;
  return shown.text.startsWith(next.text);
}

function keepNewerPreview(incoming, before, live) {
  if (!sameScope(before, live) || !sameScope(live, incoming)) return incoming;
  if (!liveJob(incoming)) return incoming;
  // An old active snapshot cannot revive a stream already retired or superseded.
  if (live.stopId !== incoming.stopId) return incoming.stopId === before.stopId ? live : incoming;
  if (before.preview === live.preview || !liveJob(live)) return incoming;
  if (!olderPreview(incoming.preview, live.preview)) return incoming;
  return {...incoming,preview:live.preview,...(live.taskState && {taskState:live.taskState})};
}

function interruptedRead(err) {
  if (!err || err.code === "window_session_expired") return false;
  if (err.status) return [502,503,504].includes(err.status);
  return err.transportFailure === true || err.name === "TimeoutError" ||
    (err instanceof TypeError && /fetch|network|load failed/i.test(err.message));
}

function retainLiveSession(state, owner, before, error) {
  const live = state.session;
  if (!owner.verified || !interruptedRead(error) || !sameScope(before, live)) return false;
  if (live.id !== owner.cid || live.project !== owner.pid || live.active === "unknown") return false;
  return liveJob(live) || Boolean(state.outgoing?.[draftKey(owner.pid, owner.cid)]);
}

export async function loadInitialSelection({ request, store, loader, applyThemeDom, isCurrent }) {
  const [appearance, inventory] = await Promise.all([
    request("appearance", {}).catch(() => ({theme:"dark", version:null})),
    request("projects", {}),
  ]);
  if (!isCurrent()) return;
  applyThemeDom(appearance?.theme === "light" ? "light" : "dark");
  store.patch({themeVer:appearance?.version ?? null});
  if (!Array.isArray(inventory) || inventory.some(p => typeof p?.id !== "string" || !p.id.trim()))
    throw Error("无法核实工程清单，请刷新工作台。");
  const projects = inventory.filter(isVisibleProject);
  const route = store.getSnapshot().routeState;
  if (!projects.length && !route.projectId && !route.chatId) {
    const fallback = await request("ensure-project", {});
    if (!isCurrent()) return;
    if (typeof fallback?.id !== "string" || !fallback.id.trim() || !isVisibleProject(fallback))
      throw Error("无法核实默认工程，请刷新工作台。");
    projects.push(fallback);
  }
  store.patch({ projects });
  if (route.chatId && !route.projectId) throw Error("未找到会话所属工程，请重新选择。");
  const pid = route.projectId || projects[0]?.id;
  if (pid && !loader.current) await loader.open(pid, route.chatId || "");
}

// A completed sidebar edit may refresh only the selection that started it.
export function projectActions({ request, store, loader, ownsSelection, navigateProject, curPid, curCid }) {
  const selection = loader?.current;

  async function restored(pid, cid) {
    // A rejected deep link has no activeProject, so ownsSelection() is false.
    // Recover only the still-failed owner and never navigate on a stale reply.
    if (selection !== loader.current) return;
    const raw = await request("projects", {});
    if (selection !== loader.current) return;
    if (!Array.isArray(raw)) throw Error("未能核实工程清单，请刷新后检查恢复结果。");
    store.patch({projects:raw.filter(isVisibleProject)});
    if (ownsSelection()) {
      if (pid === curPid) return loader.open(curPid, curCid);
      return;
    }
    if (selection?.pid !== pid || selection.verified || !store.getSnapshot().catalog?.error) return;
    if (!cid || selection.cid === cid) return loader.open(selection.pid, selection.cid);
  }

  async function refresh(pid, cid, notice) {
    if (!ownsSelection()) return;
    const raw = await request("projects", {});
    if (!ownsSelection()) return;
    if (!Array.isArray(raw)) throw Error("未能核实工程清单，请刷新后检查操作结果。");
    const projects = raw.filter(isVisibleProject);
    const present = projects.some(p => p.id === pid);
    if (pid && pid !== curPid && !present) throw Error("工程清单中未找到新工程，请刷新后检查操作结果。");
    store.patch({ projects });
    const target = present ? pid : projects[0]?.id;
    if (!target) return;
    const opening = target === curPid ? loader.open(target, cid) : navigateProject(target, "");
    const owner = loader.current;
    await opening;
    if (notice && loader.current === owner && store.getSnapshot().activeProject?.id === target)
      store.patch({ noticeBanner: { tone: "ok", text: notice } });
  }

  async function change(action, args, notice) {
    if (!ownsSelection()) return;
    const reply = await request(action, args);
    if (!ownsSelection()) return;
    const remove = action === "delete-project";
    if (reply?.ok === false || (!remove && !reply?.id)) throw Error(reply?.message || "未确认工程操作结果，请刷新后检查。");
    return refresh(remove ? "" : reply.id, "", notice);
  }

  return {
    onCreateProject: name => change("create", { name }),
    onCloneProject: title => change("clone-project", { project: curPid, title }, "已复制项目「"+title+"」"),
    onDeleteProject: confirmName => change("delete-project", { project: curPid, confirmName }, "已删除项目「"+confirmName+"」"),
    onOpenProjectFolder: async pid => {
      if (!ownsSelection() || !pid || pid !== curPid) return;
      const notice = await openProjectFolder(request, pid);
      if (ownsSelection()) store.patch(notice.tone === "ok"
        ? {errorBanner:"", noticeBanner:notice} : {errorBanner:notice.text, noticeBanner:null});
    },
    onMutateChats: removed => ownsSelection() && (removed && removed === curCid
      ? navigateProject(curPid, "") : loader.open(curPid, curCid)),
    onMutateProjects: (pid, cid) => pid ? restored(pid, cid) : refresh(curPid, curCid),
  };
}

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
      read("mission-control", { project: pid, op: "snapshot", args: { inboxCountOnly: true } }).catch(() => null),
    ]));
    if (stale || !matches(pid)) return;
    const [monitor, mission] = data;
    store.patch(({procSummary}) => ({
      ...(monitor && { procSummary: {
        totalActive: monitor.totalActive ?? null,
        safeMode: monitor.safeMode ?? procSummary.safeMode,
      }}),
      ...(mission?.ok ? inboxSnapshot(mission.summary, mission.coverage) : {inboxCoverage:null}),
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
    const before = store.getSnapshot().session;
    client.abortScope("catalog");
    client.abortScope("rail");
    if (store.getSnapshot().catalog) store.patch({ catalog: null });
    try {
      const { stale, data } = await client.scopedRead("session", read => Promise.all([
        read("conversation", { project:pid, chat:cid }),
        afterRewind && read("open", { project:pid }),
      ]));
      if (stale || owner !== current) return;
      const [incoming, project] = data;
      if (incoming?.archived || project?.archived)
        throw Error("该工程或会话已归档，请先在侧栏恢复。");
      const session = afterRewind ? incoming : keepNewerPreview(incoming, before, store.getSnapshot().session);
      if (session?.id !== cid || session.project !== pid) throw new Error("读取的会话与当前选择不符");
      if (afterRewind && (project?.id !== pid || !project.chats?.some(c => c.id === cid)))
        throw Error("回退后的工程与当前会话不符");
      const rawPreset = session.toolPermissions?.preset;
      owner.verified = true;
      const summary = project || store.getSnapshot().activeProject;
      const activeProject = projectWithTask(summary,session);
      const changed = activeProject !== summary;
      store.patch(state => ({ session, permPreset: rawPreset || "inherit",
        ...((afterRewind || changed) && { activeProject }),
        ...(state.stoppingTurns?.length && { stoppingTurns: state.stoppingTurns.filter(turn =>
          turn.project !== pid || turn.chat !== cid || (session.active && session.stopId === turn.job)) }),
      }));
      await Promise.all([loadCatalog(owner), loadRail(pid, cid)]);
    } catch (err) {
      if (current === owner) {
        client.abortScope("rail");
        if (afterRewind) {
          store.patch({ ...clearedRail(), catalog:{ error:true, retry:"session", afterRewind:true },
            errorBanner:"已回退，当前仍显示旧内容，请重新刷新会话。" });
          throw err;
        }
        const keep = retainLiveSession(store.getSnapshot(), owner, before, err);
        if (!keep) owner.verified = false;
        store.patch({ ...(!keep && {session:null}), ...clearedRail(),
          catalog: { error: true, retry: "session" }, errorBanner: err?.message || "读取会话详情失败" });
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
      if (opened.archived) throw Error("该工程已归档，请先在侧栏恢复工程。");
      const cid = owner.cid || opened.chats[0]?.id || "";
      const route=store.getSnapshot().routeState;
      const missingChat = owner.cid && !opened.chats.some(c => c.id === owner.cid);
      if (route?.workflowId && route.projectId===pid && (route.chatId!==cid || missingChat))
        throw Error("未找到该流程的原会话，请返回总控刷新任务。");
      if (missingChat)
        throw Error("找不到指定会话，可能已归档或删除，请重新选择会话。");
      const { pid: draftPid, cid: draftCid } = draftOwner();
      if (!draftPid) landing = null;
      owner.cid = cid;
      if (!cid) owner.verified = true;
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
    const { activeProject: project, session } = store.getSnapshot();
    const knownChat = sessionOnly && cid && project?.id === pid && project.chats?.some(c => c.id === cid);
    // The overview effect runs only when the project changes, never on a chat switch.
    client.abortAll(knownChat && matches(pid) ? "overview" : undefined);
    if (!current && drafts.getDraft("", "")) landing = { pid, cid };
    // A retained session is for display while this new selection is still unverified.
    current = { pid, cid, verified: false };
    const keepSession = project?.id === pid && session?.id === cid;
    store.patch({ catalog: null, switchingModel:false, errorBanner: "", ...clearedRail(),
      ...(project?.id !== pid && { activeProject: null, procSummary: { totalActive: 0, safeMode: false }, ...inboxSnapshot() }),
      ...(!keepSession && {chatFilter:"all",chatSearch:""}),
      ...(!keepSession && { session: null, permPreset: "inherit", sideChatContextFile: "",
        sideChatOpen: false, sideChatSeed: "", manuscriptVerified: false, noticeBanner: null }) });
    pending = knownChat ? loadSession(pid, cid) : loadProject(current);
    return pending;
  }

  return { open, retryCatalog, refreshAfterRewind, loadRail, loadSession, loadOverview, matches, get current() { return current; }, get pending() { return pending; },
    get draftProjectId() { return draftOwner().pid; },
    get draftChatId() { return draftOwner().cid; },
    dispose() { current = null; client.abortAll(); } };
}
