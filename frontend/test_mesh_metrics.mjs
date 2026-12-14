import test from "node:test";
import assert from "node:assert/strict";
import {meshSummary} from "./ui/mesh-metrics.mjs";
test("mesh positions aggregate across parts, other objects are excluded and spans retain axis order",()=>{
  const nodes=[{},...([3,9].map(count=>({isMesh:true,geometry:{getAttribute(name){assert.equal(name,"position");return {count};}}})))];
  assert.equal(meshSummary({traverse:visit=>nodes.forEach(visit)},[2.5,7,0.125]),"渲染顶点 12 · XYZ 跨度 2.5 × 7 × 0.125");
});
