import test from "node:test";
import assert from "node:assert/strict";
import {readToolEvents} from "./ui/chat-state.mjs";

test("subscribers resume from their own cursor and append only confirmed pages", async()=>{
  const sent=[],seen=[];
  async function load(after){sent.push(after);return [{seq:after+2}];}
  await readToolEvents(2,6,load,rows=>seen.push(...rows),()=>true);
  assert.deepEqual(sent,[2,4]);assert.deepEqual(seen,[{seq:4},{seq:6}]);
  await readToolEvents(6,6,load,()=>assert.fail(),()=>true);
  assert.deepEqual(sent,[2,4]);
});
test("a disconnected reader ignores late pages and a stalled cursor reports an error",async()=>{
  await readToolEvents(0,2,async()=>[{seq:2}],()=>assert.fail(),()=>false);
  for(const page of [[],[{seq:2}],[{seq:1}]]){
    await assert.rejects(readToolEvents(2,4,async()=>page,()=>assert.fail(),()=>true),/序号/);
  }
});
