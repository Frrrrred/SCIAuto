import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{ManuscriptAndLiteratureWorkspace: Manuscript}, {InteractiveNotebookAndCleanSuite: Lab}, {ImagesAndVectorsWorkspace: Images}] =
  await loadShell("workspaces/manuscript-workspace.js", "workspaces/lab-suite.js", "workspaces/images-workspace.js");

async function panel(t, Page, handlers = {}, writable = true) {
  const {box, root, find} = mount(t);
  const calls = [];
  async function request(op, args) {
    calls.push([op, args]);
    return handlers[op] ? handlers[op](args) : {items:[]};
  }
  root.render(h(Page, {project:{id:"p"}, session:{id:"chat"}, request, writable}));
  await tick();
  const button = name => box.all().find(el => el.tagName === "BUTTON" && el.textContent === name);
  const label = name => find("aria-label",name);
  const click = async name => {
    const el = button(name) || label(name);
    assert.ok(el, name);
    el.fire("click");
    await tick();
  };
  const input = async (name,value) => {
    assert.ok(label(name), name);
    label(name).value = value;
    label(name).fire("input");
    await tick();
  };
  async function submit() {
    find("data-academic-omnibar","true").fire("submit");
    await tick();
  }
  return {box, calls, click, label, input, submit, button};
}

test("a paper's DOI opens a prefilled check without making a new request or losing results",async t=>{
  const paper = {title:"A reliable paper", doi:"10.1234/abc"};
  const ui = await panel(t,Manuscript,{"lab-resources":({args})=>{
    if (args.tool === "paper_search") return {items:[paper]};
    assert.deepEqual(args.toolArgs,{doi:paper.doi, expected_title:paper.title});
    return {verified:true,doi:paper.doi};
  }});
  await ui.input("学术文献检索词","term");
  await ui.submit();
  await ui.click("核验 DOI " + paper.doi);
  assert.equal(ui.label("待核验 DOI").value,paper.doi);
  assert.equal(ui.label("预期论文标题核对").value,paper.title);
  assert.equal(ui.calls.filter(([op])=>op==="lab-resources").length,1);
  await ui.submit();
  assert.match(ui.box.textContent,/核验通过/);
  await ui.click("文献检索");
  assert.ok(ui.label("导出检索记录"));
  assert.ok(ui.label("核验 DOI " + paper.doi));
});

test("a failed search is distinct from zero hits, with retry and a clear action",async t=>{
  let attempts=0;
  const ui=await panel(t,Manuscript,{"lab-resources":()=>++attempts===1
    ? {ok:false,items:[],error:"服务暂不可用"} : {items:[],coverage:{status:"complete"}}});
  await ui.input("学术文献检索词","unknown");
  await ui.submit();
  assert.match(ui.box.textContent,/服务暂不可用/);
  assert.ok(!ui.label("导出检索记录"));
  await ui.click("重新检索");
  assert.match(ui.box.textContent,/未找到匹配文献/);
  assert.equal(ui.label("学术文献检索词").value,"unknown");
  await ui.click("清空检索词");
  assert.equal(ui.label("学术文献检索词").value,"");
  assert.ok(!ui.label("导出检索记录"));
});

test("a capped search offers refinement without retrying a successful source",async t=>{
  const ui=await panel(t,Manuscript,{"lab-resources":()=>({
    ok:true,items:[{title:"First paper"},{title:"Second paper"}],
    coverage:{status:"partial",truncated:true,attempts:[{source:"A",state:"partial"}]}
  })});
  await ui.input("学术文献检索词","topic");
  await ui.submit();
  assert.match(ui.box.textContent,/仅显示.*2.*篇/);
  assert.doesNotMatch(ui.box.textContent,/来源未能|检索失败/);
  assert.ok(!ui.button("重新检索"));
  let focused=false;
  ui.label("学术文献检索词").focus=()=>{focused=true;};
  await ui.click("调整检索词");
  assert.ok(focused);
  assert.equal(ui.label("学术文献检索词").value,"topic");
  assert.equal(ui.calls.filter(([op])=>op==="lab-resources").length,1);
  assert.ok(ui.label("导出检索记录"));
});

