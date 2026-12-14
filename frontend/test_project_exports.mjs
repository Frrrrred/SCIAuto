import test from "node:test";
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";

const [{createProjectDownloads,DownloadPanel},{BibtexAndDraftCompilerPanel:Compiler,LiteratureShelfAndReadingPanel:Shelf},
  {FigureExport,PlotOutput},{SplitLatexPaperStudio:Split,SplitFigureStudio:Figures},
  {ManuscriptAndLiteratureWorkspace:Manuscript,exportSearchReceipt},{ImagesAndVectorsWorkspace:Gallery}]=await loadShell(
    "components/project-downloads.js","workspaces/manuscript-suite.js","workspaces/figure-io.js",
    "components/split-workbench.js","workspaces/manuscript-workspace.js","workspaces/images-workspace.js");
const pdf=btoa("%PDF-1.7\nfixture");
const sha=createHash("sha256").update(Buffer.from(pdf,"base64")).digest("hex");
const work={id:"doi:10.12/demo",file:{sha}};
const wait=async()=>{await tick();await tick();};

async function desk(t,Component,props={},overrides={}) {
  const ui=mount(t),calls=[],written=[];
  let fail=true;
  const routes={
    "download-folder":()=>({path:"C:\\Results",version:"1"}),
    "save-download":({name,blob})=>{
      written.push({name,blob});
      if(fail)throw Error("目录不可写");
      return {name,size:blob.size};
    },
    members:()=>({items:[]}),
    "research-desk":()=>({rev:3,source:"x",bibtex:{rev:0,source:""}}),
    "save-draft":({base})=>({rev:base+1}),
    "compile-draft":({rev})=>({rev,ok:true,pdf}),
    "lab-resources":()=>null,
    "paper-state":()=>({works:[work]}),
    "reading-history":()=>({items:[],memos:[]}),
    "paper-open":()=>({id:work.id,pages:2,pdf,sha}),
    "figure-package":()=>({name:"plot.figure",blob:new Blob(["PK\u0003\u0004package"])}),
    ...overrides,
  };
  const request=async(op,args)=>{calls.push(op);return routes[op](args);};
  const queue=createProjectDownloads("p",request,{isDesktopApp:true});
  t.after(queue.dispose);
  const show=async(extra={})=>{
    ui.root.render(h("main",null,h(Component,{project:{id:"p"},session:{id:"c"},request,downloads:queue,...props,...extra})));
    await wait();
  };
  await show();
  const button=name=>ui.box.all().find(el=>el.tagName==="BUTTON" && el.textContent===name);
  const click=async name=>{const node=button(name)||ui.find("aria-label",name);assert.ok(node,name);node.fire("click");await wait();};
  async function retry(name) {
    for(let i=0;i<50&&!written.length;i++)await tick(3);
    assert.equal(written[0]?.name,name);
    assert.equal(queue.getSnapshot().rows[0]?.status,"failed");
    ui.root.render(h(DownloadPanel,{queue}));await wait();
    const before=calls.length;
    fail=false;
    await click("重试下载 "+name);
    assert.deepEqual(calls.slice(before),["download-folder","save-download"]);
    assert.deepEqual(await written[0].blob.arrayBuffer(),await written[1].blob.arrayBuffer());
    assert.equal(queue.getSnapshot().rows[0].status,"saved");
  }
  return {...ui,show,click,queue,retry,calls,written};
}

test("a failed manuscript save retries verified PDF bytes without compiling or saving a draft again",async t=>{
  const ui=await desk(t,Compiler);
  await ui.click("编译 PDF");
  await ui.click("下载编译 PDF");
  await ui.retry("manuscript-typ.pdf");
  assert.equal(ui.calls.filter(x=>x==="compile-draft").length,1);
  assert.equal(ui.written[1].blob.type,"application/pdf");
});

test("a read-only shelf checks the PDF once, including before the first queue admission",async t=>{
  const ui=await desk(t,Shelf,{writable:false});
  await ui.click("下载已核 PDF");
  await ui.retry("doi_10.12_demo.pdf");
  assert.equal(ui.calls.filter(x=>x==="paper-open").length,1);
  const bad=await desk(t,Shelf,{writable:false},{"paper-open":()=>({id:work.id,pdf,sha:"x",pages:1})});
  await bad.click("下载已核 PDF");
  for(let i=0;i<50&&!bad.find("role","alert");i++)await tick(3);
  assert.match(bad.box.textContent,/摘要不符/);
  assert.deepEqual(bad.queue.getSnapshot().rows,[]);
});

test("package and plotting retries never issue a second request for the source artifact",async t=>{
  const archive=await desk(t,FigureExport,{project:"p",item:{id:"plot"},detail:{src:"image",version:"v",scienceChat:"c"}});
  await archive.click("导出 .figure 包");
  await archive.retry("plot.figure");
  assert.equal(archive.calls.filter(x=>x==="figure-package").length,1);
  const plot=await desk(t,PlotOutput,{plot:{index:0,images:[btoa("output")]}});
  await plot.click("下载 PNG");
  await plot.retry("plot-1.png");
  assert.equal(plot.written[1].blob.type,"image/png");
});

