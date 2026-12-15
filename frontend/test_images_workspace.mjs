import test from "node:test";
import assert from "node:assert/strict";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{ImagesAndVectorsWorkspace}] = await loadShell("workspaces/images-workspace.js");
const entries = Array.from({length:18}, (_, i) => ({id:"batch."+(i+1), intent:"batch", state:"ready"}));
const raster = ({intent}) => ({png:btoa(intent)});
const svg = "<svg><text>sample</text></svg>";

async function gallery(t, handlers={}, props={}) {
  const {box,root,find}=mount(t);
  const log=[];
  async function request(op,args,signal) {
    log.push({op,args,signal});
    if (handlers[op]) return handlers[op](args,signal);
    if (op==="image-gallery") return {items:entries};
    if (op==="image-data") return raster(args);
    return {items:[]};
  }
  async function draw(extra={}) {
    root.render(h(ImagesAndVectorsWorkspace,{project:{id:"p"},session:{id:"c"},request,...props,...extra}));
    await tick();
  }
  await draw();
  const button=text=>box.all().find(e=>e.tagName==="BUTTON"&&e.textContent===text);
  const click=async el=>{el.fire("click");await tick();};
  const select=id=>click(box.all().find(e=>e.tagName==="BUTTON"&&e.className?.includes("sciauto-topo-tile")&&e.firstChild.firstChild.textContent===id));
  const pixels=()=>box.all().find(e=>e.tagName==="IMG")?.attrs.src;
  const calls=op=>log.filter(c=>c.op===op);
  async function reopen(extra={}) {
    root.render(null);await tick();await draw(extra);
  }
  const label=name=>find("aria-label",name);
  async function edit(name,value) {
    const el=label(name);
    assert.ok(el,name);
    el.value=value;
    el.fire(el.attrs.role==="combobox"?"change":"input");
    await tick();
  }
  return {box,draw,root,find,calls,button,click,select,pixels,reopen,label,edit};
}

test("the gallery fetches only the selected batch slot, including entries beyond sixteen",async t=>{
  const ui=await gallery(t);
  assert.equal(ui.pixels(),"data:image/png;base64,"+btoa("batch.1"));
  await ui.select("batch.17");
  assert.equal(ui.pixels(),"data:image/png;base64,"+btoa("batch.17"));
  assert.deepEqual(ui.calls("image-data").map(c=>c.args.intent),["batch.1","batch.17"]);
});

test("disk figures past the former limit load on selection and follow artifact changes",async t=>{
  const files=Array.from({length:18},(_,i)=>({name:i+".svg",ticket:String(i)}));
  const ui=await gallery(t,{
    members:()=>({items:files}),"host-edit-source":({item})=>({sha:item.ticket,text:svg}),
  },{activeArtifact:{path:"17.svg"}});
  assert.match(ui.pixels(),/^data:image\/svg/);
  assert.equal(ui.calls("image-data").length,0);
  assert.deepEqual(ui.calls("host-edit-source").map(c=>c.args.item.path),["17.svg"]);
  await ui.draw({activeArtifact:{path:"16.svg"}});
  assert.deepEqual(ui.calls("host-edit-source").map(c=>c.args.item.path),["17.svg","16.svg"]);
  assert.equal(ui.calls("members").length,1);
});

test("late previews cannot override a newer selection or follow a closed workspace",async t=>{
  const hold=Promise.withResolvers();
  const ui=await gallery(t,{"image-data":args=>args.intent==="batch.17"?raster(args):hold.promise});
  await ui.select("batch.17");
  assert.equal(ui.calls("image-data")[0].signal?.aborted,true);
  assert.equal(ui.pixels(),"data:image/png;base64,"+btoa("batch.17"));
  await ui.select("batch.18");
  assert.equal(ui.pixels(),undefined);
  ui.root.unmount();
  assert.equal(ui.calls("image-data").at(-1).signal?.aborted,true);
  hold.resolve({png:"late"});
  await tick();
  assert.equal(ui.pixels(),undefined);
});

test("stale list replies cannot start further reads after the project changes",async t=>{
  const hold=Promise.withResolvers();
  const ui=await gallery(t,{"image-gallery":({project})=>project==="p"?hold.promise:{items:[{id:"new"}]}});
  await ui.draw({project:{id:"other"}});
  hold.resolve({items:[{id:"old"}]});
  await tick();
  assert.deepEqual(ui.calls("image-data").map(c=>c.args.intent),["new"]);
  assert.equal(ui.calls("image-gallery")[0].signal?.aborted,true);
});

