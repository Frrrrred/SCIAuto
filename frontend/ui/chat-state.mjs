const notices = {
  queued: "任务已排队", armed: "正在发送…", sent: "等待模型回复…",
  unknown: "回复状态未确认，此会话已暂停发送。",
  failed: "本轮未完成，草稿已保留。", stopped: "任务已停止。",
};

// A host login is an explicit choice. It never supplies a default or standby reviewer.
export const NATIVE_PREFIX="ccs-via-official--~native~";
export function isNativeModel(row) {
  return typeof row?.id==="string" && row.id.startsWith(NATIVE_PREFIX);
}

export function recommendedModelId(catalog) {
  const id=catalog?.recommended;
  return isNativeModel({id}) ? "" : id;
}

export async function readToolEvents(cursor, head, load, append, active) {
  while (cursor < head) {
    const rows = await load(cursor);
    if (!active()) return;
    const last = rows.at(-1)?.seq;
    if (!(last > cursor)) throw Error("读取工具事件时序号未前进");
    append(rows);
    cursor = last;
  }
}

export function reviewerStorageKey(projectId, chatId) {
  return "sciauto.reviewer." + String(projectId || "") + "." + String(chatId || "");
}

export function readSessionReviewerMode(projectId, chatId) {
  if (!projectId || !chatId) return null;
  try {
    const raw = globalThis.sessionStorage?.getItem(reviewerStorageKey(projectId, chatId));
    if (!raw || raw === "inherit") return null;
    return raw;
  } catch {
    return null;
  }
}

export function writeSessionReviewerMode(projectId, chatId, nextMode) {
  const key = reviewerStorageKey(projectId, chatId);
  const clean = !nextMode || nextMode === "inherit" ? null : String(nextMode);
  try {
    if (clean === null) globalThis.sessionStorage?.removeItem(key);
    else globalThis.sessionStorage?.setItem(key, clean);
  } catch {}
  return clean;
}

export function resolveGoalReviewer(reviewerMode) {
  if (!reviewerMode || reviewerMode === "inherit") return undefined;
  if (reviewerMode === "off") return { mode: "off" };
  if (reviewerMode === "auto") return { mode: "auto" };
  return { mode: "model", model: String(reviewerMode) };
}

export function reviewerFingerprintToken(reviewer, sessionReviewerPolicy) {
  return reviewer ? reviewer : { mode: "inherit", saved: sessionReviewerPolicy || null };
}

const EFFORTS = ["low", "medium", "high", "xhigh", "max"];

export function catalogModel(catalog, id) {
  const row = catalog?.items?.find(item => item.id === id);
  return row && { ...row, ...catalog.capabilities?.[id] };
}

function effortLevels(model) {
  if (!model || model.supportsEffort === false) return [];
  // Pre-contract catalogues only supplied the supportsEffort flag.
  if (!Object.hasOwn(model, "effortLevels")) return model.supportsEffort === true ? EFFORTS : [];
  if (!Array.isArray(model.effortLevels)) return [];
  return EFFORTS.filter(level => model.effortLevels.includes(level));
}

export function effortForModel(model, requested) {
  const levels = effortLevels(model);
  const preferred = model?.defaults?.effort ?? "high";
  const candidate = requested || preferred;
  const value = levels.includes(candidate) ? candidate : "default";
  const reason = typeof model?.effortReason === "string" ? model.effortReason.trim() : "";
  return {levels, value, reason: reason || (!levels.length ? "当前连接未提供可调档位，使用服务默认值。" : "")};
}

export function reconcileEffortForModel(modelObj, currentOptions) {
  const base = currentOptions && typeof currentOptions === "object" ? { ...currentOptions } : { mode: "research", effort: "default" };
  if (!base.mode) base.mode = "research";
  const {value} = effortForModel(modelObj, base.effort);
  return { ...modelObj?.defaults, ...base, effort: value };
}

