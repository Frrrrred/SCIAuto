// Dedicated First-Class Images & Vectors Studio (/images) + Real Pointer Drag-Box SVG Panel Redraw Engine.
// Zero hardcoded fake figures, zero static box coordinates.
import { n as react } from "./sciauto-jsx-runtime.js";
import { AccessibleTabs, WorkspaceHeader } from "../components/tabs.js";
import { t as Button } from "./sciauto-button-primitive.js";
import {
  ChartSvg,
  CropBoxSvg,
  SparklesSvg,
  PlusSvg,
  CloseXSvg,
  SlidersSvg,
  PlaySvg,
  SendPromptSvg,
  AttachPaperclipSvg,
  CodeSvg,
} from "./sciauto-icons.js";
import { makeIntent } from "../api/rpc-client.js";
import { usePreviewJob } from "../components/pdf-preview.js";
import { DownloadPanel } from "../components/project-downloads.js";
import { figureContent, FigureExport, PlotOutput, useFigureDetail, usePlot } from "./figure-io.js";
import { DataPlot, ChartSource } from "./data-plot.js";
import { ModalDialog } from "../components/modal-dialog.js";
import { EmptyStateGraphic } from "../components/visual-graphics.js";
import * as _studioPrim from "../../ui/studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;

const React = react(),
  h = React.createElement;

const REDRAW_TARGETS = [
  ["region", "面板区域", "按住鼠标拖框圈选子图面板或局部区域"],
  ["axis", "坐标轴标题", "按住鼠标拖框圈住需要修改的横轴或纵轴标题"],
  ["legend", "图例条目", "按住鼠标拖框圈住图例区域"],
  ["curve", "数据曲线", "按住鼠标拖框圈住目标曲线线段或误差棒"],
];

const ASPECT_RATIOS = [
  ["auto", "自动"],
  ["1:1", "1:1"],
  ["16:9", "16:9"],
  ["9:16", "9:16"],
];

const QUALITY_TIERS = [
  ["high", "高清 High"],
  ["medium", "均衡 Medium"],
  ["low", "快速 Low"],
  ["auto", "自动 Auto"],
];

const VECTOR_STARTERS = [
  ["实验流程", "绘制单细胞转录组实验技术路线：组织解离与质控 → 文库构建与测序 → 降维聚类注释 → 差异通路富集验证"],
  ["机制通路", "绘制纳米递送体系跨膜释放、激活下游免疫信号通路并诱导肿瘤细胞凋亡的科研机制示意图"],
  ["算法架构", "绘制多模态预训练编码器、交叉注意力融合模块与可解释性预测头的深度学习架构框图"],
];

function pickImageModelSlug(cand) {
  const list = Array.isArray(cand?.models) ? cand.models : [];
  const img = list.find((m) => /image|flux|dall|sdxl|kolors|cogview/i.test(String(m?.slug || "")));
  return img?.slug || "";
}

