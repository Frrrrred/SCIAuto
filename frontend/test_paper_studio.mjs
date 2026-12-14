import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import test from "node:test";
import { h, mount, loadShell, tick } from "./tests/shell_dom.mjs";

const [{SplitLatexPaperStudio:Studio,SplitNotebookStudio}] = await loadShell("components/split-workbench.js");
const [{createEnvironmentView}] = await loadShell("../ui/environment-checks.js");
const pdf = btoa("%PDF-1.7\nfixture");
const workspace = {path:"shared.bib",sha:"abc"};
const digest = text => createHash("sha256").update(text).digest("hex");
const file = path => ({path,name:path.split("/").pop(),ticket:path});
const draft = {source:"original",rev:3,bibtex:{source:"entries",rev:2,workspace}};

async function editor(t, routes={}, props={}) {
  const {box,root,find} = mount(t), calls=[];
  const handlers = {
    members:({path})=>({items:path?[file(path+"/prose.typ")]:
      [file("a.tex"),file("b.tex"),file("refs.bib"),{name:"任意目录",directory:true}]}),
    "research-desk":()=>draft,
    "host-edit-source":({item})=>({text:item.path,sha:"original"}),
    "host-edit-save":({item,base})=>({status:"done",path:item.path,oldsha:base,newsha:"saved"}),
    "preview-manuscript":({kind,content})=>({kind,ok:true,pdf,sourceSha256:digest(content)}),
    "lab-resources":()=>null,
    "save-draft":({base})=>({rev:base+1}),
    "compile-draft":({rev})=>({rev,ok:true,pdf}),
    ...routes
  };
  async function request(op,args,signal) {
    calls.push({op,args,signal});
    return handlers[op](args);
  }
  const show=async extras=>{
    root.render(h("main",null,h(Studio,{project:{id:"p"},session:{id:"c"},request,...props,...extras})));
    await tick();
  };
  await show();
  const label=name=>find("aria-label",name);
  const click=async el=>{ el.fire("click"); await tick(15); };
  const change=async (el,value,action="input")=>{el.value=value;el.fire(action);await tick();};
  const input=()=>box.all().find(n=>n.tagName==="TEXTAREA"&&n.attrs["aria-label"]!=="分屏 BibTeX 源码");
  const build=()=>find("data-compile-manuscript-btn","true");
  return {box,find,show,label,click,input,build,change,
    calls:op=>calls.filter(x=>x.op===op),
    button:text=>box.all().find(n=>n.tagName==="BUTTON"&&n.textContent===text),
    choose:value=>change(label("选择文稿源文件"),value,"change"),
    compile:()=>click(build()), viewer:()=>find("data-inline-pdf-viewer","true")};
}

test("split retry requires a fresh XeLaTeX result and cannot replay an expired check",async t=>{
  const view=createEnvironmentView();
  let error={dependency:"tex_typst",message:"缺少排版工具 xelatex"};
  const ui=await editor(t,{"compile-draft":({rev})=>error?{rev,ok:false,error}:{rev,ok:true,pdf}},
    {environmentView:view,onManageEnvironment:()=>{}});
  const retry=()=>ui.find("data-retry-compile","xelatex");
  const verify=async(id,ticket=view.beginProbe(true))=>{
    view.finishProbe("p",{checks:[{id:"tex_typst",components:[{id,ok:true}]}]},ticket);
    await tick();
  };
  await verify("xelatex");
  await ui.compile();
  assert.equal(retry(),undefined);
  await verify("typst");
  assert.equal(retry(),undefined);
  await verify("xelatex");
  assert.match(ui.box.textContent,/XeLaTeX 已就绪/);
  assert.equal(ui.build(),undefined);
  assert.equal(ui.find("data-compile-error-panel","true"),undefined);
  assert.equal(ui.calls("compile-draft").length,1);
  const old=retry(),ticket=view.beginProbe(true);
  await ui.click(old);
  assert.equal(retry(),undefined);
  assert.equal(ui.calls("compile-draft").length,1);
  await verify("xelatex",ticket);
  await ui.click(ui.button("源码"));
  assert.equal(retry().textContent,"重新编译");
  assert.equal(ui.build(),undefined);
  await ui.click(ui.button("并排"));
  error=null;
  const button=retry();
  button.fire("click");await ui.click(button);
  assert.equal(ui.calls("compile-draft").length,2);
  assert.ok(ui.viewer());
  assert.equal(retry(),undefined);
});

