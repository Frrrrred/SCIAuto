import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import * as subagentsMod from "./sciauto-subagents.js";
import * as iconsMod from "./sciauto-icons.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;

const React = react(), h = React.createElement;
const PlusSvg = iconsMod.PlusSvg || (() => null);
const PeerReviewSvg = iconsMod.PeerReviewSvg || (() => null);
const SendPromptSvg = iconsMod.SendPromptSvg || (() => null);
const EditPenSvg = iconsMod.EditPenSvg || (() => null);
const TrashSvg = iconsMod.TrashSvg || (() => null);
const ArchiveBoxSvg = iconsMod.ArchiveBoxSvg || (() => null);

export function emitContextUpdated() {
  if (typeof window !== "undefined") window.dispatchEvent(new Event("sciauto-context-updated"));
}

function useRailMutation() {
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState("");
  const pending=React.useRef(false);
  async function run(guard, task, fallbackMsg, afterOk, emit = true) {
    if (!guard || pending.current) return;
    pending.current=true;
    setBusy(true); setError("");
    try {
      const res = await task();
      if (emit) emitContextUpdated();
      afterOk?.(res);
    } catch (err) {
      setError(err?.message || fallbackMsg);
    } finally {
      pending.current=false;
      setBusy(false);
    }
  }
  return { busy, error, setError, run };
}

function railCard(id, card, left, right, ...body) {
  return h("article", { id, "data-rail-card": card, className: "sciauto-rail-card" },
    h("header", { className: "flex items-center justify-between gap-2" }, left, right), ...body);
}

function expandButton(expanded, onToggle, openText, closeText, ariaLabel = "") {
  return h("button", {
    type: "button",
    ...(ariaLabel ? { "aria-label": ariaLabel } : {}),
    onClick: onToggle,
    className: "w-full rounded-lg border py-1 text-center text-[11px] text-muted-foreground hover:bg-muted hover:text-foreground",
  }, expanded ? closeText : openText);
}

const CLAIM_LABELS = {
  preference: "研究偏好",
  verified_observation: "已核观测",
  negative_result: "阴性结论",
  working_hypothesis: "待验假设",
  workflow_note: "流程备忘",
  dataset_quirk: "数据特征",
  env_pitfall: "环境陷阱",
};
const MEM_TYPE_LABELS = { user: "偏好与习惯", reference: "观察与参考", project: "工程背景", feedback: "审阅反馈" };

function renderProvenanceChips(prov) {
  if (!prov || typeof prov !== "object") return null;
  const chips = [];
  if (prov.turn) chips.push(["轮次", String(prov.turn)]);
  if (prov.file_line) chips.push(["来源", String(prov.file_line)]);
  if (prov.doi) chips.push(["DOI", String(prov.doi)]);
  if (prov.data_sha256 && typeof prov.data_sha256 === "object") {
    for (const [fname, sha] of Object.entries(prov.data_sha256)) chips.push([fname, String(sha).slice(0, 8)]);
  }
  if (!chips.length) return null;
  return h("div", { className: "mt-1 flex flex-wrap gap-1" },
    chips.map(([k, v], idx) => h("code", { key: idx, className: "sciauto-chip font-mono tabular-nums" }, `${k}:${v}`)));
}

function lastRecallText(last) {
  if (last?.status === "ok") return "最近自动召回 · 匹配 " + last.count + " 条";
  if (last?.status === "fallback") return "最近自动召回 · 已回退到本地检索";
  return "";
}

function statsText({ at, stats }) {
  const counts = stats ? "文档 "+stats.documents+" · 事实 "+stats.facts+" · 待处理 "+stats.pending+" · 失败 "+stats.failed
    : "暂无工程统计";
  return "刷新于 " + at + " · " + counts;
}

function HindsightStatus({ panel, report }) {
  const connected = panel.connected === true;
  const service = connected ? "已连通" : panel.connected === false ? "未连接" : "尚未检测";
  const location = panel.transport === "host" ? "宿主机" : "本机";
  const latest = lastRecallText(panel.lastRecall);
  return h("div", { role:"status", className:"space-y-1" },
    h("p", { className:"flex flex-wrap items-center gap-1" },
      h("strong", null, panel.enabled ? "已启用 · " + service : "未启用"),
      panel.port && h("span", { className:"text-muted-foreground" }, location + " · 127.0.0.1:" + panel.port)),
    panel.notice && h("p", null, panel.notice),
    panel.enabled && !connected && h("p", null, "本地记忆仍可用。请检查服务后刷新。"),
    report && h("p", { className:"tabular-nums" }, statsText(report)),
    latest && h("p", null, latest));
}

function hindsightButtonClass(disabled) {
  return "sciauto-chip shrink-0 border " + (disabled ? "opacity-60" : "hover:bg-muted");
}

function HindsightPermissions({ panel, busy, change }) {
  function toggle(id, label, active, hint) {
    return h("div", { className:"space-y-1" },
      h("div", { className:"flex items-center justify-between gap-2" },
        h("span", null, label),
        h("button", { type:"button", role:"switch", "data-hindsight":id, "aria-label":label,
          "aria-checked":active, disabled:busy, onClick:()=>change(id + (active ? "_off" : "_on")),
          className:hindsightButtonClass(busy) },
        active ? "已开启" : "已关闭")),
      h("p", { className:"text-muted-foreground" }, hint));
  }
  return h("div", { className:"space-y-2 border-t border-b py-2" },
    toggle("auto", "自动召回", panel.autoRecall === true,
      "发送本轮脱敏文本（最多 512 字）供 SCIAutoMemory 检索。仅引用已授权的本地记忆，不自动写入。"),
    toggle("share", "允许只读子智能体引用记忆", panel.shareWithAgents === true,
      "仅在普通研究会话中，具备完整读取权限的只读子智能体可使用本轮已授权且自动引用的本地记忆。/goal 的独立分析与审校不共享。"));
}

const hindsightInput = "w-full min-w-0 rounded-lg border bg-background px-2 py-1 text-xs";
const reviewText = "max-h-40 overflow-auto whitespace-pre-wrap break-words";
const actionRow = "flex flex-wrap items-center gap-1";

function memoryCitation(row) {
  const value = row.filename.replace(/^fabric:/, "");
  return "@memory:"+encodeURIComponent(value)+"#"+encodeURIComponent(row.version)+" ";
}

function HindsightActions({ rows, busy, call, button, onInsertPrompt, invalidateReport, onRetained }) {
  const [selection, select] = React.useState("");
  const [preview, review] = React.useState(null);
  const [query, setQuery] = React.useState("");
  const [hits, setHits] = React.useState(null);
  const [notice, say] = React.useState("");
  const chosen = rows.find(row => row.filename === selection) || rows[0];
  const activeReview = chosen && preview?.filename === chosen.filename && preview.version === chosen.version;
  const matches = (hits || []).map(hit => rows.find(row =>
    row.filename === hit.filename && row.version === hit.version)).filter(Boolean);
  function prepare() {
    const note = { filename: chosen.filename, version: chosen.version };
    review(null); say("");
    return call("preview", note, res => review({ ...note, ...res }));
  }
  function retain() {
    review(null); invalidateReport(); setHits(null);
    return call("retain", { approval: preview.approval, confirmed: true }, res=>{
      onRetained();
      say("服务已接收。事实提取可能为空，请检索核对。"+(res.mental ? maintenanceReceipt(res.mental) : ""));
    });
  }
  function recall() {
    setHits(null); say("");
    return call("recall", { query: query.trim() }, res => setHits(res.hits));
  }
  return h("div", { className: "space-y-2" },
    h("div", { className: "flex items-center gap-1" },
      h("input", { className: hindsightInput, "aria-label": "发送至 SCIAutoMemory 的查询", "data-hindsight": "query",
        maxLength: 512, disabled: busy, value: query, placeholder: "搜索已索引的记忆",
        onInput: e => { setQuery(e.target.value); setHits(null); } }),
      button("recall", "查询", recall, !query.trim())),
    hits && !matches.length && h("p", { role: "status" }, "没有命中仍有效的本地记忆。"),
    matches.map(row => h("div", { key: row.filename, className: "space-y-1 rounded-lg bg-muted/30 p-2" },
      h("strong", null, row.title),
      h("p", { className: "max-h-28 overflow-auto whitespace-pre-wrap break-words" }, row.body),
      onInsertPrompt && button("insert", "引用到输入框", () => onInsertPrompt(memoryCitation(row))))),
    chosen && h("div", { className: "flex items-center gap-1" },
      h("select", { className: hindsightInput, "aria-label": "选择要索引的本地记忆",
        value: chosen.filename, disabled: busy, onChange: e => { select(e.target.value); review(null); say(""); } },
        rows.map(row => h("option", { key: row.filename, value: row.filename }, row.title))),
      button("preview", "预览写入", prepare)),
    activeReview && h("div", { className: "space-y-1" },
      h("p", null, "将发送以下标题、正文及版本摘要，替换 SCIAutoMemory 中同条记忆的旧文档及其记忆单元。确认在两分钟内有效。"),
      h("pre", { className: reviewText }, preview.content),
      button("retain", "确认写入这一条", retain), button("cancel", "取消", () => review(null))),
    notice && h("p", { role: "status" }, notice));
}

function sourceList(label, sources) {
  if (!sources.length) return null;
  return h("div", { className:"text-muted-foreground break-words" }, label,
    sources.map(s=>h("div", { key:s.filename, title:s.filename+" · "+s.version }, s.title+" · "+s.version.slice(0,10))));
}

function sourceChanges(before, after) {
  const missing = (from, to) => from.filter(s=>!to.some(t=>t.filename===s.filename && t.version===s.version));
  const added = missing(after, before), removed = missing(before, after);
  if (!added.length && !removed.length) return h("p", null, "来源版本未变");
  return h("div", { className:"space-y-1" }, sourceList("新增来源", added), sourceList("移除来源", removed));
}

function cardContent(label, card) {
  return h("div", { className:"space-y-1 break-words rounded-lg bg-muted/30 p-2" },
    h("strong", null, label+" · "+card.title),
    card.query && h("p", { className:"text-muted-foreground" }, "提问 · "+card.query),
    h("p", { className:reviewText }, card.body), sourceList("来源", card.sources));
}

function AdoptionPreview({ before, fields, sources, button, busy, sent, back, adopt }) {
  return h("div", { className:"space-y-2" },
    before && cardContent("更新前", before),
    cardContent(before ? "更新后" : "新建", { ...fields, sources }),
    before && sourceChanges(before.sources, sources),
    sent ? !busy && h("p", null, "请刷新长期知识核对结果。再次采用需重新反思。")
      : h("div", { className:actionRow }, button("back","返回修改",back),
        button("adopt",before ? "确认更新并保留旧版" : "确认保存到本地",adopt)));
}

function AdoptReview({ result, cards, busy, button, call, saved }) {
  const [filename, choose] = React.useState("");
  const [title, setTitle] = React.useState("");
  const [body, setBody] = React.useState(result.text);
  const [stage, setStage] = React.useState("edit");
  const targets = cards.filter(c=>c.status !== "archived");
  const before = targets.find(c=>c.filename===filename);
  const fields = { title:title.trim(), body:body.trim() };
  function adopt() {
    setStage("sent");
    return call("adopt", { ...fields, approval:result.approval, confirmed:true,
      filename:before?.filename ?? null, version:before?.version ?? null },
    ({ card })=>saved(card, "已保存", cards));
  }
  if (stage !== "edit") return h(AdoptionPreview,{ before, fields, sources:result.sources,
    button, busy, sent:stage==="sent", back:()=>setStage("edit"), adopt });
  const field = (id, label) => ({ "data-hindsight":id, "aria-label":label, className:hindsightInput, disabled:busy });
  return h("div", { className:"space-y-1" },
    h("select", { ...field("target","采用到长期知识"), value:filename, onChange:e=>choose(e.target.value) },
      h("option",{ value:"" },"新建本地知识卡"),
      targets.map(c=>h("option", { key:c.filename, value:c.filename }, "更新 · "+cardLabel(c)))),
    h("input", { ...field("title","知识卡标题"), placeholder:"标题", value:title, maxLength:120, onInput:e=>setTitle(e.target.value) }),
    h("textarea", { ...field("body","核对并修改正文"), rows:5, value:body, maxLength:8000, onInput:e=>setBody(e.target.value) }),
    button("adopt_review","预览采用",()=>setStage("review"),!fields.title || !fields.body || fields.body.length>8000));
}

function ReflectionResult({ result, tools }) {
  const { button, call } = tools;
  const [cards, setCards] = React.useState(null);
  return h("div", { className:"space-y-2" },
    h("strong", null, "待核假设 · 不会自动引用"),
    h("p", { className:reviewText }, result.text),
    result.usage && h("p", { className:"text-muted-foreground" }, "本次用量 · "+result.usage.total_tokens+" tokens"),
    sourceList("已核对的来源版本", result.sources),
    result.unmatched>0 && h("p", null, result.unmatched+" 条来源未匹配本地版本。"),
    !result.canAdopt || !result.approval ? h("p", null, "缺少完整有效的来源，不可采用。")
      : cards ? h(AdoptReview, { ...tools, result, cards })
        : button("edit","核对并编辑",()=>call("knowledge",{},res=>setCards(res.cards))));
}

function Reflection({ seed, tools }) {
  const { call, busy, button } = tools;
  const [query, setQuery] = React.useState(seed);
  const [preview, setPreview] = React.useState(null);
  const [result, setResult] = React.useState(null);
  function edit(text) {
    setQuery(text); setPreview(null); setResult(null);
  }
  function reflect() {
    setPreview(null);
    return call("reflect", { approval:preview.approval, confirmed:true }, setResult);
  }
  return h("div", { className:"space-y-2" },
    h("textarea", { className:hindsightInput, "aria-label":"反思问题", "data-hindsight":"question",
      placeholder:"希望从工程记忆中复核什么？", rows:3, maxLength:512, value:query, disabled:busy,
      onInput:e=>edit(e.target.value) }),
    preview ? h("div", { className:"space-y-1 break-words" },
      h("p", null, "检索范围 · 工程 Bank "+preview.bank+"，可能包含旧版本。服务可能调用外部模型并计费。将发送以下完整问题"),
      h("p", { className:reviewText }, preview.content),
      h("div", { className:actionRow }, button("reflect","确认发送并反思",reflect), button("cancel_reflect","取消",()=>setPreview(null))))
      : button("reflect_preview","预览问题",()=>{
        setResult(null);
        return call("reflect_preview",{ query:query.trim() },setPreview);
      },!query.trim()),
    result && h(ReflectionResult,{ result, tools }));
}

