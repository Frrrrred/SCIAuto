import assert from "node:assert/strict";
import test from "node:test";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";
const [{PdfComparison}]=await loadShell("workspaces/research-pdf-compare.js");

// Synthetic 1x1 images for the DOM harness, where browser pixel decoders are unavailable.
const one="iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=";
const two="iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=";
const page=(pageCount,image=one)=>({ok:true,pageCount,pages:[image]});

async function setup(t,reply) {
  const {box,root,find}=mount(t),calls=[];
  const renderPage=async(pdf,n)=>{calls.push([pdf,n]);return reply(pdf,n)};
  const render=async(after="new")=>{root.render(h(PdfComparison,{before:"old",after,renderPage}));await tick()};
  await render();
  const button=label=>box.all().find(el=>el.tagName==="BUTTON" && el.textContent===label);
  const click=async label=>{const b=button(label);assert.ok(b,label);b.fire("click");await tick();await tick()};
  const images=()=>box.all().filter(el=>el.tagName==="IMG").map(el=>el.attrs.src);
  return {root,render,button,click,calls,images,find,text:()=>box.textContent};
}

test("a user starts the scan and can open the changed pair or the extra last page",async t=>{
  const ui=await setup(t,(pdf,i)=>pdf==="old"?page(2):page(3,i===2?two:one));
  assert.equal(ui.calls.length,0);
  await ui.click("定位变化页");
  assert.deepEqual(ui.calls,[["old",1],["new",1],["old",2],["new",2],["new",3]]);
  assert.match(ui.text(),/第 1 页.*渲染一致.*第 2 页.*渲染不同.*第 3 页.*新增页/);
  assert.deepEqual(ui.images(),[one,two].map(x=>"data:image/png;base64,"+x));
  await ui.click("查看第 3 页");
  assert.equal(ui.images().length,1);
  assert.match(ui.text(),/原稿无此页/);
  await ui.click("查看第 2 页");
  assert.equal(ui.images().length,2);
});

test("bounded batches never infer unseen pages and direct navigation does not advance the scan",async t=>{
  const ui=await setup(t,pdf=>page(pdf==="old"?9:8));
  await ui.click("定位变化页");
  assert.equal(ui.calls.length,12);
  assert.match(ui.text(),/尚未核验/);
  const input=ui.find("aria-label","对照页码");
  input.value="9";input.fire("input");await tick();
  await ui.click("查看指定页");
  assert.match(ui.text(),/修订稿无此页/);
  assert.deepEqual(ui.calls.at(-1),["old",9]);
  await ui.click("继续核对");
  assert.deepEqual(ui.calls.slice(13),[["old",7],["new",7],["old",8],["new",8],["old",9]]);
  assert.match(ui.text(),/第 9 页.*缺页/);
  assert.ok(!ui.button("继续核对"));
});

test("unstable totals, bad images, and failed renders never produce a false all-clear",async t=>{
  let failure;
  const ui=await setup(t,(pdf,n)=>n===2?failure:page(2));
  for(failure of [page(3),page(2,"invalid"),{...page(2),ok:false},page(1),page(2,"iVBORw0KGgo=")]){
    await ui.click(ui.button("继续核对")?"继续核对":"定位变化页");
    assert.match(ui.text(),/第 2 页未核验/);
    assert.doesNotMatch(ui.text(),/查看第 2 页/);
    assert.ok(ui.find("role","alert"));
  }
  failure=page(2);
  await ui.click("继续核对");
  assert.ok(ui.button("查看第 2 页"));
  assert.ok(!ui.find("role","alert"));
});

test("unknown page counts enable one-page checks without guessing the document length",async t=>{
  const ui=await setup(t,()=>page(null));
  await ui.click("定位变化页");
  assert.equal(ui.calls.length,2);
  assert.match(ui.text(),/总页数未知/);
  assert.ok(ui.button("查看指定页"));
});

test("stop, revised PDFs and unmount all invalidate an outstanding render",async t=>{
  let gate=Promise.withResolvers();
  const ui=await setup(t,()=>gate.promise);
  for(const mode of ["stop","swap","unmount"]){
    await ui.click("定位变化页");
    const total=ui.calls.length;
    if(mode==="stop")await ui.click("停止核对");
    else if(mode==="swap")await ui.render("different");
    else ui.root.unmount();
    gate.resolve(page(3));
    await tick();
    assert.equal(ui.calls.length,total);
    assert.deepEqual(ui.images(),[]);
    gate=Promise.withResolvers();
  }
});

test("two differently encoded images with identical screen pixels are visually equal",async t=>{
  const original=Object.getOwnPropertyDescriptors(globalThis);
  t.after(()=>{
    for(const key of ["Image","document"]){
      if(original[key]) Object.defineProperty(globalThis,key,original[key]);
      else delete globalThis[key];
    }
  });
  globalThis.Image=class {
    naturalWidth=1;
    naturalHeight=1;
    async decode(){}
  };
  globalThis.document={createElement:()=>({getContext:()=>({
    drawImage(){},getImageData:()=>({data:new Uint8ClampedArray([63,127,255,255])}),
  })})};
  const ui=await setup(t,pdf=>page(1,pdf==="old"?one:two));
  await ui.click("定位变化页");
  assert.match(ui.text(),/渲染一致/);
  assert.doesNotMatch(ui.text(),/渲染不同/);
});

test("scan volume is also limited by PDF length, and an invalid page number cannot be requested",async t=>{
  const ui=await setup(t,()=>page(7));
  await ui.render("a".repeat(16<<20));
  await ui.click("定位变化页");
  assert.equal(ui.calls.length,6);
  assert.match(ui.text(),/尚未核验/);
  const input=ui.find("aria-label","对照页码");
  input.value="8";input.fire("input");await tick();
  assert.ok("disabled" in ui.button("查看指定页").attrs || ui.button("查看指定页").disabled);
});

test("browser decode failure cannot be reported as a matching page, even for identical PNG strings",async t=>{
  const original=Object.getOwnPropertyDescriptor(globalThis,"Image");
  t.after(()=>{if(original) Object.defineProperty(globalThis,"Image",original);else delete globalThis.Image});
  globalThis.Image=class {async decode(){throw Error("corrupt")}};
  const ui=await setup(t,()=>page(1));
  await ui.click("定位变化页");
  assert.match(ui.text(),/第 1 页未核验/);
  assert.doesNotMatch(ui.text(),/渲染一致/);
});
