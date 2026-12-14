// Pure-MIT StudioSelect (Viewport-Portaled WAI-ARIA Select Primitive) and Global StudioTooltip Engine (<kbd> Shortcut Parser & Zero-Title Native Suppression).
import * as jsxRt from "./sciauto-jsx-runtime.js";

function getReact() {
  return typeof jsxRt.n === "function" ? jsxRt.n() : jsxRt.default || jsxRt;
}

function flattenText(input) {
  if (input === null || input === undefined || typeof input === "boolean") return "";
  if (typeof input === "string" || typeof input === "number") return String(input);
  if (Array.isArray(input)) return input.map(flattenText).join("");
  if (typeof input === "object") {
    const kids = input.children !== undefined ? input.children : input.props?.children;
    return flattenText(kids);
  }
  return "";
}

export function extractSelectOptions(children, optionsProp = null) {
  const flat = [];
  if (Array.isArray(optionsProp) && optionsProp.length > 0) {
    for (const item of optionsProp) {
      if (item === null || item === undefined) continue;
      if (Array.isArray(item)) {
        flat.push({ value: String(item[0] ?? ""), label: String(item[1] ?? item[0] ?? ""), disabled: Boolean(item[2]), group: "" });
      } else if (typeof item === "object") {
        const v = item.value !== undefined && item.value !== null ? String(item.value) : String(item.label ?? "");
        flat.push({
          value: v,
          label: String(item.label ?? v),
          disabled: Boolean(item.disabled),
          group: item.group ? String(item.group) : "",
        });
      } else {
        flat.push({ value: String(item), label: String(item), disabled: false, group: "" });
      }
    }
    return flat;
  }

  const walk = (node, activeGroup = "") => {
    if (node === null || node === undefined || typeof node === "boolean") return;
    if (Array.isArray(node)) {
      for (const child of node) walk(child, activeGroup);
      return;
    }
    if (typeof node !== "object") return;
    const tag = typeof node.type === "string" ? node.type.toLowerCase() : "";
    const rawKids = node.children !== undefined ? node.children : node.props?.children;
    if (tag === "optgroup") {
      const grpLabel = String(node.props?.label || activeGroup || "");
      walk(rawKids, grpLabel);
      return;
    }
    if (tag === "option") {
      const label = flattenText(rawKids);
      const hasVal = node.props && "value" in node.props && node.props.value !== undefined && node.props.value !== null;
      const value = hasVal ? String(node.props.value) : label;
      flat.push({
        value,
        label: label || value,
        disabled: Boolean(node.props?.disabled),
        group: activeGroup,
      });
      return;
    }
    if (rawKids !== undefined) {
      walk(rawKids, activeGroup);
    }
  };

  walk(children, "");
  return flat;
}

let _selectIdSeq = 0;

function sanitizeSelectClass(raw = "") {
  if (!raw || typeof raw !== "string") return "";
  return raw
    .split(/\s+/)
    .filter((tok) => tok && tok !== "appearance-none")
    .join(" ");
}

function maybePortal(React, vnode, anchorEl) {
  const portalFn = jsxRt.createPortal || React?.createPortal || null;
  if (
    typeof portalFn === "function" &&
    typeof document !== "undefined" &&
    document.body &&
    typeof document.body.contains === "function" &&
    anchorEl &&
    document.body.contains(anchorEl)
  ) {
    return portalFn(vnode, document.body);
  }
  return vnode;
}