function cardLabel(card) {
  const state = { current:"有效", stale:"来源失效", archived:"已归档" }[card.status];
  return card.title+" · v"+card.revision+" · "+state;
}

function VersionAction({ tools, action, card, target }) {
  const { button, call, saved } = tools;
  const [review, confirm] = React.useState(false);
  const restore = action === "restore";
  const label = restore ? "恢复此版本" : "归档";
  function commit() {
    confirm(false);
    return call(action, { filename:card.filename, version:card.version, confirmed:true,
      ...(restore && { target:target.version }) }, res=>saved(res.card, restore ? "已恢复" : "已归档"));
  }
  if (!review) return button(action+"_review",label,()=>confirm(true));
  return h("div", { className:"space-y-1" },
    h("p", null, restore ? "将用此版本生成新版本，保留原记录。" : "归档后不可引用，仍可查看历史版本。"),
    h("div", { className:actionRow }, button("cancel_"+action,"取消",()=>confirm(false)), button(action,"确认"+label,commit)));
}

function CardHistory({ tools, card, prior }) {
  const [selected, select] = React.useState("");
  if (!prior.length) return h("p", null, "暂无更早版本。");
  const target = prior.find(c=>c.version===selected) || prior[0];
  return h("div", { className:"space-y-2 border-t py-2" },
    h("select", { className:hindsightInput, "aria-label":"查看历史版本", "data-hindsight":"prior",
      value:target.version, disabled:tools.busy, onChange:e=>select(e.target.value) },
      prior.map(c=>h("option",{ key:c.version, value:c.version },cardLabel(c)))),
    cardContent("历史版本 v"+target.revision,target),
    sourceChanges(card.sources,target.sources),
    target.status === "current" ? h(VersionAction,{ key:target.version, tools, card, target, action:"restore" })
      : h("p", null, "此版本已归档或来源失效，仅可查阅。"));
}

function KnowledgeCard({ tools, current, history, showHistory }) {
  const { button, call, onInsertPrompt, rethink } = tools;
  function versions() {
    if (history) return showHistory(null);
    return call("history",{ filename:current.filename },res=>showHistory(res.cards));
  }
  return h("div", { className:"space-y-2" },
    cardContent("v"+current.revision+" · "+new Date(current.modified).toLocaleString(),current),
    current.status==="stale" && h("p", null, "来源已变更或失效，请重新核查后再采用。"),
    h("div", { className:actionRow },
      current.status==="current" && onInsertPrompt && button("cite","引用到输入框",()=>onInsertPrompt(memoryCitation(current))),
      rethink && button("rethink","重新反思",()=>rethink(current.query)),
      button("history",history ? "收起历史" : "历史版本",versions),
      current.status!=="archived" && h(VersionAction, { key:current.version, tools, card:current, action:"archive" })),
    history && h(CardHistory,{ tools, card:current, prior:history }));
}

function KnowledgeLibrary({ tools, library, show, refresh }) {
  const { cards, filename, history } = library;
  const card = cards.find(c=>c.filename===filename) || cards[0];
  function showHistory(versions) {
    if (!versions) return show({cards,filename});
    const [head, ...prior] = versions;
    const updated = cards.map(c=>c===card ? head : c).filter(Boolean);
    show({cards:updated,filename,history:head ? prior : null});
  }
  return h("div", { className:"space-y-2" },
    h("div", { className:actionRow }, h("span",null,"本地知识卡 · "+cards.length),tools.button("refresh","刷新列表",refresh)),
    card ? h("div", { className:"space-y-2" },
      h("select", { className:hindsightInput, "aria-label":"选择长期知识", "data-hindsight":"card",
        value:card.filename, disabled:tools.busy, onChange:e=>show({cards,filename:e.target.value}) },
        cards.map(c=>h("option",{ key:c.filename, value:c.filename },cardLabel(c)))),
      h(KnowledgeCard, { key:card.filename+card.version, current:card, tools, history, showHistory }))
      : h("p",null,"暂无知识卡。可在深度反思后核查并采用。"));
}

const modelTopics = { overview:"工程综述", methods:"方法与可复现性", evidence:"证据与分歧" };
const modelStates = { missing:"尚未创建", pending:"排队中", running:"处理中", completed:"已完成",
  failed:"任务失败", cancelled:"已取消", uncertain:"结果未确认", ready:"可查阅" };

function maintenanceReceipt({topic, status, remaining, notice, queued}) {
  return [modelTopics[topic],modelStates[status],"剩余 "+remaining+" 次",queued && "有待检查的变化",
    notice,"请刷新主题状态。"].filter(Boolean).join(" · ");
}

function modelDate(updated) {
  const time = new Date(updated);
  return updated && Number.isFinite(time.valueOf()) ? time.toLocaleString() : "暂无更新时间";
}

function modelSummary(model) {
  const state = model.failed ? "生成失败" : model.stale ? "已过期" : model.stale===false ? "待核实" : "时效未知";
  return h("div", { className:"space-y-1 rounded-lg bg-muted/30 p-2" },
    h("p", { className:"text-muted-foreground" }, state+" · "+modelDate(model.updated)),
    h("p", { className:reviewText }, model.content || "暂无正文"),
    model.usage && h("p", { className:"text-muted-foreground" }, "用量 · "+model.usage.total_tokens+" tokens"));
}

function ModelVersions({ versions, truncated, busy }) {
  const [index, select] = React.useState("0");
  if (!versions.length) return h("p",null,"暂无历史版本。");
  return h("div", { className:"space-y-1" },
    truncated && h("p",null,"仅显示部分历史版本。"),
    h("select", { className:hindsightInput, "data-hindsight":"mm_version", "aria-label":"查看主题历史版本",
      disabled:busy, value:index, onChange:e=>select(e.target.value) },
      versions.map((v,i)=>h("option", { key:i, value:String(i) }, "版本记录 "+(i+1)+" · "+modelDate(v.updated)))),
    h("p",{ className:reviewText },versions[index].content));
}

function ModelPermission({ data, tools }) {
  const { button, call, busy, updateTopic } = tools;
  const [limit, setLimit] = React.useState(0);
  const [preview, review] = React.useState(null);
  const mode = limit ? "auto" : data.model ? "refresh" : "create";
  const action = { create:"创建", refresh:"刷新", auto:"自动维护" }[mode];
  if (preview) return h("div",{ className:"space-y-1 break-words" },
    h("strong",null,limit ? "自动维护 · 最多 "+limit+" 次" : "仅"+action+"一次"),
    limit>0 && data.activeTopic && h("p",null,"本次授权将替换正在自动维护的主题「"+modelTopics[data.activeTopic]+"」。"),
    h("p",null,"工程 Bank "+preview.bank+" 可能包含旧版本。SCIAutoMemory 可能调用外部模型并计费。"),
    h("p",{ className:reviewText },preview.content),
    h("div",{ className:actionRow },
      button("mm_cancel","取消",()=>review(null)),
      button("mm_confirm","确认"+action,()=>updateTopic(data.topic,"mm_confirm",{approval:preview.approval,confirmed:true}))));
  return h("div",{ className:"space-y-1" },
    h("select",{ className:hindsightInput, "data-hindsight":"mm_limit", "aria-label":"自动维护次数上限",
      disabled:busy, value:String(limit), onChange:e=>setLimit(Number(e.target.value)) },
      h("option",{value:"0"},"仅本次 · 不自动维护"),
      [1,2,3].map(n=>h("option",{key:n,value:String(n)},"自动维护 · 最多 "+n+" 次"))),
    limit>0 && h("p",{ className:"text-muted-foreground" },
      "仅本次服务有效，限一个主题。确认后按需创建或刷新一次，后续由确认写入记忆或手动推进触发。创建和刷新合计计次，无变化不消耗次数。"),
    button("mm_preview","预览"+action,()=>call("mm_preview",{topic:data.topic,mode,limit},review)));
}

function modelReviewable({model,status,queued}) {
  return ["ready","completed"].includes(status) && model?.content?.trim() && !queued && !model.failed && model.stale===false;
}

function modelCommands({ data, tools, versions, history, review, pending, result }) {
  const { button, call, updateTopic } = tools;
  const { topic, model, remaining } = data;
  return h("div",{ className:actionRow },
    remaining>0 && !pending && button("mm_tick","手动推进",()=>updateTopic(topic,"mm_tick")),
    remaining>0 && button("mm_stop","停止后续维护",()=>updateTopic(topic,"mm_stop")),
    model && button("mm_history",versions ? "收起版本" : "查看版本",()=>versions ? history(null) :
      call("mm_history",{topic},history),false,Boolean(versions)),
    modelReviewable(data) && !result && button("mm_review","核对来源",()=>call("mm_review",{topic},review)));
}

function ReconcileModel({ topic, tools }) {
  const [checking, check] = React.useState(false);
  const { button, updateTopic } = tools;
  if (!checking) return button("mm_check","手动对账",()=>check(true));
  return h("div",{className:"space-y-1"},
    h("p",null,"请先在 SCIAutoMemory 核实任务状态。仅在已核实无在途任务时确认。对账只清除未决提示，不会撤销或重复提交，也不会调用模型。后续生成需重新授权。"),
    h("div",{className:actionRow},
      button("mm_check_cancel","取消",()=>check(false)),
      button("mm_reconcile","已核实无在途任务，确认对账",()=>updateTopic(topic,"mm_reconcile",{confirmed:true}))));
}

function ModelControls({ data, tools }) {
  const [versions, history] = React.useState(null);
  const [result, review] = React.useState(null);
  const pending = ["pending","running","uncertain"].includes(data.status);
  return h("div",{ className:"space-y-2" },
    modelCommands({data,tools,versions,history,review,pending,result}),
    data.status==="uncertain" && h(ReconcileModel,{topic:data.topic,tools}),
    versions && h(ModelVersions,{...versions,busy:tools.busy}),
    result ? h(ReflectionResult,{result,tools})
      : !pending && !data.remaining && h(ModelPermission,{data,tools}),
    result && !result.canAdopt && tools.button("mm_reflect","用深度反思单独核查",()=>
      tools.rethink("请核对「"+modelTopics[data.topic]+"」的主要依据、分歧和局限。")));
}

function modelStatus(data, tools) {
  const active = data.activeTopic;
  return h("div",{role:"status",className:"space-y-1"},
    h("strong",null,modelStates[data.status]),
    data.remaining>0 && h("p",null,"自动维护 · 剩余 "+data.remaining+" 次"),
    active && active!==data.topic && tools.button("mm_active","自动维护中 · "+modelTopics[active],()=>tools.updateTopic(active)),
    data.queued && h("p",null,"有待检查的变化"),
    data.notice && h("p",null,data.notice));
}

function topicFeedback(task, tools) {
  if (task.stopped) return h("p",{role:"status"},task.stopped);
  if (tools.busy || task.data) return null;
  return h("div",{className:"space-y-1"},
    h("p",null,"主题状态未确认，请刷新核对。"),
    tools.button("mm_stop","停止本主题后续维护",()=>tools.updateTopic(task.topic,"mm_stop")));
}

function MentalModels({ task, tools, write }) {
  const { topic, data } = task;
  const changed = data && task.write!==write;
  return h("div",{className:"space-y-2"},
    h("div",{className:"flex items-center gap-1"},
      h("select",{ className:hindsightInput, "aria-label":"持续知识演化主题", "data-hindsight":"mm_topic",
        value:topic, disabled:tools.busy, onChange:e=>tools.updateTopic(e.target.value) },
        Object.entries(modelTopics).map(([id,name])=>h("option",{key:id,value:id},name))),
      tools.button("mm_status","刷新状态",()=>tools.updateTopic(topic))),
    topicFeedback(task,tools),
    changed && h("p",{role:"status"},"记忆已写入，请刷新主题状态。"),
    data && !changed && h("div",{className:"space-y-2"},
      modelStatus(data,tools),
      data.model && modelSummary(data.model),
      h(ModelControls,{data,tools})));
}

function knowledgeTabs({ tools, task, setTask, library, show, refresh }) {
  const { rethink, updateTopic } = tools;
  function fold(id, label, open, start, close=()=>setTask(null)) {
    return tools.button(id,open ? "收起"+label : label,open ? close : start,false,Boolean(open));
  }
  return h("div", { className:actionRow },
    rethink && fold("reflection","深度反思",task?.query!==undefined,()=>rethink("")),
    fold("knowledge","长期知识",library,refresh,()=>show(null)),
    rethink && fold("models","持续知识演化 · Mental Models",task?.topic,()=>updateTopic("overview")));
}

function activeReview({ online, task, bank, tools, write }) {
  if (!online || !task) return null;
  if (task.topic) return h(MentalModels,{key:bank,task,tools,write});
  return h(Reflection,{ key:JSON.stringify([bank,task.query]), seed:task.query, tools });
}

function KnowledgeWorkbench({ online, bank, onMutated, write, ...props }) {
  const { call } = props;
  const [task, setTask] = React.useState(null);
  const [library, show] = React.useState(null);
  const [notice, say] = React.useState("");
  React.useEffect(()=>setTask(null),[online,bank]);
  function refresh() {
    say(""); show(null);
    return call("knowledge",{},res=>show({cards:res.cards}));
  }
  function saved(card, message, snapshot) {
    if (snapshot) setTask(null);
    show({cards:[card,...(library?.cards || snapshot).filter(c=>c.filename!==card.filename)]});
    say(message+" · "+card.title+" v"+card.revision);
    if (onMutated) onMutated(); else emitContextUpdated();
  }
  function updateTopic(topic, action="mm_status", args={}) {
    setTask({topic});
    return call(action,{topic,...args},data=>setTask(action==="mm_stop" ?
      {topic,stopped:data.notice || "后续维护已停，请刷新状态。"} : {topic,data,write}));
  }
  const tools = { ...props, saved, updateTopic, rethink:online ? query=>setTask({query}) : null };
  return h("div", { className:"space-y-2 border-t pt-2" },
    knowledgeTabs({ tools, task, setTask, library, show, refresh }),
    notice && h("p", { role:"status" }, notice),
    activeReview({online,task,bank,tools,write}),
    library && h(KnowledgeLibrary,{ tools, library, show, refresh }));
}

