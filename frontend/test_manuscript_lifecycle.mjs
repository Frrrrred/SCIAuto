import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{LiteratureShelfAndReadingPanel:Shelf,BibtexAndDraftCompilerPanel:Editor}]=await loadShell("workspaces/manuscript-suite.js");
const [{createWindowDrafts}]=await loadShell("store/window-drafts.js");
const [{createEnvironmentView}]=await loadShell("../ui/environment-checks.js");
const paper={id:"doi:10.1038/example",title:"Paper"};
const pdf=btoa("%PDF-1.7\npreview");
const draft=kind=>({rev:4,source:kind+" manuscript",bibtex:{rev:2,source:"@book{one}"}});

async function open(t, component, overrides={}, writable=true, onManageEnvironment, environmentView) {
  const {root,box,find}=mount(t), calls=[];
  const target=new EventTarget(), manuscriptDrafts=createWindowDrafts(target);
  const warns=()=>!target.dispatchEvent(new Event("beforeunload",{cancelable:true}));
  t.after(()=>manuscriptDrafts.dispose());
  const routes={
    "paper-state":()=>({works:[paper]}), "reading-history":()=>({items:[],memos:[]}),
    "research-desk":({kind})=>draft(kind),"bib-keys":()=>[{key:"one"}],
    "save-draft":({base})=>({rev:base+1}),"compile-draft":({rev})=>({rev,ok:true,pdf}),
    ...overrides
  };
  async function request(op,args) {
    calls.push({op,args});
    if (!routes[op]) throw Error("Unexpected "+op);
    return routes[op](args);
  }
  const show=(id="p",active=true,options={})=>root.render(h("main",null,h(component,{key:id,project:{id},session:{id:"c"},request,writable,onManageEnvironment,environmentView,active,manuscriptDrafts,...options})));
  const label=name=>find("aria-label",name);
  const button=text=>box.all().find(n=>n.tagName==="BUTTON"&&n.textContent===text);
  const type=async(name,value)=>{const el=label(name);el.value=value;el.fire("input");await tick();};
  const form=()=>box.all().find(el=>el.tagName==="FORM");
  show();await tick();
  return {box,show,find,label,button,type,form,warns,requests:op=>calls.filter(c=>c.op===op).map(c=>c.args)};
}

test("switching project, chat or mode preserves each unsaved source and its own save version",async t=>{
  const ui=await open(t,Editor,{
    "research-desk":({kind})=>({...draft(kind),rev:kind==="typ"?4:8}),
    "bib-save":({base,source})=>({rev:base+1,source})
  });
  const source="学术文稿排版源码", bib="编辑工程 BibTeX 源码";
  await ui.type(source,"未保存的 Typst");
  await ui.type(bib,"@book{未保存}");
  ui.button("LaTeX (.tex)").fire("click");await tick();
  await ui.type(source,"未保存的 LaTeX");
  ui.show("other");await tick();
  assert.equal(ui.label(source).value,"typ manuscript");
  assert.equal(ui.label(bib).value,"@book{one}");
  await ui.type(source,"B");
  ui.show("p",true,{session:{id:"another"}});await tick();
  assert.equal(ui.label(bib).value,"@book{one}");
  await ui.type(source,"C");
  ui.show();await tick();
  assert.equal(ui.label(source).value,"未保存的 LaTeX");
  assert.equal(ui.label(bib).value,"@book{未保存}");
  assert.match(ui.box.textContent,/未保存.*仅.*窗口/);
  assert.equal(ui.requests("save-draft").length+ui.requests("bib-save").length,0);
  ui.form().fire("submit");await tick();
  ui.button("保存草稿").fire("click");await tick();
  ui.button("Typst (.typ)").fire("click");await tick();
  assert.equal(ui.label(source).value,"未保存的 Typst");
  ui.button("保存草稿").fire("click");await tick();
  assert.deepEqual(ui.requests("save-draft").map(({kind,base})=>[kind,base]),[["tex",8],["typ",4]]);
  assert.equal(ui.requests("bib-save")[0].base,2);
  assert.doesNotMatch(ui.box.textContent,/仅.*窗口/);
  ui.show("other");await tick();
  assert.equal(ui.label(source).value,"B");
  ui.show("p",true,{session:{id:"another"}});await tick();
  assert.equal(ui.label(source).value,"C");
});

test("rapid edits are captured before rendering, navigating, confirming a reload or saving",async t=>{
  const ui=await open(t,Editor,{"bib-save":({base,source})=>({rev:base+1,source})});
  const source="学术文稿排版源码", bib="编辑工程 BibTeX 源码";
  const input=(name,value)=>{const el=ui.label(name);el.value=value;el.fire("input");};
  input(source,"latest");
  input(bib,"@book{latest}");
  ui.button("LaTeX (.tex)").fire("click");
  ui.show("other");await tick();ui.show();await tick();
  assert.equal(ui.label(bib).value,"@book{latest}");
  assert.equal(ui.label(source).value,"tex manuscript");
  ui.button("Typst (.typ)").fire("click");await tick();
  assert.equal(ui.label(source).value,"latest");
  input(bib,"@book{immediate}");
  ui.form().fire("submit");await tick();
  assert.equal(ui.requests("bib-save")[0].source,"@book{immediate}");
  assert.ok(ui.warns());
  input(source,"immediate");
  ui.button("保存草稿").fire("click");await tick();
  assert.equal(ui.requests("save-draft")[0].content,"immediate");
  assert.equal(ui.warns(),false);
  input(source,"preserve me");
  ui.button("读取最新").fire("click");await tick();
  assert.ok(ui.button("放弃修改并读取"));
  assert.equal(ui.label(source).value,"preserve me");
});

