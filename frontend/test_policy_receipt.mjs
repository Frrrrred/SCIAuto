import test from "node:test";
import assert from "node:assert/strict";
import {ChatState} from "./ui/chat-state.mjs";

test("idle chat applies authoritative policy revisions and discards superseded reads", async()=>{
  let release;
  const init={id:"A",project:"P",toolPermissions:{policies:{}}};
  const seen=[];
  const chat=new ChatState(init,false,()=>new Promise(r=>{release=r;}),()=>{},s=>seen.push(s));
  chat.live=true;
  const pending=chat.read();
  for(const [mode,revision] of [["ask",1],["deny",2]]){
    chat.policyReceipt({project:"P",chat:"A"},{policies:{terminal:{mode,revision}}});
    assert.equal(chat.session.toolPermissions.policies.terminal.revision,revision);
  }
  release(init);await pending;
  assert.equal(chat.session.toolPermissions.policies.terminal.mode,"deny");
  chat.stop();
  chat.policyReceipt({project:"P",chat:"A"},{policies:{}});
  assert.equal(seen.length,2);
});