import { registerHooks } from "node:module";
import { createRoot, n } from "../open_shell/jsx-runtime.js";

const aliases = {
  "./sciauto-jsx-runtime.js": "../open_shell/jsx-runtime.js",
  "./sciauto-button-primitive.js": "../open_shell/button-primitive.js",
  "./sciauto-icons.js": "../ui/icons.js",
  "./sciauto-context-rail-ext.js": "../ui/context-rail-ext.js",
  "./sciauto-terminal.js": "../open_shell/terminal-open.js",
  "./sciauto-event-stream.js": "../ui/event-stream.js",
  "./sciauto-subagents.js": "../open_shell/subagents-open.js",
  "./sciauto-chat-state.js": "../ui/chat-state.mjs",
  "./sciauto-dag-workflow.js": "../ui/dag-workflow.js",
  "./sciauto-side-chat.js": "../ui/side-chat.js",
  "./sciauto-process-monitor.js": "../ui/process-monitor.js",
  "./sciauto-terminal-drawer.js": "../ui/terminal-drawer.js",
};

export async function loadShell(...paths) {
  const hooks = registerHooks({
    resolve(id, context, next) {
      return aliases[id] ? { url: new URL(aliases[id], import.meta.url).href, shortCircuit: true } : next(id, context);
    },
  });
  try {
    return await Promise.all(paths.map(path => import("../open_shell/" + path)));
  } finally {
    hooks.deregister();
  }
}

export const h = n().createElement;
export const tick = (ms = 0) => new Promise(done => setTimeout(done, ms));

// The production runtime maps real input, click and keydown handlers onto this tiny DOM.
export function mount(t) {
  const doc = {
    createElement: tag => new Element(tag),
    createElementNS: (_, tag) => new Element(tag),
    createTextNode: text => Object.assign(new Element("text"), {nodeType:3, nodeValue:text}),
  };
  class Element {
    nodeType = 1;
    ownerDocument = doc;
    childNodes = [];
    style = {};
    value = "";
    attrs = {};
    events = {};
    constructor(tag) { this.tagName = tag.toUpperCase(); }
    get firstChild() { return this.childNodes[0]; }
    get nextSibling() { const nodes = this.parentNode.childNodes; return nodes[nodes.indexOf(this) + 1]; }
    get textContent() { return this.nodeValue ?? this.childNodes.map(c => c.textContent).join(""); }
    set textContent(_) { this.childNodes = []; }
    setAttribute(k, v) { this.attrs[k] = String(v); }
    removeAttribute(k) { delete this.attrs[k]; }
    removeChild(c) { this.childNodes.splice(this.childNodes.indexOf(c), 1); c.parentNode = null; }
    insertBefore(c, before) {
      c.parentNode?.removeChild(c);
      this.childNodes.splice(before ? this.childNodes.indexOf(before) : this.childNodes.length, 0, c);
      c.parentNode = this;
    }
    addEventListener(k, fn) { this.events[k] = fn; }
    removeEventListener(k) { delete this.events[k]; }
    fire(k, args = {}) { this.events[k]({target:this, preventDefault() {}, ...args}); }
    all() { return [this, ...this.childNodes.flatMap(c => c.all())]; }
  }
  const box = new Element("div"), root = createRoot(box);
  t.after(root.unmount);
  return {box, root, find:(k, value) => box.all().find(e => e.attrs[k] === value)};
}