test("save and unload protection survive revocation, a late write, and returning to the same ids",async t=>{
  const wait=Promise.withResolvers(), source="学术文稿排版源码";
  const ui=await open(t,Editor,{"save-draft":()=>wait.promise});
  const show=async options=>{ui.show("p",true,options);await tick();};
  const owner={session:{id:"c",actor:"alice",generation:1}};
  await show(owner);
  assert.equal(ui.warns(),false);
  await ui.type(source,"private");
  assert.equal(ui.warns(),true);
  ui.button("编译 PDF").fire("click");await tick();
  await show({...owner,writable:false});
  assert.equal(ui.label(source).value,"typ manuscript");
  assert.ok(ui.label(source).disabled);
  await ui.type(source,"untrusted");
  ui.button("保存草稿").fire("click");await tick();
  assert.equal(ui.requests("save-draft").length,1);
  for(const session of [{id:"c",actor:"bob",generation:1},{id:"c",actor:"alice",generation:2}]) {
    await show({session});
    assert.equal(ui.label(source).value,"typ manuscript");
  }
  await show(owner);
  assert.equal(ui.label(source).value,"private");
  await ui.type(source,"newer");
  wait.resolve({rev:5});await tick();
  assert.equal(ui.requests("compile-draft").length,0);
  assert.equal(ui.label(source).value,"newer");
  ui.show("other");await tick();await show(owner);
  assert.equal(ui.label(source).value,"newer");
  await ui.type(source,"typ manuscript");
  assert.equal(ui.warns(),false);
});

test("changed manuscript versions and replacement files cannot inherit pending edits as a new base",async t=>{
  let revision=4,filekey="original",offline=false;
  const source="学术文稿排版源码", bib="编辑工程 BibTeX 源码";
  const ui=await open(t,Editor,{"research-desk":({kind})=>{
    if(offline)throw Error("offline");
    return {...draft(kind),rev:kind==="typ"?revision:4,bibtex:{...draft(kind).bibtex,
      workspace:{path:"references.bib",filekey,sha:"same"}}};
  }});
  await ui.type(source,"my paper");
  await ui.type(bib,"my references");
  ui.show("other");await tick();
  revision=5;filekey="replacement";offline=true;
  ui.show();await tick();
  assert.equal(ui.label(source),undefined);
  assert.equal(ui.warns(),true);
  assert.equal(ui.label("未保存的 Typst 只读副本")?.value,"my paper");
  assert.equal(ui.label("未保存的 BibTeX 只读副本")?.value,"my references");
  offline=false;
  ui.button("重新加载").fire("click");await tick();
  assert.equal(ui.label(source).value,"my paper");
  assert.equal(ui.label(bib).value,"my references");
  assert.match(ui.box.textContent,/冲突/);
  assert.ok(ui.button("保存草稿").disabled);
  assert.ok(ui.button("保存 BibTeX").disabled);
  ui.button("保存草稿").fire("click");ui.form().fire("submit");await tick();
  assert.equal(ui.requests("save-draft").length+ui.requests("bib-save").length,0);
  ui.button("LaTeX (.tex)").fire("click");await tick();
  assert.ok(!ui.button("保存草稿").disabled);
  ui.button("读取最新").fire("click");await tick();
  ui.button("放弃修改并读取").fire("click");await tick();
  assert.equal(ui.warns(),false);
  assert.equal(ui.label(bib).value,"@book{one}");
  assert.doesNotMatch(ui.box.textContent,/冲突/);
});

test("failed document or citation reads expose only copyable, unverified drafts to their original writer",async t=>{
  let failure="", filekey="one";
  const source="学术文稿排版源码", bib="编辑工程 BibTeX 源码";
  const ui=await open(t,Editor,{
    "research-desk":({kind})=>{
      if(failure==="forbidden"&&kind==="tex")throw Object.assign(Error("denied"),{status:403});
      if(failure==="offline"||failure==="forbidden")throw Error("offline");
      return {...draft(kind),workspace:{path:"main."+kind,filekey}};
    },
    "bib-keys":()=>{if(failure==="index")throw Error("offline");return [{key:"one"}];}
  });
  const session={id:"c",project:"p",actor:"alice",toolEventStream:{generation:7}};
  const show=async overrides=>{
    ui.show("p",true,{session,project:{id:"p",role:"owner"},...overrides});await tick();
  };
  const copies=()=>ui.box.all().filter(el=>el.tagName==="TEXTAREA");
  await show();
  await ui.type(source,"my Typst");
  ui.button("LaTeX (.tex)").fire("click");await tick();
  await ui.type(source,"my LaTeX");
  await ui.type(bib,"my BibTeX");
  ui.show("other");await tick();
  failure="offline";
  await show();
  const check=()=>{
    assert.equal(ui.label(source),undefined);
    assert.equal(ui.label(bib),undefined);
    assert.equal(ui.warns(),true);
    assert.match(ui.box.textContent,/尚未核验/);
    assert.deepEqual(copies().map(el=>el.value),["my Typst","my LaTeX","my BibTeX"]);
    for(const el of copies())assert.ok(el.readOnly&&!el.disabled&&!el.events.input);
    for(const title of ["保存草稿","保存 BibTeX","编译 PDF"])assert.equal(ui.button(title),undefined);
  };
  check();
  for(const override of [
    {writable:false},{project:{id:"p",role:"reader"}},{project:{id:"p",role:"editor"}},
    {session:{...session,actor:"bob"}},{session:{...session,toolEventStream:{generation:8}}},
    {session:{...session,project:"other"}}
  ]) {
    await show(override);
    assert.deepEqual(copies(),[]);
  }
  failure="forbidden";
  await show();
  assert.deepEqual(copies(),[]);
  failure="index";
  ui.button("重新加载").fire("click");await tick();
  check();
  filekey="replacement";
  ui.button("重新加载").fire("click");await tick();
  assert.deepEqual(copies().map(el=>el.value),["my BibTeX"]);
  failure="";filekey="one";
  ui.button("重新加载").fire("click");await tick();
  assert.equal(ui.label(source).value,"my LaTeX");
  assert.equal(ui.label(bib).value,"my BibTeX");
  assert.ok(ui.warns());
  for(const action of ["save-draft","bib-save","compile-draft"])assert.equal(ui.requests(action).length,0);
});