test("a split compiler retry expires on source or project changes and ignores unrelated errors",async t=>{
  const view=createEnvironmentView();
  let error;
  const ui=await editor(t,{"compile-draft":({rev})=>({rev,ok:false,error})},{environmentView:view,onManageEnvironment:()=>{}});
  const verify=async issue=>{
    error=issue;
    await ui.compile();
    const ticket=view.beginProbe(true);
    const components=["typst","xelatex"].map(id=>({id,ok:true}));
    view.finishProbe("p",{checks:[{id:"tex_typst",components}]},ticket);
    await tick();
  };
  const retry=()=>ui.find("data-retry-compile","xelatex")||ui.find("data-retry-compile","typst");
  for(const issue of [{message:"缺少排版工具 typst"},{message:"语法错误",line:2},{dependency:"docker"}]){
    await verify(issue);assert.equal(retry(),undefined);
  }
  const missing={message:"缺少排版工具 xelatex"};
  await verify(missing);
  const old=retry();
  assert.ok(old);
  await ui.change(ui.input(),"new text");
  assert.equal(old.events.click,undefined);
  assert.equal(retry(),undefined);
  assert.equal(ui.calls("compile-draft").length,4);
  await verify(missing);
  assert.ok(retry());
  const replacement=createEnvironmentView();
  const doctor=view.snapshot().probe.doctor;
  for(let i=0;i<=view.snapshot().probeSequence;i++){
    const ticket=replacement.beginProbe(true);
    replacement.finishProbe("p",doctor,ticket);
  }
  await ui.show({environmentView:replacement});
  assert.equal(retry(),undefined);
  await ui.show({project:{id:"other"}});
  assert.equal(retry(),undefined);
});

test("split editor directs the user only for compiler dependency failures",async t=>{
  const visits=[];
  let error={message:"未找到 XeLaTeX",dependency:"tex_typst"};
  const ui=await editor(t,{"compile-draft":({rev})=>({ok:false,rev,error})},{onManageEnvironment:id=>visits.push(id)});
  await ui.compile();
  assert.equal(ui.find("data-manage-dependency","tex_typst").textContent,"管理排版环境");
  await ui.click(ui.find("data-manage-dependency","tex_typst"));
  assert.deepEqual(visits,["tex_typst"]);
  assert.equal(ui.calls("compile-draft").length,1);
  await ui.change(ui.input(),"new source");
  assert.equal(ui.find("data-manage-dependency","tex_typst"),undefined);
  error={message:"! Docker install: undefined control sequence",dependency:"other"};
  await ui.compile();
  assert.equal(ui.find("data-manage-dependency","docker"),undefined);
  assert.equal(ui.find("data-manage-dependency","other"),undefined);
  error={message:"缺少排版工具 xelatex"};
  await ui.compile();
  assert.ok(ui.find("data-manage-dependency","tex_typst"));
  error=null;
  await ui.compile();
  assert.equal(ui.find("data-manage-dependency","tex_typst"),undefined);
});

test("the legacy setup shortcut is limited to engines offered by the environment card",async t=>{
  let message;
  const ui=await editor(t,{"compile-draft":({rev})=>({ok:false,rev,error:{line:null,message}})},
    {onManageEnvironment:()=>{}});
  for(const tool of ["biber","bibtex","lualatex","pdflatex","typst","xelatex"]){
    message="缺少排版工具 "+tool;
    await ui.compile();
    assert.ok(ui.box.textContent.includes(message));
    assert.equal(Boolean(ui.find("data-manage-dependency","tex_typst")),["typst","xelatex"].includes(tool),tool);
  }
});

