import test from "node:test";
import assert from "node:assert/strict";
import {structurePreview} from "./ui/molecule-input.mjs";

function fixture(preview,bytes,size=bytes.length){
  const calls=[],args={item:{size,path:"model.mol",ticket:"selected"}},signal=new AbortController().signal;
  async function request(op,body,token){
    calls.push(op);assert.equal(body,args);assert.equal(token,signal);
    return op==="host-preview"?preview:{blob:new Blob([Uint8Array.from(bytes)])};
  }
  return {calls,run:(binary=false)=>structurePreview(request,args,signal,binary)};
}
test("complete preview keeps editable text; malformed input is refused",async()=>{
 const f=fixture({kind:"text",editable:true,text:"CO"},[]);assert.deepEqual(await f.run(),{kind:"molecule",data:"CO",editable:true});
 assert.deepEqual(f.calls,["host-preview"]);await assert.rejects(fixture({kind:"binary"},[]).run(),/文本/);
});
test("full text keeps its BOM encoding beyond the text preview",async()=>{
 for(const bytes of [[255,254,67,0,79,0],[254,255,0,67,0,79],[239,187,191,67,79],[67,79]]){
   const f=fixture({kind:"text",truncated:true,text:"C"},bytes);assert.equal((await f.run()).data,"CO");assert.deepEqual(f.calls,["host-preview","host-download"]);
 }
 await assert.rejects(fixture({kind:"text",truncated:true},[255,254,25]).run(),/编码/);
 // A single matching byte is insufficient to identify either UTF-16 BOM.
 for(const bytes of [[255,0,67,0],[254,0,0,67]]){
   await assert.rejects(fixture({kind:"text",truncated:true},bytes).run(),/编码/);
 }
});
test("binary stays byte-exact and oversized input makes no request",async()=>{
 const f=fixture(null,[0,128,255]);assert.deepEqual([...new Uint8Array((await f.run(true)).data)],[0,128,255]);assert.deepEqual(f.calls,["host-download"]);
 const limit=fixture(null,[74],256*1024*1024);assert.deepEqual([...new Uint8Array((await limit.run(true)).data)],[74]);
 const g=fixture(null,[],256*1024*1024+1);await assert.rejects(g.run(true),/256 MiB/);assert.deepEqual(g.calls,[]);
});
