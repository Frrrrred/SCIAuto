import test from "node:test";
import { createHash } from "node:crypto";
const sha=x=>createHash("sha256").update(x).digest("hex");
const png="iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+sLq8AAAAASUVORK5CYII=";
const receipt=({intent,code})=>({ok:true,status:"ok",intent,codeSha:sha(code),figures:[{png,sha256:sha(Buffer.from(png,"base64"))}]});
import assert from "node:assert/strict";
import { h,mount,loadShell,tick } from "./tests/shell_dom.mjs";

const [{SplitFigureStudio:Studio}]=await loadShell("components/split-workbench.js");
async function until(check) {
  for (let n=0; n<150; n++) {
    if (check()) return;
    await tick(10);
  }
  assert.ok(check(),"expected UI state did not arrive");
}
const svg=label=>'<svg viewBox="0 0 400 300"><text x="50" y="40">'+label+'</text></svg>';
const vector=id=>({id,prompt:id,version:"v1",svg:svg(id)});
const member=path=>({path,name:path.split("/").at(-1),ticket:path});
async function start(t,routes={},extra={}) {
  const {box,root,find}=mount(t),calls=[];
  const handlers={
    vectors:()=>({items:["one","two"].map(vector)}),"image-gallery":()=>({items:[]}),
    members:()=>({items:[]}),vector:({image})=>vector(image),...routes
  };
  async function request(op,args,signal){calls.push({op,args,signal});return handlers[op](args);}
  const render=async props=>{
    root.render(h("main",null,h(Studio,{project:{id:"p"},session:{id:"s"},request,...extra,...props})));
    await tick(10);
  };
  await render();
  const label=name=>find("aria-label",name);
  const button=text=>box.all().find(el=>el.tagName==="BUTTON" && el.textContent.includes(text));
  const click=async el=>{el.fire("click");await tick(8);};
  const edit=async (el,v,action="input")=>{el.value=v;el.fire(action);await tick(8);};
  const code=()=>label("Python 绘图脚本源码");
  const image=()=>box.all().find(n=>n.tagName==="IMG");
  const select=value=>edit(label("选择工程图件"),value,"change");
  async function annotate(){
    const canvas=find("data-svg-redraw-canvas","true");
    canvas.fire("pointerdown",{clientX:10,clientY:10,button:0});
    canvas.fire("pointerup",{clientX:80,clientY:60});await tick();
    await edit(label("图表重绘批注"),"new label");
    return find("data-submit-panel-redraw","true");
  }
  return {render,find,box,button,code,image,select,edit,click,annotate,label,calls:name=>calls.filter(r=>r.op===name)};
}

test("only fetch the selected figure, including batch children and entries beyond the old limit",async t=>{
  const ui=await start(t,{vectors:()=>({items:Array.from({length:18},(_,i)=>vector("v"+i))}),
    "image-gallery":()=>({items:[{id:"r.2",intent:"r",state:"ready"}]}),"image-data":()=>({png:"iVBORw0KGgo="})});
  assert.equal(ui.calls("vector").length,1);
  assert.equal(ui.calls("image-data").length,0);
  await ui.select("v17");assert.match(decodeURIComponent(ui.image().attrs.src),/>v17</);
  await ui.select("r.2");assert.equal(ui.calls("image-data")[0].args.intent,"r.2");
  assert.match(ui.image().attrs.src,/image\/png/);
});

test("stale lists and details are discarded after project switches",async t=>{
  const hold=Promise.withResolvers();
  const ui=await start(t,{vector:({project,image})=>project==="p"?hold.promise:{...vector(image),svg:svg("current")}});
  await ui.render({project:{id:"new"}});hold.resolve({...vector("one"),svg:svg("old")});await tick();
  assert.match(decodeURIComponent(ui.image().attrs.src),/>current</);
  assert.ok(ui.calls("vector")[0].signal.aborted);
});

test("file chooser browses arbitrary nested folders and renders the actual downloaded bitmap",async t=>{
  const data=new Blob([Uint8Array.from([137,80,78,71,13,10,26,10,0])]);
  const ui=await start(t,{members:({path})=>({items:path?[member("结果/x.png")]:[{name:"结果",directory:true}]}),
    "host-download":()=>({blob:data})});
  await ui.select("folder:结果");await ui.select("结果/x.png");
  assert.equal(ui.calls("host-download")[0].args.item.ticket,"结果/x.png");
  assert.match(ui.image().attrs.src,/^blob:|^data:image\/png/);
  assert.ok(ui.button("导出原图"));
});

