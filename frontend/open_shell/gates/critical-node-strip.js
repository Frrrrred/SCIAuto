// Quiet On-Demand Gate Notification Pill (renders zero visual clutter when idle, surfaces monochrome gate pills only when active).
import { n as react } from "./sciauto-jsx-runtime.js";
import {
  TargetSvg,
  FlaskMveSvg,
  LockVaultSvg,
  BrainMemorySvg,
  CitationSealSvg,
} from "./sciauto-icons.js";

const React = react(),
  h = React.createElement;

export function CriticalNodeStrip({
  isPlanReady,
  turnDecision,
  pendingToolsCount = 0,
  gatedWfCount = 0,
  staleWfCount = 0,
  sealedCount = 0,
  reviewPendingCount = 0,
  circuitTripped = false,
  manuscriptVerified = false,
  attentionQueue = null,
  onSelectPlan,
  onSelectLab,
  onSelectMemory,
  onSelectManuscript,
}) {
  const attnTotal = Number(attentionQueue?.count ?? attentionQueue?.totalCount ?? 0);
  const steps = [
    [
      "plan",
      TargetSvg,
      "研究方案与路由决策",
      isPlanReady ? "方案待批" : turnDecision || pendingToolsCount > 0 ? "决策待认" : "",
      isPlanReady || turnDecision || pendingToolsCount > 0 ? "sciauto-checkpoint-pill-active" : "",
      onSelectPlan,
    ],
    [
      "lab",
      FlaskMveSvg,
      "实验拓扑断点与重算",
      gatedWfCount > 0 ? `${gatedWfCount} 处实验断点待放行` : staleWfCount > 0 ? `${staleWfCount} 项待重算` : "",
      gatedWfCount > 0 || staleWfCount > 0 ? "sciauto-checkpoint-pill-active" : "",
      onSelectLab,
    ],
    [
      "vault",
      LockVaultSvg,
      "盲法测试集物理封存",
      sealedCount > 0 ? `盲法已封存 (${sealedCount})` : "",
      sealedCount > 0 ? "sciauto-checkpoint-pill-sealed" : "",
      onSelectLab,
    ],
    [
      "memory",
      BrainMemorySvg,
      "研究记忆与假设演化",
      circuitTripped ? "止损建议" : reviewPendingCount > 0 ? `${reviewPendingCount} 项待审` : "",
      reviewPendingCount > 0 || circuitTripped ? "sciauto-checkpoint-pill-active" : "",
      onSelectMemory,
    ],
    [
      "manuscript",
      CitationSealSvg,
      "投稿前三联定稿核验",
      manuscriptVerified ? "定稿已核验" : "",
      manuscriptVerified ? "sciauto-checkpoint-pill-sealed" : "",
      onSelectManuscript,
    ],
  ];

  const activeSteps = steps.filter(([, , , activeLabel]) => Boolean(activeLabel));
  if (activeSteps.length === 0 && attnTotal <= 0) {
    return h("div", { "data-critical-node-strip": "true", className: "hidden" });
  }

  return h(
    "div",
    { "data-critical-node-strip": "true", "aria-label": "科研关键节点把关栏", className: "sciauto-critical-strip text-xs" },
    activeSteps.map(([id, IconComp, tip, activeLabel, stateCls, handler]) =>
      h(
        "button",
        {
          key: id,
          type: "button",
          "aria-label": `${tip}：${activeLabel}`,
          title: `${tip} · ${activeLabel}`,
          onClick: handler,
          className: `sciauto-checkpoint-pill ${stateCls}`.trim(),
        },
        h(IconComp, { className: "size-3 shrink-0" }),
        h("span", null, activeLabel),
      ),
    ),
    attnTotal > 0 &&
      h(
        "span",
        {
          "data-attention-queue-pill": "true",
          title: `当前共有 ${attnTotal} 项关键节点待人工把关`,
          className: "sciauto-attn-pill ml-1 font-mono text-[11px] tabular-nums",
        },
        h("span", { className: "sciauto-status-dot-pulse", "aria-hidden": "true" }),
        `待把关事项 ${attnTotal}`,
      ),
  );
}
