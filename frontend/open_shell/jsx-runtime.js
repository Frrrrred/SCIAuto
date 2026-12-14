// Clean-room MIT reactive VDOM, Keyed Reconciler, Hooks, ErrorBoundary, and HTML snapshot runtime for SCIAuto Open Shell.

const SVG_NS = "http://www.w3.org/2000/svg";
const SVG_TAGS = new Set([
  "svg", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon",
  "g", "defs", "linearGradient", "stop", "clipPath", "text", "tspan", "foreignObject",
]);

const Fragment = Symbol.for("sciauto.fragment");
const Suspense = Symbol.for("sciauto.suspense");
const Portal = Symbol.for("sciauto.portal");

export function createPortal(children, container, key = null) {
  return {
    $$vnode: true,
    type: Portal,
    props: { container },
    children: normalizeChildren(Array.isArray(children) ? children : [children]),
    key: key !== undefined && key !== null ? String(key) : null,
  };
}

function normalizeChildren(items) {
  const out = [];
  for (const item of items) {
    if (Array.isArray(item)) {
      out.push(normalizeChildren(item));
    } else if (item === null || item === undefined || item === false || item === true) {
      // Preserve structural slot index so conditional && siblings never shift downstream DOM/hook keys
      out.push(null);
    } else {
      out.push(item);
    }
  }
  return out;
}

function createElement(type, props, ...rawChildren) {
  const normalizedProps = props ? { ...props } : {};
  const sourceChildren =
    rawChildren.length > 0
      ? rawChildren
      : normalizedProps.children !== undefined
        ? Array.isArray(normalizedProps.children)
          ? normalizedProps.children
          : [normalizedProps.children]
        : [];
  const children = normalizeChildren(sourceChildren);
  const key = normalizedProps.key !== undefined && normalizedProps.key !== null ? String(normalizedProps.key) : null;
  delete normalizedProps.key;
  delete normalizedProps.children;
  return { $$vnode: true, type, props: normalizedProps, children, key };
}

export class Component {
  constructor(props) {
    this.props = props || {};
    this.state = {};
    this._instance = null;
  }
  setState(partial) {
    const next = typeof partial === "function" ? partial(this.state, this.props) : partial;
    this.state = { ...(this.state || {}), ...(next || {}) };
    if (this._instance?.scheduleUpdate) this._instance.scheduleUpdate();
  }
}

export class ErrorBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, message: "" };
  }
  static getDerivedStateFromError(error) {
    return {
      hasError: true,
      message: error?.message ? String(error.message) : "未知渲染异常",
    };
  }
  reset = () => {
    this.setState({ hasError: false, message: "" });
    if (typeof this.props?.onReset === "function") {
      this.props.onReset();
    }
  };
  render() {
    if (this.state?.hasError) {
      const title = this.props?.fallbackTitle || "局部面板渲染遇到异常";
      return createElement(
        "div",
        {
          role: "alert",
          "data-error-boundary": "true",
          className: "sciauto-rail-card space-y-1.5 border-amber-500/40 text-xs",
        },
        createElement("strong", { className: "block text-amber-500" }, title),
        createElement("p", { className: "font-mono text-[11px] text-muted-foreground" }, this.state.message),
        createElement(
          "button",
          {
            type: "button",
            "data-error-boundary-retry": "true",
            onClick: this.reset,
            className: "sciauto-btn sciauto-btn-outline sciauto-btn-sm",
          },
          "重试渲染",
        ),
      );
    }
    return createElement(Fragment, null, ...(Array.isArray(this.props?.children) ? this.props.children : [this.props?.children]));
  }
}

let activeComponent = null;
let activeHookIndex = 0;

function ensureActiveHook(kind) {
  if (!activeComponent) {
    throw new Error(`Hook ${kind} called outside component render`);
  }
  const hooks = activeComponent.hooks;
  const idx = activeHookIndex++;
  if (idx >= hooks.length) {
    hooks.push({ kind, initialized: false });
  }
  return hooks[idx];
}

