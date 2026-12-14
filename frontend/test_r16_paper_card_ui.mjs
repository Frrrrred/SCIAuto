import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { registerHooks } from "node:module";
import test from "node:test";

let cursor, states;
globalThis.paperUI = {
  createElement: (type, props, ...children) => ({ type, props: props || {}, children: children.flat(Infinity) }),
  useState(initial) {
    const index = cursor++;
    if (!(index in states)) states[index] = initial;
    return [states[index], value => { states[index] = typeof value === "function" ? value(states[index]) : value; }];
  },
};
const hooks = registerHooks({ resolve(name, context, next) {
  const code = {
    "./sciauto-jsx-runtime.js": "export const n=()=>globalThis.paperUI",
    "./sciauto-button-primitive.js": "export const t='button'",
    "./studio-primitives.js": "export const StudioSelect='select'",
    "./sciauto-icons.js": "export {}",
    "./sciauto-subagents.js": "export {}",
  }[name];
  return code ? { shortCircuit: true, url: "data:text/javascript," + encodeURIComponent(code) } : next(name, context);
}});
const { AcademicClosuresCard } = await import("./ui/context-rail-ext.js");
hooks.deregister();

const jsonLabel = "评审协议、论文身份与分项依据（JSON）";
const walk = n => n?.children ? [n, ...n.children.flatMap(walk)] : [];
const text = n => n?.children ? n.children.map(text).join("") : String(n ?? "");
function mount(handler = () => ({})) {
  states = [];
  const calls = [];
  const props = { project: { id: "p" }, session: { id: "chat" }, request: async (name, packet) => {
    calls.push({ name, ...packet });
    return handler(packet.args);
  }};
  function draw() { cursor = 0; return AcademicClosuresCard(props); }
  const field = label => walk(draw()).find(n => n.props["aria-label"] === label);
  const edit = (label, value) => field(label).props.onChange({ target: { value } });
  const click = label => walk(draw()).find(n => n.props.onClick && text(n) === label).props.onClick();
  click("精读评分卡");
  edit("学术闭环主输入 paper-card", "Study");
  edit("原文或笔记", "Dataset");
  return { props, calls, draw, field, edit, click, run: () => click("立即执行") };
}

test("active chat and note provenance survive the UI and real offline academic RPC", async () => {
  let result;
  const ui = mount(args => {
    const script = `
import sys, json
sys.path[:0]=["frontend","frontend/tests","."]
from test_public_session import LiteratureSession, DOI
case=LiteratureSession()
try:
    case.setUp()
    case.include()
    hit=case.hits()[0]
    note=case.add(hit,case.paragraph)
    args=json.load(sys.stdin)
    if args.get("chat")=="chat": args["chat"]=case.scope[1]
    source=args["assessments"]["reproducibility"]["source"]
    assert source["noteId"]=="fixture"
    source.update(noteId=note["id"],edition=hit["edition"],anchor=hit["anchor"],quote=case.paragraph)
    args["paperId"]=DOI
    print(json.dumps(case.lib.lab_resources(case.scope[0],"r16-academic",args)))
finally:
    case.doCleanups()
`;
    const child = spawnSync(process.env.SCIAUTO_PYTHON || "python", ["-B", "-X", "utf8", "-c", script], {
      cwd: new URL("../", import.meta.url), input: JSON.stringify(args), encoding: "utf8", timeout: 30000,
    });
    if (child.status !== 0) throw Error(child.stderr || child.error);
    return result = JSON.parse(child.stdout);
  });
  ui.edit(jsonLabel, JSON.stringify({ paperId: "fixture", scholars: ["A. Author"], mode: "targeted",
    dimensions: ["reproducibility"], assessments: { reproducibility: { score: 4, source: { noteId: "fixture" } } } }));
  ui.edit("学术闭环辅助参数 paper-card", "First claim\n   \nSecond claim");
  await ui.run();
  const [call] = ui.calls;
  assert.equal(call.name, "lab-resources");
  assert.equal(call.op, "r16-academic");
  assert.equal(call.project, "p");
  assert.equal(call.args.chat, "chat");
  assert.deepEqual(call.args.claims, ["First claim", "Second claim"]);
  assert.deepEqual(call.args.scholars, ["A. Author"]);
  assert.equal(result?.scholarRubric.overallScore, 4, text(ui.draw()));
  assert.equal(result.scholarRubric.dimensions[0].source.kind, "archived_article");
  assert.match(text(ui.draw()), /scholar-9\/v1/);
  assert.match(text(ui.draw()), /归档笔记.*第 2 页/);
  ui.props.session = { id: "other" };
  assert.equal(ui.field(jsonLabel).props.value, "{}");
  assert.equal(ui.field("原文或笔记").props.value, "");
  assert.doesNotMatch(text(ui.draw()), /scholar-9\/v1/);
});

test("advanced settings cannot override session, protocol or write flags", async () => {
  const ui = mount();
  for (const config of [null, [], { chat: "other" }, { protocol: "comparative-v1" }, { apply: true }, { paperId: [] },
    { mode: "targeted", dimensions: [] }, { mode: "other" }, { dimensions: "novelty" }]) {
    ui.edit(jsonLabel, JSON.stringify(config));
    await ui.run();
    assert.ok(walk(ui.draw()).some(n => n.props.role === "alert"), JSON.stringify(config));
    assert.equal(ui.calls.length, 0);
  }
  ui.props.session = null;
  ui.edit(jsonLabel, JSON.stringify({ paperId: "id", assessments: { novelty: { source: { noteId: "n" } } } }));
  await ui.run();
  assert.equal(ui.calls.length, 0);
});

test("comprehensive results supply targeted options and missing scores are not numeric", async () => {
  const ui = mount(args => ({ scholarRubric: { protocol: "future/schema", mode: args.mode,
    dimensions: [{ id: "new_axis", label: "Emerging dimension" }], overallScore: null } }));
  assert.doesNotMatch(text(ui.draw()), /comparative-v1|scholar-v1/);
  await ui.run();
  assert.match(text(ui.draw()), /暂无评分/);
  ui.edit("评价范围", "targeted");
  const axis = ui.field("Emerging dimension");
  axis.props.onChange({ target: { checked: true } });
  await ui.run();
  assert.equal(ui.calls[1].args.mode, "targeted");
  assert.deepEqual(ui.calls[1].args.dimensions, ["new_axis"]);
  ui.click("截稿倒排");
  assert.equal(walk(ui.draw()).find(n => n.props.placeholder?.includes('"timezone_name"')).props.value, "{}");
});

test("a response using the wrong dimensions cannot appear as a targeted review", async () => {
  const expected = ["novelty", "reproducibility"];
  for (const ids of [["novelty"], ["novelty", "other"], [...expected, "other"], expected]) {
    const ui = mount(() => ({ scholarRubric: { protocol: "test", mode: "targeted",
      dimensions: ids.map(id => ({ id })), overallScore: 5 } }));
    ui.edit("评价范围", "targeted");
    ui.edit("定向维度 ID", expected.join("，"));
    await ui.run();
    assert.deepEqual(ui.calls[0].args.dimensions, expected);
    assert.equal(walk(ui.draw()).some(n => n.props.role === "alert"), ids !== expected);
    assert.equal(text(ui.draw()).includes("5 / 5.0"), ids === expected);
  }
});
