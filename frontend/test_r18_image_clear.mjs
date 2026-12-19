import test from "node:test";
import assert from "node:assert/strict";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{ ImagesAndVectorsWorkspace }] = await loadShell("workspaces/images-workspace.js");
const saved = { source:"saved", configured:true, model:"mock", migrationRequired:false };
const cleared = { source:"none", configured:false, migrationRequired:false };

async function fixture(t, { initial=saved, prepare, clear }={}) {
  const {box, root, find}=mount(t);
  const calls=[];
  let status=initial;
  async function request(op, payload) {
    if (op!=="image-provider") return {items:[]};
    calls.push(payload);
    if (payload.op==="status") return status;
    if (payload.op==="prepare-clear") return prepare ? prepare() : {source:status.source,clearVersion:"synthetic"};
    assert.equal(payload.op,"clear");
    return status=await (clear ? clear() : cleared);
  }
  async function draw(id="p",writable=true) {
    root.render(h(ImagesAndVectorsWorkspace,{project:{id,name:"合成项目"+id},session:{id:"c"},request,writable}));
    await tick();
  }
  const button=text=>box.all().find(el=>el.tagName==="BUTTON" && el.textContent===text);
  async function click(el) {
    assert.ok(el,"expected action in the workspace");
    el.fire("click");
    await tick();
  }
  await draw();
  await click(button("概念图 PNG"));
  await click(find("data-image-gen-options-trigger","true"));
  await click(find("data-image-provider-btn","true"));
  const review=()=>click(button("清除已存凭据"));
  const accept=()=>click(button("确认清除"));
  return {box, find, button, draw, click, review, accept, clears:()=>calls.filter(row=>row.op==="clear")};
}

test("clear needs a separate decision, explains personal scope, and can be cancelled",async t=>{
  const ui=await fixture(t);
  await ui.review();
  assert.match(ui.box.textContent,/合成项目p/);
  assert.match(ui.box.textContent,/个人工作台/);
  assert.match(ui.box.textContent,/所有项目/);
  assert.match(ui.box.textContent,/模型网关/);
  assert.equal(ui.clears().length,0);
  await ui.click(ui.button("取消"));
  assert.equal(ui.clears().length,0);
  await ui.review();
  await ui.accept();
  assert.deepEqual(ui.clears(),[{op:"clear",fields:{expectedVersion:"synthetic"}}]);
  assert.match(ui.box.textContent,/已清除/);
  assert.ok(!ui.button("清除已存凭据"));
});

test("migration cleanup preserves fallback messaging and cannot clear another source",async t=>{
  const ui=await fixture(t,{initial:{source:"migration",migrationRequired:true,configured:false},
    clear:()=>({source:"env",migrationRequired:false,configured:true})});
  await ui.review();
  await ui.accept();
  assert.match(ui.box.textContent,/环境变量/);
  assert.ok(!ui.button("清除已存凭据"));
});

for (const source of ["none","env","vault"]) test("no stored clear action for "+source,async t=>{
  const ui=await fixture(t,{initial:{source,configured:source!=="none"}});
  assert.ok(!ui.button("清除已存凭据"));
});

test("a change of project or write access discards confirmation",async t=>{
  const ui=await fixture(t);
  await ui.review();
  await ui.draw("p",false);
  assert.ok(!ui.button("确认清除"));
  await ui.draw("p",true);
  assert.ok(!ui.button("确认清除"));
  await ui.draw("other");
  assert.ok(!ui.button("确认清除"));
  assert.equal(ui.clears().length,0);
});

test("a delayed review cannot follow another project",async t=>{
  const pending=Promise.withResolvers();
  const ui=await fixture(t,{prepare:()=>pending.promise});
  await ui.review();
  await ui.draw("next");
  pending.resolve({source:"saved",clearVersion:"old"});
  await tick();
  assert.ok(!ui.button("确认清除"));
  assert.equal(ui.clears().length,0);
});

test("an older backend cannot implicitly authorize unversioned clear",async t=>{
  const ui=await fixture(t,{prepare:()=>saved});
  await ui.review();
  assert.ok(!ui.button("确认清除"));
  assert.equal(ui.clears().length,0);
  assert.ok(ui.find("role","alert"));
});

test("an interrupted removal is explicitly retried without clearing the fallback",async t=>{
  const ui=await fixture(t,{initial:{source:"env",configured:true,cleanupPending:true},
    prepare:()=>({source:"cleanup",clearVersion:"synthetic"}),
    clear:()=>({source:"env",configured:true,migrationRequired:false,cleanupPending:false})});
  await ui.click(ui.button("重试清理生图凭据"));
  assert.match(ui.box.textContent,/残留/);
  assert.equal(ui.clears().length,0);
  await ui.accept();
  assert.equal(ui.clears().length,1);
  assert.ok(!ui.button("重试清理生图凭据"));
  assert.match(ui.box.textContent,/环境变量/);
});

for (const [name,clear] of [
  ["version conflict",()=>{ throw Error("synthetic-private-error"); }],
  ["no receipt",()=>null],["incomplete receipt",()=>({})],["retained key",()=>saved],
  ["reported failure",()=>({...cleared,ok:false})],["pending cleanup",()=>({...cleared,cleanupPending:true})],
]) test(name+" never reports successful removal",async t=>{
  const ui=await fixture(t,{clear});
  await ui.review();
  await ui.accept();
  assert.ok(ui.find("role","alert"));
  assert.doesNotMatch(ui.box.textContent,/已清除|synthetic-private-error/);
  assert.equal(ui.clears().length,1);
});