export function StudioSelect(props = {}) {
  const React = getReact();
  const h = React.createElement;
  const useState = React.useState || ((init) => [typeof init === "function" ? init() : init, () => {}]);
  const useRef = React.useRef || ((init) => ({ current: init }));
  const useEffect = React.useEffect || (() => {});
  const useCallback = React.useCallback || ((fn) => fn);

  const {
    value,
    defaultValue,
    onChange,
    disabled = false,
    id,
    name = "",
    className = "",
    style,
    title,
    options: optionsProp,
    placeholder = "请选择…",
    children,
    ...rest
  } = props;

  const flatOptions = extractSelectOptions(children, optionsProp);
  const isControlled = value !== undefined && value !== null;
  const [uncontrolledVal, setUncontrolledVal] = useState(() =>
    defaultValue !== undefined && defaultValue !== null
      ? String(defaultValue)
      : flatOptions[0]?.value ?? "",
  );
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);
  const [placement, setPlacement] = useState("bottom");
  const [floatingStyle, setFloatingStyle] = useState(null);

  const instanceIdRef = useRef(null);
  if (!instanceIdRef.current) {
    _selectIdSeq += 1;
    instanceIdRef.current = `sciauto-sselect-${_selectIdSeq}`;
  }
  const listboxId = `${id || instanceIdRef.current}-listbox`;

  const wrapRef = useRef(null);
  const triggerRef = useRef(null);
  const popoverRef = useRef(null);

  const rawValue = isControlled ? String(value) : uncontrolledVal;
  const selectedIdx = flatOptions.findIndex((o) => o.value === rawValue);
  const effectiveOption = selectedIdx >= 0 ? flatOptions[selectedIdx] : (!isControlled && flatOptions[0] ? flatOptions[0] : null);
  const currentValue = effectiveOption ? effectiveOption.value : rawValue;
  const displayLabel = effectiveOption ? effectiveOption.label : placeholder;

  const computeFloating = useCallback(() => {
    const trig = triggerRef.current;
    if (!trig || typeof trig.getBoundingClientRect !== "function" || typeof window === "undefined") {
      setFloatingStyle(null);
      setPlacement("bottom");
      return;
    }
    const rect = trig.getBoundingClientRect();
    if (!rect || (!rect.width && !rect.height)) {
      setFloatingStyle(null);
      setPlacement("bottom");
      return;
    }
    const vw = Number(window.innerWidth) || 1440;
    const vh = Number(window.innerHeight) || 900;
    const estRows = Math.max(1, flatOptions.length);
    const estHeight = Math.min(288, Math.max(76, estRows * 31 + 16));
    const spaceBelow = vh - rect.bottom - 10;
    const spaceAbove = rect.top - 10;
    const flipTop = spaceBelow < estHeight && spaceAbove > spaceBelow;
    const nextPlacement = flipTop ? "top" : "bottom";
    const desiredW = Math.min(Math.max(Math.round(rect.width), 156), Math.max(160, vw - 16));
    const clampedLeft = Math.max(8, Math.min(Math.round(rect.left), vw - desiredW - 8));
    const maxH = Math.max(120, Math.min(288, Math.floor(flipTop ? spaceAbove : spaceBelow)));

    setPlacement(nextPlacement);
    if (flipTop) {
      setFloatingStyle({
        position: "fixed",
        left: `${clampedLeft}px`,
        bottom: `${Math.round(vh - rect.top + 5)}px`,
        minWidth: `${desiredW}px`,
        maxWidth: `${Math.min(420, vw - 16)}px`,
        maxHeight: `${maxH}px`,
        zIndex: 9988,
      });
    } else {
      setFloatingStyle({
        position: "fixed",
        left: `${clampedLeft}px`,
        top: `${Math.round(rect.bottom + 5)}px`,
        minWidth: `${desiredW}px`,
        maxWidth: `${Math.min(420, vw - 16)}px`,
        maxHeight: `${maxH}px`,
        zIndex: 9988,
      });
    }
  }, [flatOptions.length]);

  useEffect(() => {
    if (!open) return;
    computeFloating();
    if (typeof document === "undefined") return;
    const onDown = (ev) => {
      const t = ev.target;
      if (wrapRef.current?.contains?.(t) || popoverRef.current?.contains?.(t)) return;
      setOpen(false);
    };
    const onKey = (ev) => {
      if (ev.key === "Escape") setOpen(false);
    };
    const onViewportChange = (ev) => {
      if (ev?.type === "scroll" && popoverRef.current?.contains?.(ev.target)) return;
      computeFloating();
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    if (typeof window !== "undefined") {
      window.addEventListener("resize", onViewportChange);
      window.addEventListener("scroll", onViewportChange, true);
    }
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
      if (typeof window !== "undefined") {
        window.removeEventListener("resize", onViewportChange);
        window.removeEventListener("scroll", onViewportChange, true);
      }
    };
  }, [open, computeFloating]);

  const commitValue = (nextVal) => {
    if (disabled) return;
    if (!isControlled) setUncontrolledVal(nextVal);
    setOpen(false);
    const synthetic = {
      type: "change",
      target: { value: nextVal, name },
      currentTarget: { value: nextVal, name },
      preventDefault() {},
      stopPropagation() {},
    };
    onChange?.(synthetic);
  };

  const firstEnabledIndex = () => flatOptions.findIndex((o) => !o.disabled);
  const lastEnabledIndex = () => {
    for (let i = flatOptions.length - 1; i >= 0; i--) {
      if (!flatOptions[i].disabled) return i;
    }
    return -1;
  };
  const stepEnabledIndex = (fromIdx, delta) => {
    if (!flatOptions.length) return -1;
    let cursor = fromIdx;
    for (let step = 0; step < flatOptions.length; step++) {
      cursor = (cursor + delta + flatOptions.length) % flatOptions.length;
      if (!flatOptions[cursor].disabled) return cursor;
    }
    return -1;
  };

  const openMenu = () => {
    if (disabled) return;
    const startIdx = selectedIdx >= 0 && !flatOptions[selectedIdx]?.disabled ? selectedIdx : firstEnabledIndex();
    setActiveIndex(startIdx);
    computeFloating();
    setOpen(true);
  };

  const handleKeyDown = (ev) => {
    if (disabled) return;
    const k = ev.key;
    if (!open) {
      if (k === "ArrowDown" || k === "ArrowUp" || k === "Enter" || k === " ") {
        ev.preventDefault?.();
        openMenu();
      }
      return;
    }
    if (k === "Escape" || k === "Tab") {
      if (k === "Escape") ev.preventDefault?.();
      setOpen(false);
      return;
    }
    if (k === "ArrowDown") {
      ev.preventDefault?.();
      setActiveIndex((idx) => stepEnabledIndex(idx < 0 ? -1 : idx, 1));
      return;
    }
    if (k === "ArrowUp") {
      ev.preventDefault?.();
      setActiveIndex((idx) => stepEnabledIndex(idx < 0 ? 0 : idx, -1));
      return;
    }
    if (k === "Home") {
      ev.preventDefault?.();
      setActiveIndex(firstEnabledIndex());
      return;
    }
    if (k === "End") {
      ev.preventDefault?.();
      setActiveIndex(lastEnabledIndex());
      return;
    }
    if (k === "Enter" || k === " ") {
      ev.preventDefault?.();
      const picked = flatOptions[activeIndex];
      if (picked && !picked.disabled) commitValue(picked.value);
    }
  };

  const forwardAttrs = {};
  for (const [k, v] of Object.entries(rest)) {
    if (k.startsWith("data-") || k.startsWith("aria-")) forwardAttrs[k] = v;
  }

  // Group options preserving declaration order
  const renderRows = [];
  let lastGroup = "";
  flatOptions.forEach((opt, idx) => {
    if (opt.group && opt.group !== lastGroup) {
      lastGroup = opt.group;
      renderRows.push(
        h(
          "div",
          { key: `grp-${opt.group}-${idx}`, role: "presentation", className: "sciauto-studio-select-group" },
          opt.group,
        ),
      );
    }
    const isSelected = opt.value === currentValue;
    const isFocused = idx === activeIndex;
    renderRows.push(
      h(
        "button",
        {
          key: `opt-${opt.value}-${idx}`,
          id: `${listboxId}-opt-${idx}`,
          type: "button",
          role: "option",
          "aria-selected": isSelected,
          "data-option-value": opt.value,
          "data-selected": String(isSelected),
          "data-focused": String(isFocused),
          disabled: opt.disabled,
          onMouseEnter: () => {
            if (!opt.disabled) setActiveIndex(idx);
          },
          onClick: (ev) => {
            ev.stopPropagation?.();
            if (!opt.disabled) commitValue(opt.value);
          },
          className: "sciauto-studio-select-option",
        },
        h("span", { className: "sciauto-studio-select-opt-label" }, opt.label),
        isSelected &&
          h(
            "svg",
            {
              viewBox: "0 0 16 16",
              fill: "none",
              stroke: "currentColor",
              strokeWidth: "2",
              strokeLinecap: "round",
              strokeLinejoin: "round",
              "aria-hidden": "true",
              className: "sciauto-studio-select-check",
            },
            h("polyline", { points: "3.5 8.5 6.5 11.5 12.5 4.5" }),
          ),
      ),
    );
  });

  const listboxNode =
    open &&
    h(
      "div",
      {
        ref: popoverRef,
        id: listboxId,
        role: "listbox",
        "aria-label": forwardAttrs["aria-label"] || title || undefined,
        "data-studio-select-popover": "true",
        "data-placement": placement,
        style: floatingStyle || undefined,
        onKeyDown: handleKeyDown,
        className: "sciauto-studio-select-popover",
      },
      renderRows,
    );

  const cleanedCls = sanitizeSelectClass(className);
  const fullWidth = /\bw-full\b|\bflex-1\b/.test(cleanedCls);

  return h(
    "div",
    {
      ref: wrapRef,
      className: `sciauto-studio-select-wrap ${fullWidth ? "w-full" : ""}`.trim(),
    },
    h(
      "button",
      {
        ...forwardAttrs,
        ref: triggerRef,
        id,
        name: name || undefined,
        type: "button",
        role: "combobox",
        "aria-haspopup": "listbox",
        "aria-expanded": open,
        "aria-controls": open ? listboxId : undefined,
        "aria-activedescendant": open && activeIndex >= 0 ? `${listboxId}-opt-${activeIndex}` : undefined,
        "data-studio-select": "true",
        "data-value": currentValue,
        disabled,
        title,
        style,
        onClick: () => (open ? setOpen(false) : openMenu()),
        onChange: (ev) => {
          if (ev?.target?.value !== undefined) commitValue(String(ev.target.value));
        },
        onKeyDown: handleKeyDown,
        className: `sciauto-studio-select-trigger ${cleanedCls}`.trim(),
      },
      h("span", { className: "sciauto-studio-select-label" }, displayLabel),
      h(
        "svg",
        {
          viewBox: "0 0 16 16",
          fill: "none",
          stroke: "currentColor",
          strokeWidth: "1.75",
          strokeLinecap: "round",
          strokeLinejoin: "round",
          "aria-hidden": "true",
          className: "sciauto-studio-select-chevron",
        },
        h("polyline", { points: "4.25 6.25 8 10 11.75 6.25" }),
      ),
    ),
    listboxNode ? maybePortal(React, listboxNode, triggerRef.current) : null,
  );
}