test("the workspace and split editor share a single visible download panel when requested",async t=>{
  const page=await desk(t,Manuscript,{initialSubSection:"compile"});
  assert.ok(page.find("aria-label","项目下载"));
  await page.show({active:false});
  assert.equal(page.find("aria-label","项目下载"),undefined);
  const split=await desk(t,Split,{hideDownloads:true});
  assert.equal(split.find("aria-label","项目下载"),undefined);
  await split.click("编译");
  await split.click("导出 PDF");
  await split.show({hideDownloads:false});
  assert.ok(split.find("aria-label","项目下载"));
  await split.retry("main.pdf");
});

test("queue deduplicates in-flight exports, expires failed bytes and leaves no payload in history",async t=>{
  const ui=await desk(t,PlotOutput,{plot:{index:0,images:[btoa("private-sample")]}});
  const timers=[];
  t.mock.method(globalThis,"setTimeout",(fn,ms,...args)=>{
    if(ms>=60000){timers.push(fn);return {};}
    return setImmediate(fn,...args);
  });
  const save=ui.box.all().find(el=>el.textContent==="下载 PNG"&&el.tagName==="BUTTON");
  save.fire("click");save.fire("click");await wait();
  assert.equal(ui.written.length,1);
  assert.equal(timers.length,1);
  const state=ui.queue.getSnapshot();
  assert.ok(!JSON.stringify(state).includes(btoa("private-sample")));
  assert.equal(state.rows[0].blob,undefined);
  timers[0]();await wait();
  ui.queue.retry(state.rows[0].id);await wait();
  assert.equal(ui.written.length,1);
  assert.match(ui.queue.getSnapshot().rows[0].error,/重新导出/);
  ui.root.render(h(DownloadPanel,{queue:ui.queue}));await wait();
  await ui.click("移除下载记录 plot-1.png");
  assert.deepEqual(ui.queue.getSnapshot().rows,[]);
});

test("the gallery and split figure studio export the displayed SVG to the project queue",async t=>{
  const svg='<svg viewBox="0 0 3 3"><circle r="1"/></svg>';
  for(const Page of [Gallery,Figures]){
    const ui=await desk(t,Page,{},{
      vectors:()=>({items:[{id:"chart",version:"v1"}]}),
      vector:()=>({id:"chart",version:"v1",svg}),
      "image-gallery":()=>({items:[]}),
      "image-provider":()=>({}),
    });
    assert.ok(ui.find("aria-label","项目下载"));
    await ui.click("导出原图");
    await ui.retry("chart.svg");
    assert.equal(await ui.written[1].blob.text(),svg);
  }
});

test("the search receipt is a snapshot and a retry cannot include later edits",async t=>{
  const ui=await desk(t,PlotOutput,{plot:{}});
  const receipt={coverage:{searchId:"one"},notes:"before"};
  exportSearchReceipt(receipt,ui.queue);
  receipt.notes="after";
  await ui.retry("search-one.json");
  assert.equal(JSON.parse(await ui.written[1].blob.text()).notes,"before");
});

test("repeated exports of the same failed result retry it without replacing a different same-name result",async t=>{
  const ui=await desk(t,PlotOutput,{plot:{index:0,images:[btoa("first")]}});
  await ui.click("下载 PNG");
  await ui.click("下载 PNG");
  assert.equal(ui.written.length,2);
  assert.equal(ui.queue.getSnapshot().rows.length,1);
  await ui.show({plot:{index:0,images:[btoa("second")]}});
  await ui.click("下载 PNG");
  assert.equal(ui.queue.getSnapshot().rows.length,2);
  assert.equal(await ui.written[2].blob.text(),"second");
});

test("repeated exports keep a separate retry source from a project file with the same name",async t=>{
  const ui=await desk(t,PlotOutput,{plot:{index:0,images:[btoa("result")] }},{"host-download":()=>({blob:new Blob(["member"])})});
  ui.queue.enqueue({name:"plot-1.png",path:"folder/plot-1.png",ticket:"t"});
  await wait();
  await ui.click("下载 PNG");
  assert.equal(ui.written.length,2);
  assert.equal(await ui.written[1].blob.text(),"result");
  assert.equal(ui.queue.getSnapshot().rows.length,2);
});

test("switching projects discards a queued export before its destination is known",async t=>{
  const folder=Promise.withResolvers();
  const ui=await desk(t,PlotOutput,{plot:{index:0,images:[btoa("unpublished")]}},{"download-folder":()=>folder.promise});
  await ui.click("下载 PNG");
  ui.queue.dispose();
  assert.equal(ui.queue.enqueueExport("closed.png",btoa("closed"),"image/png"),false);
  folder.resolve({path:"C:\\Results",version:"1"});
  await wait();
  assert.deepEqual(ui.queue.getSnapshot().rows,[]);
  assert.equal(ui.written.length,0);
});
