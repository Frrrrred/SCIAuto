// Pure-MIT Claude @pierre/diffs & Codex-grade Side-by-Side Split <-> Unified Diff Reviewer,
// Intraline Word Highlighting, Line-Gutter '+' Anchored Review Comments, Floating Comment Basket,
// and Clean-Room Session File Changes Summary Bar with CAS Time-Travel Rewind Shortcut.
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import * as iconsMod from "./sciauto-icons.js";

const React = react(),
  h = React.createElement;

const NullSvg = () => null;
const DiffSvg = iconsMod.DiffSvg || NullSvg;
const ColumnsSvg = iconsMod.ColumnsSvg || NullSvg;
const CommentPinSvg = iconsMod.CommentPinSvg || NullSvg;
const SendPromptSvg = iconsMod.SendPromptSvg || NullSvg;
const HunkCheckSvg = iconsMod.HunkCheckSvg || NullSvg;
const HunkRejectSvg = iconsMod.HunkRejectSvg || NullSvg;
const RewindSvg = iconsMod.RewindSvg || NullSvg;

const WORD_SPLIT_RE = /([A-Za-z0-9_.-]+|[\u3400-\u9fff]|\s+|.)/g;

function coalesceTokens(tokens) {
  const out = [];
  for (const t of tokens) {
    if (!t.text) continue;
    if (out.length && out[out.length - 1].changed === t.changed) {
      out[out.length - 1].text += t.text;
    } else {
      out.push({ text: t.text, changed: Boolean(t.changed) });
    }
  }
  return out;
}

export function computeIntralineSegments(oldStr = "", newStr = "") {
  const a = String(oldStr ?? "").match(WORD_SPLIT_RE) || [];
  const b = String(newStr ?? "").match(WORD_SPLIT_RE) || [];
  let p = 0;
  while (p < a.length && p < b.length && a[p] === b[p]) p++;
  let sA = a.length - 1;
  let sB = b.length - 1;
  while (sA >= p && sB >= p && a[sA] === b[sB]) {
    sA--;
    sB--;
  }
  const prefix = a.slice(0, p).join("");
  const midA = a.slice(p, sA + 1).join("");
  const midB = b.slice(p, sB + 1).join("");
  const suffix = a.slice(sA + 1).join("");
  return {
    leftTokens: coalesceTokens([
      { text: prefix, changed: false },
      { text: midA, changed: true },
      { text: suffix, changed: false },
    ]),
    rightTokens: coalesceTokens([
      { text: prefix, changed: false },
      { text: midB, changed: true },
      { text: suffix, changed: false },
    ]),
  };
}