test("a mismatched raster version cannot be shown, exported or attached",async t=>{
  const ui=await gallery(t,{
    "image-gallery":()=>({items:[{id:"r",sha256:"expected"}]}),
    "image-data":()=>({png:"other",sha256:"wrong"}),
  });
  assert.equal(ui.pixels(),undefined);
  assert.ok(!ui.button("导出原图"));
  assert.ok(ui.find("role","alert"));
  await submitReference(ui,"r");
  assert.equal(ui.calls("generate-image-batch").length,0);
  assert.equal(ui.find("aria-label","图件生成描述").value,"sketch");
});

async function submitReference(ui,id) {
  await ui.click(ui.button("概念图 PNG"));
  await ui.click(ui.find("data-image-ref-picker-btn","true"));
  await ui.click(ui.button(id));
  const input=ui.find("aria-label","图件生成描述");
  input.value="sketch";
  input.fire("input");
  await tick();
  ui.box.all().find(e=>e.tagName==="FORM").fire("submit");
  await tick();
}

test("an unpreviewed reference sends only the encoded raster and its MIME type",async t=>{
  const ui=await gallery(t,{vectors:()=>({items:[{id:"vector"}]}),vector:()=>({id:"vector",version:"v1",svg})});
  await submitReference(ui,"batch.18");
  assert.deepEqual(ui.calls("generate-image-batch")[0].args.references,[{encoded:btoa("batch.18"),mime:"image/png"}]);
  assert.deepEqual(ui.calls("image-data").map(c=>c.args.intent),["batch.18"]);
});

test("retry rechecks a failed preview against the refreshed gallery",async t=>{
  let available=false;
  const ui=await gallery(t,{"image-data":args=>{
    if (!available) throw Error("offline");
    return raster(args);
  }});
  assert.match(ui.find("role","alert").textContent,/offline/);
  available=true;
  await ui.click(ui.button("重试"));
  assert.ok(!ui.find("role","alert"));
  assert.equal(ui.pixels(),"data:image/png;base64,"+btoa("batch.1"));
});

test("losing write access during reference loading prevents generation, preserving the prompt",async t=>{
  const hold=Promise.withResolvers();
  const ui=await gallery(t,{"image-data":args=>args.intent==="batch.18"?hold.promise:raster(args)});
  await submitReference(ui,"batch.18");
  await ui.draw({writable:false});
  hold.resolve({png:btoa("late")});
  await tick();
  assert.equal(ui.calls("generate-image-batch").length,0);
  assert.equal(ui.calls("image-data").at(-1).signal.aborted,true);
  await ui.draw({writable:true});
  const input=ui.find("aria-label","图件生成描述");
  assert.equal(input.value,"sketch");
  assert.equal(input.disabled,false);
});

test("the gallery cancels pending provider status reads when closed",async t=>{
  const hold=Promise.withResolvers();
  const ui=await gallery(t,{"image-provider":()=>hold.promise});
  ui.root.unmount();
  assert.equal(ui.calls("image-provider")[0].signal?.aborted,true);
  hold.resolve({});
});

test("script drafts are preserved when switching between vector versions",async t=>{
  const ui=await gallery(t,{
    vectors:()=>({items:[{id:"first",version:"v1"},{id:"second",version:"v2"}]}),
    vector:({image})=>({id:image,version:image==="first"?"v1":"v2",svg,source:image}),
  });
  await ui.click(ui.button("Python 绘图脚本"));
  const input=()=>ui.find("aria-label","Python 绘图源码");
  assert.equal(input().value,"first");
  input().value="edited";
  input().fire("input");
  await tick();
  await ui.select("second");
  assert.equal(input().value,"second");
  await ui.select("first");
  assert.equal(input().value,"edited");
});

