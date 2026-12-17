// Clean-room MIT RPC Client with AbortController scope cancellation, chunked Base64 & binary downloads.

export function bootstrapWindowAuth() {
  if (typeof window === "undefined") return "";
  const url = new URL(window.location.href);
  if (url.searchParams.has("desktop")) {
    sessionStorage.setItem("sciauto.desktop", url.searchParams.get("desktop") || "");
    url.searchParams.delete("desktop");
    window.history.replaceState(window.history.state, "", url.pathname + url.search + url.hash);
  }
  const hashKey = window.location.hash.slice(1);
  if (hashKey) {
    sessionStorage.setItem("sciauto.window", hashKey);
    window.history.replaceState(window.history.state, "", url.pathname + url.search);
  }
  return sessionStorage.getItem("sciauto.window") || "";
}

const pathList = paths => Array.isArray(paths) && paths.every(path => typeof path === "string" && path.trim());

export async function initializeResearchFiles(request, project, topic, sourceAttachment) {
  const args = { action: "vibe-scaffold", topic: topic || "科研课题" };
  if (sourceAttachment) args.sourceAttachment = sourceAttachment;
  const result = await request("lab-resources", { project, op: "r16-handoff", args });
  if (result?.ok !== true) throw Error(result?.error || "无法确认工程初始化结果，请检查项目目录。");
  if (sourceAttachment && !result.extractedRefFiles?.length) throw Error("工程已初始化，未确认导入来源文件。请检查文件或源码包。");
  return initializationSummary(result);
}

function initializationSummary({ created, updated, unchanged, recoveryPaths = [], extractedRefFiles = [] }) {
  const legacy = updated === undefined && unchanged === undefined;
  const files = legacy ? [created] : [created, updated, unchanged];
  if (![...files, recoveryPaths, extractedRefFiles].every(pathList))
    throw Error("工程初始化回执缺少有效文件清单，请检查项目目录。");
  const summary = legacy ? `已核对 ${created.length} 个文件`
    : `新建 ${created.length}、更新 ${updated.length}、未改动 ${unchanged.length} 个文件`;
  return summary + (extractedRefFiles.length ? `。来源文件 ${extractedRefFiles.length} 个` : "")
    + (recoveryPaths.length ? "。交接文件恢复位置为 " + recoveryPaths.join("、") : "");
}

export function makeIntent() {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID().replaceAll("-", "");
  return Array.from({ length: 32 }, () => Math.floor(Math.random() * 16).toString(16)).join("");
}

export function encodeBytesBase64(bytes) {
  const u8 = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes || []);
  if (typeof u8.toBase64 === "function") return u8.toBase64();
  const CHUNK = 0x8000;
  const parts = [];
  for (let i = 0; i < u8.length; i += CHUNK) {
    parts.push(String.fromCharCode.apply(null, u8.subarray(i, i + CHUNK)));
  }
  return btoa(parts.join(""));
}

export async function readFileAsBase64(file) {
  const buf = await file.arrayBuffer();
  return encodeBytesBase64(new Uint8Array(buf));
}

export async function stageAttachments(request,project,files) {
  const uploaded=[], failed=[];
  for (const file of files) {
    try {
      const encoded=await readFileAsBase64(file);
      const result=await request("stage-attachment",{project,name:file.name,encoded});
      if (!result?.attachment) throw Error(result?.error || "未收到上传确认");
      uploaded.push({name:file.name,ref:result.attachment});
    } catch (err) {
      failed.push(file.name+"（"+(err?.message || "无法读取文件")+"）");
    }
  }
  return {uploaded,failed};
}

export function inferMimeFromNameOrBase64(name = "", b64 = "", explicitMime = "") {
  if (explicitMime && typeof explicitMime === "string") return explicitMime;
  const lower = String(name || "").toLowerCase();
  if (lower.endsWith(".pdf") || String(b64).startsWith("JVBERi")) return "application/pdf";
  if (lower.endsWith(".zip") || lower.endsWith(".figure") || String(b64).startsWith("UEsDB")) return "application/zip";
  if (lower.endsWith(".png") || String(b64).startsWith("iVBORw0KGgo")) return "image/png";
  if (lower.endsWith(".svg")) return "image/svg+xml";
  if (lower.endsWith(".json")) return "application/json";
  if (lower.endsWith(".pptx")) return "application/vnd.openxmlformats-officedocument.presentationml.presentation";
  if (lower.endsWith(".docx")) return "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
  if (lower.endsWith(".csv")) return "text/csv;charset=utf-8";
  if (lower.endsWith(".md") || lower.endsWith(".txt") || lower.endsWith(".bib") || lower.endsWith(".tex") || lower.endsWith(".typ")) {
    return "text/plain;charset=utf-8";
  }
  return "application/octet-stream";
}

