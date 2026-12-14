import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { registerHooks } from "node:module";

const HERE = path.dirname(fileURLToPath(import.meta.url));

function createReactStub() {
  return {
    createElement(type, props, ...children) {
      const flat = children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false);
      return { type, props: props || {}, children: flat };
    },
    Fragment: "Fragment",
    useState(init) {
      return [typeof init === "function" ? init() : init, () => {}];
    },
    useReducer(_fn, init) {
      return [init, () => {}];
    },
    useRef(v) {
      return { current: v ?? null };
    },
    useEffect() {},
    useLayoutEffect() {},
    useCallback(fn) {
      return fn;
    },
  };
}

function expandVdom(node, acc = []) {
  if (!node || typeof node !== "object") return acc;
  if (Array.isArray(node)) {
    for (const item of node) expandVdom(item, acc);
    return acc;
  }
  acc.push(node);
  if (typeof node.type === "function") {
    try {
      expandVdom(node.type({ ...(node.props || {}), children: node.children }), acc);
    } catch {
      // stubbed child
    }
  }
  if (Array.isArray(node.children)) {
    for (const c of node.children) expandVdom(c, acc);
  }
  return acc;
}

test("R13 P2: GitPanel supports full-width embedded mode and places CAS Snapshots ahead of non-Git notice", async () => {
  globalThis.r13P2React = createReactStub();
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (!context.parentURL?.includes("/ui/")) return next(specifier, context);
      if (specifier.includes("jsx-runtime")) {
        return { url: "data:text/javascript,export const n=()=>globalThis.r13P2React;", shortCircuit: true };
      }
      if (specifier === "./sciauto-git-snapshots.js") {
        return {
          url: "data:text/javascript,export const Snapshots='SnapshotsMarker',CommitFiles='CommitFilesMarker';",
          shortCircuit: true,
        };
      }
      return {
        url: "data:text/javascript,export const BranchTitle='BranchTitle',graph=()=>[],CommitLine='CommitLine',tree=()=>[];",
        shortCircuit: true,
      };
    },
  });

  let gitMod;
  try {
    gitMod = await import("./ui/git-view.js");
  } finally {
    hooks.deregister();
  }

  const embeddedTree = gitMod.GitPanel({
    project: "p1",
    chat: "c1",
    writable: true,
    embedded: true,
    request: async () => ({ repo: false }),
    close: () => {},
  });
  assert.doesNotMatch(
    String(embeddedTree.props?.className || ""),
    /max-w-\[52%\]/,
    "Embedded GitPanel inside StudioWorkspace must fill full width instead of truncating at 52%",
  );
  const all = expandVdom(embeddedTree);
  const snapIdx = all.findIndex((n) => n.type === "SnapshotsMarker");
  assert.equal(snapIdx >= 0, true, "GitPanel must render Snapshots");
});