test("notebook stops a batch at an unconfirmed kernel and ignores historical Docker errors",async t=>{
  const {box,root,find}=mount(t),calls=[],visits=[];
  const cells=["a","b"].map(id=>({id,source:"1+1",outputs:[]}));
  const failed={status:"unconfirmed",message:"内核执行未确认 · 本机 Docker 未能创建固定镜像的科研容器"};
  const events=[{id:"previous",cell:"a",result:failed}];
  async function request(op,{op:action,args}) {
    calls.push(action);
    if(action==="run")events.push({id:args.intent,cell:args.cell,result:events.length===1?failed:{status:"ok"}});
    return {cells,revision:1,events:[...events]};
  }
  root.render(h(SplitNotebookStudio,{request,project:{id:"p"},onManageEnvironment:id=>visits.push(id)}));
  await tick();
  const link=()=>find("data-manage-dependency","docker");
  assert.equal(link(),undefined);
  box.all().find(n=>n.tagName==="BUTTON"&&n.textContent.includes("全部运行")).fire("click");
  await tick();
  assert.deepEqual(calls,["open","run"]);
  assert.match(box.textContent,/内核执行未确认/);
  assert.equal(link().textContent,"检查 Docker 环境");
  link().fire("click");
  assert.deepEqual(visits,["docker"]);
  find("data-run-nb-cell","a").fire("click");await tick();
  assert.equal(link(),undefined);
});

test("a partial notebook history cannot attribute a different cell's Docker failure to this run",async t=>{
  const {box,root,find}=mount(t);
  const data={cells:[{id:"a",source:"1+1",outputs:[]}],revision:1};
  const replies=[null,{...data,events:[null,{id:"old",cell:"b",result:{status:"unconfirmed",dependency:"docker"}}]}];
  root.render(h(SplitNotebookStudio,{project:{id:"p"},onManageEnvironment:()=>{},
    request:async(_,{op})=>op==="open" ? data : replies.shift()}));
  await tick();
  for(let i=0;i<2;i++){
    find("data-run-nb-cell","a").fire("click");await tick();
    assert.equal(find("data-manage-dependency","docker"),undefined);
    assert.equal(box.all().find(n=>n.attrs.role==="alert"),undefined);
  }
});

test("a delayed notebook dependency notice belongs only to its submitting project",async t=>{
  const {box,root,find}=mount(t);
  const held=Promise.withResolvers(), runs=[];
  async function request(op,{project,op:action,args}) {
    const cells=["a","b"].map(id=>({id,source:project,outputs:[]}));
    const data={cells,revision:1,events:[]};
    if(action!=="run")return data;
    runs.push(project);
    if(project==="old")await held.promise;
    const result={status:"unconfirmed",message:"工具不可用",dependency:"docker"};
    return {...data,events:[{id:args.intent,cell:args.cell,result}]};
  }
  const show=async id=>{root.render(h(SplitNotebookStudio,{request,project:{id},onManageEnvironment:()=>{}}));await tick();};
  await show("old");
  find("data-run-nb-cell","a").fire("click");
  await show("next");
  held.resolve();await tick();
  assert.equal(find("data-manage-dependency","docker"),undefined);
  assert.doesNotMatch(box.textContent,/工具不可用/);
  find("data-run-nb-cell","a").fire("click");await tick();
  assert.ok(find("data-manage-dependency","docker"));
  assert.deepEqual(runs,["old","next"]);
});

test("switching files aborts stale reads and cannot write into either target while loading", async t=>{
  const first=Promise.withResolvers(), next=Promise.withResolvers();
  const ui=await editor(t,{"host-edit-source":({item})=>item.path==="a.tex"?first.promise:next.promise});
  await ui.choose("a.tex");
  await ui.compile();
  assert.equal(ui.calls("save-draft").length,0);
  await ui.choose("b.tex");
  next.resolve({text:"new",sha:"B"});await tick();
  first.resolve({text:"old",sha:"A"});await tick();
  assert.equal(ui.input().value,"new");
  assert.ok(ui.calls("host-edit-source")[0].signal.aborted);
  await ui.compile();
  assert.deepEqual(ui.calls("host-edit-save").map(x=>[x.args.item.path,x.args.base]),[["b.tex","B"]]);
  assert.equal(ui.calls("save-draft").length,0);
  assert.ok(ui.viewer());
});

test("a failed file read clears old text and refuses save until a fresh load",async t=>{
  let fail=true;
  const ui=await editor(t,{"host-edit-source":()=>fail?{}:{text:"fixed",sha:"x"}});
  await ui.choose("a.tex");await ui.compile();
  assert.equal(ui.calls("host-edit-save").length,0);
  assert.equal(ui.calls("save-draft").length,0);
  assert.match(ui.box.textContent,/读取/);
  fail=false;await ui.click(ui.button("重新读取"));
  assert.equal(ui.input().value,"fixed");
});

