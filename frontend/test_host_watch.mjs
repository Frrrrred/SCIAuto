import test from "node:test";
import assert from "node:assert/strict";
import {readDirectories as refresh,observedPath,reconcileSelection} from "./ui/host-watch.mjs";

test("refresh keeps authorized parent data and drops stale descendants after a refusal",async()=>{
  const calls=[],folder={items:[{path:"inputs",ticket:"new"}]};
  const result=await refresh(["root/","root/inputs","root/inputs/old"],"root",async(_,args)=>{
    calls.push(args.path);
    if(args.path)throw Error("已撤权");
    return folder;
  },()=>true);
  assert.deepEqual(calls,["","inputs"]);
  assert.deepEqual(result,{"root/":folder,"root/inputs":{error:"已撤权"}});
});

test("a closed host view stops requesting deeper directories",async()=>{
  let open=true;
  assert.deepEqual(await refresh(["root/","root/inputs"],"root",async()=>{open=false;return {items:[]};},()=>open),{});
});

test("visible path distinguishes unpolled, refused, moved and replaced ancestors",()=>{
  const data={"p/":{items:[{name:"inputs",path:"inputs",directory:true}]}};
  const parts=["inputs","a.txt"];
  assert.equal(observedPath(data,"p",parts),null);
  data["p/inputs"]={error:"access denied"};
  assert.deepEqual(observedPath(data,"p",parts),{error:"access denied"});
  data["p/inputs"]={items:[]};
  assert.deepEqual(observedPath(data,"p",parts),{missing:"inputs"});
  const file={name:"a.txt",path:"inputs/a.txt",ticket:"v2"};
  data["p/inputs"].items.push(file);
  assert.deepEqual(observedPath(data,"p",parts),{item:file});
  assert.deepEqual(observedPath(data,"p",[...parts,"child"]),{missing:"inputs"});
});

test("one unavailable listing preserves a preview; repeated absence returns to the parent",()=>{
  const previous={current:null},removed=[],updated=[];
  const seen=s=>reconcileSelection(s,previous,p=>removed.push(p),v=>updated.push(v));
  seen(null);seen({missing:"inputs"});seen({item:{ticket:"new"}});
  assert.deepEqual(removed,[]);seen({missing:"inputs"});seen({missing:"inputs"});
  assert.deepEqual(removed,["inputs"]);seen({error:"revoked"});
  assert.deepEqual(updated,[{item:{ticket:"new"}},{error:"revoked"}]);
});
