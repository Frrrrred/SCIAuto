import test from "node:test";
import assert from "node:assert/strict";
import {tryStructurePreview} from "./ui/molecule-input.mjs";

function open(name, kind, size=3) {
  const args={item:{name,size,ticket:"selected-file"}}, signal=new AbortController().signal, calls=[];
  async function request(op,body,token){
    assert.equal(body,args);assert.equal(token,signal);calls.push(op);
    return op==="host-download"?{blob:new Blob([Uint8Array.of(0,128,255)])}:{kind:"text",text:"AC"};
  }
  return {calls,result:tryStructurePreview(request,args,signal,kind)};
}
test("volume and BCIF preserve the bytes of the selected file",async()=>{
  for(const [name,kind,expected] of [["pair.nii.gz","volume","volume"],["a.BCIF","binary","molecule"]]){
    const item=open(name,kind),view=await item.result;
    assert.equal(view.kind,expected);assert.deepEqual([...new Uint8Array(view.data)],[0,128,255]);
    assert.deepEqual(item.calls,["host-download"]);
  }
});
test("text structure types retain the normal preview and unknown types fall through",async()=>{
  for(const kind of ["sequence","molecule"]){
    const item=open("a.txt",kind),view=await item.result;
    assert.equal(view.kind,kind);assert.equal(view.data,"AC");assert.deepEqual(item.calls,["host-preview"]);
  }
  const unknown=open("map.bin","binary");assert.equal(unknown.result,undefined);assert.deepEqual(unknown.calls,[]);
});
test("oversized volume is refused before the download",async()=>{
  const item=open("large.nii","volume",256*1024*1024+1);
  await assert.rejects(item.result,/256 MiB/);assert.deepEqual(item.calls,[]);
});
test("failed text preview identifies the selected type and the decoding cause",async()=>{
  for(const [kind,label] of [["molecule","分子结构"],["sequence","序列"]]){
    const args={item:{name:"test.dat",size:3}},signal=new AbortController().signal;
    await assert.rejects(tryStructurePreview(async()=>({kind:"binary"}),args,signal,kind),
      {message:"无法读取"+label+"文本"});
    const invalid=async op=>op==="host-preview"?{kind:"text",truncated:true}:{blob:new Blob([Uint8Array.of(255,254,25)])};
    await assert.rejects(tryStructurePreview(invalid,args,signal,kind),
      {message:"无法读取"+label+"文本，请检查文件编码"});
  }
});
