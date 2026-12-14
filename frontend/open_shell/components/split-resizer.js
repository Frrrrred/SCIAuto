// Pointer & keyboard accessible split-pane resizer.
import { n as react } from "./sciauto-jsx-runtime.js";

const React = react(),
  h = React.createElement;

export function SplitResizer({
  label = "调整侧栏宽度",
  valuePx = 356,
  minPx = 300,
  maxPx = 860,
  onChangePx,
  className = "sciauto-dock-resizer",
}) {
  function startDrag(e) {
    if (typeof window === "undefined") return;
    e.preventDefault?.();
    const startX = e.clientX;
    const startW = valuePx;
    function onMove(ev) {
      const next = Math.max(minPx, Math.min(maxPx, startW + (startX - ev.clientX)));
      onChangePx?.(next);
    }
    function onUp() {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    }
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  }

  function onKeyDown(e) {
    if (e.key === "ArrowLeft") {
      e.preventDefault?.();
      onChangePx?.(Math.min(maxPx, valuePx + 16));
    } else if (e.key === "ArrowRight") {
      e.preventDefault?.();
      onChangePx?.(Math.max(minPx, valuePx - 16));
    }
  }

  return h("div", {
    role: "separator",
    tabIndex: 0,
    "aria-orientation": "vertical",
    "aria-label": label,
    "aria-valuenow": valuePx,
    "aria-valuemin": minPx,
    "aria-valuemax": maxPx,
    onMouseDown: startDrag,
    onKeyDown,
    className,
  });
}