function useHindsight(pid, request) {
  const [panel, setPanel] = React.useState(null);
  const [report, setReport] = React.useState(null);
  const { busy, error, run, setError } = useRailMutation();
  function call(action, args, after) {
    return run(pid, async () => {
      try {
        return await request("lab-resources", {
          project: pid, op: "r12-memory-hindsight", args: { action, ...args },
        });
      } catch (err) {
        if (["monitor","recall","retain","reflect"].includes(action)) reset({ ...panel, connected:null, notice:"" });
        throw err;
      }
    }, "SCIAutoMemory 服务不可用，本地记忆仍可用", after, false);
  }
  function reset(next) {
    setPanel(next);
    setReport(null);
    setError("");
  }
  function change(action) {
    return call(action, {}, res => {
      reset(res);
      if (action === "monitor" && res.enabled && res.connected === true) {
        setReport({ stats:res.stats, at:new Date().toLocaleTimeString() });
      }
    });
  }
  return { panel, report, busy, error, call, change, reset, close:()=>reset(null), invalidateReport:()=>setReport(null) };
}

function HindsightPanel({ pid, title, rows, request, onInsertPrompt, onMutated, HindsightWorkspace }) {
  const { panel, report, busy, error, call, change, reset, close, invalidateReport } = useHindsight(pid, request);
  const [visual, setVisual] = React.useState(false);
  const [write, markWrite] = React.useState(0);
  function button(action, label, onClick, disabled = false, expanded) {
    return h("button", { type: "button", "data-hindsight": action, disabled: busy || disabled,
      className: hindsightButtonClass(busy || disabled), "aria-expanded":expanded, onClick }, label);
  }
  return h("section", { className: "mt-2 space-y-2 rounded-xl border border-border/60 p-2 text-xs", "aria-label": "SCIAutoMemory 记忆管理" },
    h("div", { className: "flex flex-wrap items-center justify-between gap-1" },
      button("open", panel ? "收起 SCIAutoMemory" : "SCIAutoMemory · 管理与监控",
        () => panel ? close() : change("status")),
      HindsightWorkspace && button("visualize", "记忆图谱", () => setVisual(true), false, visual),
      busy && h("span", { role: "status" }, "处理中…")),
    visual && HindsightWorkspace && h(HindsightWorkspace, { pid, title, request,
      onStatus: state => { if (panel || state?.enabled) reset(state); }, onClose: () => setVisual(false) }),
    error && h("p", { role: "alert" }, error),
    panel && h("div", { className: "space-y-2" },
      h(HindsightStatus, { panel, report }),
      h("p", { className: "text-muted-foreground" }, "SCIAutoMemory 可能调用外部模型。停用或删除本地记忆后，服务仍保留已发送的副本。"),
      h("div", { className: "flex flex-wrap items-center gap-1" },
        panel.enabled ? button("disable", "停用", () => change("disable"))
          : button("enable", "为本工程启用并检测", () => change("enable")),
        panel.enabled && button("monitor", "刷新健康与统计", () => change("monitor"))),
      h("p", { className:"text-muted-foreground" }, "启用和授权仅在本工程生效，SCIAuto 服务退出后重置。"),
      panel.enabled && h("div", { className: "space-y-2" },
        h(HindsightPermissions, { panel, busy, change }),
        h("code", { className: "block break-all text-[10px] text-muted-foreground" }, panel.bank),
        panel.connected === true && h(HindsightActions, {
          key:panel.bank, rows:rows.filter(row=>row.sourceKind!=="synthesis"), busy, call, button, onInsertPrompt, invalidateReport,
          onRetained:()=>markWrite(n=>n+1),
        })),
      h(KnowledgeWorkbench,{ online:panel.enabled && panel.connected===true, bank:panel.bank, write, busy, call, button, onInsertPrompt, onMutated })));
}

const hypothesisActions = {
  tested: "登记人工意见",
  supported: "支持→已核观测",
  falsified: "证伪→阴性账本",
};
const hypothesisButton = "h-6 rounded-full px-2 text-[10px]";

function HypothesisReview({ hyp, busy, writable, submit }) {
  const [note, setNote] = React.useState("");
  const [source, setSource] = React.useState("");
  const latest = hyp.provenance?._hypothesis;
  const incomplete = busy || !note.trim() || !Number.isInteger(hyp.revision);
  const field = "w-full min-w-0 rounded-lg border bg-background px-2 py-0.5 text-[11px]";
  const action = (outcome, variant) => h(Button, {
    type: "button", size: "sm", variant, className: hypothesisButton,
    "data-hypothesis-outcome": outcome,
    disabled: incomplete || (outcome !== "tested" && !source.trim()),
    onClick: () => submit({
      memoryId: hyp.id, expectedRevision: hyp.revision, outcome, evidenceNote: note.trim(),
      ...(outcome === "tested" ? {} : { provenance: { file_line: source.trim() } }),
    }, () => { setNote(""); setSource(""); }),
  }, hypothesisActions[outcome]);
  return h("div", { "data-hypothesis-id": hyp.id, className: "min-w-0 space-y-1 rounded-lg border bg-card/70 p-2" },
    h("strong", { className: "block break-words font-medium text-foreground" }, hyp.title),
    h("p", { className: "break-words text-[11px] text-muted-foreground" }, hyp.body),
    renderProvenanceChips(hyp.provenance),
    latest && h("p", { className: "break-words text-[11px] text-muted-foreground" },
      "上次登记 · ", latest.outcome, " · ", latest.evidenceNote),
    writable && h("div", { className: "space-y-1 pt-1" },
      h("input", {
        "aria-label": "假设核验结论 " + hyp.id, placeholder: "人工意见或实验核验依据", maxLength: 600,
        disabled: busy, className: field, value: note, onChange: e => setNote(e.target.value),
      }),
      h("input", {
        "aria-label": "实验结果来源 " + hyp.id, placeholder: "新增实验结果，如 results.txt:L2",
        disabled: busy, className: field, value: source, onChange: e => setSource(e.target.value),
      }),
      h("div", { className: "flex flex-wrap items-center gap-1" },
        action("tested", "ghost"), action("supported", "secondary"), action("falsified", "outline"))));
}

function HypothesisProposal({ proposal, writable, busy, review }) {
  const id = proposal.proposalId || proposal.id;
  const label = hypothesisActions[proposal.proposedOutcome];
  const decide = (decision, text, variant) => h(Button, {
    type: "button", size: "sm", variant, className: hypothesisButton,
    disabled: busy || !id || (!label && decision === "approve"),
    onClick: () => review(id, decision),
  }, text);
  return h("div", { className: "space-y-1 rounded-lg border bg-card/70 p-2" },
    h("strong", { className: "block break-words font-medium" }, proposal.memoryTitle || proposal.memoryId),
    h("p", null, "建议", label || proposal.proposedOutcome),
    h("p", { className: "break-words text-[11px] text-muted-foreground" }, proposal.evidenceNote),
    renderProvenanceChips(proposal.provenance),
    writable && h("div", { className: "flex gap-1 pt-1" },
      decide("approve", "确认演化", "secondary"), decide("reject", "暂不采纳", "ghost")));
}

