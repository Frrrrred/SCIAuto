import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { CloseXSvg, ChevronLeftSvg, ChevronRightSvg } from "./sciauto-icons.js";
import { searchShortcut } from "./command-palette.js";

const React = react(),
  h = React.createElement;

function focusTourAnchor(name) {
  const anchor = document.querySelector?.('[data-tour-anchor="' + name + '"]');
  anchor?.scrollIntoView?.({block:"nearest"});
  if (name === "composer") anchor?.querySelector?.("textarea")?.focus?.({preventScroll:true});
}

function useTourFocus(name, surface) {
  React.useEffect(() => {
    if (!name || typeof document === "undefined") return;
    const frame = window.requestAnimationFrame?.(() => focusTourAnchor(name));
    return () => window.cancelAnimationFrame?.(frame);
  }, [name, surface]);
}

export function useTourSpotlight(store, tourSpotlight, surface) {
  const spotlightTimerRef = React.useRef(null);
  useTourFocus(tourSpotlight, surface);
  React.useEffect(() => () => clearTimeout(spotlightTimerRef.current), []);
  return React.useCallback((anchor) => {
    clearTimeout(spotlightTimerRef.current);
    store.patch({ tourSpotlight: anchor || "" });
    if (anchor) spotlightTimerRef.current = setTimeout(() => store.patch({ tourSpotlight: "" }), 2600);
  }, [store]);
}

function sameGuide(source, current) {
  return source.tourOpen === current.tourOpen && source.tourStep === current.tourStep &&
    source.activeProject?.id === current.activeProject?.id && source.session?.id === current.session?.id;
}

function guideVisitAllowed(source,store,target,ownsSelection) {
  // Reading a pending draft is safe. Inserting text requires ownership.
  return sameGuide(source,store.getSnapshot()) && (!target.prompt || ownsSelection());
}

function visitPatch({resumeAt,openProjects,openRightTab},tourStep) {
  return {tourOpen:false, tourStep:resumeAt ?? tourStep,
    ...(openProjects && {leftCollapsed:false}),
    ...(openRightTab && {rightCollapsed:false, rightTab:openRightTab})};
}

export function guideActions({store, tourStep, jumpSurface, setDraft, triggerSpotlight, ownsSelection}) {
  const source = store.getSnapshot();
  function visit(target = {}) {
    if (!guideVisitAllowed(source,store,target,ownsSelection)) return;
    store.patch(visitPatch(target,tourStep));
    if (target.surface) jumpSurface(target.surface);
    if (target.prompt && ownsSelection()) setDraft(current => current || target.prompt);
    if (target.anchor) triggerSpotlight(target.anchor);
  }
  return {
    visit,
    fillExample: prompt => visit({prompt, anchor:"composer"}),
    open: (index = tourStep) => store.patch({tourOpen:true, tourStep:typeof index === "number" ? index : 0}),
  };
}

export const TOUR_STEPS = [
  {
    id: "plan-mve",
    practice: planPractice,
    topic: "方案", title: "制定实验方案", minutes: 10,
    flow: ["提出问题", "审阅方案", "确认后执行"],
    summary: "填入 /plan 示例后，改成自己的研究问题，选好模型再发送。收到方案后，核对对照组和评价指标。",
    cta: "填入示例",
    target: {
      surface: "/",
      anchor: "composer",
      prompt: "/plan 围绕当前研究问题设计对照实验方案与评估指标。",
    },
  },
  {
    id: "dag-gate",
    practice: workflowPractice,
    topic: "流程", title: "检查工作流", minutes: 15,
    flow: ["查看依赖", "核对结果", "确认下一步"],
    summary: "在「流程图」查看哪些步骤可以并行，哪些需要确认。还没有流程时，可展开「新建流程」查看要求。提交后会启动预实验。",
    cta: "打开工作流",
    target: {
      surface: "/lab",
      anchor: "lab",
    },
  },
  {
    id: "blind-vault",
    practice: ({sealedCount}) => sealedCount ? {
      summary: `项目已封存 ${sealedCount} 个路径。对照测试集清单核对范围，调参时保持封存。`,
    } : undefined,
    topic: "封存", title: "核对测试集范围", minutes: 10,
    flow: ["划分数据", "封存测试集", "训练调参"],
    summary: "在「流程图」的「测试集封存」中，核对需要与训练数据分开的文件。练习时无需移动真实文件。",
    cta: "查看封存",
    target: {
      surface: "/lab",
      anchor: "vault",
    },
  },
  {
    id: "context-relay",
    practice: relayPractice,
    topic: "交接", title: "在新对话中继续研究", minutes: 10,
    flow: ["查看交接单", "核对待办", "继续对话"],
    summary: "在「脉络」核对交接单中的关键决策和待办。需要切换对话时，点「新窗口继续」。",
    cta: "打开脉络",
    target: {
      openRightTab: "context",
      anchor: "context",
    },
  },
  {
    id: "manuscript-gate",
    topic: "文稿", title: "核对文献引用", minutes: 15,
    flow: ["检索文献", "对照原文", "检查文稿"],
    summary: "在「核验」检索文献，核对 DOI 和标题，再读原文确认它是否支持文中的论断。有源文件时，可切换到「编译」检查输出。",
    cta: "打开文稿",
    target: {
      surface: "/manuscript",
      anchor: "manuscript",
    },
  },
];

