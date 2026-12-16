import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount } from "./tests/shell_dom.mjs";

const [{ConversationWorkspace}]=await loadShell("workspaces/conversation-workspace.js");

test("a memory receipt shows only the source, injected version and matching consent status",t=>{
  const {root,find}=mount(t);
  const source={filename:"synthetic",title:"仪器标定规则",version:"a1b2c3d4".repeat(4),body:"private note body"};
  const state={filename:source.filename,injectedVersion:source.version,label:"SCIAutoMemory 排序 · 自动授权已失效"};
  const draw=(memorySources,memorySourceStatus)=>{
    const messages=[{role:"assistant",turn:"job",content:"结果",memorySources,memorySourceStatus}];
    root.render(h(ConversationWorkspace,{activeProject:{id:"p"},session:{project:"p",id:"c",messages},
      goals:[],request:()=>assert.fail("rendering a source must not contact another service")}));
    return find("data-memory-sources","true");
  };
  const view=draw([source],[state]);
  assert.ok(view);
  assert.match(view.textContent,/仪器标定规则/);
  assert.match(view.textContent,/a1b2c3d4/);
  assert.match(view.textContent,/SCIAutoMemory 排序.*自动授权已失效/);
  assert.doesNotMatch(view.textContent,/private note body/);
  assert.doesNotMatch(draw([source],[{...state,injectedVersion:"different"}]).textContent,/SCIAutoMemory/);
  assert.ok(!draw([],[]));
});