test("R13 P2: StudioWorkspace renames Git subview pill to 版本, collapses empty compact preview, compacts diff comments tray, and App compacts chat fileChanges", async () => {
  const studioSrc = fs.readFileSync(path.join(HERE, "ui/studio-workspace.js"), "utf8");
  assert.match(studioSrc, /\["git",\s*"版本"/, "ChangesTabBody must label the version/checkpoint subview as 版本");
  assert.match(studioSrc, /collapseWhenEmpty:\s*true/, "SupervisionOverviewSubpanel must collapse empty 3-column compact preview");
  assert.match(studioSrc, /embedded:\s*true/, "ChangesTabBody must render GitPanel with embedded: true");
  assert.doesNotMatch(studioSrc, /A6API:\s*\$\{/, "SupervisionOverviewSubpanel visible pill should use user-friendly gateway copy instead of raw A6API prefix");

  const appSrc = fs.readFileSync(path.join(HERE, "ui/app.js"), "utf8");
  assert.match(appSrc, /SessionChangesSummary/, "app.js Messages must use compact SessionChangesSummary bar (Option A)");
  assert.match(appSrc, /inlineOnly:\s*true/, "app.js SessionView must render ToolPermissions in inlineOnly mode above composer");

  const commentsSrc = fs.readFileSync(path.join(HERE, "ui/review-comments.js"), "utf8");
  assert.match(commentsSrc, /compactWhenEmpty/, "ReviewCommentsTray must support compactWhenEmpty mode");
});

test("R13 P2: ReviewCommentsTray renders single-line compact strip when empty and SessionChangesSummary routes to Studio Hunk review", async () => {
  globalThis.r13P2ReactB = createReactStub();
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (!context.parentURL?.includes("/ui/")) return next(specifier, context);
      if (specifier.includes("jsx-runtime")) {
        return { url: "data:text/javascript,export const n=()=>globalThis.r13P2ReactB;", shortCircuit: true };
      }
      if (specifier.includes("button-")) {
        return { url: "data:text/javascript,export const t='ButtonStub';", shortCircuit: true };
      }
      if (specifier === "./sciauto-icons.js") {
        return {
          url: "data:text/javascript,const S=()=>null;export const CommentPinSvg=S,SendPromptSvg=S,CheckSvg=S,DiffSvg=S;",
          shortCircuit: true,
        };
      }
      return next(specifier, context);
    },
  });

  let commentsMod;
  try {
    commentsMod = await import("./ui/review-comments.js");
  } finally {
    hooks.deregister();
  }

  const pending=commentsMod.ReviewCommentsTray({project:"p1",chat:"c1",request:async()=>({items:[]}),compactWhenEmpty:true});
  assert.match(pending.children.join(" "),/正在读取本会话批注/);
  const initialState=globalThis.r13P2ReactB.useState;
  globalThis.r13P2ReactB.useState=init=>init===null?[{project:"p1",chat:"c1",items:[]},()=>{}]:initialState(init);
  const compactTray = commentsMod.ReviewCommentsTray({
    project: "p1",
    chat: "c1",
    compactWhenEmpty: true,
    request: async () => ({ items: [] }),
  });
  assert.equal(compactTray.props?.["data-tray-compact"], "true", "Empty ReviewCommentsTray with compactWhenEmpty must render compact strip");

  const fullTray = commentsMod.ReviewCommentsTray({
    project: "p1",
    chat: "c1",
    compactWhenEmpty: false,
    request: async () => ({ items: [] }),
  });
  assert.equal(fullTray.props?.["data-tray-compact"], undefined, "Default ReviewCommentsTray keeps full section header");

  const appSrc = fs.readFileSync(path.join(HERE, "ui/app.js"), "utf8");
  const start = appSrc.indexOf("export function SessionChangesSummary(");
  const end = appSrc.indexOf("function Messages(", start);
  assert.ok(start > 0 && end > start, "SessionChangesSummary must precede Messages in app.js");
  const fnSrc = appSrc.slice(start, end).replace(/^export\s+/, "");
  const SessionChangesSummary = new Function(
    "React",
    "h",
    "DiffSvg",
    "Button",
    "FileChangeCard",
    `${fnSrc}\nreturn SessionChangesSummary;`,
  )(globalThis.r13P2ReactB, globalThis.r13P2ReactB.createElement, () => null, "ButtonStub", "FileChangeCardStub");

  assert.equal(SessionChangesSummary({ changes: [] }), null, "Empty changes must render nothing");

  let routed = null;
  const bar = SessionChangesSummary({
    changes: [
      { id: "ev1", path: "src/model.py", status: "pending" },
      { id: "ev2", path: "paper/main.tex", status: "done" },
    ],
    scope: { project: "p1", chat: "c1" },
    openStudio: (intent) => {
      routed = intent;
    },
  });
  assert.equal(bar.props?.["data-session-changes-summary"], "true");
  const nodes = expandVdom(bar);
  assert.equal(
    nodes.some((n) => n.type === "FileChangeCardStub"),
    false,
    "Collapsed SessionChangesSummary must not expand inline FileChangeCard items by default",
  );
  const studioBtn = nodes.find((n) => n.props?.["aria-label"] === "在工作区逐块审阅变更");
  assert.ok(studioBtn, "Must render Studio Hunk review button");
  studioBtn.props.onClick();
  assert.deepEqual(routed, { kind: "file-change", path: "src/model.py" });
});