test("a failed source receipt retains the evidence and supports a retry without implying zero hits",async t=>{
  let calls=0;
  const ui=await panel(t,Manuscript,{"lab-resources":()=>++calls===1
    ? {ok:false,items:[],sourceErrors:{A:"超时"},coverage:{status:"failed",searchId:"ref1",attempts:[{source:"A",state:"failed"}]}}
    : {ok:true,items:[{title:"Recovered"}],coverage:{status:"complete"}}});
  await ui.input("学术文献检索词","topic");
  await ui.submit();
  assert.match(ui.box.textContent,/检索失败/);
  assert.match(ui.box.textContent,/A.*超时/);
  assert.doesNotMatch(ui.box.textContent,/未找到匹配文献/);
  assert.ok(ui.label("导出检索记录"));
  await ui.click("重新检索");
  assert.match(ui.box.textContent,/Recovered/);
  assert.doesNotMatch(ui.box.textContent,/超时/);
});

test("a capped search with another source offline offers both refinement and retry",async t=>{
  const ui=await panel(t,Manuscript,{"lab-resources":()=>({
    items:[{title:"Limited paper"}],coverage:{status:"partial",truncated:true,
      attempts:[{source:"A",state:"complete"},{source:"B",state:"failed",error:"暂不可用"}]}
  })});
  await ui.input("学术文献检索词","topic");
  await ui.submit();
  assert.match(ui.box.textContent,/Limited paper/);
  assert.match(ui.box.textContent,/B.*暂不可用/);
  assert.ok(ui.button("调整检索词"));
  assert.ok(ui.button("重新检索"));
});

test("an incomplete source record does not become an exportable search failure",async t=>{
  const ui=await panel(t,Manuscript,{"lab-resources":()=>({
    ok:false,items:[],coverage:{status:"failed",attempts:[{source:"A"}]}
  })});
  await ui.input("学术文献检索词","topic");
  await ui.submit();
  assert.ok(!ui.label("导出检索记录"));
  assert.ok(ui.button("重新检索"));
});

test("notebook read failure stops loading, retries once and allows the first cell",async t=>{
  let reads=0;
  const ui=await panel(t,Lab,{notebook:({op})=>{
    if(op==="open" && ++reads===1) throw Error("读取中断");
    return {revision:1,cells:op==="add"?[{id:"one",source:""}]:[]};
  }});
  assert.match(ui.box.textContent,/读取中断/);
  assert.doesNotMatch(ui.box.textContent,/加载中/);
  await ui.click("重新打开笔记本");
  assert.doesNotMatch(ui.box.textContent,/读取中断/);
  await ui.click("添加首个单元");
  assert.ok(ui.label("Notebook 单元 1 代码"));
  assert.deepEqual(ui.calls.map(([,args])=>args.op),["open","open","add"]);
});

test("file refresh after failed listing discovers new data without starting a cleaning job",async t=>{
  let reads=0;
  const ui=await panel(t,Lab,{
    notebook:()=>({cells:[]}),
    members:()=>{if(!reads++) throw Error("无法读取目录");return {items:[{name:"new.csv"}]};},
  },false);
  assert.ok(!ui.button("添加首个单元"));
  await ui.click("数据清洗");
  assert.match(ui.box.textContent,/无法读取目录/);
  assert.doesNotMatch(ui.box.textContent,/暂无可清洗/);
  await ui.click("刷新文件");
  assert.match(ui.box.textContent,/new.csv/);
  assert.doesNotMatch(ui.box.textContent,/无法读取目录/);
  assert.ok(!ui.button("清洗"));
});

