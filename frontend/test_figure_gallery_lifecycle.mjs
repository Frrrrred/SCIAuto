import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{FigureArchiveGallery}] = await loadShell("workspaces/manuscript-suite.js");
const button = (box, text) => box.all().find(el => el.tagName === "BUTTON" && el.textContent === text);
const tag = (box, name) => box.all().find(el => el.tagName === name);
const items = (...ids) => ({items: ids.map(id => ({id,version:"v1"}))});
const detail = id => ({id,version:"v1",svg:"<svg/>"});

async function gallery(t, request, figures=[], extra={}) {
  const {box, root, find}=mount(t);
  const uploads=[];
  const draw = async (overrides={})=>{
    root.render(h(FigureArchiveGallery,{project:{id:"p"},session:{id:"c"},request,figures,...extra,...overrides}));
    await tick();
  };
  const original=globalThis.document;
  globalThis.document={createElement:()=>({click(){uploads.push([this.download,this.href]);}})};
  t.after(()=>{if(original)globalThis.document=original; else delete globalThis.document;});
  await draw();
  return {draw,box,uploads,card:id=>find("data-figure-card",id)};
}

test("same ID vector and raster remain independently downloadable",async t=>{
  const {box,uploads}=await gallery(t,async op=>{
    if(op==="vectors")return items("same");
    if(op==="vector")return detail("same");
    if(op==="image-data")return {png:"YWJj"};
    if(op==="figure-package")return {name:"archive.figure",base64:"UEsD"};
  },[{id:"same"}]);
  assert.equal(box.all().filter(e=>e.tagName==="ARTICLE").length,2);
  button(box,"导出").fire("click");
  await tick();
  button(box,".figure 包").fire("click");
  await tick();
  assert.deepEqual(uploads,[["same.png","data:image/png;base64,YWJj"],["archive.figure","data:application/zip;base64,UEsD"]]);
});

test("a batch slot beyond the preview limit fetches its own pixels once on demand",async t=>{
  const figures=Array.from({length:13},(_,i)=>({id:"a."+(i+1),intent:"a"})), reads=[];
  const {card,uploads}=await gallery(t,async (op,args)=>{
    if(op==="vectors")return items();
    reads.push(args.intent);
    return {png:"YWJj"};
  },figures);
  assert.equal(reads.length,12);
  button(card("a.13"),"导出").fire("click");
  await tick();
  assert.equal(reads.at(-1),"a.13");
  assert.equal(uploads[0]?.[0],"a.13.png");
  button(card("a.13"),"灯箱").fire("click");
  await tick();
  assert.equal(reads.length,13);
});

test("wrong versions and wrong package identity never get downloaded",async t=>{
  let receipt={version:"v2",base64:"UEsD"};
  const {box,uploads}=await gallery(t,async op=>{
    if(op==="vectors")return items("fig");
    if(op==="vector")return detail("fig");
    return receipt;
  });
  for(const wrong of [receipt,{image:"other",base64:"UEsD"},{project:"other",base64:"UEsD"},{}]){
    receipt=wrong;
    button(box,".figure 包").fire("click");
    await tick();
    assert.equal(uploads.length,0);
    assert.ok(box.all().some(e=>e.attrs.role==="alert"));
  }
});

test("stale vector and raster content never attach to refreshed cards",async t=>{
  const {box}=await gallery(t,async op=>{
    if(op==="vectors")return items("fig");
    if(op==="vector")return {...detail("fig"),version:"v2"};
    return {png:"YWJj",sha256:"other"};
  },[{id:"r",sha256:"expected"}]);
  assert.equal(tag(box,"IMG"),undefined);
});

test("project change aborts previous reads and blocks delayed downloads",async t=>{
  const wait=Promise.withResolvers();
  let signal;
  const {box,draw,uploads}=await gallery(t,async(op,args,s)=>{
    if(op==="vectors")return args.project==="p"?items("old"):items("active");
    if(op==="vector")return detail(args.image);
    signal=s;
    return wait.promise;
  });
  button(box,".figure 包").fire("click");
  await draw({project:{id:"new"}});
  wait.resolve({base64:"UEsD"});
  await tick();
  assert.ok(signal?.aborted);
  assert.equal(uploads.length,0);
  assert.doesNotMatch(box.textContent,/old/);
});

test("a late list failure cannot clear the next project's successful load",async t=>{
  const wait=Promise.withResolvers();
  const {draw,card}=await gallery(t,async(op,args)=>{
    if(args.project==="p")return wait.promise;
    return op==="vectors"?items("active"):detail("active");
  });
  await draw({project:{id:"other"}});
  wait.reject(Error("old error"));
  await tick();
  assert.ok(card("active"));
});

test("creation clears neither the prompt nor the intent until the new figure is confirmed",async t=>{
  const created=[],wait=Promise.withResolvers();
  const {box}=await gallery(t,async(op,args)=>{
    if(op==="vectors")return items();
    created.push(args);
    if(created.length===1)return wait.promise;
    return {...detail(args.intent),id:args.intent};
  });
  button(box,"新建图表").fire("click");
  await tick();
  const input=tag(box,"INPUT");
  input.value="study";
  input.fire("input");
  await tick();
  const form=tag(box,"FORM");
  form.fire("submit");
  form.fire("submit");
  await tick();
  assert.equal(created.length,1);
  wait.reject(Error("lost"));
  await tick();
  tag(box,"FORM").fire("submit");
  await tick();
  assert.equal(created.length,2);
  assert.equal(created[1].intent,created[0].intent);
  assert.ok(!tag(box,"FORM"));
});

test("revoking write access removes a previously opened create form",async t=>{
  const {box,draw}=await gallery(t,async()=>items());
  button(box,"新建图表").fire("click");
  await tick();
  assert.ok(tag(box,"FORM"));
  await draw({writable:false});
  assert.ok(!tag(box,"FORM"));
});