function depsSame(a, b) {
  if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) {
    if (!Object.is(a[i], b[i])) return false;
  }
  return true;
}

function useState(initial) {
  return useReducer((value, next) => typeof next === "function" ? next(value) : next,
    initial, value => typeof value === "function" ? value() : value);
}

function useReducer(reducer, initialArg, initFn) {
  const slot = ensureActiveHook("reducer");
  const comp = activeComponent;
  slot.reducer = reducer;
  if (!slot.initialized) {
    slot.value = typeof initFn === "function" ? initFn(initialArg) : initialArg;
    slot.initialized = true;
    slot.dispatch = action => {
      if (!comp.root) return;
      const next = slot.reducer(slot.value, action);
      if (Object.is(slot.value, next)) return;
      slot.value = next;
      comp.root.scheduleRender();
    };
  }
  return [slot.value, slot.dispatch];
}

function useRef(initialValue = null) {
  const slot = ensureActiveHook("ref");
  if (!slot.initialized) {
    slot.value = { current: initialValue };
    slot.initialized = true;
  }
  return slot.value;
}

function clearEffect(slot) {
  const cleanup = slot.cleanup;
  slot.cleanup = null;
  if (typeof cleanup === "function") {
    try { cleanup(); } catch { /* Continue cleaning up sibling effects. */ }
  }
}

function recordEffect(slot, fn, deps, layout) {
  const comp = activeComponent;
  if (!slot.initialized || !deps || !depsSame(slot.deps, deps)) {
    slot.initialized = true;
    slot.deps = deps ? [...deps] : null;
    slot.pending = () => {
      clearEffect(slot);
      if (slot.disposed) return;
      const cleanup = fn();
      slot.cleanup = typeof cleanup === "function" ? cleanup : null;
      // A layout or passive effect may synchronously unmount its own component.
      if (slot.disposed) clearEffect(slot);
    };
    if (comp?.root) {
      if (layout) comp.root.pendingLayoutEffects.push(slot);
      else comp.root.pendingEffects.push(slot);
    }
  }
}

function useEffect(fn, deps) {
  recordEffect(ensureActiveHook("effect"), fn, deps, false);
}

function useLayoutEffect(fn, deps) {
  recordEffect(ensureActiveHook("layoutEffect"), fn, deps, true);
}

function useMemo(factory, deps) {
  const slot = ensureActiveHook("memo");
  if (!slot.initialized || !deps || !depsSame(slot.deps, deps)) {
    slot.value = factory();
    slot.deps = deps ? [...deps] : null;
    slot.initialized = true;
  }
  return slot.value;
}

function useCallback(fn, deps) {
  return useMemo(() => fn, deps);
}

function useSyncExternalStore(subscribe, getSnapshot) {
  const value = getSnapshot();
  const [, force] = useReducer((x) => x + 1, 0);
  useEffect(() => subscribe(() => force()), [subscribe]);
  return value;
}

function createContext(defaultValue) {
  const ctx = {
    _currentValue: defaultValue,
    Provider({ value, children }) {
      ctx._currentValue = value;
      return createElement(Fragment, null, ...(Array.isArray(children) ? children : [children]));
    },
  };
  return ctx;
}

function useContext(ctx) {
  return ctx ? ctx._currentValue : undefined;
}

function memo(Comp) {
  return Comp;
}

function lazy(loader) {
  let resolved, pending;
  function load() {
    if (resolved) return Promise.resolve(resolved);
    return pending ??= Promise.resolve().then(loader).then(mod => {
      const view = mod?.default || mod;
      if (typeof view !== "function") throw Error("未找到可用的面板组件");
      return resolved = view;
    }).finally(() => { pending = null; });
  }
  return function LazyWrapper(props) {
    const [result, setResult] = useState(() => ({view:resolved}));
    useEffect(() => {
      if (result.view) return;
      let active = true;
      load().then(view => active && setResult({view}), error => active && setResult({error}));
      return () => { active = false; };
    }, []);
    if ("error" in result) throw result.error;
    if (!result.view) return null;
    return createElement(result.view, props, ...(Array.isArray(props?.children) ? props.children : [props?.children]));
  };
}