function planPractice({ writable, planReady }) {
  const target = { surface: "/" };
  if (writable === false) return { target, cta: "查看对话", summary: "当前为只读项目。可先阅读已有方案，或切换到可编辑的项目练习。" };
  if (planReady) return { target, cta: "查看方案", summary: "已有方案待确认。核对研究问题、对照组和评价指标，再决定是否执行。" };
}

function workflowPractice({ staleCount, gatedCount }) {
  if (staleCount) return { summary: `有 ${staleCount} 个节点需要重新核验。在「流程图」检查上游输入和结果是否仍然有效。` };
  if (gatedCount) return { summary: `有 ${gatedCount} 个节点待确认。在「流程图」查看前置步骤的结果，判断能否继续。` };
}

function relayPractice({ hasChat, writable, policy }) {
  if (hasChat === false) return { target: { surface: "/" }, cta: "返回对话", stay: true,
    summary: "请先打开一段已有对话，或发出首条研究指令，再回来检查交接单。" };
  if (writable === false) return { summary: "当前为只读项目。可以在「脉络」查看交接单，核对待办与关键决策。" };
  if (!policy) return;
  if (policy.autoHandoff === false) return { summary: "自动接续已关闭。需要手动交接时，在「脉络」核对待办后点「新窗口继续」。" };
  if (policy.relayDepth >= policy.maxRelayDepth) return { summary: "自动接续次数已达上限。先核对交接单，再决定是否手动继续。" };
  const threshold = policy.hardWatermarkPct;
  if (policy.autoHandoff && Number.isFinite(threshold)) return {
    flow: [h(Threshold, { threshold }), "核对交接单", "继续对话"],
    summary: "对话达到交接阈值时会自动接续。在「脉络」核对交接单中的决策和待办，确认下一步要做什么。",
  };
}

function Threshold({ threshold }) {
  return h("span", { className: "inline-flex items-center gap-1" },
    h("svg", { viewBox: "0 0 20 20", className: "size-4", fill: "none", "aria-hidden": "true" },
      h("circle", { cx: 10, cy: 10, r: 8, stroke: "var(--border)", strokeWidth: 2 }),
      h("circle", { cx: 10, cy: 10, r: 8, stroke: "currentColor", strokeWidth: 2,
        pathLength: 100, strokeDasharray: 100, strokeDashoffset: 100 - threshold, transform: "rotate(-90 10 10)" }),
    ),
    `阈值 ${threshold}%`,
  );
}

// Browsing position is only a bookmark. Derive the suggested task from the live project.
function practice(step, context, hasDraft) {
  if (step.target.prompt && hasDraft) {
    const { prompt, ...target } = step.target;
    return { target, cta: "返回草稿", summary: "输入框已有草稿，将保留原文。需要示例时请新建对话。" };
  }
  if (context.hasProject === false) return { target: { openProjects: true }, cta: "选择项目", stay: true,
    summary: "先在左侧选择或新建项目，再从顶部打开指南继续这一步。" };
  return step.practice?.(context);
}

function wrapTab(e, dialog) {
  const buttons = dialog.querySelectorAll("button:not(:disabled)");
  if (!buttons.length) return;
  const first = buttons[0], end = buttons[buttons.length - 1];
  const active = dialog.ownerDocument.activeElement;
  if (active === (e.shiftKey ? first : end) || !dialog.contains(active)) {
    e.preventDefault();
    (e.shiftKey ? end : first).focus();
  }
}

function moveStepFocus(e, dialog, index, onStepChange) {
  const offset = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
  if (!offset) return;
  e.preventDefault();
  const next = index + offset;
  if (!TOUR_STEPS[next]) return;
  onStepChange?.(next);
  dialog.querySelector('[data-tour-step-dot="' + next + '"]')?.focus();
}

