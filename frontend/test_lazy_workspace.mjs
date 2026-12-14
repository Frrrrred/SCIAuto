import test from "node:test";
import assert from "node:assert/strict";
import { n, ErrorBoundary } from "./open_shell/jsx-runtime.js";
import { h, mount, tick } from "./tests/shell_dom.mjs";

test("leaving a loading page does not strand the next mount or a second consumer", async t => {
  const first = mount(t), second = mount(t);
  let finish, calls = 0;
  const View = n().lazy(() => {
    calls++;
    return new Promise(resolve => { finish = resolve; });
  });
  first.root.render(h(View, {label:"old"}));
  await tick();
  first.root.render(h("span", null, "away"));
  second.root.render(h(View, {label:"second"}));
  first.root.render(h(View, {label:"new"}));
  await tick();
  finish({default: props => h("p", null, props.label)});
  await tick();
  assert.equal(first.box.textContent, "new");
  assert.equal(second.box.textContent, "second");
  assert.equal(calls, 1);
});

test("a failed import can be retried through the standard panel boundary", async t => {
  const {root, box, find} = mount(t);
  let calls = 0;
  const Panel = n().lazy(async () => {
    if (++calls === 1) throw Error("load failed");
    return {default: () => h("span", null, "ready")};
  });
  root.render(h(ErrorBoundary, null, h(Panel)));
  await tick();
  assert.match(box.textContent, /load failed/);
  find("data-error-boundary-retry","true").fire("click");
  await tick();
  assert.equal(box.textContent, "ready");
  assert.equal(calls, 2);
});

test("a failed panel discards partial content and stops only its own subscriptions", async t => {
  const {root, box} = mount(t);
  const live = new Set();
  function Watch({id}) {
    n().useEffect(() => { live.add(id); return () => live.delete(id); }, []);
    return h("span", null, id);
  }
  function Broken() { throw Error("failed"); }
  const tree = (fail) => h("div", null, h(Watch,{id:"outside"}),
    h(ErrorBoundary, null, h(Watch,{id:"inside"}), fail && h(Broken)));
  root.render(tree(false));
  await tick();
  assert.equal(live.size, 2);
  root.render(tree(true));
  await tick();
  assert.deepEqual([...live], ["outside"]);
  assert.doesNotMatch(box.textContent, /inside/);
  assert.match(box.textContent, /failed/);
});