/* ============================================================================
 * StudioTooltip: Smart <kbd> Shortcut Parser & Zero-Title Global Singleton
 * ========================================================================== */

const SHORTCUT_TOKEN_RE =
  /^(?:(?:Ctrl|Control|Cmd|Command|Alt|Option|Opt|Shift|Meta|Win|Super|⌘|⌥|⇧|⌃)\s*\+\s*)*[A-Za-z0-9`[\]\\;',./=-]|^(?:Enter|Return|Esc|Escape|Tab|Space|Backspace|Delete|Up|Down|Left|Right|Home|End|PageUp|PageDown|F[1-9]|F1[0-2]|↵)$|^\/[a-z][a-z0-9-]{1,20}$/i;

function extractShortcutPills(parenBody = "") {
  const raw = String(parenBody || "").trim();
  if (!raw || raw.length > 36) return [];

  // Direct slash command such as /btw or /doctor
  if (/^\/[a-z][a-z0-9-]{1,20}$/i.test(raw)) {
    return [raw];
  }

  // Compound e.g. "Enter，换行 Shift+Enter" -> extract recognizable key chords
  if (/(?:Ctrl|Cmd|Shift|Alt|Enter|Esc|Tab|⌘|⇧|⌥)/i.test(raw) && !/[：:]/.test(raw)) {
    const slashOrChordMatches = raw.match(
      /(?:(?:Ctrl|Control|Cmd|Command|Alt|Opt|Shift|Meta|⌘|⌥|⇧|⌃)\+)+[A-Za-z0-9`[\]\\;',./=-]+|\b(?:Enter|Esc|Escape|Tab|Space|F[1-9]|F1[0-2])\b|\/[a-z][a-z0-9-]{1,20}/gi,
    );
    if (slashOrChordMatches && slashOrChordMatches.length > 0) {
      if (slashOrChordMatches.length === 1 && slashOrChordMatches[0] === raw && raw.includes("+")) {
        return raw.split("+").map((s) => s.trim()).filter(Boolean);
      }
      return slashOrChordMatches;
    }
  }

  if (SHORTCUT_TOKEN_RE.test(raw)) {
    return raw.includes("+") ? raw.split("+").map((s) => s.trim()).filter(Boolean) : [raw];
  }
  return [];
}