test("invalid save receipts keep each draft protected until the correct file and revision are confirmed",async t=>{
  const workspace={path:"main.typ",filekey:"file",sha:"old",stamp:"binding"};
  let paper={rev:5}, bib={rev:2,source:"new bib"};
  const ui=await open(t,Editor,{
    "research-desk":({kind})=>({...draft(kind),workspace}),
    "save-draft":()=>paper,"bib-save":()=>bib,
  });
  await ui.type("学术文稿排版源码","new text");
  await ui.type("编辑工程 BibTeX 源码","new bib");
  const save=async()=>{ui.button("保存草稿").fire("click");await tick();};
  await save();
  assert.match(ui.find("role","alert").textContent,/文件身份/);
  paper={rev:5,workspace:{path:"main.typ",filekey:"file"}};
  await save();
  assert.ok(ui.find("role","alert"));
  paper={rev:5,workspace:{...workspace,sha:"new",stamp:"new"}};
  await save();
  assert.equal(ui.find("role","alert"),undefined);
  ui.form().fire("submit");await tick();
  assert.ok(ui.find("role","alert"));
  assert.ok(ui.warns());
  bib={rev:3,source:"new bib"};
  ui.form().fire("submit");await tick();
  assert.equal(ui.warns(),false);
});

test("only a fresh check of this manuscript's compiler enables one explicit retry after returning",async t=>{
  const view=createEnvironmentView();
  const doctor=(id,ok=true)=>({checks:[{id:"tex_typst",status:"optional",components:[{id,ok}]}]});
  const recheck=async(project,result,ticket=view.beginProbe(true))=>{
    view.finishProbe(project,result,ticket);
    await tick();
  };
  const confirmed=doctor("typst");
  await recheck("p",confirmed);
  let error={message:"缺少排版工具 typst"};
  const ui=await open(t,Editor,{"compile-draft":({rev})=>error?{rev,ok:false,error}:{rev,ok:true,pdf}},true,()=>{},view);
  const retry=()=>ui.find("data-retry-compile","typst");
  const pending=view.beginProbe(true);
  ui.button("编译 PDF").fire("click");await tick();
  await recheck("p",confirmed,pending);
  assert.equal(retry(),undefined);
  const unrelated={checks:[{id:"other",components:[{id:"typst",ok:true}]}]};
  const aggregate={checks:[{id:"tex_typst",status:"ok"}]};
  for(const [project,result] of [["p",doctor("xelatex")],["other",confirmed],["p",doctor("typst",false)],
    ["p",aggregate],["p",unrelated],["p",undefined]]){
    await recheck(project,result);
    assert.equal(retry(),undefined);
  }
  ui.show("p",false);await tick();
  await recheck("p",confirmed);
  ui.show();await tick();
  assert.match(ui.find("role","status").textContent,/Typst 已就绪/);
  assert.equal(ui.button("编译 PDF"),undefined);
  assert.equal(ui.find("data-manage-dependency","tex_typst"),undefined);
  assert.equal(ui.requests("compile-draft").length,1);
  const button=retry();
  button.fire("click");button.fire("click");await tick();
  assert.equal(retry(),undefined);
  assert.ok(ui.find("data-manage-dependency","tex_typst"));
  assert.equal(ui.requests("compile-draft").length,2);
  error=null;
  await recheck("p",confirmed);
  retry().fire("click");await tick();
  assert.equal(ui.requests("compile-draft").length,3);
  assert.ok(ui.find("data-inline-pdf-viewer","true"));
  assert.equal(retry(),undefined);
});