test("nested project paths are browsed on demand, without borrowing the chat or its package",async t=>{
  const ui=await editor(t);
  assert.equal(ui.calls("members").length,1);
  await ui.choose("folder:任意目录");
  await ui.choose("任意目录/prose.typ");
  await ui.change(ui.input(),"= 内容");
  await ui.compile();
  assert.deepEqual(ui.calls("preview-manuscript").map(x=>x.args),[{project:"p",chat:"c",kind:"typ",content:"= 内容"}]);
  assert.equal(ui.calls("research-desk").length,1);
  assert.equal(ui.calls("save-draft").length,0);
  assert.ok(ui.viewer());
});

test("editing a disk bibliography only saves that file",async t=>{
  const ui=await editor(t);
  await ui.choose("refs.bib");await ui.change(ui.input(),"@book{b}");
  await ui.click(ui.button("保存 BibTeX 文件"));
  assert.equal(ui.calls("host-edit-save")[0].args.content,"@book{b}");
  for(const op of ["save-draft","compile-draft","preview-manuscript","bib-save"])assert.equal(ui.calls(op).length,0);
  assert.doesNotMatch(ui.box.textContent,/待编译|导出 PDF/);
});

test("scratch sources require a matching digest, also with no active session",async t=>{
  const ui=await editor(t,{"preview-manuscript":()=>({kind:"tex",sourceSha256:digest("wrong"),ok:true,pdf})},{session:null});
  await ui.change(ui.input(),"scratch");await ui.compile();
  assert.equal(ui.calls("preview-manuscript")[0].args.chat,"");
  assert.match(ui.box.textContent,/不符/);
  assert.equal(ui.calls("lab-resources").length,0);
  assert.equal(ui.viewer(),undefined);
  await ui.click(ui.button("Typst"));await ui.click(ui.button("LaTeX"));
  assert.equal(ui.input().value,"scratch");
});

test("an active deliverable stays separate from the chat even after edits",async t=>{
  const ui=await editor(t,{},{activeArtifact:{path:"draft.typ",kind:"latex",content:"= example"}});
  await ui.change(ui.input(),"= edited");await ui.compile();
  assert.equal(ui.calls("save-draft").length,0);
  assert.equal(ui.calls("preview-manuscript")[0].args.kind,"typ");
  assert.ok(ui.viewer());
});

test("wrong disk acknowledgements never advance the save base or start compilation",async t=>{
  const ui=await editor(t,{"host-edit-save":()=>({status:"done",path:"b.tex",oldsha:"original",newsha:"wrong"})});
  await ui.choose("a.tex");await ui.change(ui.input(),"edited");await ui.compile();await ui.compile();
  assert.deepEqual(ui.calls("host-edit-save").map(x=>x.args.base),["original","original"]);
  assert.equal(ui.calls("preview-manuscript").length,0);
  assert.equal(ui.input().value,"edited");
  assert.match(ui.box.textContent,/保存/);
});

test("project bibliography keeps the binding, rejects inconsistent saves and preserves edits",async t=>{
  const ui=await editor(t,{"bib-save":()=>({rev:3,source:"wrong"})});
  await ui.click(ui.button("BibTeX"));
  const bib=()=>ui.label("分屏 BibTeX 源码");
  await ui.change(bib(),"new entries");
  await ui.compile();
  assert.equal(ui.calls("compile-draft").length,0);
  ui.box.all().find(n=>n.tagName==="FORM").fire("submit");await tick();
  assert.deepEqual(ui.calls("bib-save")[0].args.source,{source:"new entries",workspace});
  assert.match(ui.box.textContent,/保存/);
  assert.equal(bib().value,"new entries");
});

test("a queued manual save uses the confirmed revision and workspace from autosave",async t=>{
  const hold=Promise.withResolvers(),started=Promise.withResolvers();
  const ui=await editor(t,{"research-desk":()=>({...draft,workspace:{path:"draft.tex",sha:"a"}}),
    "save-auto-draft":()=>{started.resolve();return hold.promise;},
    "save-draft":({base})=>({rev:base+1,workspace:{path:"draft.tex",sha:"c"}})});
  await ui.change(ui.input(),"first");
  await started.promise;
  await ui.change(ui.input(),"second");await ui.compile();
  assert.equal(ui.calls("save-draft").length,0);
  const updated={path:"draft.tex",sha:"b"};
  hold.resolve({rev:4,workspace:updated});await tick(20);
  assert.deepEqual(ui.calls("save-draft")[0].args,{project:"p",chat:"c",base:4,kind:"tex",content:{source:"second",workspace:updated}});
  assert.equal(ui.calls("compile-draft")[0].args.rev,5);
  assert.ok(ui.viewer());
});