export function parseTooltipContent(rawText = "") {
  const clean = String(rawText || "").replace(/\s+/g, " ").trim();
  if (!clean) return { label: "", shortcuts: [] };

  const parenMatch = /^(.*?)\s*[（(]([^（）()]{1,38})[)）]\s*$/.exec(clean);
  if (parenMatch) {
    const baseLabel = parenMatch[1].trim();
    const pills = extractShortcutPills(parenMatch[2]);
    if (baseLabel && pills.length > 0) {
      return { label: baseLabel, shortcuts: pills };
    }
  }
  return { label: clean, shortcuts: [] };
}

const nativeTitleTags = new Set(["IFRAME", "TITLE", "STYLE", "SCRIPT", "HTML", "HEAD"]);
const generatedLabels = new WeakMap();

function syncTooltipLabel(el, title) {
  const current = el.getAttribute("aria-label");
  if (current && current !== generatedLabels.get(el)) {
    generatedLabels.delete(el);
    return;
  }
  if (el.getAttribute("aria-labelledby") || String(el.textContent || "").trim()) return;
  const { label } = parseTooltipContent(title);
  if (label && current !== label) {
    generatedLabels.set(el, label);
    el.setAttribute("aria-label", label);
  }
}

export function migrateElementTitle(el) {
  if (el?.nodeType !== 1 || nativeTitleTags.has(String(el.tagName).toUpperCase())) return false;
  if (el.getAttribute?.("data-sciauto-no-tip") === "true") return false;
  const raw = el.getAttribute?.("title");
  if (raw == null) return false;
  el.removeAttribute("title");
  const title = raw.trim();
  if (title && title !== el.getAttribute("data-sciauto-tip")) {
    el.setAttribute("data-sciauto-tip", title);
  }
  if (title) syncTooltipLabel(el, title);
  return true;
}