export function triggerBlobDownload(name, blobOrBase64, explicitMime = "") {
  if (typeof document === "undefined") return false;
  const safeName = String(name || "download.bin");
  if (typeof Blob !== "undefined" && blobOrBase64 instanceof Blob && typeof URL !== "undefined" && URL.createObjectURL) {
    const url = URL.createObjectURL(blobOrBase64);
    const a = document.createElement("a");
    a.href = url;
    a.download = safeName;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 15000);
    return true;
  }
  const b64 = String(blobOrBase64 || "");
  if (!b64) return false;
  const mime = inferMimeFromNameOrBase64(safeName, b64, explicitMime);
  const a = document.createElement("a");
  a.download = safeName;
  a.href = `data:${mime};base64,${b64}`;
  a.click();
  return true;
}

const STREAM_DOWNLOAD_ACTIONS = new Set(["host-download", "host-office-pdf", "source-pdf"]);
// All workbench RPCs use POST. Never infer whether a request can be replayed from its method.
const RECONNECT_READS = new Set(["projects", "ssh-hosts", "appearance", "doctor", "connectors", "storage-preflight"]);
let sessionCheck;

function windowToken() {
  return typeof sessionStorage !== "undefined" ? sessionStorage.getItem("sciauto.window") || "" : "";
}

async function reconnect(token) {
  if (windowToken() !== token) return !!windowToken();
  if (!sessionCheck) {
    sessionCheck = Promise.resolve().then(() => window.sciautoDesktop.refreshSession())
      .catch(() => false).finally(() => { sessionCheck = null; });
  }
  const ok = await sessionCheck;
  return ok && !!windowToken() && windowToken() !== token;
}

function canReconnect(error, signal) {
  return !signal?.aborted && error?.name !== "AbortError" && typeof window !== "undefined" &&
    typeof window.sciautoDesktop?.refreshSession === "function";
}

function expiredSession(error) {
  return error.status === 403 && (error.code === "window_session_expired" ||
    error.message === "请从本机 SCIAuto 启动窗口打开");
}

// Report the original window and connection state. A refresh here could mask
// the fault or replay a probe against a different instance.
function healthFailure(error) {
  const failure = Error("未获得有效的工作台诊断结果。");
  if (Number.isInteger(error?.status)) failure.status = error.status;
  if (error?.transportFailure) failure.transportFailure = true;
  if (failure.status === 403 && error.code === "window_session_expired") failure.code = error.code;
  return failure;
}

export async function rpcRequest(action, data = {}, signal) {
  const token = windowToken();
  try {
    return await sendRpc(action, data, signal, token);
  } catch (error) {
    if (action === "health" && error?.name !== "AbortError") throw healthFailure(error);
    if (!canReconnect(error, signal)) throw error;
    const expired = expiredSession(error);
    if (!expired && !error.transportFailure) throw error;
    const connected = await reconnect(token);
    if (signal?.aborted) throw new DOMException("Request cancelled", "AbortError");
    const read = RECONNECT_READS.has(action);
    if (connected && read) return sendRpc(action, data, signal, windowToken());
    if (expired) {
      if (!connected) throw error;
      throw Object.assign(Error("工作台已重新连接，此次操作未执行，请重新提交。"), {status:403});
    }
    const status = connected ? "工作台已重新连接。" : "工作台连接中断，正在自动重连。";
    throw Object.assign(Error(status + (read ? "请稍后重试。" : "请先确认操作结果，避免重复提交。")),
      {transportFailure:true});
  }
}

async function sendRpc(action, data, signal, token) {
  const binary = action === "save-download";
  const options = {
    method: "POST",
    cache: "no-store",
    ...(action === "health" ? {redirect:"error"} : {}),
    signal,
    headers: {
      "Content-Type": binary ? "application/octet-stream" : "application/json",
      ...(binary ? {"X-SCIAuto-Name":encodeURIComponent(data.name),"X-SCIAuto-Folder":data.version} : {}),
      Authorization: "Bearer " + token,
    },
    body: binary ? data.blob : JSON.stringify(data),
  };
  let response;
  try {
    response = await fetch("/local/" + action, options);
  } catch (error) {
    if (signal?.aborted || error?.name === "AbortError") throw error;
    throw Object.assign(Error("工作台连接中断，请稍后重试。"), {transportFailure:true});
  }
  return decodeRpc(response, action, data);
}

