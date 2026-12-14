import test from "node:test";
import assert from "node:assert/strict";
import {tryStructurePreview} from "./ui/molecule-input.mjs";

test("array preview receives the entire selected file through its download ticket",async()=>{
  const bytes=Uint8Array.from({length:65538},(_,i)=>i%251);
  const args={item:{name:"packed.npz",size:bytes.length,ticket:"selected"}};
  const signal=new AbortController().signal,calls=[];
  const view=await tryStructurePreview(async(op,body,abort)=>{
    calls.push(op);
    assert.equal(body,args);
    assert.equal(abort,signal);
    return {blob:new Blob([bytes])};
  },args,signal,"array");
  assert.equal(view.kind,"array");
  assert.deepEqual(new Uint8Array(view.data),bytes);
  assert.deepEqual(calls,["host-download"]);
});

test("array preview applies the existing full-file size limit before reading",async()=>{
  let called=false;
  const args={item:{name:"large.npy",size:256*1024*1024+1}};
  await assert.rejects(tryStructurePreview(()=>{called=true;},args,undefined,"array"),/256 MiB/);
  assert.equal(called,false);
});