function sweepSubtreeTitles(root) {
  migrateElementTitle(root);
  for (const el of root.querySelectorAll?.("[title]") || []) migrateElementTitle(el);
}

function hasAddedAncestor(node, added) {
  for (let parent = node.parentNode; parent; parent = parent.parentNode) {
    if (added.has(parent)) return true;
  }
  return false;
}

// Resolve the final tree after a render, including moves within the same batch.
function migrateChangedTitles(body, records) {
  const added = new Set(), changed = new Set();
  for (const record of records) {
    if (record.type === "attributes") {
      if (record.attributeName === "title") changed.add(record.target);
    } else {
      for (const node of record.addedNodes) if (node.nodeType === 1) added.add(node);
    }
  }
  for (const node of added) {
    if (!hasAddedAncestor(node, added) && body.contains(node)) sweepSubtreeTitles(node);
  }
  for (const node of changed) {
    if (node.hasAttribute("title") && body.contains(node)) migrateElementTitle(node);
  }
}

function createTooltip(doc) {
  const existing = doc.getElementById?.("sciauto-studio-tooltip");
  if (existing) return existing;
  const tip = doc.createElement("div");
  tip.setAttribute("id", "sciauto-studio-tooltip");
  tip.setAttribute("role", "tooltip");
  tip.setAttribute("data-studio-tooltip", "true");
  tip.setAttribute("data-open", "false");
  tip.setAttribute("aria-hidden", "true");
  tip.className = "sciauto-studio-tooltip";
  return doc.body.appendChild(tip);
}

function fillTooltip(doc, tip, label, shortcuts) {
  function append(parent, tag, name, text = "") {
    const el = doc.createElement(tag);
    el.className = "sciauto-studio-" + name;
    el.textContent = text;
    return parent.appendChild(el);
  }
  tip.textContent = "";
  append(tip, "span", "tooltip-label", label);
  if (shortcuts.length) {
    const group = append(tip, "span", "tooltip-kbds");
    for (const key of shortcuts) append(group, "kbd", "kbd", key);
  }
  append(tip, "span", "tooltip-arrow").setAttribute("aria-hidden", "true");
}

function placeTooltip(win, tip, rect, width) {
  if (!rect || !(rect.width || rect.height)) return;
  const vw = Number(win?.innerWidth) || 1440;
  const vh = Number(win?.innerHeight) || 900;
  const below = rect.top < 44 && vh - rect.bottom > 44;
  const inset = 8 + Math.min(320, Math.max(72, width)) / 2;
  const center = Math.max(inset, Math.min(vw - inset, rect.left + rect.width / 2));
  tip.setAttribute("data-placement", below ? "bottom" : "top");
  tip.style.left = Math.round(center) + "px";
  tip.style.top = below ? Math.round(rect.bottom + 8) + "px" : "auto";
  tip.style.bottom = below ? "auto" : Math.round(vh - rect.top + 8) + "px";
}