test("returning from another page restores the selected figure, filter and generation options without replaying jobs",async t=>{
  const view={};
  const ui=await gallery(t,{},{view});
  await ui.select("batch.17");
  await ui.edit("搜索工程图库","17");
  await ui.click(ui.button("概念图 PNG"));
  await ui.edit("图件生成描述","my draft");
  await ui.click(ui.find("data-image-gen-options-trigger","true"));
  await ui.click(ui.find("data-image-opt-ratio","16:9"));
  await ui.click(ui.find("data-image-opt-count","3"));
  await ui.reopen();
  assert.equal(ui.pixels(),"data:image/png;base64,"+btoa("batch.17"));
  assert.equal(ui.label("搜索工程图库").value,"17");
  assert.equal(ui.label("图件生成描述").value,"my draft");
  assert.match(ui.find("data-image-gen-options-trigger","true").textContent,/16:9.*x3/);
  assert.equal(ui.find("data-image-gen-options-popover","true"),undefined);
  assert.deepEqual(ui.calls("image-data").map(c=>c.args.intent),["batch.1","batch.17","batch.17"]);
  assert.equal(ui.calls("generate-image-batch").length,0);
  assert.doesNotMatch(JSON.stringify(view),/data:image|base64/);
});

test("a new file selection takes priority over the remembered figure, but a stale route does not",async t=>{
  const ui=await gallery(t,{
    members:()=>({items:[{name:"first.svg"},{name:"other.svg"}]}),
    "host-edit-source":({item})=>({text:svg,sha:item.path}),
  },{view:{},activeArtifact:{path:"first.svg"}});
  await ui.select("batch.2");
  await ui.reopen();
  assert.equal(ui.pixels(),"data:image/png;base64,"+btoa("batch.2"));
  await ui.reopen({activeArtifact:{path:"other.svg"}});
  assert.deepEqual(ui.calls("host-edit-source").map(c=>c.args.item.path),["first.svg","other.svg"]);
});

test("a temporary empty session never exposes or overwrites drafts, and a different scope starts clean",async t=>{
  const ui=await gallery(t,{},{view:{}});
  await ui.edit("图件生成描述","private");
  await ui.reopen({session:null});
  assert.equal(ui.label("图件生成描述").value,"");
  await ui.reopen({project:null});
  assert.equal(ui.label("图件生成描述").value,"");
  await ui.draw();
  assert.equal(ui.label("图件生成描述").value,"private");
  for(const change of [{session:{id:"else"}},{project:{id:"other"}},{project:{id:"p",role:"reader"},writable:false}]){
    await ui.draw();
    await ui.edit("图件生成描述","private");
    await ui.reopen(change);
    assert.equal(ui.label("图件生成描述").value,"");
    await ui.reopen();
    assert.equal(ui.label("图件生成描述").value,"");
  }
});

test("zoom, editable script, selection and export choice follow the exact figure version",async t=>{
  let version="v1";
  const ui=await gallery(t,{
    vectors:()=>({items:[{id:"chart",version}]}),
    vector:()=>({id:"chart",version,svg,codeChat:"c"}),
    "panel-version":()=>({id:"chart",version,source:version}),
  },{view:{}});
  await ui.click(ui.button("Python 绘图脚本"));
  await ui.edit("Python 绘图源码","draft()");
  await ui.edit("图件缩放","150");
  assert.ok(ui.button("导出 .figure 包"));
  await ui.edit("图件导出格式","svg");
  await ui.click(ui.find("data-redraw-target","axis"));
  const canvas=ui.find("data-svg-redraw-canvas","true");
  canvas.fire("pointerdown",{clientX:10,clientY:10,button:0});
  canvas.fire("pointerup",{clientX:80,clientY:60});await tick();
  await ui.edit("图表重绘批注","new label");
  await ui.select("batch.1");
  assert.equal(ui.label("图件缩放").attrs["data-value"],"100");
  assert.equal(ui.label("图件导出格式"),undefined);
  assert.equal(ui.label("图表重绘批注").value,"");
  await ui.select("chart");
  await ui.reopen();
  assert.equal(ui.label("Python 绘图源码").value,"draft()");
  assert.equal(ui.label("图件缩放").attrs["data-value"],"150");
  assert.match(ui.find("data-svg-redraw-canvas","true").attrs.style,/width:\s*150%/);
  assert.equal(ui.label("图件导出格式").attrs["data-value"],"svg");
  assert.ok(ui.button("导出原图"));
  assert.equal(ui.label("图表重绘批注").value,"new label");
  assert.equal(ui.find("data-redraw-target","axis").attrs["data-active"],"true");
  assert.ok(ui.find("data-drag-selection-box","true"));
  version="v2";
  await ui.click(ui.button("刷新图库"));
  assert.equal(ui.label("Python 绘图源码").value,"v2");
  assert.equal(ui.label("图表重绘批注").value,"");
  assert.equal(ui.find("data-drag-selection-box","true"),undefined);
  assert.equal(ui.label("图件缩放").attrs["data-value"],"100");
  assert.ok(ui.button("导出 .figure 包"));
  assert.equal(ui.calls("figure-package").length,0);
});