async function decodeRpc(response, action, data) {
  const ct = String(response.headers?.get?.("Content-Type") || "").toLowerCase();
  if (action === "health" && ct.split(";")[0].trim() !== "application/json") {
    throw Object.assign(Error("诊断响应格式不兼容。"), {status:response.status});
  }
  if (response.ok && (STREAM_DOWNLOAD_ACTIONS.has(action) || (ct && !ct.includes("application/json")))) {
    const rawDisp = response.headers?.get?.("Content-Disposition") || "";
    const utf8Part = rawDisp.split("filename*=UTF-8''")[1];
    const plainMatch = rawDisp.match(/filename="?([^";]+)"?/i);
    const fallbackExt = ct.includes("pdf") ? ".pdf" : ct.includes("zip") ? ".zip" : ".bin";
    const decodedName = utf8Part
      ? decodeURIComponent(utf8Part.split(";")[0])
      : plainMatch?.[1] || `${action}${fallbackExt}`;
    return { name: decodedName, mime: ct || "application/octet-stream", blob: await response.blob() };
  }
  const payload = await response.json().catch((err) => {
    throw Object.assign(err, { status: response.status });
  });
  if (!response.ok) {
    throw Object.assign(new Error(payload?.error || `请求未完成 (${response.status})`), {
      status: response.status,
      code: payload?.code,
    });
  }
  return payload;
}

export function createScopedRpcClient(rawRequest = rpcRequest) {
  const scopes = new Map();
  const intents = new Map();

  // A lost reply can follow a committed branch. Concurrent buttons share one
  // request, and a deliberate retry keeps its intent until the result is verified.
  function withIntent(identity, note, send) {
    const key = JSON.stringify(identity);
    const pending = intents.get(key);
    if (pending?.flight) return pending.note === note
      ? pending.flight : Promise.reject(Error("交接正在进行，请稍后再试"));
    const entry = pending?.note === note ? pending : {note, intent:makeIntent()};
    intents.set(key, entry);
    entry.flight = Promise.resolve().then(() => send(entry.intent)).then(next => {
      intents.delete(key);
      return next;
    }).finally(() => { entry.flight = null; });
    return entry.flight;
  }

  function fork(project, chat, turn) {
    const op = turn ? "fork-turn" : "fork-chat";
    return withIntent([op,project,chat,turn], "", async intent => {
      const result = await rawRequest(op, { project, chat, intent, ...(turn && {turn}) });
      if (result?.ok === false || result?.project !== project ||
          typeof result?.id !== "string" || !result.id.trim() || result.id === chat)
        throw Error(result?.message || "未确认分叉结果，请刷新后检查。");
      return result.id;
    });
  }

  function handoff(project, chat, note = "") {
    const customNote = note.trim();
    return withIntent(["handoff",project,chat], customNote, async intent => {
      const result = await rawRequest("lab-resources", {
        project, op:"r18-front", args:{action:"clean-window-handoff", chat, customNote, intent},
      });
      const next = result?.targetChatId ?? result?.id;
      if (result?.ok !== true || result.project !== project || result.sourceChat !== chat ||
          typeof next !== "string" || !next.trim() || next === chat ||
          (Object.hasOwn(result,"id") && result.id !== next)) throw Error("未能核实交接结果，请重试");
      return next;
    });
  }

  async function scopedRead(name, operation) {
    abortScope(name);
    const controller = typeof AbortController === "undefined" ? null : new AbortController();
    const token = { controller };
    scopes.set(name, token);
    const stale = () => scopes.get(name) !== token;
    const read = async (action, data) => {
      if (stale()) throw new DOMException("Request superseded", "AbortError");
      return rawRequest(action, data, controller?.signal);
    };
    try {
      const data = await operation(read);
      return stale() ? { stale: true, data: null } : { stale: false, data };
    } catch (err) {
      if (stale() || err?.name === "AbortError") return { stale: true, data: null };
      throw err;
    } finally {
      if (!stale()) scopes.delete(name);
    }
  }

  function scopedRequest(name, action, data = {}) {
    return scopedRead(name, (read) => read(action, data));
  }

  function abortScope(name) {
    const token = scopes.get(name);
    scopes.delete(name);
    token?.controller?.abort();
  }

  function abortAll(exceptScope) {
    for (const key of scopes.keys()) if (key !== exceptScope) abortScope(key);
  }

  return {
    request: rawRequest,
    fork,
    handoff,
    scopedRequest,
    scopedRead,
    abortScope,
    abortAll,
  };
}