function escapeHtml(text) {
  return String(text)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function styleObjToCss(styleObj) {
  if (!styleObj || typeof styleObj !== "object") return String(styleObj || "");
  return Object.entries(styleObj)
    .filter(([, v]) => v !== null && v !== undefined && v !== "")
    .map(([k, v]) => `${k.replace(/[A-Z]/g, (m) => "-" + m.toLowerCase())}:${v}`)
    .join(";");
}

function childSlotKey(parentPath, child, idx) {
  if (child && typeof child === "object" && !Array.isArray(child) && child.key !== null && child.key !== undefined) {
    return `${parentPath}/$k:${child.key}`;
  }
  return idx === undefined ? parentPath : `${parentPath}/${idx}`;
}

const SVG_ATTR_MAP = {
  strokeWidth: "stroke-width",
  strokeLinecap: "stroke-linecap",
  strokeLinejoin: "stroke-linejoin",
  strokeDasharray: "stroke-dasharray",
  strokeDashoffset: "stroke-dashoffset",
  strokeOpacity: "stroke-opacity",
  fillOpacity: "fill-opacity",
  fillRule: "fill-rule",
  clipRule: "clip-rule",
  clipPath: "clip-path",
  textAnchor: "text-anchor",
  dominantBaseline: "dominant-baseline",
  fontSize: "font-size",
  fontWeight: "font-weight",
  fontFamily: "font-family",
  fontStyle: "font-style",
  stopColor: "stop-color",
  stopOpacity: "stop-opacity",
  vectorEffect: "vector-effect",
};

function attributeName(key, svg) {
  if (key === "className") return "class";
  if (key === "htmlFor") return "for";
  if (key === "tabIndex") return "tabindex";
  return svg ? SVG_ATTR_MAP[key] || key : key;
}

const typeIds = new WeakMap();
let nextTypeId = 0;
function componentKey(path, type) {
  if (!typeIds.has(type)) typeIds.set(type, ++nextTypeId);
  return path + "@" + (type.displayName || type.name || "Component") + ":" + typeIds.get(type);
}

function renderComponent(comp, type, props, children) {
  const previous = activeComponent, index = activeHookIndex;
  activeComponent = comp;
  activeHookIndex = 0;
  try {
    const input = { ...props, children };
    if (!(type.prototype instanceof Component)) return type(input);
    if (!comp.classInst) {
      comp.classInst = new type(input);
      if (comp.root) comp.classInst._instance = { scheduleUpdate: () => comp.root?.scheduleRender() };
    }
    comp.classInst.props = input;
    return comp.classInst.render();
  } finally {
    activeComponent = previous;
    activeHookIndex = index;
  }
}

export function renderToHtml(vnode, rootCtx = { componentStore: new Map(), pendingEffects: [], pendingLayoutEffects: [] }, pathKey = childSlotKey("r", vnode)) {
  if (vnode === null || vnode === undefined || typeof vnode === "boolean") return "";
  if (typeof vnode === "string" || typeof vnode === "number") return escapeHtml(vnode);
  if (Array.isArray(vnode)) {
    return vnode.map((child, idx) => renderToHtml(child, rootCtx, childSlotKey(pathKey, child, idx))).join("");
  }
  if (!vnode.$$vnode) return escapeHtml(String(vnode));
  const { type, props, children } = vnode;
  if (type === Fragment || type === Suspense || type === Portal) {
    return children.map((child, idx) => renderToHtml(child, rootCtx, childSlotKey(pathKey, child, idx))).join("");
  }
  if (typeof type === "function") {
    const compKey = componentKey(pathKey, type);
    let comp = rootCtx.componentStore.get(compKey);
    if (!comp) {
      comp = { hooks: [], root: null, classInst: null };
      rootCtx.componentStore.set(compKey, comp);
    }
    try {
      const subTree = renderComponent(comp, type, props, children);
      return renderToHtml(subTree, rootCtx, childSlotKey(`${compKey}>`, subTree));
    } catch (err) {
      if (comp.classInst && typeof type.getDerivedStateFromError === "function") {
        comp.classInst.state = { ...(comp.classInst.state || {}), ...type.getDerivedStateFromError(err) };
        const fallback = comp.classInst.render();
        return renderToHtml(fallback, rootCtx, childSlotKey(`${compKey}!`, fallback));
      }
      throw err;
    }
  }
  const tag = String(type);
  const isSvgTag = SVG_TAGS.has(tag);
  const attrs = [];
  for (const [k, v] of Object.entries(props || {})) {
    const isAria = k.startsWith("aria-");
    if (v === null || v === undefined || (v === false && !isAria) || k === "ref" || k.startsWith("on")) continue;
    const attrName = attributeName(k, isSvgTag);
    if (k === "style") {
      const css = styleObjToCss(v);
      if (css) attrs.push(`style="${escapeHtml(css)}"`);
    } else if (typeof v === "boolean" && isAria) {
      attrs.push(`${attrName}="${v ? "true" : "false"}"`);
    } else if (v === true) {
      attrs.push(attrName);
    } else {
      attrs.push(`${attrName}="${escapeHtml(v)}"`);
    }
  }
  const openTag = attrs.length ? `<${tag} ${attrs.join(" ")}>` : `<${tag}>`;
  const inner = children.map((child, idx) => renderToHtml(child, rootCtx, childSlotKey(pathKey, child, idx))).join("");
  return `${openTag}${inner}</${tag}>`;
}

function setRef(ref, value) {
  if (typeof ref === "function") ref(value);
  else if (ref && typeof ref === "object") ref.current = value;
}

function removeListener(el, key) {
  const listener = el._sciautoListeners?.[key];
  if (!listener) return;
  el.removeEventListener(listener.evName, listener.wrapped);
  delete el._sciautoListeners[key];
}

function releaseNode(el) {
  if (el.nodeType !== 1) return;
  for (const key of Object.keys(el._sciautoListeners || {})) removeListener(el, key);
  const ref = el._sciautoProps?.ref;
  if (typeof ref === "function" || ref?.current === el) setRef(ref, null);
  el._sciautoProps = null;
  for (const child of el.childNodes) releaseNode(child);
}

function updateListener(el, k, v) {
  if (typeof v !== "function") return removeListener(el, k);
  const listeners = el._sciautoListeners || (el._sciautoListeners = {});
  const evName =
    k === "onDoubleClick"
      ? "dblclick"
      : k === "onChange" &&
          (el.tagName === "INPUT" || el.tagName === "TEXTAREA") &&
          el.type !== "checkbox" &&
          el.type !== "radio" &&
          el.type !== "file"
        ? "input"
        : k.slice(2).toLowerCase();
  if (listeners[k]?.evName !== evName) {
    removeListener(el, k);
    const wrapped = event => listeners[k]?.raw(event);
    listeners[k] = { evName, wrapped, raw: v };
    el.addEventListener(evName, wrapped);
  } else listeners[k].raw = v;
}

// Reassigning src on a live iframe can navigate it again even when the URL is identical.
function syncAttribute(el, name, value) {
  if (el.getAttribute?.(name) === value) return;
  if (value === null) el.removeAttribute(name);
  else el.setAttribute(name, value);
}

function syncProperty(el, key, value) {
  if (el[key] !== value) el[key] = value;
}

const booleanProps = new Set(["disabled", "hidden", "required", "readOnly", "multiple"]);

function syncProp(el, k, v, isSvg) {
  if (k.startsWith("on")) return updateListener(el, k, v);
  if (k === "className" && !isSvg) return syncProperty(el, k, v ? String(v) : "");
  if (k === "style") return syncAttribute(el, k, styleObjToCss(v) || null);
  if (k === "value" && k in el) return syncProperty(el, k, String(v ?? ""));
  if (k === "checked" && k in el) return syncProperty(el, k, Boolean(v));
  if (booleanProps.has(k)) {
    syncProperty(el, k, Boolean(v));
    return syncAttribute(el, k.toLowerCase(), v ? "" : null);
  }
  const absent = v == null || (v === false && !k.startsWith("aria-")) || (k === "className" && !v);
  syncAttribute(el, attributeName(k, isSvg), absent ? null : String(v));
}

function applyDomProps(el, nextProps, prevProps = {}, isSvg = false) {
  if (prevProps.ref !== nextProps.ref) {
    setRef(prevProps.ref, null);
    setRef(nextProps.ref, el);
  }
  for (const k of Object.keys(prevProps)) {
    if (k in nextProps || k === "ref" || k === "value" || k === "checked") continue;
    syncProp(el, k, null, isSvg);
  }
  for (const [k, v] of Object.entries(nextProps)) {
    if (k !== "ref") syncProp(el, k, v, isSvg);
  }
}

export function createRoot(container) {
  const doc = container.ownerDocument;
  const rootState = {
    rootVnode: null,
    scheduled: false,
    components: new Map(),
    seenComponents: new Set(),
    portals: new Map(),
    activePortals: new Map(),
    pendingLayoutEffects: [],
    pendingEffects: [],
    scheduleRender() {
      if (rootState.scheduled) return;
      rootState.scheduled = true;
      queueMicrotask(() => {
        rootState.scheduled = false;
        commitRender();
      });
    },
  };

  function renderComponentWithBoundaries(type, props, children, compId, inSvg, out) {
    const start = out.length;
    rootState.seenComponents.add(compId);
    let comp = rootState.components.get(compId);
    if (!comp) {
      comp = { id: compId, hooks: [], root: rootState, classInst: null };
      rootState.components.set(compId, comp);
    }
    try {
      const rendered = renderComponent(comp, type, props, children);
      expandToDomDescriptors(rendered, childSlotKey(`${compId}>`, rendered), inSvg, out);
    } catch (err) {
      if (comp.classInst && typeof type.getDerivedStateFromError === "function") {
        // The fallback replaces the entire failed subtree, including its effects and portals.
        out.length = start;
        const subtree = compId + ">";
        for (const id of rootState.seenComponents) {
          if (id.startsWith(subtree)) rootState.seenComponents.delete(id);
        }
        for (const key of rootState.activePortals.keys()) {
          if (key.startsWith(subtree)) rootState.activePortals.delete(key);
        }
        comp.classInst.state = { ...(comp.classInst.state || {}), ...type.getDerivedStateFromError(err) };
        if (typeof comp.classInst.componentDidCatch === "function") {
          comp.classInst.componentDidCatch(err, { componentStack: compId });
        }
        const fallbackTree = comp.classInst.render();
        expandToDomDescriptors(fallbackTree, childSlotKey(`${compId}!`, fallbackTree), inSvg, out);
      } else {
        throw err;
      }
    }
  }

  function expandToDomDescriptors(vnode, pathKey, inSvg = false, out = []) {
    if (vnode === null || vnode === undefined || typeof vnode === "boolean") return out;
    if (typeof vnode === "string" || typeof vnode === "number") {
      out.push({ kind: "text", text: String(vnode), reconcileKey: pathKey });
      return out;
    }
    if (Array.isArray(vnode)) {
      vnode.forEach((c, idx) => expandToDomDescriptors(c, childSlotKey(pathKey, c, idx), inSvg, out));
      return out;
    }
    if (!vnode.$$vnode) {
      out.push({ kind: "text", text: String(vnode), reconcileKey: pathKey });
      return out;
    }
    const { type, props, children } = vnode;
    if (type === Portal) {
      const targetDom = props?.container;
      if (targetDom && typeof targetDom.appendChild === "function") {
        const portalDescs = [];
        children.forEach((c, idx) => expandToDomDescriptors(c, childSlotKey(`${pathKey}$p`, c, idx), false, portalDescs));
        rootState.activePortals.set(pathKey, { targetDom, descriptors: portalDescs });
      } else {
        children.forEach((c, idx) => expandToDomDescriptors(c, childSlotKey(pathKey, c, idx), inSvg, out));
      }
      return out;
    }
    if (type === Fragment || type === Suspense) {
      children.forEach((c, idx) => expandToDomDescriptors(c, childSlotKey(pathKey, c, idx), inSvg, out));
      return out;
    }
    if (typeof type === "function") {
      const compId = componentKey(pathKey, type);
      renderComponentWithBoundaries(type, props, children, compId, inSvg, out);
      return out;
    }
    const tag = String(type);
    const nextSvg = inSvg || SVG_TAGS.has(tag);
    const childDescs = [];
    children.forEach((c, idx) =>
      expandToDomDescriptors(c, childSlotKey(pathKey, c, idx), tag === "foreignObject" ? false : nextSvg, childDescs),
    );
    out.push({
      kind: "element",
      tag,
      isSvg: nextSvg,
      props: props || {},
      children: childDescs,
      reconcileKey: pathKey,
    });
    return out;
  }

  function reconcileChildren(parentDom, descriptors) {
    const wantByKey = new Map();
    for (const d of descriptors) {
      if (!wantByKey.has(d.reconcileKey)) {
        wantByKey.set(d.reconcileKey, d);
      }
    }

    // Prune unmounted or tag-changed siblings first so surviving siblings (e.g. focused <textarea>) never get moved via insertBefore
    const existingByKey = new Map();
    for (const node of Array.from(parentDom.childNodes)) {
      const k = node._sciautoKey;
      const desc = k ? wantByKey.get(k) : null;
      const matchesKind =
        desc &&
        ((desc.kind === "text" && node.nodeType === 3) ||
          (desc.kind === "element" &&
            node.nodeType === 1 &&
            node.tagName.toLowerCase() === desc.tag.toLowerCase() &&
            Boolean(node._sciautoSvg) === desc.isSvg));
      if (matchesKind && !existingByKey.has(k)) {
        existingByKey.set(k, node);
      } else {
        releaseNode(node);
        parentDom.removeChild(node);
      }
    }

    const usedNodes = new Set();
    let domCursor = parentDom.firstChild;

    for (let i = 0; i < descriptors.length; i++) {
      const desc = descriptors[i];
      const candidate = existingByKey.get(desc.reconcileKey);
      if (desc.kind === "text") {
        if (candidate && !usedNodes.has(candidate)) {
          usedNodes.add(candidate);
          if (candidate === domCursor) {
            domCursor = domCursor.nextSibling;
          } else {
            parentDom.insertBefore(candidate, domCursor);
          }
          if (candidate.nodeValue !== desc.text) candidate.nodeValue = desc.text;
        } else {
          const tn = doc.createTextNode(desc.text);
          tn._sciautoKey = desc.reconcileKey;
          usedNodes.add(tn);
          parentDom.insertBefore(tn, domCursor);
        }
      } else {
        let el = candidate && !usedNodes.has(candidate) ? candidate : null;
        if (el) {
          usedNodes.add(el);
          if (el === domCursor) {
            domCursor = domCursor.nextSibling;
          } else {
            parentDom.insertBefore(el, domCursor);
          }
        } else {
          el = desc.isSvg ? doc.createElementNS(SVG_NS, desc.tag) : doc.createElement(desc.tag);
          el._sciautoKey = desc.reconcileKey;
          el._sciautoSvg = desc.isSvg;
          el._sciautoProps = {};
          usedNodes.add(el);
          parentDom.insertBefore(el, domCursor);
        }
        applyDomProps(el, desc.props, el._sciautoProps || {}, desc.isSvg);
        el._sciautoProps = desc.props;
        reconcileChildren(el, desc.children);
        if (el.tagName === "SELECT" && desc.props && "value" in desc.props && desc.props.value !== null && desc.props.value !== undefined) {
          const wantVal = String(desc.props.value);
          if (el.value !== wantVal) el.value = wantVal;
        }
      }
    }

    for (const node of Array.from(parentDom.childNodes)) {
      if (!usedNodes.has(node)) {
        releaseNode(node);
        parentDom.removeChild(node);
      }
    }
  }

  function flushEffects(list) {
    const batch = list.splice(0, list.length);
    for (const slot of batch) {
      if (typeof slot.pending === "function") {
        const run = slot.pending;
        slot.pending = null;
        run();
      }
    }
  }

  function unmountUnseenComponents() {
    for (const [compId, comp] of rootState.components.entries()) {
      if (!rootState.seenComponents.has(compId)) {
        comp.root = null;
        if (comp.classInst) comp.classInst._instance = null;
        for (const hook of comp.hooks) {
          if (hook.kind === "effect" || hook.kind === "layoutEffect") {
            hook.disposed = true;
            hook.pending = null;
            clearEffect(hook);
          }
        }
        rootState.components.delete(compId);
      }
    }
  }

  function removePortal(host) {
    releaseNode(host);
    if (host.parentNode) host.parentNode.removeChild(host);
  }

  function commitPortals() {
    for (const [pKey, slotInfo] of rootState.portals.entries()) {
      const active = rootState.activePortals.get(pKey);
      if (!active || active.targetDom !== slotInfo.targetDom) {
        removePortal(slotInfo.hostEl);
        rootState.portals.delete(pKey);
      }
    }
    for (const [pKey, active] of rootState.activePortals.entries()) {
      let slotInfo = rootState.portals.get(pKey);
      if (!slotInfo) {
        const portalDoc = active.targetDom.ownerDocument || doc;
        const hostEl = portalDoc.createElement("div");
        hostEl.setAttribute("data-sciauto-portal-root", "true");
        hostEl.style.display = "contents";
        active.targetDom.appendChild(hostEl);
        slotInfo = { targetDom: active.targetDom, hostEl };
        rootState.portals.set(pKey, slotInfo);
      }
      reconcileChildren(slotInfo.hostEl, active.descriptors);
    }
  }

  function clearPortals() {
    for (const slotInfo of rootState.portals.values()) {
      removePortal(slotInfo.hostEl);
    }
    rootState.portals.clear();
    rootState.activePortals.clear();
  }

  function commitRender() {
    if (rootState.rootVnode == null) return;
    rootState.seenComponents.clear();
    rootState.activePortals.clear();
    const descriptors = expandToDomDescriptors(rootState.rootVnode, childSlotKey("root", rootState.rootVnode), false, []);
    reconcileChildren(container, descriptors);
    commitPortals();
    unmountUnseenComponents();
    flushEffects(rootState.pendingLayoutEffects);
    queueMicrotask(() => flushEffects(rootState.pendingEffects));
  }

  function unmount() {
    rootState.rootVnode = null;
    rootState.seenComponents.clear();
    clearPortals();
    unmountUnseenComponents();
    for (const child of container.childNodes) releaseNode(child);
    container.textContent = "";
  }

  return {
    render(vnode) {
      if (vnode == null) return unmount();
      rootState.rootVnode = vnode;
      commitRender();
    },
    unmount,
  };
}

const ReactRuntime = {
  createElement,
  Fragment,
  Suspense,
  Component,
  ErrorBoundary,
  useState,
  useReducer,
  useRef,
  useEffect,
  useLayoutEffect,
  useMemo,
  useCallback,
  useSyncExternalStore,
  createContext,
  useContext,
  memo,
  lazy,
  createRoot,
  createPortal,
  renderToHtml,
};

export function n() {
  return ReactRuntime;
}

export default ReactRuntime;