export function LiveMemoryCard({ memory, evolution, project, session, request, writable, onMutated, onInsertPrompt, HindsightWorkspace }) {
  const [filterCat, setFilterCat] = React.useState("all");
  const [searchText, setSearchText] = React.useState("");
  const [editingProposal, setEditingProposal] = React.useState(null);
  const [noteForm, setNoteForm] = React.useState(null);
  const [showAllMems, setShowAllMems] = React.useState(false);
  const [expandedMemBodies, setExpandedMemBodies] = React.useState({});
  const { busy, error, run } = useRailMutation();
  const [docRot, setDocRot] = React.useState(null);

  const dirEntries = Array.isArray(memory?.directory?.entries) ? memory.directory.entries : [];
  const canWriteMem = writable && memory?.directory?.canWrite !== false && !project?.personal;
  const autoPref = Boolean(memory?.autoAdoptPreferences);
  const fab = memory?.fabric || {};
  const fabEntries = Array.isArray(fab.entries) ? fab.entries : [];
  const approvedFab = Array.isArray(fab.approved) ? fab.approved : fabEntries.filter((e) => e.review_state === "approved");
  const hypotheses = approvedFab.filter((e) => e.claim_type === "working_hypothesis");
  const proposed = Array.isArray(fab.proposed) ? fab.proposed : fabEntries.filter((e) => e.review_state === "proposed");
  const stale = Array.isArray(fab.stale) ? fab.stale : fabEntries.filter((e) => e.review_state === "stale");
  const recallCounts = fab.recallCounts || {};
  const negativeLedgerMd = String(fab.negativeLedgerMd || "").trim();
  const claimTypes = Array.isArray(fab.claimTypes) ? fab.claimTypes : ["preference", "verified_observation", "negative_result", "working_hypothesis", "workflow_note"];
  const microSkills = Array.isArray(evolution?.microSkills) ? evolution.microSkills : [];
  const microCandidates = Array.isArray(evolution?.microCandidates) ? evolution.microCandidates : [];
  const hypoProposals = Array.isArray(memory?.hypothesisProposals) ? memory.hypothesisProposals : [];

  const needle = searchText.trim().toLowerCase();
  const visibleEntries = dirEntries.filter((row) => {
    if (filterCat === "user" && row.type !== "user" && row.type !== "feedback" && row.claimType !== "preference") return false;
    if (filterCat === "reference" && row.type !== "reference" && row.type !== "project") return false;
    if (filterCat === "hypothesis" && row.claimType !== "working_hypothesis") return false;
    if (filterCat === "negative") return false;
    return !needle || [row.title, row.description, row.body].some((s) => String(s || "").toLowerCase().includes(needle));
  });

  const mutateMem = (guard, action, payload, fallbackMsg, clearHook) =>
    run(guard, () => request(action, payload), fallbackMsg, () => { clearHook?.(); onMutated?.(); });

  const decideProposal = (item, action) =>
    mutateMem(Boolean(project?.id), "lab-resources", {
      project: project.id, op: "r12-memory-proposal",
      args: {
        action, proposalId: item.id, expectedRevision: item.revision,
        revalidateStale: item.review_state === "stale" && action === "approve",
        ...(action === "edit" && editingProposal ? { editedBody: editingProposal.body, editedClaimType: editingProposal.claimType } : {}),
      },
    }, "审阅记忆提案失败", () => setEditingProposal(null));

  const evolveHyp = (decision, clear) =>
    mutateMem(Boolean(project?.id && decision.memoryId), "lab-resources", {
      project: project.id,
      op: "r18-front",
      args: { action: "evolve-hypothesis", chat: session?.id || "", ...decision },
    }, "登记假设核验结果失败", clear);

  const triggerDocRotAudit = () =>
    run(Boolean(project?.id), () => request("lab-resources", { project: project.id, op: "r18-front", args: { action: "audit-doc-rot" } }), "执行文档引用体检失败", (res) => setDocRot(res), false);

  const reviewMicroCandidate = (skillId, accept = true) =>
    mutateMem(Boolean(project?.id && skillId), "lab-resources", {
      project: project.id,
      op: "r18-front",
      args: { action: accept ? "promote-micro-skill" : "dismiss-micro-skill", chat: session?.id || "", skillId },
    }, "审阅待晋升经验失败");

  const reviewHypProposal = (proposalId, decision = "approve") =>
    mutateMem(Boolean(project?.id && proposalId), "lab-resources", {
      project: project.id,
      op: "r18-front",
      args: { action: "review-hypothesis-proposal", chat: session?.id || "", proposalId, decision },
    }, "审阅假设演化提案失败");

  const saveManualNote = (e) => {
    e.preventDefault();
    return mutateMem(Boolean(project?.id && noteForm), "save-memory", {
      project: project.id, filename: noteForm?.filename || null, version: noteForm?.version || null,
      fields: { title: noteForm?.title?.trim() || "", description: (noteForm?.description || "").trim(), type: noteForm?.type || "reference", body: noteForm?.body?.trim() || "" },
    }, "保存工程记忆失败", () => setNoteForm(null));
  };

  return railCard(
    "sciauto-rail-memory",
    "memory",
    h("div", { className: "flex items-center gap-1.5" },
      h("h3", { className: "text-xs font-semibold text-foreground" }, "研究记忆"),
      h("span", { className: "sciauto-chip font-mono tabular-nums" }, `${dirEntries.length} 已核`),
      hypotheses.length > 0 && h("span", { className: "sciauto-chip font-mono text-sky-500 tabular-nums" }, `${hypotheses.length} 假设`),
      proposed.length > 0 && h("span", { className: "sciauto-attn-pill font-mono text-[10px] tabular-nums" }, `${proposed.length} 待审`)),
    canWriteMem && h("button", {
      type: "button", role: "switch", "aria-label": "自动采用偏好类记忆", "aria-checked": autoPref, disabled: busy,
      onClick: () => mutateMem(Boolean(project?.id), "lab-resources", { project: project.id, op: "r14-context-rail", args: { action: "memory-toggle-pref-auto", chat: session?.id || "", enabled: !autoPref } }, "切换偏好自动采用策略失败"),
      className: autoPref ? "sciauto-chip border border-emerald-500/40 text-emerald-600 cursor-pointer" : "sciauto-chip cursor-pointer hover:text-foreground",
    }, `偏好自动采用 · ${autoPref ? "开" : "关"}`),
    error && h("p", { role: "alert", className: "mt-2 text-xs" }, error),
    canWriteMem && project?.id && memory?.canManageHindsight &&
      h(HindsightPanel, { key: JSON.stringify([project.id,session?.id]), pid: project.id, title: project.name || project.title, HindsightWorkspace, rows: dirEntries, request, onInsertPrompt, onMutated }),
    stale.length > 0 && h("div", { className: "mt-2 space-y-1.5" },
      stale.map((item) => h("div", { key: item.id, role: "alert", className: "space-y-1 text-xs" },
        h("strong", { className: "block font-medium" }, `来源变动待复核 · ${item.title}`),
        h("p", { className: "text-[11px]" }, item.staleReason || "关联数据哈希已变更"),
        canWriteMem && h(Button, { type: "button", size: "sm", variant: "outline", "aria-label": `复核记忆 ${item.id}`, disabled: busy, onClick: () => decideProposal(item, "approve"), className: "h-6 rounded-full px-2 text-[10px]" }, "复核并重新批准")))),
    proposed.length > 0 && h("div", { className: "mt-2.5 space-y-1.5" },
      proposed.map((item) => {
        const isEdit = editingProposal?.id === item.id;
        return h("div", { key: item.id, "data-memory-proposal": item.id, className: "sciauto-rail-proposal rounded-xl border p-2.5 text-xs" },
          h("div", { className: "flex items-center justify-between gap-1.5" },
            h("span", { className: "font-medium text-foreground" }, item.title),
            h("span", { className: "sciauto-chip" }, CLAIM_LABELS[item.claim_type] || item.claim_type || "待分类")),
          isEdit
            ? h("div", { className: "mt-1.5 space-y-1.5" },
                h(StudioSelect, { "aria-label": `提案分类 ${item.id}`, value: editingProposal.claimType, onChange: (e) => setEditingProposal({ ...editingProposal, claimType: e.target.value }), className: "w-full text-xs" },
                  claimTypes.map((ct) => h("option", { key: ct, value: ct }, CLAIM_LABELS[ct] || ct))),
                h("textarea", { "aria-label": `修订提案正文 ${item.id}`, rows: 2, value: editingProposal.body, onChange: (e) => setEditingProposal({ ...editingProposal, body: e.target.value }), className: "w-full rounded-lg border bg-background px-2 py-1 text-xs" }))
            : h("p", { className: "mt-1 leading-snug text-foreground/90" }, item.body),
          renderProvenanceChips(item.provenance),
          canWriteMem && h("div", { className: "mt-2 flex flex-wrap items-center gap-1" },
            h(Button, { type: "button", size: "sm", variant: "secondary", "aria-label": `批准记忆提案 ${item.id}`, disabled: busy || item.needsClassification, onClick: () => decideProposal(item, "approve"), className: "h-6 rounded-full px-2 text-[10px]" }, "采纳"),
            h(Button, { type: "button", size: "sm", variant: "outline", "aria-label": isEdit ? `保存并批准记忆提案 ${item.id}` : `修订记忆提案 ${item.id}`, disabled: busy, onClick: () => (isEdit ? decideProposal(item, "edit") : setEditingProposal({ id: item.id, body: item.body, claimType: item.claim_type || "verified_observation" })), className: "h-6 rounded-full px-2 text-[10px]" }, isEdit ? "保存并批准" : "修订"),
            h(Button, { type: "button", size: "sm", variant: "ghost", "aria-label": `驳回记忆提案 ${item.id}`, disabled: busy, onClick: () => decideProposal(item, "reject"), className: "h-6 rounded-full px-2 text-[10px] text-muted-foreground hover:text-destructive" }, "驳回")));
      })),
    hypotheses.length > 0 && h("div", { "data-hypothesis-evolution": "true", className: "mt-2 space-y-1.5 rounded-xl border border-sky-500/30 bg-background/60 p-2 text-xs" },
      h("div", { className: "flex items-center justify-between" },
        h("strong", { className: "text-[11px] font-semibold text-foreground" }, `工作假设演化台 (${hypotheses.length})`),
        h("span", { className: "sciauto-chip" }, "实证演化")),
      h("p", { className: "text-[11px] text-muted-foreground" },
        "意见保留待验状态。升格须提供新增结果并人工核验，未显著不等于证伪。"),
      hypotheses.map(hyp => h(HypothesisReview, {
        key: JSON.stringify([project?.id, session?.id, hyp.id, hyp.revision]),
        hyp, busy, writable: canWriteMem, submit: evolveHyp,
      }))),
    hypoProposals.length > 0 && h("div", { "data-hypothesis-proposals": "true", className: "mt-2 space-y-1.5 rounded-xl border border-amber-500/40 bg-background/70 p-2 text-xs" },
      h("strong", { className: "block text-[11px] font-semibold text-amber-500" }, `待确认假设演化提案 (${hypoProposals.length})`),
      hypoProposals.map(proposal => h(HypothesisProposal, {
        key: proposal.proposalId || proposal.id, proposal, busy, writable: canWriteMem, review: reviewHypProposal,
      }))),
    microCandidates.length > 0 && h("div", { "data-micro-candidates": "true", className: "mt-2 space-y-1.5 rounded-xl border border-teal-500/40 bg-background/70 p-2 text-xs" },
      h("strong", { className: "block text-[11px] font-semibold text-teal-500" }, `待晋升工程经验候选 (${microCandidates.length})`),
      microCandidates.map((mc) => h("div", { key: mc.id, className: "space-y-1 rounded-lg border bg-card/70 p-2" },
        h("strong", { className: "block font-medium text-foreground" }, mc.title),
        h("p", { className: "text-[11px] text-muted-foreground" }, mc.rule),
        canWriteMem && h("div", { className: "flex gap-1 pt-1" },
          h(Button, { type: "button", size: "sm", variant: "secondary", disabled: busy, onClick: () => reviewMicroCandidate(mc.id, true), className: "h-6 rounded-full px-2 text-[10px]" }, "批准入库"),
          h(Button, { type: "button", size: "sm", variant: "ghost", disabled: busy, onClick: () => reviewMicroCandidate(mc.id, false), className: "h-6 rounded-full px-2 text-[10px]" }, "忽略"))))),
    microSkills.length > 0 && h("div", { "data-micro-skills-strip": "true", className: "mt-2 space-y-1 rounded-xl border border-border/60 bg-background/60 p-2 text-xs" },
      h("div", { className: "flex items-center justify-between" },
        h("strong", { className: "text-[11px] font-semibold text-foreground" }, `已生效工程经验规则 (${microSkills.length}/3)`),
        h("span", { className: "font-mono text-[10px] text-emerald-600 dark:text-emerald-400" }, "遇反例自动淘汰")),
      microSkills.map((ms) => h("div", { key: ms.id, className: "rounded-lg border bg-card/60 px-2 py-1 text-[11px]" },
        h("div", { className: "flex items-center justify-between gap-1" },
          h("strong", { className: "font-medium text-foreground" }, ms.title),
          h("code", { className: "font-mono text-[10px] text-muted-foreground" }, `命中 ${ms.hits || 0} · ${ms.evidenceRef}`)),
        h("p", { className: "text-muted-foreground" }, ms.rule)))),
    !project?.personal && h("div", { className: "mt-2.5 space-y-2" },
      h("div", { className: "flex flex-wrap items-center justify-between gap-1" },
        h("div", { className: "flex flex-wrap gap-1" },
          [["all", "全部"], ["hypothesis", "待验假设"], ["user", "偏好"], ["reference", "观察"], ["negative", "阴性账本"]].map(([id, label]) =>
            h("button", { key: id, type: "button", "aria-pressed": filterCat === id, onClick: () => setFilterCat(id), className: filterCat === id ? "rounded-full bg-muted px-2 py-0.5 text-[10px] font-medium text-foreground" : "rounded-full px-2 py-0.5 text-[10px] text-muted-foreground hover:bg-muted/50" }, label))),
        h("div", { className: "flex items-center gap-1" },
          h("button", { type: "button", "aria-label": "扫描文档过期引用与假设冲突", disabled: busy, onClick: triggerDocRotAudit, className: "rounded-full border border-border/60 px-2 py-0.5 text-[10px] text-muted-foreground hover:bg-muted hover:text-foreground" }, "文档引用体检"),
          canWriteMem && h("button", { type: "button", "aria-label": "行内新建工程记忆", onClick: () => setNoteForm(noteForm ? null : { filename: null, version: null, title: "", description: "", type: "reference", body: "" }), className: "inline-flex items-center gap-0.5 rounded-full border border-border/60 px-2 py-0.5 text-[10px] text-foreground/90 hover:bg-muted" },
            h(PlusSvg, { className: "size-3" }), h("span", null, noteForm ? "收起" : "记一条")))),
      docRot && h("div", { "data-doc-rot-report": "true", className: "rounded-xl border bg-background/80 p-2 text-[11px]" },
        h("div", { className: "flex items-center justify-between" },
          h("strong", { className: "text-foreground" }, `文档一致性体检：已核查 ${(docRot.checkedDocs || []).length} 份文档`),
          h("button", { type: "button", onClick: () => setDocRot(null), className: "text-[10px] text-muted-foreground hover:text-foreground" }, "关闭")),
        (docRot.staleDocRefs || []).length === 0 && (docRot.staleMemoryIds || []).length === 0 && (docRot.semanticConflicts || []).length === 0
          ? h("p", { className: "mt-1 text-emerald-600 dark:text-emerald-400" }, "零过期引用与语义冲突：AGENTS.md、Process.md 与记忆哈希全部一致。")
          : h("ul", { className: "mt-1 space-y-0.5 font-mono text-[10px] text-destructive" },
              (docRot.staleDocRefs || []).map((r, i) => h("li", { key: `r-${i}` }, `${r.doc} → 缺失引用 ${r.ref}`)),
              (docRot.semanticConflicts || []).map((c, i) => h("li", { key: `c-${i}` }, `${c.doc} → 与已证伪结论「${c.negativeTitle}」存在冲突`)))),
      noteForm && h("form", { onSubmit: saveManualNote, className: "space-y-1.5 rounded-xl border border-border/60 bg-background/80 p-2.5 text-xs" },
        h("input", { "aria-label": "记忆标题输入", required: true, placeholder: "记忆标题（例如：X 射线衍射标定波长）", value: noteForm.title, onChange: (e) => setNoteForm({ ...noteForm, title: e.target.value }), className: "w-full rounded-lg border bg-background px-2 py-1 text-xs" }),
        h("div", { className: "flex items-center gap-1.5" },
          h(StudioSelect, { "aria-label": "记忆类别选择", value: noteForm.type, onChange: (e) => setNoteForm({ ...noteForm, type: e.target.value }), className: "text-xs" },
            Object.entries(MEM_TYPE_LABELS).map(([val, lbl]) => h("option", { key: val, value: val }, lbl))),
          h("input", { "aria-label": "记忆简述输入", placeholder: "简短摘要（选填）", value: noteForm.description, onChange: (e) => setNoteForm({ ...noteForm, description: e.target.value }), className: "min-w-0 flex-1 rounded-lg border bg-background px-2 py-1 text-xs" })),
        h("textarea", { "aria-label": "记忆正文输入", required: true, rows: 2, placeholder: "输入经过核实的实验背景、单位规范或研究偏好…", value: noteForm.body, onChange: (e) => setNoteForm({ ...noteForm, body: e.target.value }), className: "w-full rounded-lg border bg-background px-2 py-1 text-xs" }),
        h("div", { className: "flex justify-end gap-1" },
          h(Button, { type: "button", size: "sm", variant: "ghost", onClick: () => setNoteForm(null), className: "h-6 px-2 text-[11px]" }, "取消"),
          h(Button, { type: "submit", size: "sm", variant: "secondary", disabled: busy, className: "h-6 px-2.5 text-[11px]" }, "保存记忆"))),
      filterCat === "negative"
        ? h("pre", { className: "max-h-36 overflow-auto whitespace-pre-wrap rounded-xl border border-border/60 bg-background/70 p-2.5 font-mono text-[11px] text-muted-foreground" }, negativeLedgerMd || "当前工程尚无已归档的阴性结论记录。")
        : h("div", { className: "space-y-1.5" },
            dirEntries.length > 2 && h("input", { "aria-label": "搜索会话与工程记忆", value: searchText, placeholder: "按关键词过滤记忆…", onChange: (e) => setSearchText(e.target.value), className: "w-full rounded-lg border bg-background px-2 py-1 text-xs" }),
            visibleEntries.length > 0
              ? h("div", { className: "space-y-1.5" },
                  h("ul", { className: "space-y-1.5" },
                    (showAllMems ? visibleEntries : visibleEntries.slice(0, 6)).map((row) => {
                      const grant = memory?.policy?.notes?.[row.filename];
                      const noteAuto = Boolean(grant?.enabled && grant.version === row.version);
                      const bodyExpanded = Boolean(expandedMemBodies[row.filename]);
                      const fabId = row.fabricId || row.filename?.replace(/\.md$/, "");
                      const accCount = Number(row.recallCount || recallCounts[fabId]?.count || 0);
                      return h("li", { key: row.filename, className: "rounded-xl border border-border/60 bg-background/60 px-2.5 py-2 text-xs" },
                        h("div", { className: "flex items-start justify-between gap-1.5" },
                          h("span", { className: "font-medium text-foreground" }, row.title),
                          h("div", { className: "flex shrink-0 items-center gap-1" },
                            accCount > 0 && h("span", { className: "sciauto-chip font-mono text-teal-500 tabular-nums" }, `唤醒×${accCount}`),
                            h("span", { className: "sciauto-chip" }, CLAIM_LABELS[row.claimType] || MEM_TYPE_LABELS[row.type] || row.type))),
                        h("p", { className: bodyExpanded ? "mt-0.5 whitespace-pre-wrap text-[11px] text-muted-foreground" : "mt-0.5 line-clamp-2 text-[11px] text-muted-foreground" }, row.body),
                        String(row.body || "").length > 140 && h("button", { type: "button", onClick: () => setExpandedMemBodies((m) => ({ ...m, [row.filename]: !m[row.filename] })), className: "mt-0.5 text-[10px] text-muted-foreground underline hover:text-foreground" }, bodyExpanded ? "收起正文" : "展开全文"),
                        canWriteMem && h("div", { className: "mt-1.5 flex items-center justify-between gap-1 text-[10px] text-muted-foreground" },
                          row.sourceKind !== "fabric"
                            ? h("button", { type: "button", "aria-label": `自动注入记忆 ${row.title}`, onClick: () => mutateMem(Boolean(project?.id), "set-memory-policy", { project: project.id, filename: row.filename, version: row.version, revision: grant?.revision ?? 0, enabled: !noteAuto }, "更新单条记忆授权失败"), className: noteAuto ? "font-medium text-emerald-600 dark:text-emerald-400" : "hover:text-foreground" }, noteAuto ? "自动注入：已启用" : "自动注入：按需")
                            : h("span", { className: "text-[10px] text-muted-foreground" }, "织体已批准 · @memory 引用"),
                          row.sourceKind === "synthesis" ? h("span",null,"长期知识 · 版本管理")
                          : h("div", { className: "flex items-center gap-0.5" },
                            h("button", { type: "button", "aria-label": `编辑记忆 ${row.title}`, title: "编辑记忆", onClick: () => setNoteForm({ filename: row.filename, version: row.version, title: row.title, description: row.description || "", type: row.type || "reference", body: row.body || "" }), className: "sciauto-icon-action" }, h(EditPenSvg, { className: "size-3" })),
                            h("button", { type: "button", "aria-label": `删除记忆 ${row.title}`, title: row.sourceKind === "fabric" ? "归档记忆" : "删除记忆", onClick: () => mutateMem(Boolean(project?.id), "drop-memory", { project: project.id, filename: row.filename, version: row.version }, "删除工程记忆失败"), className: "sciauto-icon-action sciauto-icon-action-danger" }, h(row.sourceKind === "fabric" ? ArchiveBoxSvg : TrashSvg, { className: "size-3" })))));
                    })),
                  visibleEntries.length > 6 && expandButton(showAllMems, () => setShowAllMems((v) => !v), `展开全部 ${visibleEntries.length} 条记忆`, "收起记忆列表", showAllMems ? "收起记忆列表" : `展开全部 ${visibleEntries.length} 条记忆`))
              : h("div", { className: "sciauto-empty-graphic" }, h("span", { className: "text-[11px] text-muted-foreground" }, needle ? "无匹配工程记忆" : "暂无已核记忆 · 对话结论将自动呈报")))),
  );
}