export function computeSplitHunkRows(hunk = {}) {
  if (Array.isArray(hunk.splitRows) && hunk.splitRows.length > 0) return hunk.splitRows;
  const lines = Array.isArray(hunk.lines) ? hunk.lines : [];
  const rows = [];
  let i = 0;
  let oldCursor = Number(hunk.old_start || 1);
  let newCursor = Number(hunk.new_start || 1);

  while (i < lines.length) {
    const raw = lines[i];
    const lineObj =
      typeof raw === "string"
        ? raw.startsWith("+") && !raw.startsWith("+++")
          ? { type: "add", oldLine: null, newLine: newCursor++, text: raw.slice(1) }
          : raw.startsWith("-") && !raw.startsWith("---")
            ? { type: "del", oldLine: oldCursor++, newLine: null, text: raw.slice(1) }
            : { type: "ctx", oldLine: oldCursor++, newLine: newCursor++, text: raw.startsWith(" ") ? raw.slice(1) : raw }
        : raw;

    if (!lineObj || !["ctx","del","add"].includes(lineObj.type)) throw Error("差异行类型无效");
    if (lineObj.type === "ctx") {
      const txt = String(lineObj.text ?? "");
      rows.push({
        kind: "ctx",
        leftLine: lineObj.oldLine ?? oldCursor++,
        leftText: txt,
        leftTokens: [{ text: txt, changed: false }],
        rightLine: lineObj.newLine ?? newCursor++,
        rightText: txt,
        rightTokens: [{ text: txt, changed: false }],
      });
      i++;
      continue;
    }
    const dels = [];
    const adds = [];
    while (i < lines.length) {
      const cand = lines[i];
      const t = typeof cand === "string" ? (cand.startsWith("-") && !cand.startsWith("---") ? "del" : "") : cand.type;
      if (t !== "del") break;
      dels.push(
        typeof cand === "string" ? { type: "del", oldLine: oldCursor++, newLine: null, text: cand.slice(1) } : cand,
      );
      i++;
    }
    while (i < lines.length) {
      const cand = lines[i];
      const t = typeof cand === "string" ? (cand.startsWith("+") && !cand.startsWith("+++") ? "add" : "") : cand.type;
      if (t !== "add") break;
      adds.push(
        typeof cand === "string" ? { type: "add", oldLine: null, newLine: newCursor++, text: cand.slice(1) } : cand,
      );
      i++;
    }
    const paired = Math.min(dels.length, adds.length);
    for (let k = 0; k < paired; k++) {
      const dTxt = String(dels[k].text ?? "");
      const aTxt = String(adds[k].text ?? "");
      const segs = computeIntralineSegments(dTxt, aTxt);
      rows.push({
        kind: "pair",
        leftLine: dels[k].oldLine,
        leftText: dTxt,
        leftTokens: segs.leftTokens,
        rightLine: adds[k].newLine,
        rightText: aTxt,
        rightTokens: segs.rightTokens,
      });
    }
    for (let k = paired; k < dels.length; k++) {
      const dTxt = String(dels[k].text ?? "");
      rows.push({
        kind: "del",
        leftLine: dels[k].oldLine,
        leftText: dTxt,
        leftTokens: [{ text: dTxt, changed: true }],
        rightLine: null,
        rightText: null,
        rightTokens: [],
      });
    }
    for (let k = paired; k < adds.length; k++) {
      const aTxt = String(adds[k].text ?? "");
      rows.push({
        kind: "add",
        leftLine: null,
        leftText: null,
        leftTokens: [],
        rightLine: adds[k].newLine,
        rightText: aTxt,
        rightTokens: [{ text: aTxt, changed: true }],
      });
    }
  }
  return rows;
}

function renderTokenSpans(tokens = [], side = "right") {
  if (!Array.isArray(tokens) || !tokens.length) return " ";
  return tokens.map((tok, idx) =>
    tok.changed
      ? h(
          "mark",
          {
            key: idx,
            "data-word-changed": "true",
            className: side === "left" ? "sciauto-pdiff-word-del" : "sciauto-pdiff-word-add",
          },
          tok.text,
        )
      : h("span", { key: idx }, tok.text),
  );
}