test("script edits stay with each selected figure, including delayed source data",async t=>{
  const hold=Promise.withResolvers();
  const ui=await start(t,{vector:({image})=>image==="one"?hold.promise:vector(image)});
  await ui.click(ui.button("Code"));await ui.edit(ui.code(),"edited");
  hold.resolve({...vector("one"),source:"late"});await tick();
  assert.equal(ui.code().value,"edited");
  await ui.select("two");assert.equal(ui.code().value,"");
  await ui.select("one");assert.equal(ui.code().value,"edited");
});

test("plotting requires write access, an active session and explicit confirmation",async t=>{
  const missing=[{},null];
  const ui=await start(t,{"lab-resources":()=>missing.shift()});
  await ui.click(ui.button("Code"));await ui.edit(ui.code(),"plot()");
  for (let i=0;i<2;i++) {
    await ui.click(ui.button("运行脚本"));
    await until(()=>ui.find("role","alert"));
    assert.equal(ui.code().value,"plot()");
    assert.match(ui.box.textContent,/回执/);
  }
  await ui.render({writable:false});await ui.click(ui.button("运行脚本"));
  assert.equal(ui.calls("lab-resources").length,2);
});

test("two rapid Run events submit one job and successful outputs are selected",async t=>{
  const hold=Promise.withResolvers();
  const ui=await start(t,{"lab-resources":()=>hold.promise});
  await ui.click(ui.button("Code"));await ui.edit(ui.code(),"plot()");
  const run=ui.button("运行脚本");run.fire("click");run.fire("click");await tick();
  const calls=ui.calls("lab-resources");
  assert.equal(calls.length,1);assert.match(calls[0].args.args.intent,/^[a-f0-9]{32}$/);
  hold.resolve(receipt(calls[0].args.args));await until(()=>ui.button("下载 PNG"));
  assert.equal(ui.image().attrs.src,"data:image/png;base64,"+png);
  assert.ok(ui.button("下载 PNG"));
});

test("an unexpected vector identity cannot be displayed or exported",async t=>{
  const ui=await start(t,{vector:()=>vector("other")});
  assert.equal(ui.image(),undefined);
  assert.match(ui.box.textContent,/不符/);
  assert.equal(ui.button("导出原图"),undefined);
});

test("a rejected redraw never falls back to writing an unrelated vector",async t=>{
  const ui=await start(t,{"panel-redraw":()=>{throw Error("不属于此会话");},"save-vector":()=>vector("one")});
  await ui.click(await ui.annotate());
  assert.equal(ui.calls("save-vector").length,0);
  assert.match(ui.box.textContent,/不属于此会话/);
  assert.equal(ui.label("图表重绘批注").value,"new label");
});

test("a wrong disk acknowledgement cannot replace a displayed SVG",async t=>{
  const ui=await start(t,{vectors:()=>({items:[]}),members:()=>({items:[member("fig.svg")]}),
    "host-edit-source":()=>({text:svg("old"),sha:"base"}),
    "host-edit-save":()=>({status:"done",oldsha:"base",newsha:"updated",path:"other.svg"})});
  const save=await ui.annotate();save.fire("click");save.fire("click");await tick(12);
  assert.equal(ui.calls("host-edit-save").length,1);
  assert.match(decodeURIComponent(ui.image().attrs.src),/>old</);
  assert.match(ui.box.textContent,/回执/);
});

test("source, intent and raster hashes must all match before script previews become downloadable",async t=>{
  const swaps=[{codeSha:"wrong"},{intent:"wrong"},{figures:[{png,sha256:"wrong"}]},{ok:false,error:"kernel unavailable"}];
  const ui=await start(t,{"lab-resources":({args})=>({...receipt(args),...swaps.shift()})});
  await ui.click(ui.button("Code"));await ui.edit(ui.code(),"plot()");
  for (let i=0;i<4;i++) {
    await ui.click(ui.button("运行脚本"));await until(()=>ui.find("role","alert"));
    assert.equal(ui.button("下载 PNG"),undefined);
    assert.match(ui.box.textContent,/不符|kernel unavailable/);
  }
});