function reviewerLabel(policy, recommended) {
  if (policy?.mode === "off") return "已关闭独立审查";
  if (policy?.mode === "model") return policy.model || "未设置";
  if (policy?.mode !== "auto") return "未设置";
  const label = recommended?.label || recommended?.id;
  return label ? `自动推荐 · ${label}` : "自动选择";
}

export function LiveAgentsCard(props) {
  const {project,session}=props;
  return h(AgentSession,{...props,key:JSON.stringify([project?.id,session?.id])});
}

function removeProfileAction(row,{busy,editing,pending,confirm,remove}) {
  if (pending?.filename===row.filename && pending.version===row.version)
    return h("div",{className:"flex flex-wrap items-center gap-1"},
      h(Button,{type:"button",size:"sm",variant:"ghost",disabled:busy,onClick:()=>confirm(null)},"取消移除"),
      h(Button,{type:"button",size:"sm",variant:"outline",disabled:busy,onClick:()=>remove(row)},"确认移除"));
  return h("button",{type:"button","aria-label":"删除专职智能体 "+row.name,title:"移除专家",
    disabled:busy || editing,onClick:()=>confirm(row),className:"sciauto-icon-action sciauto-icon-action-danger"},
    h(TrashSvg,{className:"size-3"}));
}

function AgentSession({ agents, project, session, request, writable, onInsertPrompt, onMutated, onPickProfile, pickingDisabled }) {
  const reading=React.useRef(null);
  React.useEffect(()=>()=>reading.current?.abort(),[request]);
  const [transcript, setTranscript] = React.useState(null);
  const [transcriptLoading, setTranscriptLoading] = React.useState(false);
  const [agentForm, setAgentForm] = React.useState(null);
  const [pendingRemoval,confirmRemoval] = React.useState(null);
  const [showAllDelegated, setShowAllDelegated] = React.useState(false);
  const [showAllBuiltins, setShowAllBuiltins] = React.useState(false);
  const { busy, error, setError, run } = useRailMutation();

  const customItems = Array.isArray(agents?.customAgents?.items) ? agents.customAgents.items : [];
  const toRemove = pendingRemoval && customItems.find(row=>
    row.filename===pendingRemoval.filename && row.version===pendingRemoval.version);
  const canWriteAgents = writable && agents?.customAgents?.canWrite !== false && !project?.personal;
  const builtinProfiles = Array.isArray(agents?.builtinProfiles) ? agents.builtinProfiles : [];
  const delegatedHistory = Array.isArray(agents?.delegatedHistory) ? agents.delegatedHistory : [];
  const foldedCount = delegatedHistory.filter((d) => d?.foldedIntoMainLoop).length;
  const leadLabel = agents?.leadModel?.label || agents?.leadModel?.id || "未选择模型";
  const reviewerText = reviewerLabel(agents?.reviewerPolicy, agents?.observedReviewer);

  async function openTranscript(childId) {
    if (!project?.id || !session?.id || !childId) return;
    reading.current?.abort();
    const controller = reading.current = new AbortController();
    setTranscript(null);setTranscriptLoading(true);setError("");
    try {
      const args = {action:"subagent-transcript",chat:session.id,childId};
      const result = await request("lab-resources",{project:project.id,op:"r14-context-rail",args},controller.signal);
      if (result?.childId !== childId || !Array.isArray(result.messages)) throw Error("返回的轨迹与当前子任务不符");
      if (!controller.signal.aborted) setTranscript(result);
    } catch (err) {
      if (!controller.signal.aborted) setError(err?.message || "读取子智能体轨迹失败");
    } finally {
      if (!controller.signal.aborted) setTranscriptLoading(false);
    }
  }
  const changed = () => onMutated ? onMutated() : emitContextUpdated();
  function removeProfile(row) {
    return run(Boolean(project?.id && canWriteAgents && !agentForm && row===toRemove),async()=>{
      const receipt=await request("delete-subagent",{project:project.id,filename:row.filename,version:row.version});
      if(receipt?.removed!==true) throw Error("未确认移除，请刷新专家列表后核对。");
    },"移除专家失败",()=>{confirmRemoval(null);changed();},false);
  }
  function chooseExpert(id,name) {
    return onPickProfile && h(Button,{type:"button",size:"sm",variant:"ghost","aria-label":"选择专家 "+name,
      disabled:pickingDisabled,onClick:()=>onPickProfile(id)},"选择");
  }
  const saveAgentProfile = (e) => {
    e.preventDefault();
    return run(Boolean(project?.id && canWriteAgents && agentForm), async () => {
      const saved=await request("save-subagent", {
      project: project.id, filename: agentForm?.filename || null, version: agentForm?.version || null,
      fields: { name: agentForm?.name?.trim() || "", description: agentForm?.description?.trim() || "", prompt: agentForm?.prompt?.trim() || "", skills: Array.isArray(agentForm?.skills) ? agentForm.skills : [], mcpServers: Array.isArray(agentForm?.mcpServers) ? agentForm.mcpServers : [] },
      });
      if(!saved?.filename || !saved.version || (agentForm.filename && agentForm.filename!==saved.filename))
        throw Error("未确认保存，请核对专家信息后重试。");
    }, "保存专家失败", () => { setAgentForm(null); changed(); }, false);
  };

  return railCard(
    "sciauto-rail-agents",
    "agents",
    h("div", { className: "flex items-center gap-1.5" },
      h("h3", { className: "text-xs font-semibold text-foreground" }, "专家与协作"),
      foldedCount > 0 && h("span", { className: "sciauto-chip font-mono text-teal-500 tabular-nums" }, `已合并到主对话 · ${foldedCount}`)),
    canWriteAgents && h("button", { type: "button", "aria-label": "新建专职子智能体", disabled:busy || !!agentForm || !!toRemove, onClick: () => setAgentForm({ filename: null, version: null, name: "", description: "", prompt: "", skills: [], mcpServers: [] }), className: "inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] text-foreground hover:bg-muted" },
      h(PlusSvg, { className: "size-3" }), h("span", null, "新建专家")),
    h("div", { className: "mt-2 grid grid-cols-2 gap-2 rounded-xl border bg-background/60 p-2.5 text-[11px]" },
      h("div", { className: "min-w-0" }, h("span", { className: "block text-[10px] text-muted-foreground" }, "主研究模型"), h("strong", { className: "block truncate font-medium text-foreground" }, leadLabel)),
      h("div", { className: "min-w-0 border-l pl-2.5" }, h("span", { className: "inline-flex items-center gap-1 text-[10px] text-muted-foreground" }, h(PeerReviewSvg, { className: "size-3" }), "独立审查"), h("strong", { className: "block truncate font-medium text-foreground" }, reviewerText))),
    error && h("p", { role: "alert", className: "mt-2 text-xs" }, error),
    canWriteAgents && agentForm && h("form", { onSubmit: saveAgentProfile, className: "mt-2 space-y-1.5 rounded-xl border border-border/60 bg-background/80 p-2.5 text-xs" },
      h("input", { "aria-label": "专职智能体名称", disabled: busy, required: true, placeholder: "角色名称（例如：统计功效审计员）", value: agentForm.name, onChange: (e) => setAgentForm({ ...agentForm, name: e.target.value }), className: "w-full rounded-lg border bg-background px-2 py-1 text-xs" }),
      h("input", { "aria-label": "专职智能体职责简述", disabled: busy, required: true, placeholder: "一句话职责描述（用于自动路由匹配）", value: agentForm.description, onChange: (e) => setAgentForm({ ...agentForm, description: e.target.value }), className: "w-full rounded-lg border bg-background px-2 py-1 text-xs" }),
      h("textarea", { "aria-label": "专职智能体系统提示词", disabled: busy, required: true, rows: 2, placeholder: "输入该子智能体的核查清单、输出格式与证据红线…", value: agentForm.prompt, onChange: (e) => setAgentForm({ ...agentForm, prompt: e.target.value }), className: "w-full rounded-lg border bg-background px-2 py-1 text-xs" }),
      h("div", { className: "flex justify-end gap-1" },
        h(Button, { type: "button", size: "sm", variant: "ghost", disabled: busy, onClick: () => setAgentForm(null), className: "h-6 px-2 text-[11px]" }, "取消"),
        h(Button, { type: "submit", size: "sm", variant: "secondary", disabled: busy, className: "h-6 px-2.5 text-[11px]" }, busy ? "保存中…" : "保存专家"))),
    session?.id && h(subagentsMod.SubagentSwimlanesPanel, {
      rail:true,compactWhenIdle:true,project:project?.id,chat:session.id,request,writable,openTranscript,
    }),
    delegatedHistory.length > 0 && h("div", { className: "mt-2.5 space-y-1" },
      h("p", { className: "text-[11px] font-medium text-muted-foreground" }, "本会话已委派子任务"),
      (showAllDelegated ? delegatedHistory : delegatedHistory.slice(0, 5)).map((item) => h("div", { key: item.child, className: "flex items-center justify-between gap-2 rounded-xl border border-border/60 bg-background/60 px-2.5 py-1.5 text-xs" },
        h("div", { className: "min-w-0 flex-1" }, h("strong", { className: "block truncate font-medium text-foreground" }, item.role), h("p", { className: "truncate text-[10px] text-muted-foreground" }, item.objective || item.modelLabel)),
        h(Button, { type: "button", size: "sm", variant: "outline", "aria-label": `查看分步轨迹 ${item.role}`, disabled: transcriptLoading, onClick: () => openTranscript(item.child), className: "h-6 shrink-0 rounded-full px-2 text-[10px]" }, "分步轨迹"))),
      delegatedHistory.length > 5 && expandButton(showAllDelegated, () => setShowAllDelegated((v) => !v), `展开全部 ${delegatedHistory.length} 项子任务`, "收起子任务列表", showAllDelegated ? "收起已委派子任务" : `展开全部 ${delegatedHistory.length} 项子任务`)),
    transcript && h("section", { "aria-label": "子智能体分步推理轨迹", "data-transcript-child": transcript.childId, className: "sciauto-subtle-box mt-2.5 space-y-1.5 text-xs" },
      h("div", { className: "flex items-center justify-between gap-2 border-b pb-1.5" },
        h("div", { className: "min-w-0" },
          h("strong", { className: "block truncate font-semibold text-foreground" }, `${transcript.role} · 分步轨迹`),
          h("span", { className: "font-mono text-[10px] text-muted-foreground" }, `${transcript.modelLabel || "子会话"} · ${transcript.status}`)),
        h("button", { type: "button", "aria-label": "关闭子智能体分步轨迹", onClick: () => setTranscript(null), className: "rounded-full px-2 py-0.5 text-[11px] text-muted-foreground hover:bg-muted hover:text-foreground" }, "收起")),
      h("div", { className: "max-h-48 space-y-1.5 overflow-y-auto pr-0.5" },
        (transcript.messages || []).map((msg, idx) => h("div", { key: idx, className: "rounded-lg border bg-background/80 p-2 text-[11px]" },
          h("span", { className: "mb-0.5 block font-mono text-[10px] font-medium text-muted-foreground" }, msg.role === "user" ? "委派目标" : "执行与结论"),
          h("p", { className: "whitespace-pre-wrap leading-relaxed text-foreground" }, msg.content),
          Array.isArray(msg.tools) && msg.tools.length > 0 && h("div", { className: "mt-1 flex flex-wrap gap-1" },
            msg.tools.map((t, ti) => h("code", { key: ti, className: "sciauto-chip font-mono" }, t.name))))))),
    (customItems.length > 0 || builtinProfiles.length > 0) && h("div", { className: "mt-2.5 space-y-1.5" },
      h("p", { className: "text-[11px] font-medium text-muted-foreground" }, "专家列表"),
      h("ul", { className: "space-y-1" },
        customItems.map((row) => h("li", { key: row.filename, className: "flex items-center justify-between gap-1.5 rounded-xl border bg-background/60 px-2.5 py-1.5 text-xs" },
          h("div", { className: "min-w-0 flex-1" }, h("span", { className: "font-medium text-foreground" }, row.name), row.description && h("p", { className: "truncate text-[10px] text-muted-foreground" }, row.description)),
          h("div", { className: "flex shrink-0 items-center gap-0.5 text-[10px]" },
            row.valid!==false && row.version && chooseExpert(row.filename,row.name),
            onInsertPrompt && h("button", { type: "button", "aria-label": `点名委派 ${row.name}`, onClick: () => onInsertPrompt(`请委派专职子智能体「${row.name}」执行：`), className: "inline-flex items-center gap-1 rounded-full border bg-background px-2.5 py-0.5 font-medium text-foreground hover:bg-muted" }, h(SendPromptSvg, { className: "size-2.5" }), "@委派"),
            canWriteAgents && h("button", { type: "button", "aria-label": `编辑专职智能体 ${row.name}`, title: "编辑专家", disabled:busy || !!agentForm || !!toRemove, onClick: () => setAgentForm({ filename: row.filename, version: row.version, name: row.name, description: row.description || "", prompt: row.prompt || "", skills: row.skills || [], mcpServers: row.mcpServers || [] }), className: "sciauto-icon-action" }, h(EditPenSvg, { className: "size-3" })),
            canWriteAgents && removeProfileAction(row,{busy,editing:!!agentForm,pending:toRemove,confirm:confirmRemoval,remove:removeProfile})))),
        (showAllBuiltins ? builtinProfiles : builtinProfiles.slice(0, 6)).map((prof) => h("li", { key: prof.name, className: "flex items-center justify-between gap-1.5 rounded-xl border bg-background/60 px-2.5 py-1.5 text-[11px]" },
          h("span", { className: "truncate" }, prof.label && prof.label + " · ",
            h("span", {className:"font-mono text-muted-foreground"}, prof.name)),
          chooseExpert("builtin:"+prof.name,prof.name),
          onInsertPrompt && h("button", { type: "button", "aria-label": `点名委派 ${prof.name}`, onClick: () => onInsertPrompt(`请调用内置只读审阅专家「${prof.name}」核查：`), className: "shrink-0 rounded-full border px-2.5 py-0.5 text-[10px] text-foreground hover:bg-muted" }, "@审阅")))),
      builtinProfiles.length > 6 && expandButton(showAllBuiltins, () => setShowAllBuiltins((v) => !v), `展开全部 ${builtinProfiles.length} 位内置专家`, "收起内置专家")),
  );
}

