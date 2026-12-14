import test from "node:test";
import assert from "node:assert/strict";
import {toggleBranch,childCount,tipLabel} from "./ui/tree-folding.mjs";
test("nested folds are independent even with identical display names",()=>{
  const leaf={children:[]},child={name:"same",children:[leaf]},parent={name:"same",children:[child]};
  let folds=toggleBranch(new Set(),child);
  const both=toggleBranch(folds,parent);assert.equal(childCount(parent,both),0);
  folds=toggleBranch(both,parent);assert.equal(childCount(parent,folds),1);assert.equal(childCount(child,folds),0);
  assert.equal(both.size,2);assert.equal(leaf.children.length,0);
  assert.equal(tipLabel({leaves:[0,1],nodes:[child,leaf]},folds,x=>x.count+" ends"),"1 ends · 已折叠 1 个分支");
  assert.equal(tipLabel({leaves:[0],nodes:[leaf]},new Set(),x=>x.count+" ends"),"1 ends");
});
