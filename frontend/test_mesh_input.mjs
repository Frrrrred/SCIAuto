import test from "node:test";
import assert from "node:assert/strict";
import {tryStructurePreview} from "./ui/molecule-input.mjs";
function open(editable,size=4){
  const args={item:{size,name:"object.ply",ticket:"selected"}},signal=new AbortController().signal,calls=[];
  const request=async(op,body,token)=>{
    calls.push(op);assert.equal(body,args);assert.equal(token,signal);
    return op==="host-download"?{blob:new Blob([Uint8Array.of(80,0,128,255)])}:{editable};
  };
  return {calls,result:tryStructurePreview(request,args,signal,"mesh")};
}
test("original mesh reader gets the selected bytes and retains host editability",async()=>{
  for(const editable of [true,false,undefined]){
    const item=open(editable),view=await item.result;
    assert.equal(view.kind,"mesh");assert.deepEqual([...new Uint8Array(view.data)],[80,0,128,255]);
    assert.equal(Boolean(view.editable),Boolean(editable));assert.deepEqual(item.calls,["host-download","host-preview"]);
  }
});
test("oversized mesh does not start either file request",async()=>{
  const item=open(false,256*1024*1024+1);await assert.rejects(item.result,/256 MiB/);assert.deepEqual(item.calls,[]);
});
