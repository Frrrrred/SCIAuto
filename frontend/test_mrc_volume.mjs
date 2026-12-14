import assert from "node:assert/strict";
import test from "node:test";
import {mrcVolume} from "./ui/mrc-volume.mjs";

test("big-endian MRC with permuted axes keeps signed voxels and physical transform",()=>{
  const bytes=new ArrayBuffer(1028),view=new DataView(bytes);
  [2,1,1,1].forEach((v,i)=>view.setInt32(i*4,v));
  [2,1,3].forEach((v,i)=>view.setInt32(64+i*4,v));
  view.setUint8(212,17);view.setUint8(213,17);
  view.setInt16(1024,-12);view.setInt16(1026,99);
  const result=new DataView(mrcVolume(bytes,{spacing:[2,3,4],affine:[[2,0,0,5],[0,3,0,6],[0,0,4,7],[0,0,0,1]]}));
  assert.equal(result.getInt16(352,true),-12); assert.equal(result.getInt16(354,true),99);
  assert.equal(result.getUint8(123),3); assert.equal(result.getInt16(254,true),1);
  assert.ok(Math.abs(result.getFloat32(296,true)-0.0003)<1e-10);
  assert.ok(Math.abs(result.getFloat32(292,true)-0.0005)<1e-10);
});
