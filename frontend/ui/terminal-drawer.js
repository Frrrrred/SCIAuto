import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import * as iconsMod from "./sciauto-icons.js";

const React = react(),
  h = React.createElement;
const TerminalSvg = iconsMod.TerminalSvg || (() => null);
const LazyHostTerminal = typeof React.lazy === "function"
  ? React.lazy(() => import("./sciauto-terminal.js").then((m) => ({ default: m.HostTerminal })))
  : () => null;

export function TerminalDrawer({ open, heightPx = 260, request, onToggle, onHeightChange }) {
  function startDrag(event) {
    if (!onHeightChange) return;
    event.preventDefault();
    const target = event.currentTarget;
    target.setPointerCapture?.(event.pointerId);
    const startY = event.clientY;
    const startH = Number(heightPx) || 260;
    function onMove(ev) {
      const next = Math.max(160, Math.min(540, Math.round(startH + (startY - ev.clientY))));
      onHeightChange(next);
    }
    function onUp() {
      target.removeEventListener("pointermove", onMove);
      target.removeEventListener("pointerup", onUp);
      target.removeEventListener("pointercancel", onUp);
    }
    target.addEventListener("pointermove", onMove);
    target.addEventListener("pointerup", onUp);
    target.addEventListener("pointercancel", onUp);
  }

  if (!open) return null;

  return h(
    "section",
    {
      "data-terminal-drawer": "true",
      "aria-label": "会话底部多标签终端抽屉",
      style: { height: `${Math.max(160, Math.min(540, Number(heightPx) || 260))}px` },
      className: "relative flex shrink-0 flex-col border-t bg-background/95",
    },
    h("div", {
      role: "separator",
      "aria-orientation": "horizontal",
      "aria-label": "拖拽调节底部终端高度",
      onPointerDown: startDrag,
      className: "h-1.5 w-full cursor-row-resize bg-transparent transition-colors hover:bg-ring/40",
    }),
    h(
      "div",
      { className: "flex items-center justify-between gap-2 border-b bg-muted/20 px-3 py-1 text-xs" },
      h(
        "div",
        { className: "flex items-center gap-1.5 font-medium text-foreground" },
        h(TerminalSvg, { className: "size-3.5 text-muted-foreground" }),
        h("span", null, "终端"),
      ),
      h(
        Button,
        {
          type: "button",
          size: "sm",
          variant: "ghost",
          "aria-label": "收起底部终端抽屉",
          onClick: onToggle,
          className: "h-6 rounded-full px-2 text-[11px]",
        },
        "收起",
      ),
    ),
    h(
      "div",
      { className: "flex min-h-0 flex-1 flex-col overflow-hidden" },
      React.Suspense
        ? h(React.Suspense, { fallback: null }, h(LazyHostTerminal, { visible: true, request }))
        : h(LazyHostTerminal, { visible: true, request }),
    ),
  );
}