function tooltipHost(doc, tip, node) {
  while (node?.nodeType === 1 && node !== doc.body && node !== doc.documentElement) {
    if (node === tip) return null;
    if (node.hasAttribute?.("title")) migrateElementTitle(node);
    if (node.hasAttribute?.("data-sciauto-tip")) return node;
    node = node.parentNode;
  }
  return null;
}

function bindTooltipEvents(doc, win, enter, leave, dismiss) {
  const listeners = [
    [doc, "mouseover", enter, true], [doc, "focusin", enter, true],
    [doc, "mouseout", leave, true],
    ...["focusout", "pointerdown", "mousedown", "keydown", "wheel"].map(type => [doc, type, dismiss, true]),
    [win, "scroll", dismiss, true], [win, "blur", dismiss], [win, "resize", dismiss],
  ];
  for (const [target, ...args] of listeners) target?.addEventListener(...args);
  return () => {
    for (const [target, ...args] of listeners) target?.removeEventListener(...args);
  };
}

function observeTitles(body, refresh) {
  sweepSubtreeTitles(body);
  if (typeof globalThis.MutationObserver !== "function") return;
  const observer = new globalThis.MutationObserver(records => {
    migrateChangedTitles(body, records);
    refresh();
  });
  observer.observe(body, { subtree: true, childList: true, attributes: true, attributeFilter: ["title", "data-sciauto-tip"] });
  return observer;
}

function activateTooltips(doc, win, options) {
  const openDelayMs = Number.isFinite(options.openDelayMs) ? options.openDelayMs : 140;
  const warmWindowMs = Number.isFinite(options.warmWindowMs) ? options.warmWindowMs : 400;
  const tip = createTooltip(doc);
  let active = null, timer = null, lastShownAt = 0, shown = "";

  function hide(markWarm = false) {
    clearTimeout(timer);
    active = null;
    if (!shown) return;
    if (markWarm) lastShownAt = Date.now();
    shown = "";
    tip.setAttribute("data-open", "false");
    tip.setAttribute("aria-hidden", "true");
  }

  function show() {
    if (!active || active.isConnected === false || active.getAttribute("aria-expanded") === "true") return hide();
    const raw = active.getAttribute("data-sciauto-tip") || "";
    const { label, shortcuts } = parseTooltipContent(raw);
    if (!label) return hide();
    fillTooltip(doc, tip, label, shortcuts);
    placeTooltip(win, tip, active.getBoundingClientRect?.(), raw.length * 11 + shortcuts.length * 26);
    tip.setAttribute("data-open", "true");
    tip.setAttribute("aria-hidden", "false");
    shown = raw;
    lastShownAt = Date.now();
  }

  function enter(event) {
    const host = tooltipHost(doc, tip, event.target);
    if (!host) return hide(true);
    if (host === active) return;
    clearTimeout(timer);
    active = host;
    if (shown || Date.now() - lastShownAt <= warmWindowMs) show();
    else timer = setTimeout(show, openDelayMs);
  }

  function leave(event) {
    if (active && !tooltipHost(doc, tip, event.relatedTarget)) hide(true);
  }

  const observer = observeTitles(doc.body, () => {
    if (active && !doc.body.contains(active)) return hide();
    if (shown && active.getAttribute("data-sciauto-tip") !== shown) show();
  });
  const detach = bindTooltipEvents(doc, win, enter, leave, () => hide());
  return () => {
    hide();
    observer?.disconnect();
    detach();
    tip.parentNode?.removeChild(tip);
  };
}

const mountedTooltips = new WeakMap();

export function mountStudioTooltipSystem(options = {}) {
  const doc = options.doc || globalThis.document;
  if (!doc?.body) return () => {};
  let entry = mountedTooltips.get(doc);
  if (!entry) {
    entry = { refs: 0, destroy: activateTooltips(doc, options.win || globalThis.window, options) };
    mountedTooltips.set(doc, entry);
  }
  entry.refs++;
  return () => {
    if (!entry) return;
    if (--entry.refs === 0) {
      entry.destroy();
      mountedTooltips.delete(doc);
    }
    entry = null;
  };
}