function handleGuideKey(e, dialog, index, onStepChange, onClose) {
  if (e.isComposing || e.defaultPrevented || !dialog) return;
  if (e.key === "Tab") return wrapTab(e, dialog);
  if (e.key === "Escape") {
    e.preventDefault();
    return onClose?.();
  }
  moveStepFocus(e, dialog, index, onStepChange);
}

function useGuideDialog(open, index, onStepChange, onClose) {
  const dialog = React.useRef(null);
  React.useEffect(() => {
    if (!open || typeof document === "undefined") return;
    const previous = document.activeElement;
    dialog.current?.querySelector('[aria-current="step"]')?.focus();
    return () => previous?.focus();
  }, [open]);
  React.useEffect(() => {
    if (!open || typeof window === "undefined") return;
    const onKey = e => handleGuideKey(e, dialog.current, index, onStepChange, onClose);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, index, onClose, onStepChange]);
  return dialog;
}

function StepControls({ index, cur, onStepChange, onClose, onJumpAction }) {
  const next = (index + 1) % TOUR_STEPS.length;
  const last = next === 0;
  return h("div", { className: "flex flex-wrap items-center gap-1.5" },
    h(Button, {
      size: "icon-sm", variant: "outline", "data-tour-prev": "true", "aria-label": "上一步",
      disabled: index === 0, onClick: () => onStepChange?.(index - 1),
    }, h(ChevronLeftSvg, { className: "size-3.5" })),
    h(Button, {
      size: "sm", variant: "outline", "data-tour-next": "true",
      onClick: () => {
        onStepChange?.(next);
        if (last) onClose?.();
      },
    }, last ? "完成浏览" : "下一步", !last && h(ChevronRightSvg, { className: "size-3.5" })),
    h(Button, {
      size: "sm", variant: "default", "data-tour-action": "true",
      onClick: () => onJumpAction?.({ ...cur.target, resumeAt: cur.stay ? index : next }),
    }, cur.cta),
  );
}

export function TutorialGuideModal({ open = false, stepIndex = 0, hasDraft = false, context = {}, onStepChange, onClose, onJumpAction }) {
  const safeIdx = Math.max(0, Math.min(TOUR_STEPS.length - 1, Math.trunc(Number(stepIndex)) || 0));
  const dialog = useGuideDialog(open, safeIdx, onStepChange, onClose);
  if (!open) return null;

  const step = TOUR_STEPS[safeIdx];
  const cur = { ...step, ...practice(step, context, hasDraft) };

  return h(
    "div",
    {
      ref: dialog,
      "data-tutorial-modal": "true",
      role: "dialog",
      "aria-modal": "true",
      "aria-label": "操作指南",
      className: "sciauto-tour-backdrop",
      onClick: (e) => {
        if (e.target === e.currentTarget) onClose?.();
      },
    },
    h("div", { className: "sciauto-tour-modal" },
      h("header", { className: "flex items-center gap-2" },
        h("strong", null, "操作指南"),
        h("span", { className: "text-xs text-muted-foreground tabular-nums" }, `${safeIdx + 1} / ${TOUR_STEPS.length}`),
        h(Button, { size: "icon-sm", variant: "ghost", className: "ml-auto", "aria-label": "关闭指南", onClick: onClose },
          h(CloseXSvg, { className: "size-3.5" })),
      ),
      h("div", { className: "sciauto-tour-steps", role: "group", "aria-label": "选择步骤" },
        TOUR_STEPS.map((st, idx) =>
          h("button", {
            key: st.id,
            type: "button",
            "data-tour-step-dot": String(idx),
            className: "sciauto-tour-step",
            "aria-current": idx === safeIdx ? "step" : undefined,
            "aria-label": `第 ${idx + 1} 步，${st.topic}，${st.title}`,
            onClick: () => onStepChange?.(idx),
          }, st.topic),
        ),
      ),
      h("section", { "aria-live": "polite" },
        h("div", { className: "flex flex-wrap items-center justify-between gap-2" },
          h("h2", { className: "font-semibold" }, cur.title),
          h("span", { className: "text-xs text-muted-foreground" }, `建议 ${cur.minutes} 分钟`),
        ),
        h("ol", { className: "sciauto-tour-flow", "aria-label": "操作顺序" },
          cur.flow.map((label, i) => h("li", { key: i }, label)),
        ),
        h("p", null, cur.summary),
      ),
      h("footer", { className: "flex flex-wrap items-center justify-between gap-2 border-t pt-3" },
        h("p", { className: "text-xs text-muted-foreground" }, searchShortcut + " 搜索「指南」继续，Esc 关闭"),
        h(StepControls, { index: safeIdx, cur, onStepChange, onClose, onJumpAction }),
      ),
    ),
  );
}
