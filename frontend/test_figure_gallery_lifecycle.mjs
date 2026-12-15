import assert from "node:assert/strict";
import test from "node:test";
import {rpcRequest} from "./open_shell/api/rpc-client.js";
import {createHash} from "node:crypto";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{FigureArchiveGallery}] = await loadShell("workspaces/manuscript-suite.js");
const button = (box, text) => box.all().find(el => el.tagName === "BUTTON" && el.textContent === text);
const tag = (box, name) => box.all().find(el => el.tagName === name);
const items = (...ids) => ({items: ids.map(id => ({id,version:"v1"}))});
const detail = id => ({id,version:"v1",svg:"<svg/>",scienceChat:"c"});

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

test("gallery sends the owning chat and exports decoded ZIP bytes through real RPC decoding",async t=>{
  const zip=Buffer.from("PK\x03\x04payload");
  const digest=createHash("sha256").update(zip).digest("hex");
  const calls=[],files=[];
  const downloads={enqueueExport:(...file)=>{files.push(file);return true;}};
  let sha256=digest;
  t.mock.method(globalThis,"fetch",async(url,options)=>{
    const args=JSON.parse(options.body);
    calls.push(args);
    return Response.json({name:"archive.figure",base64:zip.toString("base64"),sha256,...args});
  });
  const {box}=await gallery(t,async(op,args,signal)=>{
    if(op==="vectors")return items("sample");
    if(op==="vector")return {...detail("sample"),scienceChat:"owner"};
    return rpcRequest(op,args,signal);
  },[],{downloads});
  assert.match(box.textContent,/原始数据/);
  button(box,".figure 包").fire("click");
  for(let i=0;i<30&&!files.length;i++)await tick(3);
  assert.deepEqual(calls,[{project:"p",image:"sample",chat:"owner",version:"v1"}]);
  assert.equal(files[0][0],"archive.figure");
  assert.deepEqual(Buffer.from(await files[0][1].arrayBuffer()),zip);
  sha256="0".repeat(64);
  button(box,".figure 包").fire("click");
  for(let i=0;i<30&&!box.all().some(e=>e.attrs.role==="alert");i++)await tick(3);
  assert.equal(files.length,1);
  assert.match(box.textContent,/摘要/);
});

test("an ordinary vector exports its original SVG without asking for an archive",async t=>{
  const files=[];
  const {box}=await gallery(t,async op=>{
    if(op==="vectors")return items("plain");
    assert.equal(op,"vector");
    return {id:"plain",version:"v1",svg:"<svg/>"};
  },[],{downloads:{enqueueExport:(...file)=>{files.push(file);return true;}}});
  button(box,"导出").fire("click");await tick();
  assert.equal(files[0][0],"plain.svg");
  assert.equal(await files[0][1].text(),"<svg/>");
});

test("same ID vector and raster remain independently downloadable",async t=>{
  const saved=[];
  const {box}=await gallery(t,async op=>{
    if(op==="vectors")return items("same");
    if(op==="vector")return detail("same");
    if(op==="image-data")return {png:"YWJj"};
    if(op==="figure-package")return {name:"archive.figure",base64:"UEsDBA=="};
  },[{id:"same"}],{downloads:{enqueueExport:(...file)=>{saved.push(file);return true;}}});
  assert.equal(box.all().filter(e=>e.tagName==="ARTICLE").length,2);
  button(box,"导出").fire("click");
  await tick();
  button(box,".figure 包").fire("click");
  await tick();
  assert.deepEqual(saved.map(row=>row[0]),["same.png","archive.figure"]);
  assert.equal(saved[0][1],"YWJj");
  assert.equal(await saved[1][1].text(),"PK\x03\x04");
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
  let receipt={version:"v2",base64:"UEsDBA=="};
  const {box,uploads}=await gallery(t,async op=>{
    if(op==="vectors")return items("fig");
    if(op==="vector")return detail("fig");
    return receipt;
  });
  for(const wrong of [receipt,{image:"other",base64:"UEsDBA=="},{project:"other",base64:"UEsDBA=="},{base64:"YmFk"},{}]){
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
