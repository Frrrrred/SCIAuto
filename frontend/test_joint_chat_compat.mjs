import test from "node:test";
import assert from "node:assert/strict";
import {ChatState} from "./ui/chat-state.mjs";

test("plain research chat still sends its own connector and cancels its own turn",async()=>{
  const records=[],session={id:"c",project:"p",model:"m",options:{mode:"research"}};
  async function request(name,args){
    records.push({name,args});
    if(name==="conversation")return session;
    if(name==="send-turn")return {status:"done"};
    if(name==="stop-turn")throw Error("job already stopped");
    return {};
  }
  const chat=new ChatState(session,false,request,()=>{},()=>{});
  chat.catalog={items:[{id:"m"}],version:"v"};chat.researchConnector="demo";
  await chat.send("measure",()=>{});
  assert.deepEqual(records[0].args.files,[{researchConnector:"demo"}]);
  assert.equal(records[0].name,"send-turn");
  chat.session.options={mode:"other"};
  await chat.send("ordinary",()=>{});
  assert.deepEqual(records.find(r=>r.args.prompt==="ordinary").args.files,[]);
  await chat.cancelTurn();
  chat.session.stopId="job";chat.stopping=true;await chat.cancelTurn();
  assert.ok(!records.some(r=>r.name==="stop-turn"));
  chat.stopping=false;await chat.cancelTurn();
  assert.equal(chat.notice,"job already stopped");
  assert.deepEqual(records.at(-1),{name:"stop-turn",args:{project:"p",chat:"c",job:"job"}});
  chat.stop();
});