test("a manuscript edit or a change of engine retires a pending compiler retry",async t=>{
  const view=createEnvironmentView();
  const ui=await open(t,Editor,{"compile-draft":({rev})=>({rev,ok:false,error:{dependency:"tex_typst",message:"工具缺失"}})},true,()=>{},view);
  const check=async()=>{
    const ticket=view.beginProbe(true);
    view.finishProbe("p",{checks:[{id:"tex_typst",components:[{id:"typst",ok:true}]}]},ticket);
    await tick();
  };
  ui.button("编译 PDF").fire("click");await tick();
  await check();
  const old=ui.find("data-retry-compile","typst");
  assert.ok(old);
  await ui.type("学术文稿排版源码","new text");
  assert.equal(old.events.click,undefined);
  assert.equal(ui.requests("save-draft").length,1);
  assert.equal(ui.find("data-retry-compile","typst"),undefined);
  ui.button("编译 PDF").fire("click");await tick();
  ui.button("LaTeX (.tex)").fire("click");await tick();
  await check();
  assert.equal(ui.find("data-retry-compile","typst"),undefined);
  assert.equal(ui.requests("compile-draft").length,2);
});

test("only confirmed missing dependencies link to settings, without saving or compiling twice",async t=>{
  let error={message:"缺少排版工具 typst",line:null};
  const visits=[];
  const ui=await open(t,Editor,{"compile-draft":({rev})=>({ok:false,rev,error})},true,id=>visits.push(id));
  const compile=async()=>{ui.button("编译 PDF").fire("click");await tick();};
  await compile();
  const alert = ui.find("role","alert");
  assert.match(alert.textContent,/缺少排版工具/);
  assert.ok(alert.all().includes(ui.find("data-manage-dependency","tex_typst")));
  ui.find("data-manage-dependency","tex_typst").fire("click");
  assert.deepEqual(visits,["tex_typst"]);
  assert.equal(ui.requests("compile-draft").length,1);
  assert.equal(ui.requests("save-draft").length,1);
  ui.button("LaTeX (.tex)").fire("click");await tick();
  assert.equal(ui.find("data-manage-dependency","tex_typst"),undefined);
  error={message:"镜像不可用",dependency:"docker"};
  await compile();
  ui.find("data-manage-dependency","docker").fire("click");
  assert.deepEqual(visits,["tex_typst","docker"]);
  error={message:"缺少排版工具 xelatex",line:5};
  await compile();
  assert.match(ui.box.textContent,/第 5 行/);
  assert.equal(ui.find("data-manage-dependency","tex_typst"),undefined);
});

test("personal notes use a write receipt, preserve text across disconnect and reuse one intent",async t=>{
  let retry=false;
  const ui=await open(t,Shelf,{"reading-memo":args=>{
    if (!retry) throw Error("disconnected");
    return {id:args.intent,identity:paper.id,value:args.value};
  }});
  ui.label("新增精读锚点笔记").fire("click");await tick();
  await ui.type("文献 DOI 或标识",paper.id);
  await ui.type("方法学摘录或批判笔记","review");
  const form=ui.form();
  form.fire("submit");form.fire("submit");await tick();
  assert.equal(ui.requests("reading-memo").length,1);
  assert.equal(ui.label("方法学摘录或批判笔记").value,"review");
  retry=true;ui.form().fire("submit");await tick();
  const [first,second]=ui.requests("reading-memo");
  assert.match(first.intent,/^[0-9a-f]{32}$/);
  assert.deepEqual(first,second);
  assert.equal(ui.requests("reading-note").length,0);
  assert.match(ui.box.textContent,/doi:10.1038\/example · review/);
});

test("load notes separately from lookup history and surface genuine shelf errors",async t=>{
  const ui=await open(t,Shelf,{
    "paper-state":()=>{throw Error("offline");},
    "reading-history":()=>({items:[{seq:3,doi:"10.1038/lookup"}],memos:[{id:"m",identity:"pmid:42",value:"saved"}]})
  });
  assert.match(ui.box.textContent,/pmid:42 · saved/);
  assert.match(ui.box.textContent,/阅读笔记 \(1\)/);
  assert.match(ui.find("role","alert").textContent,/offline/);
});

test("failed batch import never claims success, and a late initial load cannot erase a new work",async t=>{
  const late=Promise.withResolvers();
  let success=false;
  const ui=await open(t,Shelf,{
    "paper-state":()=>late.promise,
    "paper-import":({intent})=>({works:success?[paper]:[],events:[{intent,id:success?paper.id:null,status:success?"新增":"失败",detail:"无法解析"}]})
  });
  ui.label("按 DOI 或 arXiv 批量导入文献").fire("click");await tick();
  await ui.type("文献标识或论文 URL",paper.id);
  ui.form().fire("submit");await tick();
  assert.match(ui.find("role","alert").textContent,/无法解析/);
  assert.equal(ui.label("文献标识或论文 URL").value,paper.id);
  success=true;ui.form().fire("submit");await tick();
  late.resolve({works:[]});await tick();
  assert.match(ui.box.textContent,/Paper/);
});

test("mismatched, absent or corrupt PDFs cannot be labelled verified",async t=>{
  for(const result of [{},{id:"other",pdf,pages:1,sha:"0".repeat(64)},{id:paper.id,pdf,pages:1,sha:"f".repeat(64)}]){
    const ui=await open(t,Shelf,{"paper-open":()=>result});
    ui.label("获取开放全文").fire("click");
    for(let i=0;i<100&&!ui.find("role","alert");i++)await tick(5);
    assert.doesNotMatch(ui.box.textContent,/已核验全文版本/);
    assert.ok(ui.find("role","alert"));
  }
});


