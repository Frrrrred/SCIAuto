import assert from "node:assert/strict";
import { test } from "node:test";
import { h, loadShell, mount } from "./tests/shell_dom.mjs";

const [{ IllustratedStarterDeck }] = await loadShell("components/visual-graphics.js");

test("home shortcuts fill their own draft or open the first guide step", t => {
  const {root, box, find} = mount(t);
  const drafts = [], visits = [];
  root.render(h(IllustratedStarterDeck, {
    onSelectPrompt:text => drafts.push(text), onOpenTour:index => visits.push(index),
  }));
  const actions = box.all().filter(el => el.tagName === "BUTTON");
  assert.deepEqual(actions.map(el => el.textContent), ["文献调研", "实验方案", "数据分析", "论文润色", "使用指南"]);
  assert.equal(find("data-tour-starter-card", "true"), actions[4]);
  for (const button of actions) {
    assert.equal(button.attrs.type, "button");
    assert.equal(button.attrs.tabindex, undefined);
    button.fire("click");
  }
  assert.deepEqual(visits, [0]);
  assert.equal(drafts.length, 4);
  assert.match(drafts[0], /检索.*文献/);
  assert.match(drafts[1], /^\/plan .*对照实验/);
  assert.match(drafts[2], /^\/goal .*统计检验/);
  assert.match(drafts[3], /文稿.*学术表达/);
  const icons = actions.map(el => el.all().find(node => node.tagName === "SVG"));
  assert.ok(icons.every(svg => svg.attrs["aria-hidden"] === "true" && svg.attrs.stroke === "currentColor"));
  assert.equal(new Set(icons.map(svg => JSON.stringify(svg.childNodes.map(node => node.attrs)))).size, 5);
});

test("home shortcuts only offer actions that are available", t => {
  const {root, box, find} = mount(t);
  root.render(h(IllustratedStarterDeck, {onOpenTour:() => {}}));
  assert.equal(box.textContent, "使用指南");
  root.render(h(IllustratedStarterDeck, {onSelectPrompt:() => {}}));
  assert.equal(find("data-tour-starter-card", "true"), undefined);
  assert.equal(box.all().filter(el => el.tagName === "BUTTON").length, 4);
  root.render(h(IllustratedStarterDeck, {}));
  assert.equal(find("data-illustrated-starter-deck", "true"), undefined);
});