test("a panel uses its owning chat, version and a single resolved target",async t=>{
  const ui=await start(t,{vector:({image})=>({...vector(image),codeChat:"owner"}),
    "panel-version":()=>({id:"one",version:"v1",regionBounds:{A:[0,200],B:[200,400]}}),
    "panel-redraw":()=>({id:"one",version:"v2",svg:svg("label")})});
  assert.ok(ui.button("导出 .figure 包"));
  await ui.click(await ui.annotate());
  const {args}=ui.calls("panel-redraw")[0];
  assert.equal(args.chat,"owner");assert.equal(args.target,"A");
  assert.deepEqual(args.note,{text:"new label",field:"scale"});
});

test("a corrupt figure archive reports an error rather than silently exporting an SVG",async t=>{
  const ui=await start(t,{vector:({image})=>({...vector(image),codeChat:"owner"}),
    "panel-version":()=>({id:"one",version:"v1"}),"figure-package":()=>({base64:btoa("bad zip")})});
  await ui.click(ui.button("导出 .figure 包"));await until(()=>ui.find("role","alert"));
  assert.equal(ui.calls("figure-package")[0].args.chat,"owner");
  assert.match(ui.box.textContent,/复算包内容无效/);
});

test("without an active session no script can run and failure can be retried after refresh",async t=>{
  let available=false;
  const ui=await start(t,{vectors:()=>{if(!available) throw Error("offline");return {items:[vector("one")]};}},{session:null});
  assert.match(ui.box.textContent,/offline/);
  available=true;await ui.click(ui.label("刷新图库"));assert.ok(ui.image());
  await ui.click(ui.button("Code"));await ui.edit(ui.code(),"plot()");await ui.click(ui.button("运行脚本"));
  assert.equal(ui.calls("lab-resources").length,0);
  assert.match(ui.box.textContent,/打开会话/);
});

test("a lost receipt reuses its intent, while a confirmed failure allows a fresh execution",async t=>{
  let count=0;
  const ui=await start(t,{"lab-resources":({args})=>{
    if (++count===1) throw Error("connection lost");
    if (count===2) return {...receipt(args),ok:false,status:"pending",error:"pending"};
    if (count===3) return {...receipt(args),ok:false,status:"error",error:"no result"};
    return receipt(args);
  }});
  await ui.click(ui.button("Code"));await ui.edit(ui.code(),"plot()  ");
  for (let i=0;i<3;i++) {
    await ui.click(ui.button("运行脚本"));await until(()=>ui.find("role","alert"));
  }
  await ui.click(ui.button("运行脚本"));await until(()=>ui.button("下载 PNG"));
  const ids=ui.calls("lab-resources").map(c=>c.args.args.intent);
  assert.equal(ids[0],ids[1]);assert.equal(ids[1],ids[2]);assert.notEqual(ids[2],ids[3]);
});

test("a late source or plot response cannot corrupt a different chat",async t=>{
  const hold=Promise.withResolvers();
  const ui=await start(t,{"lab-resources":()=>hold.promise});
  await ui.click(ui.button("Code"));await ui.edit(ui.code(),"plot()");
  await ui.click(ui.button("运行脚本"));
  const request=ui.calls("lab-resources")[0];
  await ui.render({session:{id:"new-chat"}});
  assert.equal(request.signal.aborted,true);
  hold.resolve(receipt(request.args.args));await tick();
  await ui.click(ui.button("Code"));
  assert.equal(ui.code().value,"");
  assert.equal(ui.button("下载 PNG"),undefined);
});

test("a stale or incomplete redraw receipt cannot replace the selected version",async t=>{
  const cases=[null,{ok:false},{svg:svg("new"),version:"v1"},{id:"wrong",version:"v2",svg:svg("new")}];
  const ui=await start(t,{"panel-redraw":()=>cases.shift()});
  const save=await ui.annotate();
  for (let i=0;i<4;i++) {
    await ui.click(save);
    assert.match(ui.box.textContent,/回执不符/);
    assert.match(decodeURIComponent(ui.image().attrs.src),/>one</);
  }
});