test("verified PDFs download on first acquisition or from read-only cache",async t=>{
  const sha=Buffer.from(await crypto.subtle.digest("SHA-256",Buffer.from(pdf,"base64"))).toString("hex");
  const downloads=[], previous=globalThis.document;
  globalThis.document={createElement:()=>({click(){downloads.push(this.href);}})};
  t.after(()=>{if(previous)globalThis.document=previous; else delete globalThis.document;});
  const fresh=await open(t,Shelf,{"paper-open":()=>({id:paper.id,pdf,pages:1,sha})});
  fresh.label("获取开放全文").fire("click");
  for(let i=0;i<100&&!fresh.find("role","status");i++)await tick(5);
  assert.match(fresh.box.textContent,/已核验全文版本/);
  assert.equal(downloads.pop(),"data:application/pdf;base64,"+pdf);
  const ui=await open(t,Shelf,{
    "paper-state":()=>({works:[{...paper,file:{sha}}]}),
    "paper-open":()=>({id:paper.id,pdf,pages:1,sha})
  },false);
  ui.label("下载已核 PDF").fire("click");
  for(let i=0;i<100&&!ui.find("role","status");i++)await tick(5);
  assert.deepEqual(downloads,["data:application/pdf;base64,"+pdf]);
  assert.match(ui.box.textContent,/已核验全文版本/);
  assert.equal(ui.label("新增精读锚点笔记"),undefined);
});

test("immutable desk snapshots can be saved and malformed build results cannot expose a download",async t=>{
  const ui=await open(t,Editor,{
    "research-desk":({kind})=>Object.freeze(draft(kind)),
    "compile-draft":({rev})=>({rev,ok:true,pdf:"JVBERi0!!"})
  });
  ui.button("编译 PDF").fire("click");await tick();
  assert.equal(ui.requests("compile-draft").length,1);
  assert.ok(ui.find("role","alert"));
  assert.equal(ui.label("学术手稿在线 PDF 预览"),undefined);
  assert.equal(ui.button("下载编译 PDF"),undefined);
});

test("conflicted drafts require confirmation, survive failed reloads, then save against the refreshed revision",async t=>{
  let mode="initial";
  const ui=await open(t,Editor,{
    "research-desk":({kind})=>{
      if(mode==="offline"&&kind==="tex")throw Error("offline");
      return mode==="initial"?draft(kind):{rev:9,source:"new "+kind,bibtex:{rev:3,source:"@book{two}"}};
    },
    "save-draft":({base})=>{if(base===4)throw Error("conflict");return {rev:base+1};}
  });
  const source="学术文稿排版源码", bib="编辑工程 BibTeX 源码";
  const click=async name=>{assert.ok(ui.button(name),name);ui.button(name).fire("click");await tick();};
  await ui.type(source,"typ draft");
  await click("保存草稿");
  assert.match(ui.box.textContent,/conflict/);
  await click("LaTeX (.tex)");
  await click("读取最新");
  await click("取消");
  assert.equal(ui.requests("research-desk").length,2);
  await ui.type(bib,"bib draft");
  mode="offline";
  await click("读取最新");
  await click("放弃修改并读取");
  assert.match(ui.box.textContent,/offline/);
  assert.equal(ui.label(bib).value,"bib draft");
  await click("Typst (.typ)");
  assert.equal(ui.label(source).value,"typ draft");
  await ui.type(source,"typ manuscript");
  mode="updated";
  await click("读取最新");
  await click("放弃修改并读取");
  assert.equal(ui.label(source).value,"new typ");
  assert.equal(ui.label(bib).value,"@book{two}");
  await click("保存草稿");
  assert.equal(ui.requests("save-draft").at(-1).base,9);
});

test("reloading clears the old PDF and excludes repeated reads, edits and saves until sources are ready",async t=>{
  const wait=Promise.withResolvers();
  let slow=false;
  const ui=await open(t,Editor,{"research-desk":({kind})=>slow?wait.promise:draft(kind)});
  ui.button("编译 PDF").fire("click");await tick();
  assert.ok(ui.label("学术手稿在线 PDF 预览"));
  slow=true;
  const reload=ui.button("读取最新");
  reload.fire("click");reload.fire("click");ui.button("保存草稿").fire("click");await tick();
  assert.equal(ui.requests("save-draft").length,1);
  assert.equal(ui.requests("research-desk").length,4);
  assert.ok(!ui.label("学术手稿在线 PDF 预览"));
  assert.ok(ui.label("学术文稿排版源码").disabled);
  wait.resolve(draft("updated"));await tick();
  assert.equal(ui.label("学术文稿排版源码").value,"updated manuscript");
});

test("a malformed bibliography index offers retry and a new manuscript embeds the saved library",async t=>{
  let available=false;
  const ui=await open(t,Editor,{"bib-keys":()=>available?[{key:"one"}]:[{}]});
  assert.ok(ui.find("role","alert"));
  available=true;
  ui.button("重新加载").fire("click");await tick();
  ui.button("加入稿件并保存").fire("click");await tick();
  assert.deepEqual(ui.requests("save-draft")[0].content,{
    source:"typ manuscript",package:{folder:"",entry:"main.typ",files:{"references.bib":"@book{one}"}}
  });
  assert.equal(ui.button("加入稿件并保存"),undefined);
});