const CLOSURE_TABS = [
  ["rebuttal", "审稿回复"],
  ["rigor-repro", "复现审计"],
  ["clean-cot", "清洗残留"],
  ["humanize", "学术润色"],
  ["prose-audit", "6维文风门禁"],
  ["integrity-gate", "7类缺陷门禁"],
  ["lit-verify", "文献与DOI核验"],
  ["submission-plan", "截稿倒排"],
  ["paper-card", "精读评分卡"],
  ["feynman-quiz", "费曼测验"],
];

const PROSE_METRIC_LABELS = {
  em_dashes: "破折号滥用 (— / --)",
  prose_var_symbols: "正文夹杂代码符号",
  ordinal_templates: "First/Second/Third 模板",
  discussion_consistent_with: "consistent-with 填充 (≤1)",
  outline_artifacts: "大纲编号/粗体冒号残留",
  textbook_table_notes: "教科书式表注",
};

const MAIN_PLACEHOLDERS = {
  rebuttal: "粘贴审稿人意见（按行或 Reviewer 分段，自动按统计/消融/方法学分类）…",
  "rigor-repro": "输入最小可信复现命令（如 python eval.py --seed 42）…",
  "prose-audit": "粘贴英文学术段落或留空以直接扫描上方文稿路径…",
  "integrity-gate": "粘贴分析脚本代码（用于检测 NaN 静默丢弃、切分前 fit_transform 泄漏、缺随机种子等）…",
  "lit-verify": "输入检索主题关键词，或粘贴待核验的 DOI（如 10.1038/...）…",
  "submission-plan": "目标截稿日期（YYYY-MM-DD，如 2027-03-15）…",
  "paper-card": "论文标题或标识符…",
  "feynman-quiz": "输入待掌握的科研理论/统计方法主题…",
};
const AUX_PLACEHOLDERS = {
  rebuttal: "对应实验证据摘要或脚本行号…",
  "integrity-gate": "粘贴文稿统计结论或待做 L3 原文核验的主张句…",
  "lit-verify": "粘贴原文献摘录或预期标题（用于 DOI/L3 一致性核对，可选）…",
  "submission-plan": "预计所需 GPU 卡时（如 48）…",
  "paper-card": "核心主张列表（每行一条）…",
  "feynman-quiz": "输入你的费曼白话复述以供盲点诊断…",
};

function jsonOptions(raw) {
  try {
    const value = JSON.parse(raw);
    if (value && typeof value === "object" && !Array.isArray(value)) return value;
  } catch { /* Let the editor keep incomplete JSON while typing. */ }
  return null;
}

function paperArgs(draft, chat) {
  const config = jsonOptions(draft.json);
  if (!config) throw Error("配置必须是 JSON 对象");
  const keys = ["paperId", "mode", "dimensions", "assessments", "historical", "scholars"];
  const unknown = Object.keys(config).find(key => !keys.includes(key));
  if (unknown !== undefined) throw Error(`不支持评审字段「${unknown}」，会话和当前量表协议由系统确定`);
  const { mode = "comprehensive", dimensions = [], assessments } = config;
  if ("paperId" in config && typeof config.paperId !== "string") throw Error("论文标识必须是文本");
  if (!["comprehensive", "targeted"].includes(mode)) throw Error("请选择全面评价或定向评价");
  if (!Array.isArray(dimensions) || dimensions.some(id => typeof id !== "string" || !id.trim()) ||
      (mode === "targeted") !== Boolean(dimensions.length)) throw Error("仅定向评价需要指定一个或多个维度 ID");
  if (Object.values(assessments || {}).some(row => row?.source?.noteId) && (!chat || !config.paperId)) {
    throw Error("引用归档笔记需要打开原会话并填写论文标识");
  }
  return { ...config, action: "paper-card", chat, mode, dimensions: [...new Set(dimensions.map(id => id.trim()))],
    title: draft.title, notes: draft.notes,
    claims: draft.claims.split("\n").map(line => line.trim()).filter(Boolean) };
}

function reviewAxes(rubric, args, prior) {
  if (!rubric?.protocol || rubric.mode !== args.mode || !Array.isArray(rubric.dimensions)) {
    throw Error("未收到与评价范围一致的论文评分结果");
  }
  const current = rubric.dimensions.map(({ id, label }) => ({ id, label }));
  if (args.mode === "comprehensive") return current;
  const received = new Set(current.map(axis => axis.id));
  if (received.size !== args.dimensions.length || args.dimensions.some(id => !received.has(id))) {
    throw Error("结果与所选维度不一致，请重新执行评价");
  }
  return prior;
}

function paperSettings(draft, update, axes) {
  const config = jsonOptions(draft.json);
  const disabled = !config;
  const mode = typeof config?.mode === "string" ? config.mode : "comprehensive";
  const selected = Array.isArray(config?.dimensions) ? config.dimensions.filter(id => typeof id === "string") : [];
  const patch = fields => update({ json: JSON.stringify({ ...config, ...fields }, null, 2) });
  return h("div", { className: "space-y-1.5 rounded-xl border bg-background/60 p-2" },
    h("div", { className: "sciauto-form-grid" },
      h("label", { className: "sciauto-field" },
        h("span", null, "论文唯一标识 (DOI / arXiv)"),
        h("input", { "aria-label": "论文唯一标识", disabled, placeholder: "DOI 或 arXiv 编号", value: typeof config?.paperId === "string" ? config.paperId : "",
          onChange: e => patch({ paperId: e.target.value }), className: "w-full font-mono text-xs" })),
      h("label", { className: "sciauto-field" },
        h("span", null, "评价范围"),
        h(StudioSelect, { "aria-label": "评价范围", disabled, value: mode, className: "w-full text-xs",
          onChange: e => patch({ mode: e.target.value, dimensions: [] }) },
          h("option", { value: "comprehensive" }, "全面评价"),
          h("option", { value: "targeted" }, "定向评价")))),
    mode === "targeted" && h("fieldset", { className: "space-y-1" },
      h("legend", null, "选择评价维度"),
      axes.length ? axes.map(({ id, label }) =>
        h("label", { key: id, className: "flex items-center gap-1 text-[11px]" },
          h("input", { type: "checkbox", "aria-label": label, checked: selected.includes(id),
            onChange: e => patch({ dimensions: e.target.checked ? [...selected, id] : selected.filter(key => key !== id) }) }), label))
        : h("p", { className: "text-[11px] text-muted-foreground" }, "先执行全面评价可获得可选维度，也可在下方直接填写维度 ID。"),
      h("input", { "aria-label": "定向维度 ID", className: "w-full font-mono text-xs", placeholder: "多个 ID 用逗号分隔",
        value: selected.join(", "), onChange: e => patch({ dimensions: e.target.value.split(/[,，]/).map(id => id.trim()) }) })),
    h("details", { className: "sciauto-disclosure" },
      h("summary", null, "高级评审分项 JSON（可选）"),
      h("p", { className: "text-[11px] text-muted-foreground" }, "可补充 scholars、assessments 和 historical。系统会按当前会话核对笔记，并在结果中标明量表协议。"),
      h("textarea", { "aria-label": "评审协议、论文身份与分项依据（JSON）", rows: 2, className: "mt-1 w-full font-mono text-[11px]",
        value: draft.json, onChange: e => update({ json: e.target.value }) })));
}

const WRITE_LABELS = {
  "rigor-repro": "导出复现包", rebuttal: "保存回复草稿",
  "clean-cot": "一键写回文稿", humanize: "一键写回文稿",
};
const isManuscript = tab => tab === "clean-cot" || tab === "humanize";
const isBlind = (tab,form) => tab === "integrity-gate" && form.integMode === "blind-commit";
const r18 = new Set(["lit-verify", "integrity-gate", "prose-audit"]);
const calendarDefaults = { timezone_name: "Asia/Shanghai", buffer_days: 3, hours: 8 };
const emptyForm = {
  textA:"", textB:"", targetPath:"", notes:"", seed:"42", team:"1", stage:"experiments",
  calendar:"{}", json:"{}", metricRef:{step:"",call:"",protocol:"",measurement:""},
  runId:"", changeId:"", lang:"zh", integMode:"failure-modes", litMode:"academic_search",
};

function requireText(text, name) {
  if (!text.trim()) throw Error("请填写"+name);
  return text.trim();
}

function numeric(value,name,min,integer=true) {
  const n=Number(value);
  if (!String(value).trim() || !Number.isFinite(n) || n<min || (integer && !Number.isSafeInteger(n)))
    throw Error(name+"无效");
  return n;
}

function calendarArgs(form) {
  const config=jsonOptions(form.calendar);
  if (!config) throw Error("配置必须是 JSON 对象");
  const {timezone_name=calendarDefaults.timezone_name, capacity={}, buffer_days=calendarDefaults.buffer_days, alternatives=[]}=config;
  if (!capacity || typeof capacity!=="object" || Array.isArray(capacity) || !Array.isArray(alternatives))
    throw Error("请核对日容量和备选会议列表");
  const hours=numeric(capacity.default ?? calendarDefaults.hours,"每日有效科研工时",1,false);
  if (hours>24) throw Error("每日工时不能超过 24 小时");
  return {...config,action:"submission-plan",timezone_name,capacity:{...capacity,default:hours},
    buffer_days:numeric(buffer_days,"反馈缓冲天数",0),deadline:requireText(form.textA,"目标截稿日期"),
    gpu_hours:numeric(form.textB || 0,"GPU 时数",0,false),team_size:numeric(form.team,"团队人数",1),current_stage:form.stage,
    alternatives:alternatives.map(venue=>{
      if (typeof venue==="string") return {venue:requireText(venue,"备选会议"),tier:"alternative"};
      if (!venue?.tier) throw Error("请填写备选会议的 tier");
      return venue;
    })};
}

function integrityArgs(form) {
  const {integMode:mode,textA,textB,targetPath,notes,changeId}=form;
  const base={action:"integrity-audit",mode};
  if (mode==="claim-entailment") return {...base,claim:requireText(textB || textA,"主张"),
    citationKey:requireText(targetPath,"引文键"),sourceExcerpt:requireText(notes,"原文"),locator:requireText(changeId,"原文定位符")};
  if (mode==="blind-commit" || mode==="blind-verify") {
    const commitmentId=requireText(targetPath,"预承诺标识");
    if (!/^[\p{L}\p{N}_-][\p{L}\p{N}_.-]{0,95}$/u.test(commitmentId) || commitmentId.endsWith(".")) throw Error("请填写有效的预承诺标识，不能包含路径");
    requireText(textA,"预测");
    return {...base,commitmentId,prediction:textA};
  }
  if (!textA.trim() && !textB.trim()) throw Error("请填写分析代码或稿件内容");
  return {...base,codeText:textA,manuscriptText:textB};
}

function reproArgs({runId,metricRef,seed,textA,notes},chat,apply) {
  const supplied=Object.values(metricRef).some(v=>v.trim());
  if (supplied && (!runId || Object.values(metricRef).some(v=>!v.trim())))
    throw Error("请选择已完成的运行并补全测量凭据");
  return {action:"rigor-repro",targetCommand:textA,datasetNote:notes,seed:numeric(seed,"种子",0),
    runId,evidence:supplied ? {...metricRef,run:runId} : null,chat,apply};
}

function literatureArgs({litMode:tool,textA,textB}) {
  const term=requireText(textA,"检索词或 DOI");
  return {action:"mcp-research",tool,toolArgs:tool==="verify_doi_bibtex"
    ? {doi:term,expected_title:textB.trim()} : {query:term,max_results:5}};
}