function parseSvgViewBox(svgText = "") {
  const m = String(svgText || "").match(/viewBox\s*=\s*["']\s*([-\d.]+)[,\s]+([-\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)\s*["']/i);
  if (m) {
    const minX = Number(m[1]),
      minY = Number(m[2]),
      width = Number(m[3]),
      height = Number(m[4]);
    if (width > 0 && height > 0) return { minX, minY, width, height };
  }
  const wMatch = String(svgText || "").match(/\bwidth\s*=\s*["']([\d.]+)/i);
  const hMatch = String(svgText || "").match(/\bheight\s*=\s*["']([\d.]+)/i);
  const w = Number(wMatch?.[1]) || 400;
  const hPx = Number(hMatch?.[1]) || 300;
  return { minX: 0, minY: 0, width: w, height: hPx };
}

function mapPointerToViewBox(canvasEl, event, viewBox) {
  const rect = canvasEl?.getBoundingClientRect?.() || { left: 0, top: 0, width: viewBox.width, height: viewBox.height };
  const safeW = rect.width > 0 ? rect.width : viewBox.width;
  const safeH = rect.height > 0 ? rect.height : viewBox.height;
  const relX = Math.max(0, Math.min(safeW, (Number(event.clientX) || 0) - (rect.left || 0)));
  const relY = Math.max(0, Math.min(safeH, (Number(event.clientY) || 0) - (rect.top || 0)));
  return {
    x: Math.round((viewBox.minX + (relX / safeW) * viewBox.width) * 100) / 100,
    y: Math.round((viewBox.minY + (relY / safeH) * viewBox.height) * 100) / 100,
  };
}

function escapeSvgXml(text = "") {
  return String(text || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export function applyLocalVectorRegionRevision(svgText, box, targetKind, noteText) {
  const src = String(svgText || "").trim();
  if (!src || !/<\/svg>\s*$/i.test(src)) return src;
  const cleanNote = String(noteText || "").trim().slice(0, 120);
  if (!cleanNote) return src;

  let replacedInBox = false;
  const xMin=box.x, xMax=xMin+box.width, yMin=box.y, yMax=yMin+box.height;

  const updated = src.replace(/<text\b([^>]*)>([\s\S]*?)<\/text>/gi, (full, attrs, inner) => {
    if (replacedInBox) return full;
    const xm = attrs.match(/\bx\s*=\s*["']([-\d.]+)["']/i);
    const ym = attrs.match(/\by\s*=\s*["']([-\d.]+)["']/i);
    if (!xm || !ym) return full;
    const tx = Number(xm[1]),
      ty = Number(ym[1]);
    if (tx >= xMin && tx <= xMax && ty >= yMin && ty <= yMax) {
      replacedInBox = true;
      return `<text${attrs}>${escapeSvgXml(cleanNote)}</text>`;
    }
    return full;
  });
  if (replacedInBox) return updated;

  const strokeColor = targetKind === "curve" ? "#38bdf8" : targetKind === "axis" ? "#f59e0b" : "#a78bfa";
  const labelY = Math.max(14, Math.round((box.y + Math.min(18, box.height * 0.5)) * 10) / 10);
  const labelX = Math.round((box.x + 8) * 10) / 10;
  const overlay =
    `  <g id="sciauto-redraw-${Math.round(box.x)}-${Math.round(box.y)}">\n` +
    `    <rect x="${box.x}" y="${box.y}" width="${box.width}" height="${box.height}" rx="6" fill="none" stroke="${strokeColor}" stroke-width="1.6" stroke-dasharray="5,3"/>\n` +
    `    <text x="${labelX}" y="${labelY}" fill="${strokeColor}" font-family="sans-serif" font-size="11">${escapeSvgXml(cleanNote)}</text>\n` +
    `  </g>\n`;
  return src.replace(/<\/svg>\s*$/i, `${overlay}</svg>\n`);
}

export async function refreshMemberAfterSave(pid, item, request) {
  if (!pid || !item?.path || !request) return item;
  try {
    const slashIdx = item.path.lastIndexOf("/");
    const parentDir = slashIdx >= 0 ? item.path.slice(0, slashIdx) : "";
    const res = await request("members", { project: pid, path: parentDir });
    const items = Array.isArray(res?.items) ? res.items : [];
    const found = items.find((it) => (it.path || (parentDir ? `${parentDir}/${it.name}` : it.name)) === item.path);
    return found ? { ...found, path: item.path } : item;
  } catch {
    return item;
  }
}

export async function discoverProjectDiskFigures(pid, request, onFailure = () => {}) {
  if (!pid || !request) return [];
  const found = [];
  try {
    const rootRes = await request("members", { project: pid, path: "" });
    const rootItems = Array.isArray(rootRes?.items) ? rootRes.items : [];
    for (const it of rootItems) {
      const isDir = it.kind === "directory" || it.isDir || it.directory;
      if (isDir && /^(figures|images|plots|figs)$/i.test(it.name)) {
        const sub = await request("members", { project: pid, path: it.name }).catch(onFailure);
        for (const child of Array.isArray(sub?.items) ? sub.items : []) {
          if (/\.(svg|png|jpg|jpeg|webp)$/i.test(child.name)) {
            found.push({ ...child, path: child.path || `${it.name}/${child.name}` });
          }
        }
      } else if (!isDir && /\.(svg|png|jpg|jpeg|webp)$/i.test(it.name)) {
        found.push({ ...it, path: it.path || it.name });
      }
    }
  } catch {
    onFailure();
    return [];
  }
  return found;
}

function normalizeBox(a, b) {
  return {
    x: Math.round(Math.min(a.x, b.x) * 100) / 100,
    y: Math.round(Math.min(a.y, b.y) * 100) / 100,
    width: Math.round(Math.abs(b.x - a.x) * 100) / 100,
    height: Math.round(Math.abs(b.y - a.y) * 100) / 100,
  };
}

const fields={
  region:[["scale","纵轴刻度"],["layout","布局"]],
  axis:[["label","标题"],["size","字号"],["style","字形"]],
  legend:[["label","图例文字"],["position","位置"]],
  curve:[["line","线型"],["color","颜色"],["marker","标记"]],
};

function segmentInBox(a,b,box) {
  let lo=0,hi=1;
  for (const [i,key,size] of [[0,"x","width"],[1,"y","height"]]) {
    const start=box[key],end=start+box[size],d=b[i]-a[i];
    if (!d) {
      if (a[i]<start || a[i]>end) return false;
      continue;
    }
    const left=(start-a[i])/d,right=(end-a[i])/d;
    lo=Math.max(lo,Math.min(left,right));
    hi=Math.min(hi,Math.max(left,right));
  }
  return lo<=hi;
}

function panelSelection(record,kind,box,field,text) {
  if (!record?.codeChat) return {target:kind,note:text};
  const targets=kind==="region"?record.regionBounds:record[kind+"Targets"];
  const hits=Object.entries(targets || {}).filter(([,location])=>{
    if (kind==="region") return Math.max(location[0],box.x)<Math.min(location[1],box.x+box.width);
    if (kind==="curve") return location.slice(1).some((pt,i)=>segmentInBox(location[i],pt,box));
    return segmentInBox(location,location,box);
  });
  if (hits.length!==1) throw Error("请仅框选一个对应类型的目标。");
  return {target:hits[0][0],note:{field:field || fields[kind][0][0],text}};
}

async function saveDiskFigure(project,item,base,svg,send) {
  const saved=await send("host-edit-save",{project,item,base,content:svg,intent:makeIntent()});
  if (saved?.status!=="done" || saved.path!==item.path || saved.oldsha!==base || !saved.newsha)
    throw Error("图件保存回执不符，请刷新图库后核对。");
  const diskItem=await refreshMemberAfterSave(project,item,send);
  return {svg,version:saved.newsha,sha:saved.newsha,diskItem};
}

export function InteractiveSvgRedrawStage({
  record,
  project,
  session,
  figureItem,
  svgText = "",
  imageSrc = "",
  version = "",
  writable = true,
  request,
  onRedrawn,
  onInsertPrompt,
  editor,
  zoom,
}) {
  const [targetKind, setTargetKind] = useDraft(editor,"target","region");
  const [liveBox, setLiveBox] = React.useState(null);
  const [selectedBox, setSelectedBox] = useDraft(editor,"box",null);
  const [note, setNote] = useDraft(editor,"note","");
  const [busy, setBusy] = React.useState(false);
  const [feedback, setFeedback] = React.useState(null);
  const canvasRef = React.useRef(null);
  const dragStartRef = React.useRef(null);

  const viewBox = React.useMemo(() => parseSvgViewBox(svgText), [svgText]);
  const pid = project?.id || "";
  const cid = session?.id || "";
  const activeBox = liveBox || selectedBox;
  const targetMeta = REDRAW_TARGETS.find(([k]) => k === targetKind) || REDRAW_TARGETS[0];

  React.useEffect(() => {
    if (editor) return;
    setNote("");
    setSelectedBox(null);
    setLiveBox(null);
    dragStartRef.current = null;
    setFeedback(null);
  }, [figureItem?.id, version]);

  const job=usePreviewJob(request);
  const [field,setField]=useDraft(editor,"field","");
  const panel=!!record?.codeChat;
  const local=figureItem?.isDiskSvg || record?.scienceChat;
  React.useLayoutEffect(()=>{
    job.cancel();
    setBusy(false);
  },[pid,cid,figureItem?.id,version,writable]);

  function submitRedraw(e,writeLabel=false) {
    e?.preventDefault?.();
    const text=note.trim();
    if (!text || busy || !writable || !figureItem) return;
    if (!svgText || (!cid && !local && !panel && !writeLabel)) {
      if (!onInsertPrompt) return setFeedback({tone:"error",text:"请先打开会话。"});
      onInsertPrompt("请按批注修订图表 "+figureItem.id+" · "+text);
      setNote("");
      return;
    }
    if (!selectedBox) return setFeedback({tone:"error",text:"请先拖框选择图件区域。"});
    if (!pid || !request || !version) return setFeedback({tone:"error",text:"请先刷新图件版本。"});
    return job.run(async (send,signal)=>{
      setBusy(true);
      setFeedback(null);
      const image=figureItem.id;
      let result;
      if (local || writeLabel) {
        const svg=applyLocalVectorRegionRevision(svgText,selectedBox,targetKind,text);
        if (svg===svgText) throw Error("没有可保存的 SVG 修改");
        result=figureItem.isDiskSvg ? await saveDiskFigure(pid,figureItem.diskItem,version,svg,send)
          : await send("save-vector",{project:pid,image,version,svg});
      } else {
        const selection=panelSelection(record,targetKind,selectedBox,field,text);
        result=await send("panel-redraw",{project:pid,chat:record?.codeChat || cid,image,version,
          ...selection,box:selectedBox,intent:makeIntent()});
      }
      signal.throwIfAborted();
      if (result?.ok===false || !result?.svg || !result.version || result.version===version ||
          (result.id && result.id!==image)) throw Error("图件重绘回执不符，请刷新后核对。");
      setNote("");
      setBusy(false);
      setFeedback({tone:"ok",text:local || writeLabel ? "SVG 批注已保存" : "局部重绘已保存"});
      onRedrawn?.(result);
    },err=>{
      setBusy(false);
      setFeedback({tone:"error",text:err.message || "重绘失败"});
    });
  }

  const displaySrc = imageSrc || (svgText ? `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svgText)}` : "");

  return h(
    "div",
    { className: "sciauto-figure-stage space-y-2.5 text-xs" },
    svgText &&
      writable &&
      h(
        "div",
        { className: "flex flex-wrap items-center justify-between gap-2" },
        h(
          "div",
          { role: "radiogroup", "aria-label": "框选重绘目标类型", className: "sciauto-segmented" },
          REDRAW_TARGETS.map(([id, lbl]) =>
            h(
              "button",
              {
                key: id,
                type: "button",
                "data-redraw-target": id,
                "data-active": String(targetKind === id),
                onClick: () => {
                  setField("");
                  setTargetKind(id);
                  setSelectedBox(null);
                  setFeedback(null);
                },
                className: "sciauto-segmented-btn",
              },
              lbl,
            ),
          ),
        ),
        h(
          "span",
          { className: "font-mono text-[11px] text-muted-foreground" },
          selectedBox
            ? `已框选 [${selectedBox.x}, ${selectedBox.y}, ${selectedBox.width}×${selectedBox.height}]`
            : targetMeta[2],
        ),
      ),
    displaySrc
      ? h("div",{style:zoom?{overflow:"auto",maxHeight:"26rem"}:undefined},h(
          "div",
          {
            ref: (el) => {
              canvasRef.current = el;
            },
            "data-svg-redraw-canvas": "true",
            style:zoom?{width:zoom+"%",padding:0,margin:"0 auto"}:undefined,
            onPointerDown: (e) => {
              if (!writable || !svgText || (e.button !== undefined && e.button !== 0)) return;
              e.preventDefault?.();
              e.currentTarget?.setPointerCapture?.(e.pointerId);
              const pt = mapPointerToViewBox(e.currentTarget || canvasRef.current, e, viewBox);
              dragStartRef.current = pt;
              setLiveBox({ x: pt.x, y: pt.y, width: 0, height: 0 });
              setFeedback(null);
            },
            onPointerMove: (e) => {
              const startPt = dragStartRef.current;
              if (!startPt) return;
              e.preventDefault?.();
              const pt = mapPointerToViewBox(e.currentTarget || canvasRef.current, e, viewBox);
              setLiveBox(normalizeBox(startPt, pt));
            },
            onPointerUp: (e) => {
              const startPt = dragStartRef.current;
              if (!startPt) return;
              e.preventDefault?.();
              const pt = mapPointerToViewBox(e.currentTarget || canvasRef.current, e, viewBox);
              const box = normalizeBox(startPt, pt);
              dragStartRef.current = null;
              setLiveBox(null);
              if (box.width < 4 || box.height < 4) {
                setSelectedBox(null);
                setFeedback({ tone: "warn", text: "框选范围过小，请按住鼠标拖动圈出需要修改的局部区域。" });
              } else {
                setSelectedBox(box);
              }
            },
            onPointerCancel: () => {
              dragStartRef.current = null;
              setLiveBox(null);
            },
            className: "sciauto-pub-figure-canvas sciauto-redraw-canvas-host",
          },
          h("img", {
            src: displaySrc,
            alt: figureItem?.title || figureItem?.prompt || figureItem?.id || "科研图件",
            draggable: false,
            style:zoom?{maxHeight:"none"}:undefined,
            className: "sciauto-redraw-figure-img",
          }),
          activeBox &&
            activeBox.width > 0 &&
            activeBox.height > 0 &&
            h("div", {
              "data-drag-selection-box": "true",
              style: {
                position: "absolute",
                left: `${((activeBox.x - viewBox.minX) / viewBox.width) * 100}%`,
                top: `${((activeBox.y - viewBox.minY) / viewBox.height) * 100}%`,
                width: `${(activeBox.width / viewBox.width) * 100}%`,
                height: `${(activeBox.height / viewBox.height) * 100}%`,
              },
              className: "sciauto-redraw-selection-rect",
            }),
        ))
      : h(EmptyStateGraphic, { kind: "figures", title: "当前工程暂无已生成图件，请在上方新建矢量图、概念图或运行 Python 绘图脚本" }),
    feedback &&
      h(
        "p",
        {
          role: feedback.tone === "error" ? "alert" : "status",
          className: `rounded-lg px-2.5 py-1.5 ${
            feedback.tone === "error" ? "sciauto-banner-error" : feedback.tone === "warn" ? "sciauto-banner-warn" : "sciauto-banner-ok"
          }`,
        },
        feedback.text,
      ),
    h(
      "form",
      { onSubmit: submitRedraw, "data-figure-annotation-popover": "true", className: "sciauto-figure-revision-popover" },
      h(
        "div",
        { className: "flex items-center justify-between gap-2 text-[11px]" },
        h(
          "span",
          { className: "inline-flex items-center gap-1.5 font-medium text-foreground" },
          h(CropBoxSvg, { className: "size-3.5" }),
          svgText ? `框选局部重绘（目标：${targetMeta[1]}）` : "图表修订批注",
        ),
        selectedBox &&
          h(
            "button",
            { type: "button", onClick: () => setSelectedBox(null), className: "font-mono text-[10px] text-muted-foreground underline" },
            "清除选框",
          ),
      ),
      panel && h(StudioSelect,{"aria-label":"选择重绘属性",options:fields[targetKind],disabled:busy,
        value:field || fields[targetKind][0][0],onChange:e=>setField(e.target.value)}),
      h(
        "div",
        { className: "flex items-center gap-1.5" },
        svgText && !panel && !local && writable && h(Button,{type:"button",size:"sm",variant:"outline",
          disabled:busy || !note.trim(),onClick:e=>submitRedraw(e,true)},"写入 SVG 批注"),
        h("input", {
          "aria-label": "图表重绘批注",
          maxLength: local ? 120 : 360,
          disabled: busy || !writable,
          value: note,
          onChange: (e) => setNote(e.target.value),
          placeholder: local ? "替换选区内文字或添加 SVG 批注…" : svgText ? "先在图上拖框圈选区域，再输入修订指令（如：将横轴单位改为 eV）…" : "输入图表修订指令…",
          className: "min-w-0 flex-1 text-xs",
        }),
        h(
          Button,
          {
            type: "submit",
            size: "sm",
            variant: "default",
            "data-submit-panel-redraw": "true",
            disabled: busy || !writable || !note.trim(),
            onClick: submitRedraw,
            className: "rounded-full gap-1 shrink-0",
          },
          h(SendPromptSvg, { className: "size-3" }),
          busy ? "保存中…" : local ? "保存批注" : svgText ? "重绘" : "插入批注",
        ),
      ),
    ),
  );
}

function useProviderStatus(enabled,request,apply) {
  const job=usePreviewJob(request);
  React.useEffect(()=>{
    if (!enabled || !request) return;
    job.run(async send=>{
      const result=await send("image-provider",{op:"status",fields:{}});
      if (result && typeof result==="object") apply(result);
    },()=>{});
    return job.cancel;
  },[enabled,request]);
}

function storedImageSource(status) {
  if (status?.migrationRequired === true) return "migration";
  if (status?.cleanupPending === true) return "cleanup";
  return status?.source === "saved" && status.configured === true ? "saved" : null;
}

function clearedImageNotice(status) {
  if (status?.migrationRequired !== false || status.cleanupPending || status.hubProviderId) return "";
  if (status.ok === false || status.error || status.success === false) return "";
  if (status.source === "none" && status.configured === false) return "已清除个人工作台的生图凭据。";
  if (status.source === "env" && status.configured === true) return "已清除个人工作台的生图凭据。当前仍有环境变量提供的密钥。";
  if (status.source === "vault" && status.configured === true) return "已清除个人工作台的生图凭据。独立凭据库仍有可用配置。";
  return "";
}

function ImageProviderConfigModal({ open, project, status, request, onUpdated, onClose }) {
  const [baseUrl, setBaseUrl] = React.useState("");
  const [apiKey, setApiKey] = React.useState("");
  const [model, setModel] = React.useState("");
  const [admitRoute, setAdmitRoute] = React.useState(true);
  const [configured, setConfigured] = React.useState(false);
  const [hubCandidates, setHubCandidates] = React.useState([]);
  const [hubProviderId, setHubProviderId] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [msg, setMsg] = React.useState(null);
  const [stored, setStored] = React.useState(null);
  const [review, setReview] = React.useState(null);
  const active = React.useRef(true);
  const clearing = React.useRef(false);
  React.useLayoutEffect(() => {
    active.current = true;
    return () => { active.current = false; };
  }, []);

  const applyRes = (res) => {
    if (!res) return;
    setBaseUrl(res.baseUrl || res.endpoint || "");
    setModel(res.model || "");
    setAdmitRoute(res.admitRoute !== false);
    setConfigured(Boolean(res.configured || res.hasKey));
    setHubCandidates(Array.isArray(res.hubCandidates) ? res.hubCandidates : []);
    setHubProviderId(res.hubProviderId || "");
  };
  React.useEffect(()=>{if(open)applyRes(status);},[open]);
  useProviderStatus(open,request,res=>{
    applyRes(res);
    setStored(storedImageSource(res));
    onUpdated?.(res);
  });

  if (!open) return null;

  async function clearStored() {
    if (!active.current || !project?.id || !request || !stored || busy || clearing.current) return;
    clearing.current = true;
    setBusy(true);
    setMsg(null);
    try {
      if (!review) {
        const snapshot = await request("image-provider", {op:"prepare-clear", fields:{}});
        if (!active.current) return;
        if (snapshot?.source !== stored || typeof snapshot.clearVersion !== "string" || !snapshot.clearVersion)
          throw Error("review unavailable");
        setReview(snapshot.clearVersion);
        return;
      }
      const next = await request("image-provider", {op:"clear", fields:{expectedVersion:review}});
      if (!active.current) return;
      const text = clearedImageNotice(next);
      if (!text) throw Error("unverified result");
      applyRes(next);
      setStored(null);
      setReview(null);
      setApiKey("");
      onUpdated?.(next);
      setMsg({tone:"ok", text});
    } catch {
      if (!active.current) return;
      setReview(null);
      setStored(null);
      setMsg({tone:"error",text:"无法确认清除结果。设置可能已变化或操作未完成，请重新打开配置核对后再试。"});
    } finally {
      clearing.current = false;
      if (active.current) setBusy(false);
    }
  }

  if (review) return h(ModalDialog, {
    open:true, title:"清除已存生图凭据？", dataAttr:"data-image-provider-modal",
    maxWidth:"32rem", onClose:busy ? undefined : () => setReview(null),
  },
    h("p", {className:"break-words"}, "当前项目为「", project.name || project.title || project.id, "」。生图设置由个人工作台共享，清除会影响使用它的所有项目。"),
    h("p", {className:"text-muted-foreground"}, stored === "cleanup"
      ? "上次清理尚未完成。将重试移除残留的生图凭据，保留图像、模型网关原始密钥、环境变量及独立凭据库。"
      : "将移除已保存的生图密钥、端点、模型和渠道绑定。已生成的图像、模型网关原始密钥、环境变量及独立凭据库均保留。再次使用此配置需要重新设置。"),
    h("div", {className:"flex justify-end gap-2 pt-1"},
      h(Button, {type:"button", size:"sm", variant:"ghost", autoFocus:true, disabled:busy, onClick:()=>setReview(null)}, "取消"),
      h(Button, {type:"button", size:"sm", variant:"outline", disabled:busy, onClick:clearStored}, busy ? "清除中…" : "确认清除"),
    ));

  async function bindHub(cand) {
    if (!request || busy) return;
    setBusy(true);
    setMsg(null);
    try {
      const next = await request("image-provider", {
        op: "use-hub",
        fields: {
          providerId: cand.id,
          model: model.trim() || pickImageModelSlug(cand),
          admitRoute: true,
        },
      });
      if (next) onUpdated?.(next);
      setStored(storedImageSource(next));
      setHubProviderId(cand.id);
      setConfigured(true);
      setMsg({ tone: "ok", text: `已复用网关渠道「${cand.name}」。` });
    } catch (err) {
      setMsg({ tone: "error", text: err?.message || "绑定网关渠道失败" });
    } finally {
      setBusy(false);
    }
  }

  async function saveProvider(e) {
    e?.preventDefault?.();
    if (!request || busy) return;
    setBusy(true);
    setMsg(null);
    try {
      const next = await request("image-provider", {
        op: "save",
        fields: {
          baseUrl: baseUrl.trim() || "https://api.openai.com",
          model: model.trim(),
          admitRoute,
          ...(apiKey.trim() ? { apiKey: apiKey.trim() } : {}),
        },
      });
      if (next) onUpdated?.(next);
      setStored(storedImageSource(next));
      setApiKey("");
      setConfigured(true);
      setMsg({ tone: "ok", text: "已保存图像生成服务端点与密钥配置。" });
    } catch (err) {
      setMsg({ tone: "error", text: err?.message || "保存生图服务配置失败" });
    } finally {
      setBusy(false);
    }
  }

  return h(
    ModalDialog,
    { open: true, title: "生图渠道与服务端点配置", maxWidth: "32rem", dataAttr: "data-image-provider-modal", onClose },
    h(
      "form",
      { onSubmit: saveProvider, className: "space-y-3 text-xs" },
      msg &&
        h(
          "p",
          { role: msg.tone === "error" ? "alert" : "status", className: `rounded-lg px-2.5 py-1.5 ${msg.tone === "error" ? "sciauto-banner-error" : "sciauto-banner-ok"}` },
          msg.text,
        ),
      hubCandidates.length > 0 &&
        h(
          "div",
          { className: "sciauto-subtle-box space-y-1.5" },
          h("strong", { className: "block text-foreground" }, "已接入模型网关兼容渠道（免重复输密钥）"),
          hubCandidates.map((cand) =>
            h(
              "div",
              { key: cand.id, className: "flex items-center justify-between gap-2 rounded-lg border bg-background px-2.5 py-1.5" },
              h(
                "div",
                { className: "min-w-0 flex-1" },
                h("strong", { className: "block truncate text-foreground" }, cand.name),
                h("span", { className: "block truncate font-mono text-[10px] text-muted-foreground" }, `${cand.baseUrl}${cand.apiKeyMasked ? ` · ${cand.apiKeyMasked}` : ""}`),
              ),
              h(
                Button,
                {
                  type: "button",
                  size: "sm",
                  variant: hubProviderId === cand.id ? "secondary" : "outline",
                  disabled: busy,
                  onClick: () => bindHub(cand),
                  className: "rounded-full",
                },
                hubProviderId === cand.id ? "当前已绑定" : "一键选用",
              ),
            ),
          ),
        ),
      h(
        "label",
        { className: "sciauto-field" },
        h("span", null, "Base URL（兼容 OpenAI Images API）"),
        h("input", {
          "aria-label": "生图服务端点 URL",
          value: baseUrl,
          onChange: (e) => setBaseUrl(e.target.value),
          placeholder: "https://api.openai.com",
          className: "w-full font-mono text-xs",
        }),
      ),
      h(
        "label",
        { className: "sciauto-field" },
        h("span", null, "生图模型标识"),
        h("input", {
          "aria-label": "默认生图模型标识",
          value: model,
          onChange: (e) => setModel(e.target.value),
          placeholder: "例如 gpt-image-1 / flux-1-dev",
          className: "w-full font-mono text-xs",
        }),
      ),
      h(
        "label",
        { className: "sciauto-field" },
        h("span", null, configured ? "API 密钥（已安全保存，留空保持不变）" : "API 密钥"),
        h("input", {
          type: "password",
          "aria-label": "生图服务 API 密钥",
          value: apiKey,
          onChange: (e) => setApiKey(e.target.value),
          placeholder: "sk-...",
          className: "w-full font-mono text-xs",
        }),
      ),
      h(
        "label",
        { className: "flex items-center gap-2 text-muted-foreground" },
        h("input", {
          type: "checkbox",
          checked: admitRoute,
          onChange: (e) => setAdmitRoute(e.target.checked),
        }),
        h("span", null, "确认启用此自定义生图渠道与型号用于当前课题图像生成"),
      ),
      h(
        "div",
        { className: "flex flex-wrap justify-end gap-2 pt-1" },
        stored && h(Button, { type:"button", size:"sm", variant:"ghost", className:"mr-auto", disabled:busy, onClick:clearStored },
          stored === "cleanup" ? "重试清理生图凭据" : "清除已存凭据"),
        h(Button, { type: "button", size: "sm", variant: "ghost", onClick: onClose }, "关闭"),
        h(Button, { type: "submit", size: "sm", variant: "default", disabled: busy, className: "rounded-full" }, busy ? "保存中…" : "保存配置"),
      ),
    ),
  );
}

function galleryItems(vectors,rasters,files) {
  const items=new Map();
  for (const v of vectors) if (v?.id) items.set(v.id,{...v,isVector:true});
  for (const r of rasters) {
    const id=r?.id || r?.intent || r?.name;
    if (id && !items.has(id) && (!r.state || r.state==="ready")) items.set(id,{...r,id});
  }
  for (const file of files) {
    const id=file.path, isDiskSvg=/\.svg$/i.test(id);
    if (!items.has(id)) items.set(id,{id,title:id,isVector:isDiskSvg,isDiskSvg,diskItem:file});
  }
  return [...items.values()];
}

function galleryRows(result) {
  if (result?.ok===false) return null;
  const rows=result?.items ?? result;
  return Array.isArray(rows) ? rows : null;
}

function useGallerySelection(items,path,draft) {
  const [selection,choose]=useDraft(draft,"selection",{});
  const selected=path && path!==selection.path ? path : selection.id;
  const select=id=>choose({id,path});
  const item=items.find(it=>it.id===selected) || items[0];
  React.useLayoutEffect(()=>{
    if (item && (!selection.id || path!==selection.path)) select(item.id);
  },[item,path]);
  return {item,select};
}

async function readGallery(pid,send) {
  let diskFailed=false;
  const [v,g,files]=await Promise.all([
    send("vectors",{project:pid}).catch(()=>null),
    send("image-gallery",{project:pid}).catch(()=>null),
    discoverProjectDiskFigures(pid,send,()=>{diskFailed=true;}),
  ]);
  const vectors=galleryRows(v), rasters=galleryRows(g);
  return {items:galleryItems(vectors || [],rasters || [],files),provider:g?.providerStatus,
    problem:!vectors || !rasters || diskFailed ? "部分图库列表读取失败" : ""};
}

function useGallery(pid,request,path,setProviderStatus,setQuality,draft) {
  const [items,set]=React.useState([]);
  const {item,select}=useGallerySelection(items,path,draft);
  const [revision,refresh]=React.useState(0);
  const [problem,report]=React.useState("");
  const [loading,setLoading]=React.useState(false);
  const list=usePreviewJob(request);
  React.useLayoutEffect(()=>{
    if (!pid || !request) return;
    list.run(async (send,signal)=>{
      setLoading(true);
      report("");
      const result=await readGallery(pid,send);
      if (signal.aborted) return;
      set(result.items);
      setLoading(false);
      report(result.problem);
      if (result.provider) setProviderStatus(result.provider);
      if (result.provider?.quality) setQuality(result.provider.quality);
    },err=>{setLoading(false);report(err.message || "图库读取失败");});
    return list.cancel;
  },[pid,request,revision]);
  const preview=useFigureDetail(pid,item,request);
  function update(result) {
    const next=preview.confirm(result);
    set(prev=>prev.map(it=>it===item?next:it));
  }
  return {items,item,select,update,detail:preview.detail,error:preview.error,problem,loading,reload:()=>refresh(n=>n+1)};
}

function filteredFigures(items,term) {
  const query=term.trim().toLowerCase();
  if (!query) return items;
  return items.filter(it=>[it.title,it.prompt,it.id].some(value=>String(value || "").toLowerCase().includes(query)));
}

function GalleryList({gallery, filter, locked, draft}) {
  const [term,setTerm]=useDraft(draft,"filter","");
  const visible=filteredFigures(gallery.items,term);
  function clear() {
    setTerm("");
    filter.current?.focus?.();
  }
  function searchKey(e) {
    if (e.isComposing || !term.trim()) return;
    if (e.key==="Escape") clear();
    else if (e.key==="Enter" && !locked && visible.length===1) gallery.select(visible[0].id);
    else return;
    e.preventDefault();
    e.stopPropagation?.();
  }
  return h("section",{className:"sciauto-rail-card space-y-2"},
    h("div",{className:"flex flex-wrap items-center justify-between gap-2"},
      h("strong",{className:"text-foreground"},"工程图库"),
      h(Button,{size:"sm",variant:"ghost",disabled:locked || gallery.loading,onClick:gallery.reload},gallery.loading?"刷新中…":"刷新图库")),
    gallery.problem && h("p",{role:"alert",className:"sciauto-banner-error"},gallery.problem),
    h("div",{className:"flex items-center gap-1"},
      h("input",{type:"search",ref:filter,"aria-label":"搜索工程图库",placeholder:"按名称、描述或编号搜索",value:term,
        className:"min-w-0 flex-1 text-xs",onKeyDown:searchKey,onChange:e=>setTerm(e.target.value)}),
      term && h(Button,{size:"sm",variant:"ghost",onClick:clear},"清除筛选")),
    term.trim() && h("p",{role:"status",className:"text-muted-foreground"},
      visible.length ? "匹配 "+visible.length+" 项" : "未找到匹配图件",
      visible.length===1 && !locked && visible[0]!==gallery.item && " · 按 Enter 打开"),
    h("ul",{className:"max-h-96 space-y-1.5 overflow-y-auto"},
      visible.map(item=>h(GalleryRow,{key:item.id,item,gallery,locked}))));
}

function GalleryRow({item,gallery,locked}) {
  const selected=gallery.item?.id===item.id;
  const kind=item.diskItem ? item.id.split(".").pop().toUpperCase() : item.isVector ? "SVG" : "PNG";
  const name=item.title || item.prompt || item.id;
  return h("li",null,
    h("button",{type:"button","data-active":String(selected),"aria-pressed":selected,title:name,
      disabled:locked,onClick:()=>gallery.select(item.id),className:"sciauto-topo-tile w-full text-left"},
      h("div",{className:"min-w-0 flex-1"},
        h("strong",{className:"block truncate text-foreground"},name),
        h("span",{className:"font-mono text-[10px] text-muted-foreground"},
          kind+(item.isVector?" 矢量":" 位图")+(item.version?" · "+String(item.version).slice(0,8):"")))));
}

function GalleryStart({gallery,enabled,writable,onOpenProjectFiles}) {
  if (!enabled) return h("p",{role:"status",className:"text-muted-foreground"},"请先选择项目。");
  if (gallery.loading) return h("p",{role:"status",className:"text-muted-foreground"},"正在读取图库…");
  return h("div",{className:"sciauto-rail-card flex flex-wrap items-center justify-between gap-2"},
    gallery.problem
      ? h("p",{role:"alert",className:"sciauto-banner-error"},gallery.problem)
      : h("span",{className:"text-muted-foreground"},writable
        ? "暂无已生成图件。可将图片放入项目根目录或 figures 文件夹后刷新。"
        : "暂无已生成图件。"),
    h("div",{className:"flex flex-wrap items-center gap-2"},
      !gallery.problem && onOpenProjectFiles && h(Button,{size:"sm",onClick:onOpenProjectFiles},
        writable ? "打开项目文件" : "查看项目文件"),
      h(Button,{size:"sm",variant:"secondary",onClick:gallery.reload},"刷新图库")));
}

async function imageReferences(project,items,gallery,send) {
  return Promise.all(items.map(async item=>{
    if (!item || item.isVector) throw Error("请选择图库中的 PNG、JPEG 或 WebP 参考图");
    const detail=item===gallery.item && gallery.detail ? gallery.detail : await figureContent(project,item,send);
    if (!detail.b64) throw Error("参考图内容缺失");
    return {mime:detail.mime,encoded:detail.b64};
  }));
}

// Only user edits go into the route's in-memory view. Fetch fresh pixels and provider status on return.
function useDraft(draft,name,initial) {
  const state=React.useState(()=>draft?.[name]??initial);
  React.useLayoutEffect(()=>{if (draft) draft[name]=state[0];},[draft,name,state[0]]);
  return state;
}

export function ImagesAndVectorsWorkspace({view,...props}) {
  const {id:pid,role}=props.project||{},cid=props.session?.id;
  const scope=JSON.stringify([pid,cid,role]);
  const draft=React.useMemo(()=>view?.gallery?.scope===scope ? view.gallery : {scope,figures:new Map()},[view,scope]);
  React.useLayoutEffect(()=>{
    if (view && pid && cid) view.gallery=draft;
  },[view,draft]);
  return h(ImageGallery,{...props,key:scope,draft});
}

function figureKey(item,detail) {
  if (!item) return "new";
  const revision=detail?.version || item.version || item.sha256;
  const file=item.diskItem;
  return JSON.stringify([item.id,item.isVector,revision || (file && [file.size,file.mtimeMs])]);
}

function useReferences(draft,items) {
  const [keys,set]=useDraft(draft,"references",[]);
  const matches=React.useMemo(()=>keys.map(key=>items.find(it=>!it.isVector && figureKey(it)===key)),[keys,items]);
  function toggle(key) {
    set(prev=>prev.includes(key)?prev.filter(value=>value!==key):prev.length<4?[...prev,key]:prev);
  }
  return {keys,matches,toggle,missing:matches.includes(undefined),clear:()=>set([])};
}

function GenerationChoices({name,label,value,options,onSelect}) {
  return h(React.Fragment,null,
    h("div",{className:"sciauto-composer-menu-section"},label),
    h("div",{["data-image-"+name+"-select"]:"true",className:"sciauto-session-opt-grid-2"},
      options.map(([id,text])=>h("button",{key:id,type:"button",["data-image-opt-"+name]:String(id),
        "data-active":String(value===id),"aria-pressed":value===id,
        onClick:()=>onSelect(id),className:"sciauto-session-opt-chip"},text))));
}

function ScriptPanel({plot,busy,editor,source,canRun}) {
  const [script,setScript]=useDraft(editor,"script",undefined);
  const code=script??source??"";
  return h("section",{className:"sciauto-rail-card space-y-2"},
    h("div",{className:"flex items-center justify-between gap-2"},
      h("span",{className:"inline-flex items-center gap-1.5 font-semibold text-foreground"},
        h(CodeSvg,{className:"size-3.5 text-muted-foreground"}),"可复现 Python 科学绘图脚本"),
      h(Button,{size:"sm",variant:"default",disabled:busy || !canRun || !code.trim(),onClick:()=>plot.run(code),className:"rounded-full gap-1"},
        h(PlaySvg,{className:"size-3"}),plot.busy?"执行绘图中…":"运行脚本生成图件")),
    h("textarea",{"aria-label":"Python 绘图源码",rows:8,disabled:busy,value:code,
      onChange:e=>{setScript(e.target.value);plot.clear();},
      placeholder:"使用 matplotlib.pyplot 和 plt.show() 生成图片并下载。",className:"w-full font-mono text-xs leading-relaxed"}));
}

function FigureTools({downloads,editor,zoom,setZoom,item,detail,project,request}) {
  const [format,choose]=useDraft(editor,"format","package");
  const packaged=detail.codeChat || detail.scienceChat;
  const output=packaged && format==="svg" ? {svg:detail.svg,src:detail.src} : detail;
  return h("div",{className:"flex flex-wrap items-center gap-1.5"},
    h(StudioSelect,{"aria-label":"图件缩放",value:String(zoom),onChange:e=>setZoom(Number(e.target.value)),
      options:[50,75,100,125,150,200,300].map(n=>[String(n),n+"%"])}),
    packaged && h(StudioSelect,{"aria-label":"图件导出格式",value:format,onChange:e=>choose(e.target.value),
      options:[["package","复算包"],["svg","SVG 原图"]]}),
    h(FigureExport,{downloads,key:format,item,detail:output,project,request}));
}

function GalleryPreview({downloads,editor,gallery,project,session,writable,request,onInsertPrompt}) {
  const {item,detail,error}=gallery;
  const [zoom,setZoom]=useDraft(editor,"zoom",100);
  const title=item.title || item.prompt || item.id;
  return h("section",{className:"sciauto-rail-card min-w-0 space-y-2.5"},
    h("div",{className:"flex flex-wrap items-center justify-between gap-2"},
      h("strong",{className:"text-foreground min-w-0 truncate",title},"当前检视图件："+title),
      detail && h(FigureTools,{downloads,editor,zoom,setZoom,item,detail,project:project.id,request})),
    detail?.sourceData && h(ChartSource,{data:detail.sourceData}),
    error ? h("p",{role:"alert",className:"sciauto-banner-error"},error,
      h(Button,{size:"sm",variant:"ghost",onClick:gallery.reload},"重试")) :
    !detail ? h("p",{role:"status"},"正在读取图件…") :
    h(InteractiveSvgRedrawStage,{record:detail,project,session,figureItem:item,editor,zoom,
      svgText:detail.svg,imageSrc:detail.src,version:detail.version || item.version,
      writable,request,onInsertPrompt,onRedrawn:gallery.update}));
}

function ImageGallery({ downloads, project, session, activeArtifact = null, writable = true, request, onInsertPrompt, onOpenProjectFiles, draft }) {
  const [genKind, setGenKind] = useDraft(draft,"mode","vector");
  const [prompt, setPrompt] = useDraft(draft,"prompt","");
  const [count, setCount] = useDraft(draft,"count",1);
  const [aspectRatio, setAspectRatio] = useDraft(draft,"ratio","auto");
  const [quality, setQuality] = React.useState("medium");
  const [providerStatus, setProviderStatus] = React.useState(null);
  const [genOptsOpen, setGenOptsOpen] = React.useState(false);
  const [showRefPicker, setShowRefPicker] = React.useState(false);
  const [providerOpen, setProviderOpen] = React.useState(false);

  const [busy, setBusy] = React.useState(false);
  const [banner, setBanner] = React.useState(null);

  const pid = project?.id || "";
  const cid = session?.id || "";

  const gallery=useGallery(pid,request,activeArtifact?.path,setProviderStatus,setQuality,draft);
  const filter=React.useRef(null);
  const {items:allItems,item:activeItem,detail:activeDetail}=gallery;
  const refs=useReferences(draft,allItems);
  const needsReview=genKind==="raster" && refs.missing;
  const references=showRefPicker ? allItems.filter(item=>!item.isVector) : [];
  useProviderStatus(true,request,st=>{
    setProviderStatus(st);
    if (st.quality) setQuality(st.quality);
  });

  const scriptKey=figureKey(activeItem,activeDetail);
  const editor=React.useMemo(()=>draft.figures.get(scriptKey)||{},[draft,scriptKey]);
  React.useLayoutEffect(()=>{draft.figures.set(scriptKey,editor);},[draft,scriptKey]);

  const generation=usePreviewJob(request);
  React.useLayoutEffect(()=>{
    if (!writable) {
      generation.cancel();
      setProviderOpen(false);
      setBusy(false);
    }
  },[writable]);
  function handleGenerate(e) {
    e?.preventDefault?.();
    if (!pid || !request || !writable || !prompt.trim() || busy || needsReview) return;
    return generation.run(async (send,signal)=>{
      setBusy(true);
      setBanner(null);
      const args={project:pid,intent:makeIntent(),prompt:prompt.trim()};
      if (genKind==="vector") {
        const created=await send("new-vector",args);
        if (created?.id) gallery.select(created.id);
      } else if (count>1 || refs.keys.length || aspectRatio!=="auto") {
        const references=await imageReferences(pid,refs.matches,gallery,send);
        await send("generate-image-batch",{...args,count,references,aspectRatio});
      } else {
        await send("generate-image",args);
      }
      signal.throwIfAborted();
      setPrompt("");
      setBanner({tone:"ok",text:"图件生成已完成并归档至当前工程图库。"});
      setBusy(false);
      gallery.reload();
    },err=>{
      setBanner({tone:"error",text:err?.message || "生成图件失败（请检查生图服务端点配置）"});
      setBusy(false);
    });
  }

  const plot=usePlot(pid,cid,request,writable);
  React.useLayoutEffect(()=>plot.clear(),[scriptKey]);

  const hubCandidates = Array.isArray(providerStatus?.hubCandidates) ? providerStatus.hubCandidates : [];
  const activeChannelLabel =
    providerStatus?.dispatchStatus === "admitted" && providerStatus?.model
      ? providerStatus.model
      : providerStatus?.configured && providerStatus?.source === "saved"
        ? "已配置渠道"
        : "未配置渠道";
  const genOptsSummary = [
    "生成选项",
    activeChannelLabel,
    aspectRatio !== "auto" ? aspectRatio : "",
    quality !== "auto" ? quality.toUpperCase() : "",
    count > 1 ? `x${count}` : "",
  ]
    .filter(Boolean)
    .join(" · ");

  async function selectQualityTier(nextQ) {
    setQuality(nextQ);
    if (!request) return;
    try {
      const st = await request("image-provider", { op: "set-quality", fields: { quality: nextQ } });
      if (st && typeof st === "object") setProviderStatus(st);
    } catch (err) {
      setBanner({ tone: "error", text: err?.message || "更新生图画质档位失败" });
    }
  }

  async function selectHubChannel(cand) {
    if (!request) return;
    try {
      const st = await request("image-provider", {
        op: "use-hub",
        fields: { providerId: cand.id, model: pickImageModelSlug(cand), admitRoute: true },
      });
      if (st && typeof st === "object") setProviderStatus(st);
      setBanner({ tone: "ok", text: `已一键绑定模型网关渠道「${cand.name}」。` });
    } catch (err) {
      setBanner({ tone: "error", text: err?.message || "复用网关渠道失败" });
    }
  }

  return h(
    "div",
    { "data-surface": "images", className: "sciauto-studio-canvas space-y-3 text-xs" },
    h(WorkspaceHeader, {
      "data-image-studio-header": "true", title: "图像与矢量工作室",
      badge: allItems.length>0 && h("button", {type:"button",className:"sciauto-chip font-mono",
        title:"搜索工程图库",onClick:()=>filter.current?.focus?.()}, `${allItems.length} 项图件`),
    }, h(AccessibleTabs, {
      label: "绘图方式", activeId: genKind, onSelect: id => { setGenKind(id); setGenOptsOpen(false); },
      items: [["vector", "矢量 SVG"], ["raster", "概念图 PNG"], ["script", "Python 绘图脚本"], ["data", "数据绘图"]],
    })),
    downloads && h(DownloadPanel,{queue:downloads}),
    banner &&
      h(
        "p",
        {
          role: banner.tone === "error" ? "alert" : "status",
          className: `rounded-lg px-3 py-1.5 ${banner.tone === "error" ? "sciauto-banner-error" : "sciauto-banner-ok"}`,
        },
        banner.text,
      ),
    genKind === "data" ? h(DataPlot,{project,chat:cid,request,writable,gallery}) : genKind !== "script"
      ? h(
          "form",
          { onSubmit: handleGenerate, className: "sciauto-rail-card space-y-2" },
          h("input", {
            "aria-label": "图件生成描述",
            value: prompt,
            disabled: busy || !writable,
            onChange: (e) => setPrompt(e.target.value),
            placeholder: genKind === "vector" ? "自然语言描述科研机制图、技术路线或架构框图（生成可编辑 SVG）…" : "描述高分辨率科学概念图、图文摘要或分子机理场景…",
            className: "w-full text-xs",
          }),
          h(
            "div",
            { className: "flex flex-wrap items-center justify-between gap-2 pt-0.5" },
            genKind === "raster"
              ? h(
                  "div",
                  { className: "flex flex-wrap items-center gap-1.5" },
                  h(
                    "div",
                    { className: "sciauto-popover-anchor shrink-0" },
                    h(
                      "button",
                      {
                        type: "button",
                        "data-image-gen-options-trigger": "true",
                        "aria-label": "生成选项",
                        "aria-expanded": genOptsOpen,
                        disabled: busy || !writable,
                        onClick: () => setGenOptsOpen((v) => !v),
                        className: "sciauto-model-pill-trigger",
                      },
                      h(SlidersSvg, { className: "size-3.5 shrink-0" }),
                      h("span", { className: "truncate" }, genOptsSummary),
                    ),
                    genOptsOpen &&
                      h(
                        "div",
                        {
                          role: "dialog",
                          "aria-label": "生成选项",
                          "data-image-gen-options-popover": "true",
                          className: "sciauto-model-popover sciauto-session-options-popover sciauto-popover-down",
                        },
                        h(
                          "div",
                          { className: "sciauto-session-opt-head" },
                          h("strong", { className: "text-xs text-foreground" }, "图像生成选项"),
                          h(
                            "span",
                            { className: "font-mono text-[11px] text-muted-foreground" },
                            providerStatus?.dispatchStatus === "admitted" ? "渠道已准入" : "待配置/准入",
                          ),
                        ),
                        h("div", { className: "sciauto-composer-menu-section" }, "生图渠道与模型（支持网关一键复用）"),
                        hubCandidates.length > 0 &&
                          h(
                            "div",
                            { className: "space-y-1" },
                            hubCandidates.map((cand) =>
                              h(
                                "button",
                                {
                                  key: cand.id,
                                  type: "button",
                                  "data-image-use-hub": cand.id,
                                  "data-active": String(providerStatus?.hubProviderId === cand.id),
                                  onClick: () => selectHubChannel(cand),
                                  className: "sciauto-session-opt-pill w-full",
                                },
                                h(
                                  "span",
                                  { className: "min-w-0 flex-1 text-left" },
                                  h("span", { className: "block truncate font-medium" }, cand.name),
                                  h("span", { className: "block truncate font-mono text-[10px] text-muted-foreground" }, `${pickImageModelSlug(cand) || "OpenAI Images"} · ${cand.baseUrl}`),
                                ),
                              ),
                            ),
                          ),
                        h(
                          "button",
                          {
                            type: "button",
                            "data-image-provider-btn": "true",
                            onClick: () => {
                              setGenOptsOpen(false);
                              setProviderOpen(true);
                            },
                            className: "sciauto-session-opt-link w-full text-center",
                          },
                          providerStatus?.configured ? "自定义或管理独立生图端点与密钥…" : "配置独立生图服务端点与密钥…",
                        ),
                        h(GenerationChoices,{name:"ratio",label:"画幅比例",options:ASPECT_RATIOS,value:aspectRatio,onSelect:setAspectRatio}),
                        h(GenerationChoices,{name:"quality",label:"API 画质档位",options:QUALITY_TIERS,value:quality,onSelect:selectQualityTier}),
                        h(GenerationChoices,{name:"count",label:"单次生成张数",options:[1,2,3,4].map(n=>[n,n+" 张"]),value:count,onSelect:setCount}),
                      ),
                  ),
                  h(
                    "button",
                    {
                      type: "button",
                      "data-image-ref-picker-btn": "true",
                      disabled: busy || !writable,
                      onClick: () => setShowRefPicker((v) => !v),
                      className: "sciauto-model-pill-trigger",
                    },
                    h(AttachPaperclipSvg, { className: "size-3.5" }),
                    refs.keys.length > 0 ? `参考图 (${refs.keys.length})` : "参考图",
                  ),
                )
              : h(
                  "div",
                  { className: "flex flex-wrap items-center gap-1.5" },
                  VECTOR_STARTERS.map(([lbl, sample]) =>
                    h(
                      "button",
                      {
                        key: lbl,
                        type: "button",
                        disabled: busy || !writable,
                        onClick: () => setPrompt(sample),
                        className: "sciauto-model-pill-trigger",
                      },
                      lbl,
                    ),
                  ),
                ),
            h(
              Button,
              { type: "submit", size: "sm", variant: "default", disabled: busy || !writable || !prompt.trim() || needsReview, className: "rounded-full gap-1 shrink-0" },
              h(SparklesSvg, { className: "size-3" }),
              busy ? "生成中…" : genKind === "vector" ? "生成矢量图" : "生成位图",
            ),
          ),
          needsReview && !gallery.loading && h("div",{role:"alert",className:"flex flex-wrap items-center gap-2"},
            "参考图已变更或不可用，请清除后重新选择。",
            h(Button,{type:"button",variant:"outline",size:"sm",onClick:refs.clear},"清除参考图")),
          genKind === "raster" &&
            showRefPicker &&
            h(
              "div",
              { className: "flex flex-wrap items-center gap-1.5 border-t pt-2" },
              h("span", { className: "text-[11px] text-muted-foreground" }, "勾选工程图件作为视觉参考（最多 4 张）："),
              references.length > 0
                ? references.map((it) => {
                    const key=figureKey(it), picked=refs.keys.includes(key);
                    return h(
                      "button",
                      {
                        key: it.id,
                        type: "button",
                        "aria-pressed": picked,
                        disabled: busy || !writable || (!picked && refs.keys.length>=4),
                        onClick: () => refs.toggle(key),
                        className: `sciauto-chip cursor-pointer ${picked ? "text-foreground font-semibold" : "text-muted-foreground"}`,
                      },
                      `${picked ? "✓ " : ""}${it.title || it.prompt || it.id}`,
                    );
                  })
                : h("span", { className: "text-[11px] text-muted-foreground" }, "工程图库暂无可选参考图"),
            ),
        )
      : h(ScriptPanel,{key:scriptKey,editor,plot,source:activeDetail?.source,canRun:!!cid,
          busy:busy || plot.busy || !writable || gallery.loading || !!(activeItem && !activeDetail)}),
    genKind==="script" && h(PlotOutput,{plot,downloads}),
    !activeItem ? h(GalleryStart,{gallery,enabled:!!(pid && request),writable,onOpenProjectFiles}) : h(
      "div",
      { className: "sciauto-bento-asym items-start" },
      h(GalleryPreview,{downloads,key:scriptKey,editor,gallery,project,session,writable,request,onInsertPrompt}),
      h(GalleryList,{gallery,filter,locked:!!plot.busy,draft}),
    ),
    providerOpen && writable && !!pid && h(ImageProviderConfigModal, {
      project,
      open: providerOpen,
      status: providerStatus,
      request,
      onUpdated: (st) => {
        if (st && typeof st === "object") {
          setProviderStatus(st);
          if (st.quality) setQuality(st.quality);
        }
      },
      onClose: () => setProviderOpen(false),
    }),
  );
}