test("a rejected compiler job preserves its log but never displays the previous PDF",async t=>{
  let failed=false;
  const ui=await open(t,Editor,{"compile-draft":({rev})=>({ok:!failed,rev,pdf,log:failed?"build failed":""})});
  ui.button("编译 PDF").fire("click");await tick();
  assert.ok(ui.label("学术手稿在线 PDF 预览"));
  await ui.type("学术文稿排版源码","edited");
  assert.equal(ui.label("学术手稿在线 PDF 预览"),undefined);
  failed=true;
  ui.button("编译 PDF").fire("click");await tick();
  assert.ok(ui.find("role","alert"));
  assert.ok(ui.box.all().some(el=>el.tagName==="PRE"&&el.textContent==="build failed"));
  assert.equal(ui.label("学术手稿在线 PDF 预览"),undefined);
});


test("restoring the committed source on disk keeps its revision and adopts the fresh workspace token",async t=>{
  const workspace={path:"article.typ",filekey:"doc",stamp:"observed"};
  const updated={...workspace,stamp:"saved"};
  const ui=await open(t,Editor,{
    "research-desk":({kind})=>({...draft(kind),workspace,workspaceDirty:true}),
    "save-draft":()=>({rev:4,workspace:updated})
  });
  await ui.type("学术文稿排版源码","original");
  ui.button("保存草稿").fire("click");await tick();
  assert.equal(ui.find("role","alert"),undefined);
  ui.button("编译 PDF").fire("click");await tick();
  assert.deepEqual(ui.requests("save-draft")[1].content.workspace,updated);
  assert.equal(ui.requests("compile-draft")[0].rev,4);
});


test("missing or inconsistent memo receipts always retain the editor and intent",async t=>{
  let receipt;
  const ui=await open(t,Shelf,{"reading-memo":args=>receipt({id:args.intent,value:args.value,identity:paper.id})});
  ui.label("新增精读锚点笔记").fire("click");await tick();
  await ui.type("文献 DOI 或标识",paper.id);
  await ui.type("方法学摘录或批判笔记","text");
  for(receipt of [()=>null,r=>({...r,id:"wrong"}),r=>({...r,value:"wrong"}),r=>({...r,identity:""})]){
    ui.form().fire("submit");await tick();
    assert.match(ui.find("role","alert").textContent,/尚未确认保存内容/);
    assert.equal(ui.label("方法学摘录或批判笔记").value,"text");
  }
  assert.equal(new Set(ui.requests("reading-memo").map(r=>r.intent)).size,1);
});

test("a missing build receipt reports a version mismatch",async t=>{
  const ui=await open(t,Editor,{"compile-draft":()=>null});
  ui.button("编译 PDF").fire("click");await tick();
  assert.match(ui.find("role","alert").textContent,/版本不符/);
});

test("wrong PDF digest is identified even before a paper has a cached version",async t=>{
  const ui=await open(t,Shelf,{"paper-open":()=>({id:paper.id,pages:1,pdf,sha:"a".repeat(64)})});
  ui.label("获取开放全文").fire("click");
  for(let i=0;i<100&&!ui.find("role","alert");i++)await tick(5);
  assert.match(ui.find("role","alert").textContent,/全文摘要不符/);
});

test("a compile operation is exclusive and cannot continue after switching projects",async t=>{
  const wait=Promise.withResolvers();
  const ui=await open(t,Editor,{"save-draft":()=>wait.promise});
  const compile=ui.button("编译 PDF");
  compile.fire("click");compile.fire("click");
  ui.show("another");await tick();
  wait.resolve({rev:5});await tick();
  assert.equal(ui.requests("save-draft").length,1);
  assert.equal(ui.requests("compile-draft").length,0);
});

test("draft edits and failed rebuilds retire the old PDF, and invalid save revisions stop compilation",async t=>{
  let rev=5,fail=false;
  const ui=await open(t,Editor,{"save-draft":()=>({rev}),"compile-draft":()=>{
    if(fail)throw Error("failed build");
    return {rev,ok:true,pdf};
  }});
  ui.button("编译 PDF").fire("click");await tick();
  assert.ok(ui.label("学术手稿在线 PDF 预览"));
  fail=true;ui.button("编译 PDF").fire("click");await tick();
  assert.equal(ui.label("学术手稿在线 PDF 预览"),undefined);
  await ui.type("学术文稿排版源码","new text");
  rev=3;ui.button("编译 PDF").fire("click");await tick();
  assert.equal(ui.requests("compile-draft").length,2);
  assert.equal(ui.label("学术文稿排版源码").value,"new text");
});

test("attaching the saved library preserves every other package member and workspace binding",async t=>{
  const bundle={folder:"paper",entry:"article.tex",files:{"notes.tex":"keep","references.bib":"older"}};
  const workspace={path:"paper/article.tex",filekey:"doc"};
  const ui=await open(t,Editor,{"research-desk":({kind})=>({...draft(kind),workspace,package:bundle}),
    "save-draft":()=>({rev:5,workspace})});
  ui.button("LaTeX (.tex)").fire("click");await tick();
  ui.button("替换稿件中的 references.bib 并保存").fire("click");await tick();
  const {content,base,kind}=ui.requests("save-draft")[0];
  assert.equal(kind,"tex");assert.equal(base,4);
  assert.deepEqual(content,{source:"tex manuscript",workspace,package:{...bundle,files:{"notes.tex":"keep","references.bib":"@book{one}"}}});
  assert.equal(bundle.files["references.bib"],"older");
});