test("filtering the gallery keeps the preview and offers an immediate reset on no matches",async t=>{
  const ui=await panel(t,Images,{
    "image-gallery":()=>({items:[{id:"a",title:"alpha"},{id:"b",title:"beta"}]}),
    "image-data":()=>({png:btoa("preview")}),
  });
  await ui.input("搜索工程图库","nonexistent");
  assert.match(ui.box.textContent,/未找到匹配图件/);
  assert.match(ui.box.textContent,/当前检视图件：alpha/);
  await ui.click("清除筛选");
  assert.match(ui.box.textContent,/beta/);
  await ui.input("搜索工程图库","ALPHA");
  assert.doesNotMatch(ui.box.textContent,/beta/);
  assert.equal(ui.calls.filter(([op])=>op==="image-data").length,1);
});

test("empty gallery does not offer redraw; refresh can discover a newly added image",async t=>{
  let reads=0;
  const ui=await panel(t,Images,{
    "image-gallery":()=>({items:reads++?[{id:"new"}]:[]}),
    "image-data":()=>({png:btoa("preview")}),
  });
  assert.ok(!ui.box.all().some(el=>el.attrs["data-figure-annotation-popover"]));
  await ui.click("刷新图库");
  assert.match(ui.box.textContent,/当前检视图件：new/);
  assert.ok(ui.box.all().some(el=>el.tagName==="IMG"));
});

test("a slow or failed gallery never claims there are no figures",async t=>{
  const pending=Promise.withResolvers();
  const ui=await panel(t,Images,{members:()=>pending.promise},false);
  assert.match(ui.box.textContent,/正在读取图库/);
  assert.doesNotMatch(ui.box.textContent,/暂无已生成/);
  pending.reject(Error("拒绝访问"));
  await tick();
  assert.match(ui.box.textContent,/读取失败/);
  assert.doesNotMatch(ui.box.textContent,/暂无已生成/);
});

test("the gallery count focuses its filter and each listed asset indicates selection",async t=>{
  const ui=await panel(t,Images,{"image-gallery":()=>({items:[{id:"asset"}]}),"image-data":()=>({png:btoa("a")})});
  let focused=false;
  const input=ui.label("搜索工程图库");
  assert.ok(input);
  input.focus=()=>{focused=true;};
  await ui.click("1 项图件");
  assert.ok(focused);
  assert.equal(ui.box.all().find(el=>el.className?.includes("sciauto-topo-tile"))?.attrs["aria-pressed"],"true");
});

test("a partial search keeps its hits, retries the same query and accepts complete coverage",async t=>{
  let reads=0;
  const ui=await panel(t,Manuscript,{"lab-resources":({args})=>{
    assert.equal(args.toolArgs.query,"topic");
    return {coverage:{status:reads++?"complete":"partial"},items:[{title:"paper"}]};
  }});
  await ui.input("学术文献检索词","topic");
  await ui.submit();
  assert.match(ui.box.textContent,/结果可能不完整/);
  assert.match(ui.box.textContent,/paper/);
  await ui.click("重新检索");
  assert.equal(reads,2);
  assert.ok(!ui.button("重新检索"));
});

test("a user can refresh the directory without dropping a drafted cleaning rule",async t=>{
  const source={id:"file",version:1,path:"a.csv",fields:[{name:"x",storage:"numeric"}],versions:[],changed:[]};
  const ui=await panel(t,Lab,{notebook:()=>({cells:[]}),"clean-list":()=>({items:[source]}),"clean-view":()=>source});
  await ui.click("数据清洗");
  const reason=()=>ui.label("清洗原因");
  assert.ok(reason());
  await ui.input("清洗原因","draft");
  await ui.click("刷新文件");
  assert.equal(reason().value,"draft");
  assert.equal(ui.calls.filter(([op])=>op==="clean-view").length,1);
});

test("a malformed gallery response offers recovery instead of a false empty status",async t=>{
  const ui=await panel(t,Images,{"image-gallery":()=>({ok:false,error:"offline"})});
  assert.match(ui.box.textContent,/读取失败/);
  assert.doesNotMatch(ui.box.textContent,/暂无已生成/);
});