const academicRequests = {
  "paper-card":(form,chat)=>paperArgs({...form,title:form.textA,claims:form.textB},chat),
  "integrity-gate":integrityArgs, "submission-plan":calendarArgs, "rigor-repro":reproArgs, "lit-verify":literatureArgs,
  "prose-audit":f=>({action:"prose-audit",path:f.textA.trim()?"":requireText(f.targetPath,"文稿路径或正文"),text:f.textA.trim()}),
  "feynman-quiz":f=>({action:"feynman-quiz",topic:requireText(f.textA,"主题"),notes:f.notes,userExplanation:f.textB}),
  rebuttal:(f,chat,apply)=>({action:"rebuttal",comments:requireText(f.textA,"审稿意见"),evidence:f.textB,changeId:f.changeId,chat,apply}),
};

function academicArgs(active,form,chat,apply,receipt) {
  if (!isManuscript(active)) return academicRequests[active](form,chat,apply);
  return {action:active,path:requireText(form.targetPath,"文稿路径").replaceAll("\\","/").replace(/^\.\//,""),
    ...(active==="humanize" && {lang:form.lang}),apply,...(apply && {preview:receipt.preview})};
}

const digest = value => typeof value==="string" && /^[a-f0-9]{64}$/.test(value);
function confirmManuscript(out,args) {
  const text=args.action==="humanize" ? out.revisedText : out.cleanedText;
  if (out.path!==args.path || !digest(out.preview) || !digest(out.sourceSha256) || typeof text!=="string")
    throw Error("返回内容与当前文稿或版本不符");
  if (typeof out.applied!=="boolean" || (args.apply ? out.preview!==args.preview : out.applied))
    throw Error("文稿写入状态与预览不符");
  return out.applied;
}

function confirmAudit(out,args) {
  if (args.mode==="blind-commit") {
    if (out.commitmentId!==args.commitmentId || !digest(out.payloadSha256)) throw Error("预承诺回执不符");
    return true;
  }
  if (args.mode==="blind-verify") {
    if (out.commitmentId!==args.commitmentId || !digest(out.expectedSha256) || !digest(out.actualSha256) ||
        out.verified!==(out.expectedSha256===out.actualSha256)) throw Error("未收到有效的盲法回查回执");
    return false;
  }
  if (args.mode==="claim-entailment") {
    if (out.citationKey!==args.citationKey || out.locator!==args.locator || !out.status) throw Error("引文核验结果与来源不符");
  } else if (!Array.isArray(out.findings)) throw Error("未收到统计检查结果");
  return false;
}

function checkLiterature(out,args) {
  const {query,doi}=args.toolArgs;
  if (query) {
    if (out.query!==query || !Array.isArray(out.items)) throw Error("检索回执与关键词不符");
    return;
  }
  const normalize=value=>String(value).replace(/^(?:doi:\s*|https?:\/\/(?:dx\.)?doi\.org\/)/i,"").trim().toLowerCase();
  if (typeof out.verified!=="boolean" || normalize(out.doi)!==normalize(doi)) throw Error("返回的 DOI 与所查条目不符");
}

function checkReadOnly(out,args) {
  if (args.action==="mcp-research") checkLiterature(out,args);
  if (args.action==="feynman-quiz" && (out.topic!==args.topic || !Array.isArray(out.steps))) throw Error("测验结果与主题不符");
  if (args.action==="submission-plan" && (!Array.isArray(out.milestones) || typeof out.feasible!=="boolean"))
    throw Error("排期结果不完整");
  if (args.action==="prose-audit" && Object.keys(PROSE_METRIC_LABELS).some(key=>!Number.isInteger(out.counts?.[key])))
    throw Error("未收到完整的文风检查结果");
}

function confirmResponse(out,args) {
  if (!out || out.ok===false) throw Error(out?.error?.message || out?.error || "未收到有效结果");
  if (isManuscript(args.action)) return confirmManuscript(out,args);
  if (args.action==="integrity-audit") return confirmAudit(out,args);
  if (args.action==="rebuttal" && (!out.markdown || Boolean(out.savedPath)!==args.apply))
    throw Error("未确认回复草稿或保存路径");
  if (args.action==="rigor-repro" && (out.seed!==args.seed || out.published!==args.apply || !out.status))
    throw Error("未确认复现包状态或种子");
  checkReadOnly(out,args);
  return args.apply;
}

const integrityInputs = {
  analysisCode:"分析代码", manuscript:"稿件", baselineBudget:"调参预算", benchmarkCoverage:"基准报告",
};
const integrityRules = {
  silent_nan_or_inf_drop:"缺失值剔除记录", train_test_split_leakage:"训练与测试集泄漏",
  uncontrolled_multiple_testing:"多重比较校正", seed_cherry_picking_or_missing_seed:"随机种子",
  metric_threshold_posthoc_tuning:"测试集阈值选择", baseline_hyperparam_asymmetry:"调参预算对称性",
  selective_subset_reporting:"选择性报告",
};
const inputLabels = {
  valid:"有效", missing:"待补输入", empty:"内容为空", unsupported:"语言不支持", invalid_encoding:"编码异常",
  syntax_error:"语法错误", invalid:"输入无效", no_signal:"无适用规则", conflict:"来源不一致",
};
const ruleLabels = {checked:"已核查", failed:"发现问题", unchecked:"未核查", not_applicable:"未见适用条件"};

function firstUnverifiedInput({inputStatus, inputCoverage}) {
  if (!inputStatus) return "旧报告待复核";
  for (const key of Object.keys(integrityInputs)) {
    const state = inputStatus[key]?.state;
    if (state !== "valid") return Object.hasOwn(inputLabels,state) ? inputLabels[state] : "待复核";
    if (inputCoverage?.[key] !== true) return "待复核";
  }
  return null;
}

function rulesVerified(checks) {
  if (!checks || !Object.keys(integrityRules).every(key=>Object.hasOwn(checks,key))) return false;
  if (!Object.values(checks).every(state=>state==="checked" || state==="not_applicable")) return false;
  const codeRules = ["silent_nan_or_inf_drop","train_test_split_leakage",
    "seed_cherry_picking_or_missing_seed","metric_threshold_posthoc_tuning"];
  return checks.baseline_hyperparam_asymmetry === "checked" && checks.selective_subset_reporting === "checked" &&
    codeRules.some(key=>checks[key]==="checked");
}

function receiptVerified(report) {
  return report.passed === true && report.assessment === "checked" &&
    report.inputStatus.analysisCode.parser === "parsed" && report.findingCount === 0 &&
    Array.isArray(report.findings) && Object.values(report.inputCoverage).every(value=>value === true) &&
    rulesVerified(report.checks);
}

export function statisticsStatus(report) {
  if (!report) return {label:"未核查", passed:false};
  const {findings, findingCount} = report;
  const count = Math.max(Array.isArray(findings) ? findings.length : 0,
    Number.isSafeInteger(findingCount) ? findingCount : 0);
  if (count) return {label:`${count} 项问题`, passed:false};
  const issue = firstUnverifiedInput(report);
  if (issue) return {label:issue, passed:false};
  const passed = receiptVerified(report);
  return {label:passed ? "静态检查通过" : "待复核", passed};
}

function inputDetail(key, label, item) {
  const parser = {parsed:"解析成功", failed:"解析失败", skipped:"未解析"};
  const state = Object.hasOwn(inputLabels,item?.state) ? inputLabels[item.state] : "未知";
  return [label, state, item?.field, key==="analysisCode" && parser[item?.parser],
    item?.line && `第 ${item.line} 行`].filter(Boolean).join(" · ");
}

export function statisticsDetails({inputStatus, checks}) {
  const inputs = inputStatus ? Object.entries(integrityInputs).map(([key,label])=>
    inputDetail(key,label,inputStatus[key])) : ["旧报告缺少解析证据，请重新检查。"];
  const rules = checks ? Object.entries(integrityRules).map(([key,label])=>
    label+" · "+(ruleLabels[checks[key]] || "未核查")) : [];
  return {inputs,rules};
}

function auditSummary(out) {
  const status = statisticsStatus(out);
  const {inputs,rules} = statisticsDetails(out);
  const findings = out.findings.map(f=>[integrityRules[f?.mode] || f?.mode,f?.detail,f?.remediation].filter(Boolean).join(" · "));
  const heading = status.passed || findings.length ? status.label : "尚未核验完整 · "+status.label;
  return [heading,...inputs,...rules,...findings].join("\n");
}

function literatureSummary(out) {
  const status=out.coverage?.status;
  const notice=status==="complete" ? "" : status==="partial" ? "检索仅覆盖部分结果，请核对来源。" : "检索覆盖未知，请核对来源。";
  const sources=Array.isArray(out.sourcesQueried) && out.sourcesQueried.length ? "查询来源 · "+out.sourcesQueried.join(" / ") : "";
  const rows=out.items.map((r,i)=>[i+1+". "+r.title,r.year,r.source,r.doi].filter(Boolean).join(" · "));
  return [sources,notice,rows.join("\n") || (notice ? "暂无可显示的文献" : "未检索到文献")].filter(Boolean).join("\n");
}

function academicSummary(output,apply) {
  if (!output) return "";
  if (output.applied!==undefined) {
    const notice=apply ? (output.applied?"文稿已写回":"文稿无变化，无需写入")+"\n" : "";
    return notice+(output.revisedText ?? output.cleanedText ?? "");
  }
  if (output.markdown) return output.markdown;
  if (output.findings) return auditSummary(output);
  if (output.citationKey) return ["引文 "+output.citationKey,output.locator,output.status,output.reason,
    output.lexicalOverlapRatio!=null && "词汇锚定率 "+output.lexicalOverlapRatio].filter(Boolean).join(" · ");
  if (output.commitmentId && output.expectedSha256)
    return [output.commitmentId,output.verified?"预测匹配":"预测不匹配","原摘要 "+output.expectedSha256,"回查摘要 "+output.actualSha256].join("\n");
  if (output.payloadSha256) return "盲法预承诺已锁定 "+output.commitmentId+"\nSHA-256 "+output.payloadSha256;
  if (output.query && Array.isArray(output.items)) return literatureSummary(output);
  if (output.verified!==undefined) return ["DOI "+output.doi, output.verified ? "已核实" : "未核实",output.error,output.metadata?.title,output.bibtex].filter(Boolean).join("\n");
  if (output.seed!==undefined) return reproductionSummary(output);
  if (output.milestones) return calendarSummary(output);
  if (output.steps) return [output.feynmanFeedback,...output.steps.map(s=>s.step+". "+s.prompt)].join("\n");
  return "";
}

function reproductionSummary(output) {
  return [output.evidence && [output.evidence.step, output.evidence.call, output.evidence.protocol, output.evidence.measurement].filter(Boolean).join(" · "), output.status === "run_evidence_verified" ? "已核对既有运行凭据" : "准备包，目标命令尚未核验执行", "配置种子 " + output.seed, output.executionSeedStatus === "recorded" ? "原执行种子 " + output.executionSeed : "原执行种子未核验", output.execution?.run, ...(output.files?.length ? output.files : output.plannedFiles || [])].filter(Boolean).join("\n");
}

function calendarSummary(output) {
  return [output.feasible ? "排期可行" : "当前排期高风险不可行", "关键路径 "+(output.criticalPath?.criticalPath || []).join(" → "), ...output.milestones.map((m) => m.targetDate + " · " + m.phase), ...(output.tierPortfolio || []).map(v=>[v.label,v.officialDeadline || "假设窗口",v.targetDeadline,v.source?.url].filter(Boolean).join(" · ")), ...(output.assumptions || [])].join("\n");
}

function useAcademicReview({project,session,request,writable,onMutated}) {
  const scope=JSON.stringify([project?.id,session?.id]);
  const [active,select]=React.useState("rebuttal");
  const [snapshot,setSnapshot]=React.useState({});
  const [control]=React.useState({});
  const current=value=>value.scope===scope ? value : {scope,drafts:{},axes:[]};
  const state=current(snapshot);
  const form=state.drafts[active] || emptyForm;
  const patch=fields=>setSnapshot(old=>({...current(old),...fields}));
  function cancel() {
    control.flight?.abort();
    control.flight=null;
  }
  React.useLayoutEffect?.(()=>{
    patch({busy:false,error:"",receipt:null});
    return cancel;
  },[scope,writable]);
  function update(fields) {
    cancel();
    setSnapshot(old=>{
      const s=current(old);
      const values={...(s.drafts[active] || emptyForm),...fields};
      return {...s,drafts:{...s.drafts,[active]:values},busy:false,error:"",receipt:null};
    });
  }
  function choose(tab) {
    if (tab===active) return;
    cancel();
    select(tab);
    patch({busy:false,error:"",receipt:null});
  }
  const {receipt,busy,error,axes}=state;
  const canApply=writable && receipt?.allowApply && !busy;
  const blocked=!project?.id || busy || (isBlind(active,form) && !writable);
  async function invoke(apply=false) {
    if (blocked || control.flight || (apply && !canApply)) return;
    const flight=control.flight=new AbortController();
    const {signal}=flight;
    patch({busy:true,error:"",receipt:null});
    try {
      const args=academicArgs(active,form,session?.id,apply,receipt?.data);
      const op=r18.has(active) ? "r18-front" : "r16-academic";
      const data=await request("lab-resources",{project:project.id,op,args},signal);
      if (signal.aborted) return;
      const changed=confirmResponse(data,args);
      const nextAxes=active==="paper-card" ? reviewAxes(data.scholarRubric,args,axes) : axes;
      patch({busy:false,axes:nextAxes,receipt:{data,allowApply:!apply,text:academicSummary(data,apply)}});
      if (changed) { emitContextUpdated();onMutated?.(); }
    } catch (err) {
      if (!signal.aborted) patch({busy:false,error:err.message || "学术工具请求失败"});
    } finally {
      if (control.flight===flight) control.flight=null;
    }
  }
  return {active,form,choose,update,axes,invoke,busy,error,blocked,canApply,output:receipt?.data,previewText:receipt?.text};
}

function academicActions(view,writable,onInsertPrompt) {
  const {active,invoke,busy,blocked,canApply,previewText}=view;
  const action=(label,onClick,disabled,variant)=>h(Button,{type:"button",size:"sm",variant,disabled,onClick,className:"rounded-full"},label);
  const label=isManuscript(active)?"生成预览对比":"立即执行";
  return h("div",{className:"flex flex-wrap items-center gap-1.5"},
    action(busy?"处理中…":label,()=>invoke(),!!blocked,"secondary"),
    WRITE_LABELS[active] && writable && action(WRITE_LABELS[active],()=>invoke(true),!canApply,"outline"),
    isBlind(active,view.form) && !writable && h("span",null,"只读模式下仅可回查已有承诺"),
    previewText && onInsertPrompt && action("送入输入框",()=>onInsertPrompt(previewText.slice(0,1200)),false,"ghost"));
}

function sourceFields(active,{targetPath,lang,integMode,litMode},update) {
  return [
      ["clean-cot", "humanize", "prose-audit"].includes(active) &&
        h("div", { className: "flex items-center gap-1.5" },
          h("input", { "aria-label": "目标文稿路径", value: targetPath, onChange: (e) => update({targetPath:e.target.value}), placeholder: "工程文稿路径（如 draft.md 或 main.tex）", className: "min-w-0 flex-1 rounded-lg border bg-background px-2 py-1 text-xs font-mono" }),
          active === "humanize" && h(StudioSelect, { "aria-label": "润色语种", value: lang, onChange: (e) => update({lang:e.target.value}), className: "rounded-lg border bg-background px-1.5 py-1 text-xs" },
            h("option", { value: "zh" }, "中文"), h("option", { value: "en" }, "English"))),
      active === "integrity-gate" &&
        h("div", { className: "flex items-center gap-1.5" },
          h(StudioSelect, { "aria-label": "科研诚信核验子模式", value: integMode, onChange: (e) => update({integMode:e.target.value,targetPath:"",notes:"",changeId:"",textA:"",textB:""}), className: "rounded-lg border bg-background px-2 py-1 text-xs" },
            h("option", { value: "failure-modes" }, "7 类统计与切分泄漏审计"),
            h("option", { value: "claim-entailment" }, "L3 原文定位符蕴含核验（禁转引）"),
            h("option", { value: "blind-commit" }, "盲法预测 SHA-256 预承诺锁定"), h("option", { value: "blind-verify" }, "回查盲法预测")),
          integMode !== "failure-modes" &&
            h("input", { "aria-label": "引文键或预承诺标识", value: targetPath, onChange: (e) => update({targetPath:e.target.value}), placeholder: integMode === "claim-entailment" ? "引文键（如 smith2025）" : "承诺 ID（如 blind_01）", className: "min-w-0 flex-1 rounded-lg border bg-background px-2 py-1 font-mono text-xs" })),
      active === "lit-verify" &&
        h(StudioSelect, { "aria-label": "学术检索与核验模式", value: litMode, onChange: (e) => update({litMode:e.target.value,textA:"",textB:""}), className: "w-full rounded-lg border bg-background px-2 py-1 text-xs" },
          h("option", { value: "academic_search" }, "多源文献检索"),
          h("option", { value: "verify_doi_bibtex" }, "DOI 元数据逐字段核验与标准 BibTeX 导出")),
  ];
}

function academicInputs({active,form,update}) {
  const {integMode,textA,notes,changeId,textB,litMode}=form;
  const isPaper=active==="paper-card";
  const modeInput=active==="integrity-gate" && integMode!=="failure-modes";
  const hideAux=modeInput || (active==="lit-verify" && litMode==="academic_search");
  return [
      !["clean-cot", "humanize"].includes(active) &&
        h("textarea", { "aria-label": `学术闭环主输入 ${active}`, rows: 2, value: textA, onChange: e => update({textA:e.target.value}), placeholder: modeInput ? integMode==="claim-entailment"?"待核验主张":"预测原文，请保留原始空格和换行" : MAIN_PLACEHOLDERS[active], className: "w-full rounded-lg border bg-background px-2 py-1 text-xs" }),
      (["rigor-repro", "paper-card", "feynman-quiz"].includes(active) || (active === "integrity-gate" && integMode === "claim-entailment")) &&
        h("textarea", { "aria-label": "原文或笔记", rows: 2, placeholder: active === "rigor-repro" ? "数据与版本说明" : active === "integrity-gate" ? "粘贴一手原文献逐字摘录 (source_excerpt)…" : "粘贴本篇摘要、原文或对照笔记", value: notes, onChange: e => update({notes:e.target.value}), className: "w-full rounded-lg border bg-background px-2 py-1 text-xs" }),
      (active === "rebuttal" || (active === "integrity-gate" && integMode === "claim-entailment")) &&
        h("input", { "aria-label": "稿件修订凭据", placeholder: active === "integrity-gate" ? "精确原文定位符（如 Table 2, p. 6）" : "当前会话的稿件修订 ID（可选）", value: changeId, onChange: (e) => update({changeId:e.target.value}), className: "w-full rounded-lg border bg-background px-2 py-1 font-mono text-xs" }),
      !hideAux && AUX_PLACEHOLDERS[active] && h(isPaper ? "textarea" : "input", { "aria-label": `学术闭环辅助参数 ${active}`, rows: isPaper ? 2 : undefined, value: textB, onChange: e => update({textB:e.target.value}), placeholder: AUX_PLACEHOLDERS[active], className: "w-full rounded-lg border bg-background px-2 py-1 text-xs" }),
  ];
}

function reproductionFields({seed,runId,metricRef},session,update) {
  return h("div", { className: "flex flex-wrap items-center gap-1.5" },
        h("label", { className: "inline-flex items-center gap-1 text-[11px] text-muted-foreground" }, "种子", h("input", { "aria-label": "配置种子", type: "number", value: seed, onChange: (e) => update({seed:e.target.value}), className: "w-16 rounded-lg border bg-background px-1.5 py-0.5 font-mono text-xs text-foreground" })),
        ...Object.entries({step:"已结束步骤 ID",call:"工具回执 ID",protocol:"事前实验判据路径",measurement:"测量结果路径"}).map(([key,label])=>h("input",{key,"aria-label":label,placeholder:label,value:metricRef[key],onChange:e=>update({metricRef:{...metricRef,[key]:e.target.value}}),className:"min-w-0 flex-1 rounded-lg border bg-background px-2 py-0.5 font-mono text-xs"})),
        h(StudioSelect, { "aria-label": "已完成科研运行", value: runId, onChange: (e) => update({runId:e.target.value}), className: "min-w-0 flex-1 rounded-lg border bg-background px-2 py-0.5 text-xs" },
          h("option", { value: "" }, "仅准备复现包"),
          (session?.goals || []).filter((g) => g.status === "complete" && g.outputs?.evidenceBundle?.runEvidenceDigest).map((g) => h("option", { key: g.id, value: g.id }, g.objective || g.id))));
}

function scheduleFields({calendar,stage,team},update) {
  const setCalendar=calendar=>update({calendar});
  const calObj = jsonOptions(calendar) || {};
  const updateCalField = (patch) => {
    const nextObj = { ...calObj, ...patch };
    setCalendar(JSON.stringify(nextObj, null, 2));
  };
  return [
    h("div", { className: "space-y-1.5 rounded-xl border bg-background/60 p-2" },
          h("div", { className: "sciauto-form-grid" },
            h("label", { className: "sciauto-field" },
              h("span", null, "目标时区"),
              h("input", { "aria-label": "投稿截稿时区", value: calObj.timezone_name ?? calendarDefaults.timezone_name, onChange: (e) => updateCalField({ timezone_name: e.target.value }), className: "w-full font-mono text-xs" })),
            h("label", { className: "sciauto-field" },
              h("span", null, "每日有效科研工时 (h)"),
              h("input", { "aria-label": "每日有效科研工时", type: "number", min: 1, max: 24, value: calObj.capacity?.default ?? calendarDefaults.hours, onChange: (e) => updateCalField({ capacity: { ...(calObj.capacity || {}), default: e.target.value } }), className: "w-full font-mono text-xs" })),
            h("label", { className: "sciauto-field" },
              h("span", null, "返修与导师反馈缓冲天数"),
              h("input", { "aria-label": "反馈缓冲天数", type: "number", min: 0, max: 30, value: calObj.buffer_days ?? calendarDefaults.buffer_days, onChange: (e) => updateCalField({ buffer_days: e.target.value }), className: "w-full font-mono text-xs" })),
            h("label", { className: "sciauto-field" },
              h("span", null, "备选投稿会议/期刊窗口（逗号分隔）"),
              h("input", { "aria-label": "备选投稿会议窗口", placeholder: "NeurIPS, ICLR, TPAMI…", value: Array.isArray(calObj.alternatives) ? calObj.alternatives.map((a) => (typeof a === "string" ? a : a?.venue || a?.label || "")).join(", ") : "", onChange: (e) => updateCalField({ alternatives: e.target.value.split(/[,，]/).map((s) => s.trim()) }), className: "w-full text-xs" }))),
          h("details", { className: "sciauto-disclosure" },
            h("summary", null, "高级排期 JSON 参数（可选细化任务依赖）"),
            h("textarea", { "aria-label": "任务、时区、日容量、反馈、缓冲与会议来源（JSON）", placeholder: '{"timezone_name":"Asia/Shanghai","tasks":[],"alternatives":[]}', rows: 2, className: "mt-1 w-full font-mono text-[11px]", value: calendar, onChange: (e) => setCalendar(e.target.value) }))),
    h("div", { className: "flex flex-wrap items-center gap-1.5" },
        h("label", { className: "inline-flex items-center gap-1 text-[11px] text-muted-foreground" }, "人数", h("input", { "aria-label": "团队人数", type: "number", min: 1, value: team, onChange: (e) => update({team:e.target.value}), className: "w-14 rounded-lg border bg-background px-1.5 py-0.5 font-mono text-xs text-foreground" })),
        h(StudioSelect, { "aria-label": "当前阶段", value: stage, onChange: (e) => update({stage:e.target.value}), className: "min-w-0 flex-1 rounded-lg border bg-background px-2 py-0.5 text-xs" },
          [["experiments", "实验"], ["analysis", "分析"], ["writing", "写作"], ["review", "复核"], ["submission", "提交"]].map(([value, label]) => h("option", { key: value, value }, label)))),
  ];
}

function proseScorecard(output) {
  return output?.counts && h("div", { "data-prose-scorecard": "true", className: "grid grid-cols-2 gap-1 rounded-xl border bg-background/80 p-2 text-[10px]" },
        h("div", { className: "col-span-2 flex items-center justify-between border-b pb-1 font-medium" },
          h("span", null, "英文 SCI 6 维学术文风检查"),
          h("span", { className: output.passed ? "text-emerald-600 dark:text-emerald-400" : "text-destructive" }, output.passed ? "✓ 全项达标" : `⚠ 检出 ${output.totalViolations} 处超标`)),
        Object.entries(PROSE_METRIC_LABELS).map(([k, lbl]) => {
          const val = Number(output.counts[k] || 0);
          const okMetric = k === "discussion_consistent_with" ? val <= 1 : val === 0;
          return h("div", { key: k, className: "flex items-center justify-between rounded border px-1.5 py-0.5" },
            h("span", { className: "truncate text-muted-foreground" }, lbl),
            h("code", { className: okMetric ? "font-mono text-emerald-600 dark:text-emerald-400" : "font-mono font-semibold text-destructive" }, String(val)));
        }));
}

function paperRubric(output) {
  return output?.scholarRubric && h("div", { "data-paper-rubric": "true", className: "space-y-1 rounded-xl border bg-background/80 p-2 text-[10px]" },
        h("div", { className: "flex items-center justify-between font-medium" },
          h("span", null, output.scholarRubric.protocol+" · "+(output.scholarRubric.paperId || output.title)),
          h("code", { className: "font-mono text-teal-500" }, output.scholarRubric.overallScore == null ? "暂无评分" : `${output.scholarRubric.overallScore} / 5.0`)),
        (output.scholarRubric.dimensions || []).map((d) => h("div", { key: d.id, className: "flex items-center justify-between text-muted-foreground" },
          h("span", null, d.label),
          h("code", { className: "font-mono text-foreground" }, [d.score ?? (d.evidenceStatus==="not_applicable"?"N/A":"缺失"),({ heuristic_cue: "文本线索估计", submitted_assessment: "提交的评价", missing: "缺少依据" })[d.basis] ?? d.basis,
            d.reason, d.source?.path, d.source?.line, d.source?.kind === "archived_article" ? "归档笔记" : "",
            d.source?.page && `第 ${d.source.page} 页`, d.historical && "历史 "+d.historical.score].filter(v=>v!=null && v!=="").join(" · ")))));
}

export function AcademicClosuresCard(props) {
  const view=useAcademicReview(props);
  const {active,form,update,axes,output,error,previewText}=view;
  return railCard(
    "sciauto-rail-academic",
    "academic",
    h("h3", { className: "text-xs font-semibold text-foreground" }, "学术闭环与诚信审计"),
    h("span", { className: "sciauto-chip font-mono tabular-nums" }, CLOSURE_TABS.length+" 项能力"),
    h("div", { className: "mt-2 flex flex-wrap gap-1" },
      CLOSURE_TABS.map(([id, label]) => h("button", {
        key: id, type: "button", "aria-pressed": active === id,
        onClick: () => view.choose(id),
        className: active === id ? "rounded-full bg-muted px-2.5 py-0.5 text-[11px] font-medium text-foreground" : "rounded-full border px-2.5 py-0.5 text-[11px] text-muted-foreground hover:text-foreground",
      }, label))),
    h("div", { className: "mt-2 space-y-1.5 text-xs" },
      sourceFields(active,form,update),
      academicInputs(view),
      active==="rigor-repro" && reproductionFields(form,props.session,update),
      active==="submission-plan" && scheduleFields(form,update),
      active==="paper-card" && paperSettings(form,update,axes),
      academicActions(view,props.writable,props.onInsertPrompt),
      error && h("p", { role: "alert", className: "text-xs text-destructive" }, error),
      proseScorecard(output),
      paperRubric(output),
      previewText && h("pre", { "data-academic-output": active, className: "max-h-40 overflow-auto whitespace-pre-wrap rounded-xl border border-border/60 bg-background/80 p-2 font-mono text-[11px] leading-relaxed" }, previewText)),
  );
}