test("a restored reference must still match its original version before a generation request",async t=>{
  let sha256="a";
  const ui=await gallery(t,{
    "image-gallery":()=>({items:[{id:"ref",sha256}]}),
    "image-data":()=>({png:"YWJj",sha256}),
  },{view:{}});
  await ui.click(ui.button("概念图 PNG"));
  await ui.edit("图件生成描述","sketch");
  await ui.click(ui.find("data-image-ref-picker-btn","true"));
  await ui.click(ui.button("ref"));
  await ui.reopen();
  assert.ok(ui.button("参考图 (1)"));
  assert.equal(ui.button("生成位图").disabled,false);
  sha256="b";
  await ui.reopen();
  assert.ok(ui.button("生成位图").disabled);
  ui.box.all().find(el=>el.tagName==="FORM").fire("submit");await tick();
  assert.equal(ui.calls("generate-image-batch").length,0);
  assert.equal(ui.calls("generate-image").length,0);
  await ui.click(ui.button("清除参考图"));
  assert.equal(ui.button("生成位图").disabled,false);
  assert.equal(ui.label("图件生成描述").value,"sketch");
});

async function chartStudio(t,handlers={},props={}) {
  const source={name:"means.csv",path:"trial/means.csv",ticket:"ticket"};
  const fields=[{name:"site",numeric:false},...["x","y"].map(name=>({name,label:name,numeric:true}))];
  const meta={path:source.path,sha256:"4".repeat(64),fields,rows:3};
  const stats={slope:"2",intercept:"1",n:3,r2:"1"};
  const record={id:"native",version:"v1",svg,scienceChat:"c"};
  let made=false;
  const ui=await gallery(t,{
    members:({path})=>({items:path?[source]:[{name:"trial",path:"trial",directory:true},{name:".sciauto-progress",path:".sciauto-progress",directory:true}]}),
    "image-gallery":()=>({items:[]}),
    "data-fields":()=>meta,
    "data-figure":()=>{made=true;return {id:record.id,stats};},
    vectors:()=>({items:made?[{id:"older"},record]:[]}),
    vector:({image})=>image===record.id?record:{id:image,svg},
    "science-version":()=>({...record,sourceData:{path:source.path,sha256:meta.sha256,status:"current",stats}}),
    ...handlers
  },{writable:true,...props});
  Object.getPrototypeOf(ui.box).showModal=function(){this.open=true;};
  assert.ok(ui.button("数据绘图"),"缺少工程表格绘图入口");
  await ui.click(ui.button("数据绘图"));
  async function choose() {
    await ui.click(ui.button("选择数据文件"));
    await ui.click(ui.button("▸ trial"));
    await ui.click(ui.button("means.csv"));
  }
  return {...ui,choose,meta,source,record};
}

test("local table plot uses the selected member, opens the new figure and never invokes a model",async t=>{
  const ui=await chartStudio(t);
  assert.equal(ui.calls("data-fields").length,0);
  await ui.choose();
  assert.match(ui.box.textContent,/3 行/);
  assert.ok(ui.button("生成可编辑图件").attrs.disabled!==undefined);
  await ui.edit("X 字段","x");
  await ui.edit("Y 字段","y");
  await ui.edit("Y 单位","cm");
  await ui.click(ui.button("生成可编辑图件"));
  const {intent,...args}=ui.calls("data-figure")[0].args;
  assert.match(intent,/^[a-f0-9]{32}$/);
  assert.deepEqual(args,{project:"p",chat:"c",item:ui.source,checksum:ui.meta.sha256,
    settings:{x:"x",y:"y",xUnit:"",yUnit:"cm",method:"ols"}});
  assert.equal(ui.calls("vector").at(-1).args.image,"native");
  assert.match(ui.box.textContent,/已存入工程图库/);
  assert.match(ui.box.textContent,/斜率 2/);
  assert.match(ui.box.textContent,/截距 1/);
  assert.ok(ui.button("导出 .figure 包"));
  for (const name of ["new-vector","generate-image","lab-resources","select-member"]) assert.equal(ui.calls(name).length,0);
});

