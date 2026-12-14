// Accessible WAI-ARIA Tabs primitive with roving tabindex and Arrow/Home/End keyboard navigation.
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";

const React = react(),
  h = React.createElement;

export function WorkspaceHeader({title, badge, children, ...attributes}) {
  return h("header", {...attributes, className: "sciauto-workspace-header"},
    h("div", { className: "sciauto-workspace-heading" },
      h("h1", { className: "sciauto-workspace-title" }, title), badge),
    children);
}

export function AccessibleTabs({label, items = [], activeId, onSelect, itemAttribute,
  className = "sciauto-subtab-bar", tabClass, size = "sm", segmented = false}) {
  const tabs = items.map(item => Array.isArray(item)
    ? {id:item[0], label:item[1], icon:item[2]} : item);
  const enabled = tabs.filter(tab => !tab.disabled);
  const current = enabled.find(tab => tab.id === activeId) || enabled[0];
  const pill = tabClass || className === "sciauto-subtab-bar";

  function onKeyDown(e, tab) {
    if (tab.disabled || e.altKey || e.ctrlKey || e.metaKey) return;
    const pos = enabled.indexOf(tab);
    let next;
    switch (e.key) {
      case "ArrowRight": next = enabled[(pos + 1) % enabled.length]; break;
      case "ArrowLeft": next = enabled[(pos + enabled.length - 1) % enabled.length]; break;
      case "Home": next = enabled[0]; break;
      case "End": next = enabled[enabled.length - 1]; break;
      default: return;
    }
    e.preventDefault();
    const buttons = e.currentTarget?.parentNode?.querySelectorAll?.('[role="tab"]');
    buttons?.[tabs.indexOf(next)]?.focus?.();
    if (next !== tab || enabled.length===1) onSelect?.(next.id);
  }

  return h("div", {role:"tablist", "aria-label":label, className:segmented ? "sciauto-segmented" : className},
    tabs.map(tab => {
      const selected = tab === current;
      return h(pill || segmented ? "button" : Button, {
        type:"button", key:tab.id, role:"tab", disabled:!!tab.disabled,
        "aria-selected":selected, "data-active":String(selected), tabIndex:selected ? 0 : -1,
        ...(itemAttribute && {[itemAttribute]:tab.id}),
        ...(pill || segmented ? {className:segmented ? "sciauto-segmented-btn" : tabClass || "sciauto-subtab-pill"}
          : {size, variant:selected ? "secondary" : "ghost"}),
        onClick:() => !tab.disabled && onSelect?.(tab.id), onKeyDown:e => onKeyDown(e, tab),
      }, tab.icon && h(tab.icon, {className:"size-3.5 shrink-0", "aria-hidden":true}), tab.label);
    }));
}
