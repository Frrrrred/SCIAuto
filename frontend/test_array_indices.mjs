import test from "node:test";
import assert from "node:assert/strict";
import {sourceIndex} from "./ui/array-index.mjs";
test("image readout retains singleton axes at every position",()=>{
  assert.deepEqual(sourceIndex([2,3,5],[1,2,4]),[1,2,4]);
  assert.deepEqual(sourceIndex([1,2,1,3,5,1],[1,2,4]),[0,1,0,2,4,0]);
});
test("multi-channel display keeps one coordinate per spatial axis",()=>{
  assert.deepEqual(sourceIndex([2,1,5,3,1],[1,4]),[1,0,4,0]);
});