test("only a fresh matching metadata response can enable plotting, and readers cannot dispatch",async t=>{
  const ui=await chartStudio(t,{"data-fields":()=>({...ui.meta,path:"elsewhere.csv"})});
  await ui.choose();
  assert.match(ui.box.textContent,/字段.*不符/);
  assert.ok(!ui.label("X 字段"));
  await ui.draw({writable:false});
  assert.ok(!ui.button("选择数据文件"));
  assert.ok(!ui.button("生成可编辑图件"));
  assert.equal(ui.calls("data-figure").length,0);
});

test("changing chat discards late replies and no chart is dispatched by a stale action",async t=>{
  const wait=Promise.withResolvers();
  const ui=await chartStudio(t,{"data-fields":()=>wait.promise});
  await ui.choose();
  await ui.draw({session:{id:"other"}});
  assert.equal(ui.calls("data-fields")[0].signal.aborted,true);
  wait.resolve(ui.meta);
  await tick();
  assert.doesNotMatch(ui.box.textContent,/means.csv/);
  assert.equal(ui.calls("data-figure").length,0);
});

test("an uncertain chart submission reuses its intent until the parameters change",async t=>{
  const ui=await chartStudio(t,{"data-figure":()=>{throw Error("未收到回执");}});
  await ui.choose();
  await ui.edit("X 字段","x");
  await ui.edit("Y 字段","y");
  for(let n=0;n<2;n++) await ui.click(ui.button("生成可编辑图件"));
  await ui.edit("图形","mean-sd");
  await ui.click(ui.button("生成可编辑图件"));
  const [first,retry,edited]=ui.calls("data-figure").map(call=>call.args);
  assert.equal(first.intent,retry.intent);
  assert.notEqual(first.intent,edited.intent);
  assert.equal(edited.settings.method,"mean-sd");
});

test("plot picker hides the internal checkpoint directory",async t=>{
  const ui=await chartStudio(t);
  await ui.click(ui.button("选择数据文件"));
  assert.doesNotMatch(ui.box.textContent,/sciauto-progress/);
  assert.ok(ui.button("▸ trial"));
});

test("a stored SVG edit record must never populate executable Python source",async t=>{
  const ui=await gallery(t,{
    vectors:()=>({items:[{id:"old"}]}),vector:()=>({id:"old",svg,version:"v1",scienceChat:"c"}),
    "science-version":()=>({id:"old",version:"v1",svg,source:'{"replacements":[],"baseSha256":"sha"}'})
  });
  await ui.click(ui.button("Python 绘图脚本"));
  assert.equal(ui.label("Python 绘图源码").value,"");
  assert.equal(ui.calls("lab-resources").length,0);
});

test("matching direct data does not hide a changed upstream input",async t=>{
  const ui=await gallery(t,{
    vectors:()=>({items:[{id:"old"}]}), vector:()=>({id:"old",svg,version:"v1",scienceChat:"c"}),
    "science-version":()=>({id:"old",version:"v1",svg,sourceData:{path:"means.csv",sha256:"f".repeat(64),
      status:"current",upstream:{status:"changed",workflowId:"series"}}})
  });
  assert.match(ui.box.textContent,/上游.*series.*复核/);
  assert.equal(ui.calls("data-figure").length,0);
});

test("an archived plot still opens with a visible changed-source warning",async t=>{
  const ui=await gallery(t,{
    vectors:()=>({items:[{id:"old"}]}),vector:()=>({id:"old",svg,version:"v1",scienceChat:"c"}),
    "science-version":()=>({id:"old",version:"v1",svg,sourceData:{path:"a.csv",sha256:"f".repeat(64),status:"changed"}})
  });
  assert.match(ui.box.textContent,/源文件已变化/);
  assert.ok(ui.button("导出 .figure 包"));
  assert.equal(ui.calls("data-figure").length,0);
});
