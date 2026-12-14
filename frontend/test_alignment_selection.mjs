import test from "node:test";
import assert from "node:assert/strict";
import {cellAt,rectangle,excerpt} from "./ui/alignment-selection.mjs";

const g={left:63,top:20,cw:12,ch:18,cols:12,rows:3,width:260,height:120};
test("a captured drag outside a scrolled viewport cannot select hidden cells",()=>{
  const panel={...g,rows:140,cols:600,width:1307,height:634};
  assert.equal(cellAt(1340,667,panel,1350,900),null);
  assert.equal(cellAt(1307,100,panel,1350,900),null);
  assert.equal(cellAt(95,634,panel,1350,900),null);
  assert.deepEqual(cellAt(1306,633,panel,1350,900),[84,216]);
});
test("scrolled coordinates exclude headers and cells past matrix edges",()=>{
  assert.deepEqual(cellAt(69,29,g,24,18),[1,2]);
  assert.equal(cellAt(60,29,g,24,18),null);
  assert.equal(cellAt(69,17,g,24,18),null);
  assert.deepEqual(cellAt(63,20,g,0,0),[0,0]);
  assert.deepEqual(cellAt(206,73,g,0,0),[2,11]);
  for(const [x,y] of [[62,30],[75,19],[207,29],[69,74]])assert.equal(cellAt(x,y,g,0,0),null);
});
test("reverse selection includes both edges, original gaps and visual padding",()=>{
  const a=[{name:"one",residues:"A-C--D"},{name:"two",residues:"-BA"}];
  const r=rectangle([1,4],[0,1]);
  assert.deepEqual(r,{top:0,bottom:1,left:1,right:4});
  assert.deepEqual(excerpt(a,r),["one  -C--","two  BA--"]);
  assert.deepEqual(excerpt(a,rectangle([0,0],[0,0])),["one  A"]);
});
test("large selections retain the range and limit only its text preview",()=>{
  const rows=Array.from({length:6},(_,n)=>({name:String(n),residues:"Q".repeat(90)}));
  const exact=excerpt(rows,rectangle([1,1],[4,80]));
  assert.deepEqual(exact,[1,2,3,4].map(n=>n+"  "+"Q".repeat(80)));
  const large=excerpt(rows,rectangle([1,1],[5,81]));
  assert.deepEqual(large,exact.map(x=>x+"…"));
});