test("an empty project library leaves the frozen manuscript bibliography visible and intact",async t=>{
  const ui=await open(t,Editor,{
    "bib-keys":()=>[],
    "research-desk":({kind})=>({...draft(kind),bibtex:{rev:3,source:""},
      package:{folder:"",entry:"main."+kind,files:{"references.bib":"@book{old}"}}})
  });
  assert.match(ui.box.textContent,/工程参考库为空，编译仍使用稿件中保存的 references\.bib/);
  assert.equal(ui.button("替换稿件中的 references.bib 并保存"),undefined);
  ui.button("编译 PDF").fire("click");await tick();
  assert.equal(ui.requests("compile-draft").length,1);
});

test("compilation cannot silently use a different bibliography than the editor shows",async t=>{
  const ui=await open(t,Editor,{"bib-save":({source})=>({rev:3,source})});
  await ui.type("编辑工程 BibTeX 源码","@book{two}");
  ui.button("编译 PDF").fire("click");await tick();
  assert.equal(ui.requests("save-draft").length,0);
  assert.match(ui.find("role","alert").textContent,/保存.*参考文献/);
  ui.form().fire("submit");await tick();
  assert.equal(ui.requests("bib-save")[0].base,2);
  ui.button("LaTeX (.tex)").fire("click");await tick();
  ui.button("编译 PDF").fire("click");await tick();
  assert.equal(ui.requests("compile-draft")[0].kind,"tex");
  assert.ok(ui.label("学术手稿在线 PDF 预览"));
});

const chart={id:"1".repeat(32),version:"2".repeat(32),prompt:"均值趋势"};
const chartSVG='<svg xmlns="http://www.w3.org/2000/svg"><text>均值</text></svg>';
const chartFile="figure-"+chart.id+"-"+chart.version+".svg";
const chartRecord={...chart,head:chart.version,svg:chartSVG,sourceData:{status:"current",upstream:{status:"current"}}};

function chartRoutes(override={}) {
  return {
    "research-desk":({kind})=>({...draft(kind),dataFigures:[chart]}),
    vector:()=>({...chart,svg:chartSVG,scienceChat:"c",codeProject:"p"}),
    "science-attachment":()=>chartRecord,...override
  };
}

test("Typst appends verified SVG bytes without writing until save and retains the original package",async t=>{
  const files={"notes.typ":"keep","references.bib":"frozen",[chartFile.toUpperCase()]:"other"};
  let state={...draft("typ"),package:{folder:"paper",entry:"study.typ",files},dataFigures:[chart]};
  const ui=await open(t,Editor,chartRoutes({
    "research-desk":({kind})=>kind==="typ"?state:draft(kind),
    "save-draft":({kind,base,content})=>{
      assert.equal(kind,"typ"); assert.equal(base,state.rev);
      state={...state,...content,rev:base+1};return {rev:state.rev};
    }
  }));
  const source="学术文稿排版源码";
  await ui.type(source,"正在编辑");
  await ui.type("编辑工程 BibTeX 源码","unsaved library");
  const append=ui.find("data-append-chart",chart.id);
  assert.ok(append);
  assert.match(ui.box.textContent,/完整核对/);
  assert.equal(ui.requests("science-attachment").length,0);
  append.fire("click");append.fire("click");await tick();
  assert.equal(ui.requests("science-version").length,0);
  assert.deepEqual(ui.requests("vector"),[{project:"p",image:chart.id}]);
  assert.deepEqual(ui.requests("science-attachment"),[{project:"p",chat:"c",image:chart.id,version:chart.version}]);
  assert.equal(ui.requests("save-draft").length,0);
  assert.equal(ui.requests("compile-draft").length,0);
  const name=chartFile.replace(".svg","-2.svg");
  assert.equal(ui.label(source).value,'正在编辑\n\n#image("'+name+'")\n');
  assert.equal(ui.label("编辑工程 BibTeX 源码").value,"unsaved library");
  ui.button("保存草稿").fire("click");await tick();
  assert.deepEqual(state.package,{folder:"paper",entry:"study.typ",files:{...files,[name]:Buffer.from(chartSVG).toString("base64")}});
  assert.equal(ui.label("编辑工程 BibTeX 源码").value,"unsaved library");
  ui.show("other");await tick();ui.show();await tick();
  assert.equal(ui.label(source).value,state.source);
  assert.equal(ui.label("编辑工程 BibTeX 源码").value,"unsaved library");
  assert.ok(ui.button("替换稿件中的 references.bib 并保存").disabled);
  ui.button("读取最新").fire("click");await tick();
  ui.button("放弃修改并读取").fire("click");await tick();
  ui.find("data-append-chart",chart.id).fire("click");await tick();
  assert.equal(ui.label(source).value,state.source);
  assert.match(ui.box.textContent,/未重复追加/);
  ui.button("替换稿件中的 references.bib 并保存").fire("click");await tick();
  assert.equal(state.package.files[name],Buffer.from(chartSVG).toString("base64"));
  assert.equal(state.package.files["references.bib"],"@book{one}");
});