export class ChatState {
  constructor(session, reader, request, changed, history) {
    this.session = session;
    this.scope = {project: session.project, chat: session.id};
    this.reader = reader;
    this.request = request;
    this.changed = changed;
    this.history = history;
    this.catalog = {items: []};
    this.notice = "";
    this.pending = "";
    this.generation = 0;
    this.readVersion = 0;
    this.reviewerMode = readSessionReviewerMode(session.project, session.id);
    this.intentKey = "sciauto.intent."+session.project+"."+session.id;
    try { this.intent = JSON.parse(globalThis.sessionStorage?.getItem(this.intentKey) || "null"); } catch {}
  }
  get disabled() {
    return Boolean(this.reader || this.pending || this.session.active || this.runningGoal);
  }
  get canSteerActive() {
    return Boolean(
      !this.reader &&
      !this.supplementing && this.session.stopId &&
      (this.session.canSupplement ?? ["research", "delegate", "plan"].includes(this.session.options?.mode))
    );
  }
  get runningGoal() {
    return this.session.goals?.find(goal => goal.status === "running");
  }
  get status() {
    return this.notice || notices[this.session.active] || this.pending || this.selectionNotice;
  }
  get modelPublished() {
    return this.catalog.items.some(item => item.id === this.session.model);
  }
  get selectionNotice() {
    if (this.reader || !this.catalog.version || !this.session.model || this.modelPublished) return "";
    return "所选模型在当前连接中已不可用，请重新选择模型。";
  }
  available(draft) {
    const text = draft.trim();
    if (!text || this.reader) return false;
    if (this.canSteerActive && !/^\/goal\s+(clear|stop|off|reset|none|cancel)$/i.test(text)) return true;
    const localSlash = /^\/(compact|btw|doctor|terminal|handoff|vibe-init|permissions|clear)(?:\s|$)/i.test(text);
    return !this.disabled && (localSlash || this.modelPublished);
  }
  start() {
    this.live = true;
    if (!this.reader) this.models();
    if (typeof window !== "undefined" && !this._onModelsChanged) {
      this._onModelsChanged = () => { if (this.live && !this.reader) this.models(); };
      window.addEventListener("sciauto-models-changed", this._onModelsChanged);
    }
    this.schedule();
  }
  stop() {
    this.live = false;
    clearTimeout(this.timer);
    if (typeof window !== "undefined" && this._onModelsChanged) {
      window.removeEventListener("sciauto-models-changed", this._onModelsChanged);
      this._onModelsChanged = null;
    }
  }
  notify() {
    if (this.live) this.changed();
  }
  async cancelTurn() {
    const job=this.session.stopId;
    const goal=this.runningGoal;
    if((!job&&!goal)||this.stopping)return;
    this.stopping=true;
    try{
      if(goal) await this.request("stop-goal",{...this.scope,goal:goal.id});
      else await this.request("stop-turn",{...this.scope,job});
      this.notice="已请求停止，正在核对原任务状态。";
      await this.read();
    }catch(error){this.notice=error.message;}
    finally{this.stopping=false;this.notify();}
  }
  async models() {
    const generation = ++this.generation;
    let catalog;
    try { catalog = await this.request("models", this.scope); }
    catch (error) { catalog = {items: [], error: error.message}; }
    if (generation !== this.generation) return;
    this.catalog = catalog.capabilities ? {...catalog,items:catalog.items.map(m=>({...m,...catalog.capabilities[m.id]}))} : catalog;
    this.notice = catalog.error || "";
    this.notify();
  }
  policyReceipt(scope, permissions) {
    if (!this.live || scope.project !== this.scope.project || scope.chat !== this.scope.chat) return;
    ++this.readVersion;
    this.session = {...this.session, toolPermissions: permissions};
    this.history(this.session, {toolPermissions:permissions});
    this.notify();
  }
  async read() {
    const version = ++this.readVersion;
    const session = await this.request("conversation", this.scope);
    if (version !== this.readVersion || !this.live) return;
    this.session = session;
    this.history(session);
  }
  schedule() {
    clearTimeout(this.timer);
    if (!this.live || !this.sending && !this.runningGoal && !["queued","armed","sent"].includes(this.session.active)) return;
    this.timer = setTimeout(() => this.poll(), 180);
  }
  async poll() {
    try { await this.read(); } catch (e) {
      this.notice = e.message;
      if (e.status === 403 || e.status === 404) {
        this.reader = true;
        this.session = {...this.session,preview:null,messages:[],goals:[],active:null,accessLost:true};
        this.history(this.session);
        return this.notify();
      }
    }
    this.notify();
    this.schedule();
  }
  async act(message, operation) {
    if (this.disabled) return;
    this.pending = message;
    this.notice = "";
    this.notify();
    try { await operation(); } catch (e) {
      if(e.code==="route_changed"){
        this.clearIntent();
        await this.models();
      }
      this.notice = e.message;
    }
    finally { this.pending = ""; this.notify(); this.schedule(); }
  }
  async choose(model) {
    if (!model) return false;
    let selected = false;
    await this.act("正在选择模型…", async () => {
      const result = await this.request("choose", {...this.scope, version: this.catalog.version, model});
      if (result?.model !== model) throw Error("服务端未确认所选模型，请重试。");
      const modelObj = catalogModel(this.catalog, model);
      let merged = {...this.session, ...result};
      if (merged.options && modelObj) {
        const safeOpts = reconcileEffortForModel(modelObj, merged.options);
        if (safeOpts.effort !== merged.options.effort) {
          const saved = await this.request("options", {...this.scope, version: this.catalog.version, model, options: safeOpts});
          if (saved?.options?.effort !== safeOpts.effort) throw Error("未确认新的推理强度，请刷新会话。");
          merged = {...merged,...saved};
        }
      }
      if (merged.model !== model) throw Error("保存选项时模型已变更，请重新选择。");
      this.session = merged;
      selected = true;
    });
    return selected;
  }
  async bindStage(stage) {
    const decision = this.catalog.recommendations?.[stage];
    if (!decision?.model) throw Error(decision?.reason || "当前阶段没有获准型号");
    const previous = {model:this.session.model ?? null, stage:this.session.routingStage || (this.session.model ? "locked" : "balanced")};
    const result = await this.request("choose-stage", {...this.scope, version:this.catalog.version,
      model:decision.model, stage, previous});
    this.session = {...this.session, ...result};
  }
  chooseStage(stage) {
    return this.act("正在按阶段选择模型…", () => this.bindStage(stage));
  }
  async confirmRoute(fingerprint) {
    const stage = this.session.routingStage;
    if (!stage || stage === "locked" || (this.intent?.draft === fingerprint && this.intent.model === this.session.model)) return true;
    await this.models();
    if (this.catalog.error) throw Error(this.catalog.error);
    if (this.catalog.recommendations?.[stage]?.model === this.session.model) return true;
    await this.bindStage(stage);
    this.notice = "阶段推荐已更新为 " + this.session.label + "，请确认后再次发送。";
    return false;
  }
  configure(options) {
    return this.act("正在保存会话选项…", async () => {
      const result = await this.request("options", {...this.scope, version:this.catalog.version,model:this.session.model,options});
      this.session = {...this.session,...result};
    });
  }
  intentFor(model, draft) {
    if (this.intent?.draft !== draft || this.intent.model !== model) {
      this.intent = {draft, model, id: crypto.randomUUID().replaceAll("-", "")};
    }
    globalThis.sessionStorage?.setItem(this.intentKey,JSON.stringify(this.intent));
    return this.intent.id;
  }
  async queueSupplement(text, clearDraft) {
    if (!this.session.stopId || this.stopping) return;
    const intent = crypto.randomUUID().replaceAll("-", "");
    if(this.supplementing)return;
    this.supplementing=true;
    this.notice = "";
    this.notify();
    try {
      await this.request("add-supplement", { ...this.scope, job: this.session.stopId, intent, text });
      clearDraft?.();
      this.notice = "已加入下一轮纠偏队列。";
      await this.read();
    } catch (e) {
      this.notice = e.message;
    } finally {
      this.supplementing=false;
      this.notify();
    }
  }
  send(draft, clearDraft, files=[], uiHooks=null) {
    const trimmed = draft.trim();
    const command = /^\/goal(?:\s+([\s\S]*))?$/.exec(trimmed);
    if(command && /^(clear|stop|off|reset|none|cancel)$/i.test(command[1]||""))return this.cancelTurn();
    if (this.canSteerActive && trimmed && !trimmed.startsWith("/")) {
      return this.queueSupplement(trimmed, clearDraft);
    }
    if (/^\/btw(?:\s+([\s\S]*))?$/i.test(trimmed)) {
      const q = (/^\/btw(?:\s+([\s\S]*))?$/i.exec(trimmed)?.[1] || "").trim();
      clearDraft?.();
      if (uiHooks?.onSideChat) uiHooks.onSideChat(q);
      else if (typeof window !== "undefined") window.dispatchEvent(new CustomEvent("sciauto-open-side-chat", { detail: { question: q, ...this.scope } }));
      return;
    }
    if (trimmed === "/doctor") {
      clearDraft?.();
      if (uiHooks?.onDoctor) uiHooks.onDoctor();
      else if (typeof window !== "undefined") window.dispatchEvent(new CustomEvent("sciauto-open-doctor", { detail: this.scope }));
      return;
    }
    if (trimmed === "/terminal") {
      clearDraft?.();
      if (uiHooks?.onTerminal) uiHooks.onTerminal();
      else if (typeof window !== "undefined") window.dispatchEvent(new CustomEvent("sciauto-toggle-terminal", { detail: this.scope }));
      return;
    }
    if (/^\/handoff(?:\s+([\s\S]*))?$/i.test(trimmed)) {
      const note = (/^\/handoff(?:\s+([\s\S]*))?$/i.exec(trimmed)?.[1] || "").trim();
      clearDraft?.();
      if (uiHooks?.onHandoff) return uiHooks.onHandoff(note);
      if (typeof window !== "undefined") window.dispatchEvent(new CustomEvent("sciauto-trigger-handoff", { detail: { note, ...this.scope } }));
      return;
    }
    if (trimmed === "/clear") {
      clearDraft?.();
      if (uiHooks?.onClear) return uiHooks.onClear();
      if (typeof window !== "undefined") window.dispatchEvent(new CustomEvent("sciauto-new-clean-chat", { detail: this.scope }));
      return;
    }
    if (!this.available(draft)) return;
    if (/^\/vibe-init(?:\s+([\s\S]*))?$/i.test(trimmed)) {
      const topic = (/^\/vibe-init(?:\s+([\s\S]*))?$/i.exec(trimmed)?.[1] || "").trim();
      return this.act("正在初始化 Vibe Research 标准工程目录…", async () => {
        await this.request("lab-resources", { project: this.scope.project, op: "r16-handoff", args: { action: "vibe-scaffold", topic } });
        clearDraft?.();
        this.notice = "已生成 Vibe Research 标准目录（AGENTS.md、docs/HANDOFF.md、docs/ENV.md、docs/DATASET.md、ref-papers/）。";
      });
    }
    if (/^\/permissions(?:\s+(\S+))?$/i.test(trimmed)) {
      const preset = (trimmed.split(/\s+/)[1] || "").toLowerCase();
      return this.act("正在切换会话工具权限预设…", async () => {
        const receipt = await this.request("lab-resources", { project: this.scope.project, op: "r16-permission-preset", args: { chat: this.scope.chat, preset,expected:this.session.toolPermissions?.policyVersion } });
        this.policyReceipt(this.scope, receipt);
        clearDraft?.();
        this.notice = `已切换工具权限档位：${preset}`;
      });
    }
    if (trimmed === "/compact") return this.act("正在压缩上下文…", async () => {
      if (files.length) throw Error("请先移除本次草稿的附件，再压缩已完成的轮次。");
      await this.request("compact-chat", this.scope);
      clearDraft();
      await this.read();
    });
    if (/^\/plan(?:\s+([\s\S]*))?$/i.test(trimmed)) {
      const planBody = (/^\/plan(?:\s+([\s\S]*))?$/i.exec(trimmed)?.[1] || "").trim();
      if (!planBody) {
        const curOpts = this.session.options || { mode: "research", effort: "high" };
        clearDraft?.();
        return this.configure({ ...curOpts, mode: "plan" });
      }
      const planOpts = { ...(this.session.options || { effort: "high" }), mode: "plan" };
      return this.act("正在执行只读规划勘察…", async () => {
        const saved=await this.request("options",{...this.scope,version:this.catalog.version,model:this.session.model,options:planOpts});
        this.session={...this.session,...saved};
        return this.sendMessage(planBody,clearDraft,files);
      });
    }
    if (/^\/rebuttal(?:\s+([\s\S]*))?$/i.test(trimmed)) {
      const rebBody = ["请基于当前工程证据构建逐点审稿回复函（Point-by-Point Rebuttal）。", (/^\/rebuttal(?:\s+([\s\S]*))?$/i.exec(trimmed)?.[1] || "").trim()].filter(Boolean).join("\n\n");
      return this.act("等待模型回复…", () => this.sendMessage(rebBody, clearDraft, files));
    }
    if (/^\/humanize(?:\s+([\s\S]*))?$/i.test(trimmed)) {
      const humBody = ["请对所选文稿执行学术表达润色并严格锁定全部统计数值与引文键。", (/^\/humanize(?:\s+([\s\S]*))?$/i.exec(trimmed)?.[1] || "").trim()].filter(Boolean).join("\n\n");
      return this.act("等待模型回复…", () => this.sendMessage(humBody, clearDraft, files));
    }
    if(command) return this.act("正在启动目标…", () => this.sendGoal(command[1],draft,clearDraft,files));
    return this.act("等待模型回复…", () => this.sendMessage(draft,clearDraft,files));
  }
  clearIntent() {
    this.intent=null;
    globalThis.sessionStorage?.removeItem(this.intentKey);
  }
  async sendGoal(prompt,draft,clearDraft,files) {
    if(!prompt)throw Error("请在 /goal 后描述目标和完成条件。联合使用科研终端、文献检索和浏览器时，选择工程 CSV 并输入 /goal 联合科研 加上任务说明。");
    const reviewer=resolveGoalReviewer(this.reviewerMode);
    const revToken=reviewerFingerprintToken(reviewer,this.session?.reviewerPolicy);
    const fingerprint=JSON.stringify([draft,files,revToken]);
    if (!await this.confirmRoute(fingerprint)) return;
    const model=this.session.model;
    const intent=this.intentFor(model,fingerprint);
    await this.request("start-goal",{...this.scope,model,intent,version:this.catalog.version,prompt,files,...(reviewer?{reviewer}:{})});
    clearDraft();
    this.clearIntent();
    await this.read();
  }
  async sendMessage(draft,clearDraft,files) {
    const options=this.session.options;
    if(!options && files?.length) throw Error("当前会话尚未载入发送选项，附件和草稿已保留。请刷新会话后发送。");
    if(options?.mode==="research"&&this.researchConnector)files=[...files,{researchConnector:this.researchConnector}];
    let activeStyle="";
    try{
      const savedCraft=globalThis.localStorage?.getItem?.("sciauto.prose.craft");
      if(savedCraft){
        const st=String(JSON.parse(savedCraft)?.style||"").trim().toLowerCase();
        if(["concise","rigorous","reviewer","feynman"].includes(st))activeStyle=st;
      }
    }catch{}
    const activeModelObj=catalogModel(this.catalog,this.session.model);
    const safeBaseOpts=options?reconcileEffortForModel(activeModelObj,options):options;
    const sendOpts=safeBaseOpts?(activeStyle?{...safeBaseOpts,responseStyle:activeStyle}:safeBaseOpts):safeBaseOpts;
    const rawReviewer=resolveGoalReviewer(this.reviewerMode);
    const savedMode=this.session?.reviewerPolicy?.mode;
    const reviewer=!rawReviewer?null:(rawReviewer.mode==="auto"&&(!savedMode||savedMode==="auto")?null:rawReviewer);
    const extra=sendOpts?{options:sendOpts,files,...(reviewer?{reviewer}:{})}:{};
    const fingerprint=sendOpts?JSON.stringify([draft,sendOpts,files,reviewer]):draft;
    if (!await this.confirmRoute(fingerprint)) return;
    const model=this.session.model;
    this.sending=true;
    this.schedule();
    let result;
    try {
      result=await this.request(options?"send-turn":"send",{...this.scope,model,prompt:draft,
        ...extra,version:this.catalog.version,intent:this.intentFor(model,fingerprint)});
    } finally { this.sending=false; }
    this.messageResult(result.status,clearDraft);
    if(result.status==="failed" && result.notice)this.notice=result.notice;
    await this.read();
  }
  messageResult(status,clearDraft) {
    if(status==="done")clearDraft();
    if(["done","failed","stopped","unknown"].includes(status))this.researchConnector=null;
    if(["done","failed","stopped"].includes(status))this.clearIntent();
    this.notice=notices[status]||"";
  }
}
