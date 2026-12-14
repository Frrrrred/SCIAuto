import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import test from "node:test";

const hooks = registerHooks({resolve(name, context, next) {
  if (name === "./sciauto-jsx-runtime.js") return {shortCircuit:true, url:new URL("./open_shell/jsx-runtime.js", import.meta.url).href};
  if (name === "./sciauto-button-primitive.js") return {shortCircuit:true, url:new URL("./open_shell/button-primitive.js", import.meta.url).href};
  return next(name, context);
}});
const {AccessibleTabs, WorkspaceHeader} = await import("./open_shell/components/tabs.js");
const {renderToHtml, n} = await import("./open_shell/jsx-runtime.js");
hooks.deregister();

const h = n().createElement;
const items = [
  {id:"locked", label:"不可用", disabled:true},
  ["a","甲"], {id:"b",label:"乙",disabled:true}, ["c","丙"], {id:"d",label:"丁"},
  {id:"last", label:"末尾", disabled:true},
];

function navigation(options = {}) {
  const changes = [], focus = [];
  const tree = AccessibleTabs({label:"工具", items, activeId:"c", onSelect:id => changes.push(id), ...options});
  const tabs = tree.children.flat().map(child => child.props);
  const buttons = tabs.map((_, i) => ({focus:() => focus.push(i)}));
  const parentNode = {querySelectorAll(selector) {
    assert.equal(selector, '[role="tab"]');
    return buttons;
  }};
  function press(index, key, event = {}) {
    let prevented = false;
    tabs[index].onKeyDown({key, currentTarget:{parentNode}, preventDefault() { prevented = true; }, ...event});
    return prevented;
  }
  return {tree, tabs, press, changes, focus};
}

test("workspace navigation wraps, skips disabled tabs and moves focus in DOM order", () => {
  const {press, focus, changes, tabs} = navigation();
  for (const [index, key] of [[1,"ArrowRight"], [4,"ArrowRight"], [1,"ArrowLeft"], [3,"ArrowLeft"], [3,"End"], [4,"Home"]]) {
    assert.equal(press(index, key), true);
  }
  assert.deepEqual(focus, [3,1,4,1,4,1]);
  tabs[4].onClick();
  assert.deepEqual(changes, ["c","a","d","a","d","a","d"]);
});

test("workspace shortcuts leave browser commands and unrelated keys untouched", () => {
  const {press, changes, focus} = navigation();
  for (const modifier of ["ctrlKey", "altKey", "metaKey"]) {
    assert.equal(press(1, "ArrowRight", {[modifier]:true}), false);
  }
  for (const key of ["Tab", "Escape", "ArrowDown", "Enter"]) assert.equal(press(1, key), false);
  assert.deepEqual(changes, []);
  assert.deepEqual(focus, []);
});

test("only the current enabled tab is reachable, with a fallback for a missing or disabled selection", () => {
  for (const [activeId, selected] of [["c",3], ["removed",1], ["b",1]]) {
    const {tree, tabs} = navigation({activeId, itemAttribute:"data-section"});
    assert.equal(tree.props.role, "tablist");
    assert.equal(tree.props["aria-label"], "工具");
    assert.deepEqual(tabs.map(tab => tab["data-section"]), ["locked","a","b","c","d","last"]);
    assert.deepEqual(tabs.map(tab => tab.disabled), [true,false,true,false,false,true]);
    tabs.forEach((tab, i) => {
      assert.equal(tab.role, "tab");
      assert.equal(tab.tabIndex, i === selected ? 0 : -1);
      assert.equal(tab["aria-selected"], i === selected);
      assert.equal(tab["data-active"], String(i === selected));
    });
    const html = renderToHtml(tree);
    assert.equal(html.match(/tabindex="0"/gi)?.length, 1);
    assert.equal(html.match(/aria-selected="true"/g)?.length, 1);
  }
});

test("a disabled tab in a mixed group ignores programmatic clicks and key events", () => {
  const {tabs, press, changes, focus} = navigation();
  tabs[2].onClick();
  assert.deepEqual(changes, []);
  assert.equal(press(2, "ArrowRight"), false);
  assert.deepEqual(focus, []);
  assert.deepEqual(changes, []);
});

test("empty and fully disabled groups stay inert, a single enabled tab cycles to itself", () => {
  assert.equal(navigation({items:undefined}).tabs.length, 0);
  const locked = navigation({items:[items[0]]});
  assert.equal(locked.tabs[0].tabIndex, -1);
  assert.equal(locked.tabs[0]["aria-selected"], false);
  assert.equal(locked.press(0, "End"), false);
  assert.deepEqual(locked.changes, []);
  assert.deepEqual(locked.focus, []);
  const single = navigation({items:items.slice(0,3)});
  for (const key of ["ArrowLeft","ArrowRight","Home","End"]) single.press(1, key);
  assert.deepEqual(single.changes, ["a","a","a","a"]);
  assert.deepEqual(single.focus, [1,1,1,1]);
});

test("missing focus targets and optional handlers are safe during tab removal", () => {
  const {press, changes} = navigation();
  for (const currentTarget of [
    null, {}, {parentNode:{}}, {parentNode:{querySelectorAll:() => []}},
    {parentNode:{querySelectorAll:() => [{},{}]}},
  ]) {
    assert.equal(press(4, "Home", {currentTarget}), true);
  }
  assert.deepEqual(changes, Array(5).fill("a"));
  const inert = navigation({onSelect:undefined});
  inert.tabs[1].onClick();
  assert.equal(inert.press(3, "ArrowRight"), true);
  assert.deepEqual(inert.focus, [4]);
});

test("tab icons are decorative and each layout uses its own button styling", () => {
  const Icon = props => h("svg", props);
  const render = extra => renderToHtml(h(AccessibleTabs, {
    label:"视图", items:[["table","表格",Icon], {id:"plot", label:"图形"}], activeId:"plot", ...extra,
  }));
  const pills = render();
  assert.match(pills, /class="sciauto-subtab-bar"/);
  assert.equal(pills.match(/class="sciauto-subtab-pill"/g)?.length, 2);
  assert.match(pills, /<svg[^>]*aria-hidden="true"[^>]*><\/svg>表格/);
  assert.match(pills, />图形<\/button>/);
  assert.equal(pills.match(/<svg/g)?.length, 1);
  const custom = render({className:"toolbar", tabClass:"pill"});
  assert.match(custom, /class="toolbar"/);
  assert.equal(custom.match(/class="pill"/g)?.length, 2);
  const segmented = render({className:"toolbar", segmented:true});
  assert.match(segmented, /class="sciauto-segmented"/);
  assert.equal(segmented.match(/class="sciauto-segmented-btn"/g)?.length, 2);
  const buttons = render({className:"toolbar", size:"default"});
  assert.match(buttons, /sciauto-btn-ghost sciauto-btn-md/);
  assert.match(buttons, /sciauto-btn-secondary sciauto-btn-md/);
  assert.doesNotMatch(buttons, /sciauto-subtab-pill/);
});

test("workspace heading retains the page title, actions, count and integration hooks", () => {
  const html = renderToHtml(h(WorkspaceHeader, {title:"图像",badge:h("span", null,"5 项"),"data-image-studio-header":"true"},
    h("button", null, "新建")));
  assert.match(html,/data-image-studio-header="true"/);
  assert.match(html,/<h1[^>]*>图像<\/h1>.*5 项.*新建/);
});