test("failed autosave remains visible and revoking write permission prevents further writes",async t=>{
  const ui=await editor(t,{"save-auto-draft":()=>{throw Error("保存冲突");}});
  await ui.change(ui.input(),"unsaved");await tick(860);
  assert.match(ui.box.textContent,/保存冲突/);
  await ui.choose("a.tex");
  assert.equal(ui.input().value,"unsaved");
  await ui.change(ui.input(),"edit again");
  await ui.show({writable:false});await ui.compile();await tick(830);
  assert.equal(ui.calls("save-auto-draft").length,1);
  assert.equal(ui.calls("save-draft").length,0);
  assert.equal(ui.calls("compile-draft").length,0);
});

test("restoring the previous text cannot switch files before an in-flight write settles",async t=>{
  const hold=Promise.withResolvers();
  const ui=await editor(t,{"save-draft":()=>hold.promise});
  await ui.change(ui.input(),"in progress");await ui.compile();
  await ui.change(ui.input(),"original");await ui.choose("a.tex");
  assert.equal(ui.calls("host-edit-source").length,0);
  hold.resolve({rev:4});await tick();
  assert.equal(ui.calls("compile-draft").length,0);
  assert.equal(ui.input().value,"original");
  assert.match(ui.box.textContent,/未保存/);
  await ui.compile();
  assert.equal(ui.calls("save-draft")[1].args.base,4);
});

test("discarding a library edit cannot undo independent source text",async t=>{
  const ui=await editor(t);
  await ui.change(ui.input(),"handwritten");
  await ui.click(ui.button("BibTeX"));
  const library=()=>ui.label("分屏 BibTeX 源码");
  await ui.change(library(),"extra");
  await ui.click(ui.button("撤销参考库修改"));
  assert.equal(library().value,"entries");
  assert.equal(ui.input().value,"handwritten");
  assert.equal(ui.calls("bib-save").length,0);
});

test("saving the project bibliography accepts only the matching workspace receipt",async t=>{
  const ui=await editor(t,{"bib-save":({source,base})=>({rev:base+1,source:source.source,workspace:{path:"shared.bib",sha:"new"}})});
  await ui.click(ui.button("BibTeX"));
  for (const text of ["first","second"]) {
    await ui.change(ui.label("分屏 BibTeX 源码"),text);
    ui.box.all().find(n=>n.tagName==="FORM").fire("submit");await tick();
    assert.match(ui.box.textContent,/参考库已保存/);
  }
  assert.deepEqual(ui.calls("bib-save")[1].args,{project:"p",chat:"c",base:3,source:{source:"second",workspace:{path:"shared.bib",sha:"new"}}});
  await ui.compile();assert.ok(ui.viewer());
});

test("an unchanged disk save compiles the current file and never borrows the chat revision",async t=>{
  const ui=await editor(t,{"host-edit-save":()=>({id:null,status:"unchanged"})});
  await ui.choose("a.tex");await ui.compile();
  assert.equal(ui.calls("compile-draft").length,0);
  assert.equal(ui.calls("preview-manuscript")[0].args.content,"a.tex");
  assert.ok(ui.viewer());
});

test("missing or stale disk receipts display a save error and never start a preview",async t=>{
  const ok={status:"done",path:"a.tex",oldsha:"original",newsha:"next"};
  const receipts=[null,{...ok,oldsha:"stale"},{...ok,status:"pending"},{...ok,newsha:""}];
  const ui=await editor(t,{"host-edit-save":()=>receipts.shift()});
  await ui.choose("a.tex");
  for (let i=0;i<4;i++) {
    await ui.compile();
    assert.match(ui.box.textContent,/工程文件保存回执/);
  }
  assert.equal(ui.calls("preview-manuscript").length,0);
  assert.equal(ui.calls("host-edit-save").length,4);
});

test("a missing preview receipt is diagnosed without showing an internal exception",async t=>{
  const ui=await editor(t,{"preview-manuscript":()=>null},{session:null});
  await ui.change(ui.input(),"draft");await ui.compile();
  assert.match(ui.box.textContent,/预览回执/);
  assert.equal(ui.viewer(),undefined);
});
