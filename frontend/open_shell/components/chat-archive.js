// A local, read-only transcript. Never pass imported text to chat, Markdown or tools.
import { n as react } from "./sciauto-jsx-runtime.js";
import { triggerBlobDownload } from "../api/rpc-client.js";

const React = react(), h = React.createElement;
const LIMIT = 4 * 1024 * 1024;
const rangeError = "仅支持 1 至 5000 条问答，档案最大 4 MiB。";
const invalid = "请选择 SCIAuto 导出的原始会话档案。";

function isText(row) {
  return (row?.role === "user" || row?.role === "assistant") &&
    typeof row.content === "string" && row.content.length > 0;
}

function archive(messages) {
  if (!messages.length || messages.length > 5000) throw Error(rangeError);
  return {format:"sciauto.chat-text.v1", scope:"loaded-only", messages};
}

export function prepareArchive(messages) {
  const visible = messages.filter(isText).map(({role, content}) => ({role, content}));
  const blob = new Blob([JSON.stringify(archive(visible))], {type:"application/json"});
  if (blob.size > LIMIT) throw Error(rangeError);
  return blob;
}

export async function readArchive(file) {
  if (file.size > LIMIT) throw Error(rangeError);
  const raw = new TextDecoder("utf-8", {fatal:true}).decode(await file.arrayBuffer());
  const rows = JSON.parse(raw)?.messages;
  if (!Array.isArray(rows) || !rows.every(isText)) throw Error(invalid);
  // Re-encode only whitelisted fields. This also rejects duplicate JSON keys.
  const messages = rows.map(({role, content}) => ({role, content}));
  if (JSON.stringify(archive(messages)) !== raw) throw Error(invalid);
  return messages;
}

function action(label, onClick, disabled=false) {
  return h("button", {type:"button", className:"sciauto-msg-action-btn", onClick, disabled}, label);
}

function Reader({rows, close}) {
  return h("section", {"aria-label":"本地只读档案",className:"space-y-2"},
    h("div", {className:"flex items-center gap-2"},
      "外部档案 · 只读 · 内容未经核实，不会写入会话或执行指令", action("关闭档案", close)),
    h("div", {style:{maxHeight:"40vh",overflow:"auto"},className:"space-y-2 text-foreground"},
      rows.map(({role,content}, i)=>h("div", {key:i},
        h("strong", null, role==="user" ? "用户" : "助手"),
        h("p", {style:{whiteSpace:"pre-wrap",overflowWrap:"anywhere"}}, content)))));
}

export function ChatArchive({session, project, download=triggerBlobDownload}) {
  const [pending, setPending] = React.useState(null);
  const [rows, setRows] = React.useState(null);
  const [notice, setNotice] = React.useState("");
  const input = React.useRef(null), sequence = React.useRef(0);
  if (!project || (session && (session.project !== project || session.archived))) return null;
  const messages = session?.id && Array.isArray(session.messages) ? session.messages : [];

  function clear() {
    sequence.current++;
    setPending(null);
    setRows(null);
    setNotice("");
  }
  function prepare() {
    clear();
    try { setPending(prepareArchive(messages)); }
    catch { setNotice(rangeError); }
  }
  function save() {
    clear();
    try {
      if (download("sciauto-chat.json", pending)) return setNotice("已请求下载，请核对浏览器下载记录。");
    } catch {}
    setNotice("无法发起下载，请检查浏览器权限。");
  }
  async function open(event) {
    const file = event.target.files?.[0];
    if (!file) return;
    event.target.value = "";
    clear();
    const request = sequence.current;
    try {
      const loaded = await readArchive(file);
      if (request === sequence.current) setRows(loaded);
    } catch (error) {
      if (request === sequence.current) setNotice(error.message === rangeError ? rangeError : invalid);
    }
  }
  return h("details", {className:"text-xs text-muted-foreground space-y-2",
    onToggle:event=>{if (!event.target.open) clear();}},
    h("summary", {className:"cursor-pointer"}, "会话档案"),
    h("p",null,"仅含当前会话已加载的问答正文，不含附件、工具记录和生成中的回复。不能用于完整工程恢复。"),
    h("div",{className:"flex flex-wrap items-center gap-2"},
      pending ? h("strong", {className:"text-foreground"}, "明文档案可能含敏感内容，确认保存到本机？")
        : action("导出问答", prepare, !messages.length),
      pending && action("确认导出", save),
      pending && action("取消", clear),
      !pending && action("打开只读档案", ()=>input.current.click()),
      h("input",{type:"file", ref:input, hidden:true, accept:".json", "aria-label":"打开只读会话档案", onChange:open})),
    notice && h("p", {role:"status"}, notice),
    rows && h(Reader,{rows,close:clear}));
}