export function FloatingReviewCommentBasket({
  project = "",
  chat = "",
  request = null,
  writable = true,
  onInsertPrompt = null,
  refreshToken = 0,
}) {
  const [items, setItems] = React.useState([]);
  const [expanded, setExpanded] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const [notice, setNotice] = React.useState("");

  React.useEffect(() => {
    if (!project || !chat || typeof request !== "function") return;
    let alive = true;
    request("lab-resources", {
      project,
      op: "r12-comment-manage",
      args: { action: "list", chat },
    })
      .then((res) => {
        if (alive && Array.isArray(res?.items)) {
          setItems(res.items.filter((c) => c.status !== "resolved"));
        }
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [project, chat, request, refreshToken]);

  if (!items.length && !notice) return null;

  async function bundleToPrompt() {
    if (!project || !chat || typeof request !== "function" || busy) return;
    setBusy(true);
    try {
      const openCount = items.filter((c) => c.status === "open").length;
      const res = await request("lab-resources", {
        project,
        op: "r12-comment-manage",
        args: { action: "bundle", chat, includeBundled: openCount === 0 },
      });
      if (res?.prompt) {
        onInsertPrompt?.(res.prompt);
        setNotice(`已汇总 ${res.count || items.length} 条行级批注至输入框`);
      }
    } finally {
      setBusy(false);
    }
  }

  return h(
    "aside",
    { "data-floating-comment-basket": "true", className: "sciauto-pdiff-basket" },
    h(
      "div",
      { className: "sciauto-pdiff-basket-bar" },
      h(
        "button",
        {
          type: "button",
          onClick: () => setExpanded((v) => !v),
          className: "sciauto-pdiff-basket-toggle",
        },
        h(CommentPinSvg, { className: "size-3.5 shrink-0" }),
        h("strong", null, `审阅批注篮 · ${items.length} 条`),
      ),
      writable &&
        items.length > 0 &&
        h(
          Button,
          {
            type: "button",
            size: "sm",
            variant: "default",
            "data-bundle-review-comments": "true",
            disabled: busy,
            onClick: bundleToPrompt,
          },
          h(SendPromptSvg, { className: "size-3.5" }),
          "一键汇总发回修订",
        ),
    ),
    notice && h("p", { role: "status", className: "sciauto-pdiff-basket-note" }, notice),
    expanded &&
      items.length > 0 &&
      h(
        "ul",
        { className: "sciauto-pdiff-basket-list" },
        items.map((c) =>
          h(
            "li",
            { key: c.id, className: "sciauto-pdiff-basket-item" },
            h("code", { className: "sciauto-pdiff-loc" }, `${c.targetPath || "file"}${c.anchor?.line ? `:L${c.anchor.line}` : ""}`),
            h("span", { className: "truncate" }, c.body),
          ),
        ),
      ),
  );
}

function checkedComment(comment, path, body, anchor) {
  if (!comment?.id || comment.targetPath !== path || comment.body !== body)
    throw Error("未收到匹配的批注，请刷新后核对");
  if (anchor.event && ["event","sourceSha","line","side"].some(k=>comment.anchor?.[k]!==anchor[k]))
    throw Error("批注定位与当前提议不符，请刷新核对");
  return comment;
}

export function PierreSplitDiffReviewer({
  project = "",
  chat = "",
  eventId = "",
  sourceSha = "",
  filePath = "变更文件",
  hunks = [],
  selectedIds = null,
  onToggleHunk = null,
  completed = false,
  sourceSide = completed ? "final" : "proposal",
  writable = true,
  defaultLayout = "split",
  request = null,
  onInsertPrompt = null,
  onCommentSaved = null,
  showBasket = true,
}) {
  const [layout, setLayout] = React.useState(defaultLayout === "unified" ? "unified" : "split");
  const [commentPin, setCommentPin] = React.useState(null); // { hunkId, line, side, quote }
  const [commentBody, setCommentBody] = React.useState("");
  const [savingComment, setSavingComment] = React.useState(false);
  const [commentError, setCommentError] = React.useState("");
  const commentLock = React.useRef(false);
  const [basketPulse, setBasketPulse] = React.useState(0);

  const validHunks = Array.isArray(hunks) ? hunks : [];
  if (!validHunks.length) return null;

  const chosen = selectedIds ? new Set(selectedIds) : null;
  const totalAdded = validHunks.reduce((acc, hk) => acc + (Number(hk.added) || 0), 0);
  const totalRemoved = validHunks.reduce((acc, hk) => acc + (Number(hk.removed) || 0), 0);

  async function submitLineComment(ev) {
    ev?.preventDefault?.();
    if (!writable || !commentPin || !commentBody.trim() || !project || !chat || !request || commentLock.current) return;
    const anchor = {event:eventId || undefined,hunkId:commentPin.hunkId,side:sourceSide,
      line:commentPin.line,sourceSha:sourceSha || undefined};
    commentLock.current = true;
    setCommentError("");
    setSavingComment(true);
    try {
      const res = await request("lab-resources", {
        project,
        op: "r12-comment-manage",
        args: {
          action: "add",
          chat,
          targetPath: filePath,
          modality: /\.(tex|typ)$/i.test(filePath) ? "manuscript_tex" : "code_hunk",
          anchor,
          quote: commentPin.quote || "",
          body: commentBody.trim(),
          severity: "major",
        },
      });
      const saved = checkedComment(res?.comment,filePath,commentBody.trim(),anchor);
      setCommentBody("");
      setCommentPin(null);
      setBasketPulse((n) => n + 1);
      onCommentSaved?.(saved);
      if (typeof window !== "undefined") {
        window.dispatchEvent(new CustomEvent("sciauto-context-updated"));
      }
    } catch (error) {
      setCommentError(error.message || "保存批注失败");
    } finally {
      commentLock.current = false;
      setSavingComment(false);
    }
  }

  function renderInlineLineCommentForm() {
    if (!commentPin || !writable) return null;
    return h(
      "form",
      {
        "data-inline-line-comment-form": "true",
        onSubmit: submitLineComment,
        className: "sciauto-pdiff-cmt-form",
      },
      h("code", { className: "sciauto-pdiff-loc" }, `${filePath}:L${commentPin.line}`),
      commentError && h("span",{role:"alert"},commentError),
      h("input", {
        "data-line-comment-input": "true",disabled:savingComment,
        "aria-label": `针对 ${filePath} 第 ${commentPin.line} 行添加批注`,
        value: commentBody,
        onChange: (e) => setCommentBody(e.target.value),
        placeholder: "输入此行审阅意见，保存后汇入审阅批注篮…",
        className: "sciauto-pdiff-cmt-input",
      }),
      h(
        Button,
        {
          type: "submit",
          size: "sm",
          variant: "secondary",
          "data-line-comment-submit": "true",
          disabled: savingComment || !commentBody.trim(),
          onClick: (ev) => {
            ev?.preventDefault?.();
            submitLineComment(ev);
          },
        },
        "加入批注篮",
      ),
      h(
        Button,
        {
          type: "button",
          size: "sm",
          variant: "ghost",
          disabled:savingComment,onClick: () => {setCommentPin(null);setCommentError("");setCommentBody("");},
        },
        "取消",
      ),
    );
  }

  return h(
    "section",
    {
      "data-pierre-split-diff": "true",
      "data-diff-layout": layout,
      className: "sciauto-pdiff-root",
    },
    h(
      "header",
      { className: "sciauto-pdiff-head" },
      h(
        "div",
        { className: "sciauto-pdiff-file-meta" },
        h(DiffSvg, { className: "size-3.5 shrink-0" }),
        h("code", { className: "sciauto-pdiff-path truncate" }, filePath),
        totalAdded > 0 && h("span", { className: "sciauto-pdiff-stat-add" }, `+${totalAdded}`),
        totalRemoved > 0 && h("span", { className: "sciauto-pdiff-stat-del" }, `-${totalRemoved}`),
      ),
      h(
        "div",
        { className: "sciauto-pdiff-toggle-group" },
        [
          ["split", "并排双栏"],
          ["unified", "统一单栏"],
        ].map(([modeId, lbl]) =>
          h(
            "button",
            {
              key: modeId,
              type: "button",
              "data-diff-view-toggle": modeId,
              "data-active": String(layout === modeId),
              onClick: () => setLayout(modeId),
              className: "sciauto-pdiff-toggle-btn",
            },
            modeId === "split" && h(ColumnsSvg, { className: "size-3" }),
            lbl,
          ),
        ),
      ),
    ),
    validHunks.map((hk, hIdx) => {
      const hid = hk.id || `hunk_${hIdx}`;
      const accepted = chosen ? chosen.has(hid) : true;
      const splitRows = computeSplitHunkRows(hk);
      return h(
        "div",
        {
          key: hid,
          "data-hunk-id": hid,
          className: "sciauto-pdiff-hunk",
        },
        h(
          "div",
          { className: "sciauto-pdiff-hunk-bar" },
          h("code", { className: "sciauto-pdiff-hunk-hdr" }, `${hk.header || "@@"} (+${hk.added ?? 0} / -${hk.removed ?? 0})`),
          h(
            "div",
            { className: "sciauto-pdiff-hunk-actions" },
            onToggleHunk
              ? h(
                  Button,
                  {
                    type: "button",
                    size: "sm",
                    variant: accepted ? "secondary" : "outline",
                    "data-hunk-accept-toggle": hid,
                    "aria-label": "接受此差异块",
                    onClick: () => onToggleHunk(hid, !accepted),
                  },
                  h(accepted ? HunkCheckSvg : HunkRejectSvg, { className: "size-3" }),
                  accepted ? "已采纳此块" : "已跳过此块",
                )
              : completed
                ? h("span", { className: "sciauto-pdiff-loc" }, accepted ? "已写入" : "已跳过")
                : null,
          ),
        ),
        layout === "split"
          ? h(
              "div",
              { className: "sciauto-pdiff-table" },
              splitRows.map((sr, rIdx) => {
                const targetLine = sr.rightLine;
                const rowPinned = commentPin && commentPin.hunkId === hid && commentPin.line === targetLine;
                return h(
                  React.Fragment,
                  { key: `${hid}-s-${rIdx}` },
                  h(
                    "div",
                    { "data-split-row-kind": sr.kind, className: "sciauto-pdiff-split-grid" },
                    /* Left (Before) Column */
                    h(
                      "div",
                      {
                        className: `sciauto-pdiff-cell ${sr.kind === "del" || sr.kind === "pair" ? "sciauto-pdiff-bg-del" : sr.leftLine == null ? "sciauto-pdiff-bg-empty" : ""}`,
                      },
                      h("span", { className: "sciauto-pdiff-ln" }, sr.leftLine != null ? String(sr.leftLine) : ""),
                      h(
                        "span",
                        { className: "sciauto-pdiff-code" },
                        sr.leftText == null ? " " : renderTokenSpans(sr.leftTokens, "left"),
                      ),
                    ),
                    /* Right (After) Column with Codex '+' Gutter Trigger */
                    h(
                      "div",
                      {
                        className: `sciauto-pdiff-cell ${sr.kind === "add" || sr.kind === "pair" ? "sciauto-pdiff-bg-add" : sr.rightLine == null ? "sciauto-pdiff-bg-empty" : ""}`,
                      },
                      h(
                        "span",
                        { className: "sciauto-pdiff-ln sciauto-pdiff-ln-interactive" },
                        h("span", null, sr.rightLine != null ? String(sr.rightLine) : ""),
                        targetLine != null && writable &&
                          project &&
                          chat &&
                          request &&
                          h(
                            "button",
                            {
                              type: "button",
                              "data-line-comment-plus": String(targetLine),
                              "aria-label": `在第 ${targetLine} 行添加审阅批注`,
                              title: `点击添加第 ${targetLine} 行审阅批注`,
                              onClick: () =>
                                setCommentPin({
                                  hunkId: hid,
                                  line: targetLine,
                                  side: sourceSide,
                                  quote: sr.rightText ?? sr.leftText ?? "",
                                }),
                              className: "sciauto-pdiff-plus-btn",
                            },
                            "+",
                          ),
                      ),
                      h(
                        "span",
                        { className: "sciauto-pdiff-code" },
                        sr.rightText == null ? " " : renderTokenSpans(sr.rightTokens, "right"),
                      ),
                    ),
                  ),
                  rowPinned && renderInlineLineCommentForm(),
                );
              }),
            )
          : h(
              "div",
              { className: "sciauto-pdiff-table" },
              splitRows.flatMap((sr, rIdx) => {
                const uRows = [];
                if (sr.kind === "ctx") {
                  uRows.push({
                    key: `ctx-${rIdx}`,
                    tone: "ctx",
                    oldLn: sr.leftLine,
                    newLn: sr.rightLine,
                    prefix: " ",
                    tokens: sr.rightTokens,
                    side: "right",
                    quote: sr.rightText,
                  });
                } else {
                  if (sr.leftText != null) {
                    uRows.push({
                      key: `del-${rIdx}`,
                      tone: "del",
                      oldLn: sr.leftLine,
                      newLn: null,
                      prefix: "-",
                      tokens: sr.leftTokens,
                      side: "left",
                      quote: sr.leftText,
                    });
                  }
                  if (sr.rightText != null) {
                    uRows.push({
                      key: `add-${rIdx}`,
                      tone: "add",
                      oldLn: null,
                      newLn: sr.rightLine,
                      prefix: "+",
                      tokens: sr.rightTokens,
                      side: "right",
                      quote: sr.rightText,
                    });
                  }
                }
                return uRows.map((ur) => {
                  const targetLine = ur.newLn;
                  const rowPinned = commentPin && commentPin.hunkId === hid && commentPin.line === targetLine && commentPin.key === ur.key;
                  return h(
                    React.Fragment,
                    { key: `${hid}-u-${ur.key}` },
                    h(
                      "div",
                      {
                        className: `sciauto-pdiff-unified-row ${ur.tone === "add" ? "sciauto-pdiff-bg-add" : ur.tone === "del" ? "sciauto-pdiff-bg-del" : ""}`,
                      },
                      h("span", { className: "sciauto-pdiff-ln" }, ur.oldLn != null ? String(ur.oldLn) : ""),
                      h(
                        "span",
                        { className: "sciauto-pdiff-ln sciauto-pdiff-ln-interactive" },
                        h("span", null, ur.newLn != null ? String(ur.newLn) : ""),
                        targetLine != null && writable &&
                          project &&
                          chat &&
                          request &&
                          h(
                            "button",
                            {
                              type: "button",
                              "data-line-comment-plus": String(targetLine),
                              "aria-label": `在第 ${targetLine} 行添加审阅批注`,
                              onClick: () =>
                                setCommentPin({
                                  key: ur.key,
                                  hunkId: hid,
                                  line: targetLine,
                                  side: sourceSide,
                                  quote: ur.quote || "",
                                }),
                              className: "sciauto-pdiff-plus-btn",
                            },
                            "+",
                          ),
                      ),
                      h("span", { className: "sciauto-pdiff-sign" }, ur.prefix),
                      h("span", { className: "sciauto-pdiff-code" }, renderTokenSpans(ur.tokens, ur.side)),
                    ),
                    rowPinned && renderInlineLineCommentForm(),
                  );
                });
              }),
            ),
      );
    }),
    showBasket && project &&
      chat &&
      request &&
      h(FloatingReviewCommentBasket, {
        project,
        chat,
        request,
        writable,
        onInsertPrompt,
        refreshToken: basketPulse,
      }),
  );
}

function buildExcludedRanges(skipped) {
  const ranges = [];
  for (const index of [...skipped].sort((a,b)=>a-b)) {
    const last = ranges.at(-1);
    if (last && last[1]+1===index) last[1] = index;
    else ranges.push([index,index]);
  }
  return ranges;
}

export function reviewKey(project,chat,row) {
  return JSON.stringify([project,chat,row.id,row.path,row.status,row.oldsha,row.newsha]);
}

function checkCursor({page,row,column,count,next}) {
  if (!Number.isSafeInteger(count) || count<0 || page>=Math.max(count,1)) return false;
  if (next===null) return page===Math.max(count-1,0);
  if (!Array.isArray(next) || next.length!==3 || !next.every(n=>Number.isSafeInteger(n) && n>=0)) return false;
  const [p,r,c]=next;
  if (p===page) return r>row || (r===row && c>column);
  return p===page+1 && p<count && !r && !c;
}

function checkReviewPage(data,file,cursor) {
  if (!data || data.path!==file.path || !data.baseSha || !data.proposedSha ||
      typeof data.baseSha!=="string" || typeof data.proposedSha!=="string")
    throw Error("无法核对差异来源，请刷新文件列表");
  if ((file.oldsha && file.oldsha!==data.baseSha) ||
      (file.status==="pending" && file.newsha && file.newsha!==data.proposedSha))
    throw Error("文件版本已改变，请刷新");
  if (data.page!==cursor[0] || data.row!==cursor[1] || data.column!==cursor[2] || !checkCursor(data))
    throw Error("差异分页不一致，请重新读取");
  if (!Array.isArray(data.hunks) || data.hunks.length!==(data.count ? 1 : 0))
    throw Error("未收到完整的差异页");
  if (data.count) checkHunk(data.hunks[0],data.page);
}

function checkHunk(hunk,page) {
  if (!hunk?.id || hunk.index!==page || !Array.isArray(hunk.lines) || !hunk.lines.length ||
      hunk.lines.some(line=>!["ctx","add","del"].includes(line?.type) || typeof line.text!=="string"))
    throw Error("差异块内容无效");
}

// The server pages within a single hunk, including continuations of long lines.
// Retain cursor history rather than buffering the full file in the renderer.
function useReviewPages({project,chat,row,request}) {
  const [history,setHistory]=React.useState([[0,0,0]]);
  const cursor=history.at(-1);
  const [state,set]=React.useState({});
  const [attempt,retry]=React.useState(0);
  const original=React.useRef(null);
  const [complete,finish]=React.useState(false);
  React.useEffect(()=>{
    const owner=new AbortController(), {signal}=owner;
    const [page,offset,column]=cursor;
    async function load(){
      try {
        const data=await request("lab-resources",{project,op:"r12-hunk-diff",
          args:{chat,event:row.id,page,row:offset,column}},signal);
        if(signal.aborted)return;
        checkReviewPage(data,row,cursor);
        const fingerprint=JSON.stringify([data.baseSha,data.proposedSha,data.count]);
        if(original.current && fingerprint!==original.current)throw Error("差异版本已改变，请刷新");
        original.current=fingerprint;
        if(!data.next)finish(true);
        set({cursor,data});
      } catch(error) {
        if (!signal.aborted) set({cursor,error:error.message || "无法读取文件变更"});
      }
    }
    load();
    return ()=>owner.abort();
  },[project,chat,row.id,cursor,attempt,request]);
  const current=state.cursor===cursor ? state : {};
  function navigate(back) {
    const next=current.data?.next;
    if (back && history.length>1) setHistory(history.slice(0,-1));
    if (!back && next) setHistory([...history,next]);
  }
  return {...current,complete,canBack:history.length>1,navigate,
    retry:()=>{set({});retry(n=>n+1);}};
}

function confirmedWrite(receipt,row,whole) {
  if (receipt?.status!=="done") return false;
  if (whole) return receipt.id===row.id && receipt.path===row.path &&
    receipt.oldsha===row.oldsha && receipt.newsha===row.newsha;
  return receipt.event===row.id && receipt.remainingHunks===0 && !!receipt.checkpointId;
}

function useReviewWrite({project,chat,row,writable,request,refresh}) {
  const lock=React.useRef(false), owner=React.useRef(null);
  const [state,set]=React.useState({});
  React.useLayoutEffect(()=>{
    const controller=new AbortController();
    owner.current=controller;
    return ()=>controller.abort();
  },[]);
  const pending=writable && row.status==="pending" && !state.receipt;
  async function sync(receipt, signal) {
    if (signal.aborted) return;
    set({receipt,busy:true});
    try {
      await refresh?.(receipt);
      if (!signal.aborted) set({receipt});
    } catch(err) {
      if (!signal.aborted) set({receipt,error:"已完成审阅，刷新失败 · "+err.message});
    }
  }
  async function write(decision) {
    if (!pending || lock.current || !row.id || !project || !chat) return;
    const {signal}=owner.current;
    if (signal.aborted) return;
    lock.current=true;
    set({busy:true});
    try {
      const event=row.id;
      const receipt=decision ?
        await request("lab-resources",{project,op:"r12-hunk-apply",args:{chat,event,...decision,finishReview:true}},signal):
        await request("edit-apply",{project,chat,event},signal);
      if (!confirmedWrite(receipt,row,!decision)) throw Error("无法确认文件写入结果，请刷新核对");
      await sync(receipt,signal);
    } catch(err) {
      if (!signal.aborted) set({error:err.message || "未能确认写入，请刷新核对"});
      lock.current=false;
    }
  }
  return {...state,pending,write,reload:()=>sync(state.receipt,owner.current.signal)};
}

export function useFileReview(props) {
  const pages=useReviewPages(props), operation=useReviewWrite(props);
  const [skipped,skip]=React.useState([]);
  const {data}=pages;
  const active=operation.pending && !operation.busy;
  function toggle(id,checked) {
    if (!active || data?.hunks[0]?.id!==id) return;
    skip(old=>checked ? old.filter(i=>i!==data.page) : [...new Set([...old,data.page])]);
  }
  function apply(rejectAll) {
    if (!active || !data?.count || (!rejectAll && !pages.complete)) return;
    const excludedRanges=rejectAll ? [[0,data.count-1]] : buildExcludedRanges(skipped);
    return operation.write({baseSha:data.baseSha,proposedSha:data.proposedSha,excludedRanges});
  }
  return {pages,operation,skipped,apply,toggle:active?toggle:null};
}

function reviewButton(label,onClick,disabled,attrs={}) {
  return h(Button,{type:"button",size:"sm",variant:"outline",disabled:!!disabled,
    onClick:()=>{if(!disabled)onClick();},...attrs},label);
}

export function ReviewNotice({operation}) {
  if (operation.error) return h("p",{role:"alert",className:"text-xs text-destructive"},
    operation.error,operation.receipt && reviewButton("重试刷新",operation.reload,operation.busy));
  if (operation.receipt) return h("p",{role:"status"},"文件审阅已完成");
  return null;
}

function ReviewDecisions({event,review,legacy}) {
  const {pages,operation,apply,skipped}=review;
  const {count}=pages.data;
  const selected=count-skipped.length;
  return h("div",{className:"flex flex-wrap items-center gap-1.5 text-xs"},
    h("span",{className:"text-muted-foreground"},pages.complete ?
      "已勾选 "+selected+" / "+count+" 块" : "看完所有差异页后即可确认所选块"),
    reviewButton(legacy?"确认所选块":"采纳所选块 ("+selected+"/"+count+")",()=>apply(false),
      operation.busy || !pages.complete,{"data-apply-selected-hunks":event,variant:"default"}),
    reviewButton("全部回退",()=>apply(true),operation.busy,{"data-revert-all-hunks":event,
      title:"拒绝本文件全部 "+count+" 个差异块，保留原文件"}));
}

export function ReviewHunks({row,review,legacy=false,...props}) {
  const {pages,operation,skipped,toggle}=review;
  const {data,error,navigate}=pages;
  if (error) return h("p",{role:"alert"},error,reviewButton("重试",pages.retry));
  if (!data) return h("p",{role:"status"},"正在读取文件变更…");
  if (!data.count) return h("p",null,"没有可审阅的差异块");
  if (operation.receipt) return null;
  const done=row.status==="done", hk=data.hunks[0];
  const selected=done ? hk.accepted!==false : !skipped.includes(hk.index);
  return h(React.Fragment,null,
    h("nav",{"aria-label":"差异分页",className:"flex flex-wrap items-center gap-1.5 text-xs"},
      reviewButton("上一页",()=>navigate(true),!pages.canBack || operation.busy),
      h("span",null,"差异块 "+(data.page+1)+" / "+data.count,(data.row || data.column) ? " · 续页":""),
      reviewButton("下一页",()=>navigate(false),!data.next || operation.busy)),
    operation.pending && h(ReviewDecisions,{event:row.id,review,legacy}),
    h(PierreSplitDiffReviewer,{...props,eventId:row.id,sourceSha:data.proposedSha,
      sourceSide:"proposal",filePath:row.path,hunks:data.hunks,selectedIds:selected?[hk.id]:[],
      onToggleHunk:toggle,completed:done,writable:props.writable && !operation.busy}));
}

function ChangeReview(props) {
  const review=useFileReview(props);
  const {row}=props;
  return h("div",{className:"space-y-1.5"},
    h("strong",{className:"text-xs"},row.path,
      row.status==="conflict"?" · 版本冲突，未写入":row.status==="done"?" · 原提议及写入结果":""),
    h(ReviewNotice,{operation:review.operation}),
    h(ReviewHunks,{...props,review}));
}

function lineTotal(rows,field,fallback) {
  let count=0;
  for (const row of rows) {
    const n=row[field] ?? row[fallback];
    if (Number.isSafeInteger(n) && n>=0) count+=n;
    else if (Array.isArray(row.hunks)) count+=row.hunks.reduce((s,hk)=>s+(Number(hk[field])||0),0);
  }
  return count;
}

export function OpenSessionChangesSummaryBar({
  project,chat,fileChanges,writable=true,request,onInsertPrompt,onOpenRewind,onApplied,
}) {
  const [expanded,setExpanded]=React.useState(null);
  const [pulse,update]=React.useState(0);
  const rows=Array.isArray(fileChanges)?fileChanges:[];
  if (!rows.length) return null;
  const totalAdd=lineTotal(rows,"added","diffAdd"),totalDel=lineTotal(rows,"removed","diffDel");
  return h(
    "section",
    { "data-session-changes-summary": "true", className: "sciauto-pdiff-summary-bar" },
    h(
      "div",
      { className: "sciauto-pdiff-summary-top" },
      h(
        "div",
        { className: "sciauto-pdiff-file-meta" },
        h(DiffSvg, { className: "size-3.5 shrink-0" }),
        h("strong", null, `本会话共 ${rows.length} 处文件变更`),
        totalAdd > 0 && h("span", { className: "sciauto-pdiff-stat-add" }, `+${totalAdd}`),
        totalDel > 0 && h("span", { className: "sciauto-pdiff-stat-del" }, `-${totalDel}`),
        rows.slice(0, 3).map((r, idx) =>
          h("code", { key: r.path || idx, className: "sciauto-pdiff-loc truncate" }, r.path || "文件"),
        ),
      ),
      h(
        "div",
        { className: "sciauto-pdiff-hunk-actions" },
        onOpenRewind &&
          h(
            Button,
            {
              type: "button",
              size: "sm",
              variant: "outline",
              "data-quick-cas-rewind": "true",
              onClick: onOpenRewind,
            },
            h(RewindSvg, { className: "size-3" }),
            "快照回退",
          ),
        h(
          Button,
          {
            type: "button",
            size: "sm",
            variant: "secondary",
            onClick: () => setExpanded((v) => !v),
          },
          expanded ? "收起审阅" : "双栏审阅",
        ),
      ),
    ),
    expanded!==null && h("div",{className:"sciauto-pdiff-summary-list",hidden:!expanded,
      style:{display:expanded?"":"none"}},
      rows.map(row=>h(ChangeReview,{key:reviewKey(project,chat,row),project,chat,row,
        writable,request,onInsertPrompt,refresh:onApplied,showBasket:false,onCommentSaved:()=>update(n=>n+1)})),
      h(FloatingReviewCommentBasket,{key:JSON.stringify([project,chat]),project,chat,request,writable,onInsertPrompt,refreshToken:pulse})),
  );
}