test("a late chart save clears its warning only after a fresh read confirms the complete package",async t=>{
  let saved;
  const receipt=Promise.withResolvers();
  const ui=await open(t,Editor,chartRoutes({
    "research-desk":({kind})=>({...draft(kind),dataFigures:[chart],...(kind==="typ"&&saved)}),
    "save-draft":({base,content})=>{saved={rev:base+1,...content};return receipt.promise;}
  }));
  ui.find("data-append-chart",chart.id).fire("click");await tick();
  ui.button("保存草稿").fire("click");await tick();
  ui.show("other");await tick();
  receipt.resolve({rev:5});await tick();
  assert.ok(ui.warns());
  const actual=saved;
  saved={...actual,package:{...actual.package,files:{}}};
  ui.show();await tick();
  assert.ok(ui.warns());
  assert.match(ui.box.textContent,/冲突/);
  ui.show("other");await tick();
  saved=actual;
  ui.show();await tick();
  assert.equal(ui.warns(),false);
  assert.equal(ui.label("学术文稿排版源码").value,actual.source);
  assert.equal(ui.requests("save-draft").length,1);
});

test("a stale or unrelated figure cannot be inserted into a draft",async t=>{
  for(const [scope,record] of [
    [{scienceChat:"other"},{}],[{codeProject:"other"},{}],[{version:"old"},{}],
    [{},{head:"stale"}],[{},{id:"wrong"}],[{},{svg:"different"}],[{},{version:"old"}],
    [{},{sourceData:null}],[{},{sourceData:{status:"changed"}}],
    [{},{sourceData:{status:"current",upstream:{status:"changed"}}}],
    [{},{sourceData:{status:"current",upstream:{status:"unverified"}}}]
  ]){
    const ui=await open(t,Editor,chartRoutes({
      vector:()=>({...chart,svg:chartSVG,scienceChat:"c",codeProject:"p",...scope}),
      "science-attachment":()=>({...chartRecord,...record})
    }));
    ui.find("data-append-chart",chart.id).fire("click");await tick();
    assert.match(ui.find("role","alert").textContent,/图件/);
    assert.equal(ui.requests("science-attachment").length,Object.keys(scope).length?0:1);
    assert.equal(ui.label("学术文稿排版源码").value,"typ manuscript");
    assert.equal(ui.requests("save-draft").length,0);
  }
});

test("figure insertion is local, writable and cannot continue after changing projects",async t=>{
  const wait=Promise.withResolvers();
  const ui=await open(t,Editor,chartRoutes({vector:()=>wait.promise}));
  ui.button("LaTeX (.tex)").fire("click");await tick();
  assert.equal(ui.find("data-append-chart",chart.id),undefined);
  ui.button("Typst (.typ)").fire("click");await tick();
  ui.find("data-append-chart",chart.id).fire("click");
  ui.show("other");await tick();
  wait.resolve({...chart,svg:chartSVG,scienceChat:"c",codeProject:"p"});await tick();
  assert.equal(ui.requests("science-attachment").length,0);
  assert.equal(ui.label("学术文稿排版源码").value,"typ manuscript");
  const bound=await open(t,Editor,chartRoutes({
    "research-desk":({kind})=>({...draft(kind),workspace:{path:"main.typ"},dataFigures:[chart]})
  }));
  assert.equal(bound.find("data-append-chart",chart.id),undefined);
  const reader=await open(t,Editor,chartRoutes(),false);
  assert.equal(reader.find("data-append-chart",chart.id),undefined);
});

test("an uncommitted chart survives a failed save and clearing the text still protects pending attachments",async t=>{
  let rev=4;
  const ui=await open(t,Editor,chartRoutes({
    "science-attachment":()=>({...chartRecord,sourceData:{status:"current"}}),
    "save-draft":()=>({rev})
  }));
  ui.find("data-append-chart",chart.id).fire("click");await tick();
  assert.match(ui.label("学术文稿排版源码").value,/#image/);
  await ui.type("学术文稿排版源码","typ manuscript");
  ui.button("读取最新").fire("click");await tick();
  ui.button("取消").fire("click");await tick();
  ui.button("保存草稿").fire("click");await tick();
  assert.match(ui.find("role","alert").textContent,/未确认新草稿版本/);
  ui.show("other");await tick();ui.show();await tick();
  assert.ok(ui.warns());
  rev=5;
  ui.button("保存草稿").fire("click");await tick();
  const [failed,saved]=ui.requests("save-draft");
  assert.deepEqual(failed,saved);
  assert.equal(saved.content.package.files[chartFile],Buffer.from(chartSVG).toString("base64"));
  assert.match(ui.find("role","status").textContent,/v5/);
});

test("Typst examples or comments never count as an inserted chart",async t=>{
  const ref='#image("'+chartFile+'")',files={[chartFile]:Buffer.from(chartSVG).toString("base64")};
  for(const source of ["// "+ref+"\n","/*\n"+ref+"\n*/","\x60\x60\x60typ\n"+ref+"\n\x60\x60\x60"]){
    const ui=await open(t,Editor,chartRoutes({
      "research-desk":({kind})=>({...draft(kind),source,dataFigures:[chart],package:{folder:"",entry:"main.typ",files}})
    }));
    ui.find("data-append-chart",chart.id).fire("click");await tick();
    assert.equal(ui.label("学术文稿排版源码").value,source+"\n\n"+ref+"\n");
    assert.match(ui.find("role","status").textContent,/文末/);
  }
});
