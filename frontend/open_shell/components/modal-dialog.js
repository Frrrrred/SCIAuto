// Accessible Modal Dialog primitive with aria-modal, Escape dismissal, backdrop scrim, and focus restoration.
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { CloseXSvg } from "./sciauto-icons.js";

const React = react(),
  h = React.createElement;

export function ModalDialog({
  open,
  title,
  subtitle = "",
  maxWidth = "44rem",
  headerExtra = null,
  headerContent = null,
  footer = null,
  dataAttr = "",
  onClose,
  children,
}) {
  const close = React.useRef(onClose);
  close.current = onClose;
  React.useEffect(() => {
    if (!open || typeof window === "undefined") return;
    const prevFocus = typeof document !== "undefined" ? document.activeElement : null;
    function onKey(e) {
      if (e.key === "Escape") {
        e.preventDefault?.();
        close.current?.();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      if (prevFocus?.isConnected !== false) prevFocus?.focus?.();
    };
  }, [open]);

  if (!open) return null;

  const extraProps = dataAttr ? { [dataAttr]: "true" } : {};

  return h(
    "div",
    {
      ...extraProps,
      className: "sciauto-modal-backdrop",
      onClick: (e) => {
        if (e.target === e.currentTarget) onClose?.();
      },
    },
    h(
      "div",
      {
        role: "dialog",
        "aria-modal": "true",
        "aria-label": title || "对话框",
        className: "sciauto-modal-panel text-xs",
        style: { maxWidth },
      },
      h(
        "header",
        { className: "flex items-center justify-between gap-2 border-b px-4 py-3" },
        headerContent ?? h(
          "div",
          { className: "min-w-0" },
          h("strong", { className: "block truncate text-sm font-semibold text-foreground" }, title),
          subtitle && h("span", { className: "block truncate text-[11px] text-muted-foreground" }, subtitle),
        ),
        h(
          "div",
          { className: "flex items-center gap-1.5 shrink-0" },
          headerExtra,
          h(
            Button,
            { size: "icon-sm", variant: "ghost", "aria-label": "关闭弹窗", title: "关闭 (Esc)", onClick: onClose },
            CloseXSvg ? h(CloseXSvg, { className: "size-3.5" }) : "×",
          ),
        ),
      ),
      h("div", { className: "min-h-0 flex-1 space-y-3 overflow-y-auto p-4" }, children),
      footer,
    ),
  );
}
