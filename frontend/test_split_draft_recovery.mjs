import assert from "node:assert/strict";
import test from "node:test";
import {h, loadShell, mount, tick} from "./tests/shell_dom.mjs";

const [{SplitLatexPaperStudio:Studio},{createWindowDrafts}] =
  await loadShell("components/split-workbench.js","store/window-drafts.js");

const base = {source:"server",rev:3,bibtex:{source:"library",rev:1}};
async function editor(t, routes={}, initial={}) {
  const {box,root,find}=mount(t), target=new EventTarget(), calls=[];
  const manuscriptDrafts=createWindowDrafts(target);
  t.after(()=>manuscriptDrafts.dispose());
  const handlers={
    members:()=>({items:[{path:"论文 1.tex",ticket:"test"}]}),
    "host-edit-source":()=>({text:"file",sha:"sha1"}),
    "research-desk":()=>base,
    "save-draft":({base})=>({rev:base+1}),
    "compile-draft":({rev})=>({ok:false,rev,error:"No compiler"}),
    ...routes
  };
  async function request(op,args,signal) {
    calls.push({op,args,signal});
    return handlers[op](args,signal);
  }
  async function show(props={}) {
    root.render(props && h(Studio,{request,manuscriptDrafts,project:{id:"p"},session:{id:"c"},...initial,...props}));
    await tick();
  }
  const field=name=>find("aria-label",name);
  const source=()=>box.all().find(n=>n.tagName==="TEXTAREA" && n.attrs["aria-label"].endsWith("源码编辑器"));
  const bib=()=>field("分屏 BibTeX 源码");
  const click=async label=>{box.all().find(n=>n.tagName==="BUTTON"&&n.textContent===label).fire("click");await tick();};
  const edit=async (value,node=source(),event="input")=>{node.value=value;node.fire(event);await tick();};
  await show();
  return {show,click,edit,box,source,bib,field,choose:path=>edit(path,field("选择文稿源文件"),"change"),
    calls:op=>calls.filter(c=>c.op===op),warns:()=>!target.dispatchEvent(new Event("beforeunload",{cancelable:true}))};
}

test("split source and library outlive the editor and are isolated by project, session and generation",async t=>{
  const ui=await editor(t);
  await ui.edit("A text");
  await ui.click("BibTeX");
  await ui.edit("A references",ui.bib());
  for(const props of [{project:{id:"other"}},{session:{id:"other"}},{session:{id:"c",generation:2}}]){
    await ui.show(props);
    assert.equal(ui.source().value,"server");
    await ui.click("BibTeX");
    assert.equal(ui.bib().value,"library");
  }
  await ui.show(null);
  await ui.show();
  assert.equal(ui.source().value,"A text");
  assert.equal(ui.bib().value,"A references");
  assert.ok(ui.warns());
  await ui.click("撤销参考库修改");
  assert.ok(ui.warns());
  await ui.click("编译");
  assert.equal(ui.calls("save-draft")[0].args.content,"A text");
  assert.equal(ui.warns(),false);
});

test("a detached save cannot erase a newer Typst edit or cause a replay on remount",async t=>{
  const held=Promise.withResolvers();
  const ui=await editor(t,{"save-draft":()=>held.promise});
  await ui.click("Typst");
  await ui.edit("first");
  await ui.click("编译");
  await ui.edit("second");
  await ui.show(null);
  await ui.show();
  held.resolve({rev:4});
  await tick(830);
  assert.equal(ui.source().attrs["aria-label"],"Typst 源码编辑器");
  assert.equal(ui.source().value,"second");
  assert.equal(ui.calls("save-auto-draft").length,0);
  assert.equal(ui.calls("compile-draft").length,0);
  assert.ok(ui.warns());
});

test("a changed disk file cannot be overwritten through a recovered buffer",async t=>{
  let sha="sha1";
  const ui=await editor(t,{"host-edit-source":()=>({text:"file "+sha,sha})});
  await ui.choose("论文 1.tex");
  await ui.edit("unsaved");
  await ui.show(null);
  sha="sha2";
  await ui.show();
  assert.equal(ui.source().value,"unsaved");
  assert.match(ui.box.textContent,/版本|更新/);
  await ui.click("编译");
  assert.equal(ui.calls("host-edit-save").length,0);
  assert.ok(ui.warns());
  await ui.click("撤销源码修改");
  assert.equal(ui.source().value,"file sha2");
  assert.equal(ui.warns(),false);
});

test("scratch and deliverable previews survive closing the split and can be discarded",async t=>{
  const ui=await editor(t,{}, {session:null});
  await ui.edit("mine");
  const artifact={activeArtifact:{path:"paper.tex",kind:"latex",content:"received"}};
  await ui.show(artifact);
  assert.equal(ui.source().value,"received");
  await ui.edit("annotated");
  await ui.show(null);
  await ui.show(artifact);
  assert.equal(ui.source().value,"annotated");
  await ui.click("撤销源码修改");
  assert.ok(ui.warns());
  await ui.show();
  assert.equal(ui.source().value,"mine");
  await ui.click("撤销源码修改");
  assert.equal(ui.warns(),false);
  assert.equal(ui.calls("save-draft").length,0);
});

test("replaced file identities block source and library writes even if contents and revision match",async t=>{
  let filekey="old";
  const linked=item=>({...item,workspace:{path:"file",filekey,sha:"unchanged"}});
  const ui=await editor(t,{"research-desk":()=>({...linked(base),bibtex:linked(base.bibtex)})});
  await ui.edit("first");
  await ui.click("BibTeX");
  await ui.edit("annotations",ui.bib());
  await ui.show(null);
  filekey="new";
  await ui.show();
  ui.box.all().find(n=>n.tagName==="FORM").fire("submit");
  await ui.click("撤销参考库修改");
  await ui.click("编译");
  assert.equal(ui.calls("bib-save").length,0);
  assert.equal(ui.calls("save-draft").length,0);
  assert.ok(ui.warns());
  await ui.click("撤销源码修改");
  assert.equal(ui.warns(),false);
});

test("a disk file replaced at the same path is not silently rebound on remount",async t=>{
  let filekey="first";
  const ui=await editor(t,{"host-edit-source":()=>({text:"same",sha:"sha",origin:{filekey}})});
  await ui.choose("论文 1.tex");
  await ui.edit("unsaved");
  await ui.show(null);
  filekey="second";
  await ui.show();
  await ui.click("编译");
  assert.equal(ui.calls("host-edit-save").length,0);
  assert.equal(ui.source().value,"unsaved");
  assert.ok(ui.warns());
});

test("unchanged revision or mismatched file identity cannot clear edited content",async t=>{
  const workspace={path:"source.tex",filekey:"a",sha:"before"};
  const receipts=[{rev:3,workspace},{rev:4,workspace:{...workspace,filekey:"b"}}];
  const ui=await editor(t,{"research-desk":()=>({...base,workspace}),"save-draft":()=>receipts.shift()});
  await ui.edit("mine");
  for(let attempt=0;attempt<2;attempt++){
    await ui.click("编译");
    assert.equal(ui.calls("compile-draft").length,0);
    assert.ok(ui.warns());
    await ui.show(null);
    await ui.show();
    assert.equal(ui.source().value,"mine");
  }
});

test("unavailable sources keep both local edits copyable until a verified reread",async t=>{
  let online=true;
  const ui=await editor(t,{"research-desk":()=>{if(!online)throw Error("offline");return base;}});
  await ui.edit("prose");
  await ui.click("BibTeX");
  await ui.edit("references",ui.bib());
  await ui.show(null);
  online=false;
  await ui.show();
  assert.equal(ui.field("未保存的源码").value,"prose");
  assert.equal(ui.field("未保存的参考库").value,"references");
  assert.ok(ui.warns());
  online=true;
  await ui.click("重新读取");
  assert.equal(ui.source().value,"prose");
  assert.equal(ui.bib().value,"references");
});

test("LaTeX and Typst edits including empty strings switch without replay or cross-write",async t=>{
  const ui=await editor(t);
  await ui.edit("");
  await ui.click("Typst");
  await ui.edit("= typed");
  await ui.click("LaTeX");
  assert.equal(ui.source().value,"");
  await ui.click("编译");
  assert.ok(ui.warns());
  await ui.click("Typst");
  assert.equal(ui.source().value,"= typed");
  await ui.click("编译");
  assert.equal(ui.warns(),false);
  assert.deepEqual(ui.calls("save-draft").map(x=>[x.args.kind,x.args.content]),[["tex",""],["typ","= typed"]]);
});

test("reverting during a pending save and returning before its receipt keeps the reverted local version",async t=>{
  const held=Promise.withResolvers();
  let head=base;
  const ui=await editor(t,{"research-desk":()=>head,"save-draft":(_,signal)=>{
    // Simulate fetch: abort rejects the local call, but the host may still commit.
    signal?.addEventListener("abort",()=>held.reject(signal.reason),{once:true});
    return held.promise;
  }});
  await ui.edit("in flight");
  await ui.click("编译");
  await ui.edit(base.source);
  await ui.click("编译"); // queued behind the in-flight write
  await ui.show(null);
  await ui.show();
  assert.ok(ui.warns());
  head={...base,source:"in flight",rev:4};
  held.resolve({rev:4});
  await tick();
  await ui.show(null);
  await ui.show();
  assert.equal(ui.source().value,base.source);
  assert.ok(ui.warns());
  assert.equal(ui.calls("save-draft").length,1);
  assert.equal(ui.calls("compile-draft").length,0);
});

for (const field of ["sha","stamp"]) test("incomplete "+field+" proof cannot clear a signed source or bibliography",async t=>{
  const workspace={path:"source.tex",filekey:"a",sha:"old",stamp:"old-proof"};
  const binding={...workspace,path:"refs.bib",filekey:"b"};
  const incomplete=ws=>({...ws,sha:"new",stamp:"new-proof",[field]:undefined});
  const ui=await editor(t,{
    "research-desk":()=>({...base,workspace,bibtex:{...base.bibtex,workspace:binding}}),
    "save-draft":()=>({rev:4,workspace:incomplete(workspace)}),
    "bib-save":({source})=>({rev:2,source:source.source,workspace:incomplete(binding)})
  });
  await ui.edit("draft");
  await ui.click("编译");
  assert.equal(ui.calls("compile-draft").length,0);
  assert.ok(ui.warns());
  await ui.click("BibTeX");
  await ui.edit("notes",ui.bib());
  ui.box.all().find(n=>n.tagName==="FORM").fire("submit");
  await tick();
  assert.equal(ui.calls("bib-save").length,1);
  await ui.show(null);
  await ui.show();
  assert.equal(ui.source().value,"draft");
  assert.equal(ui.bib().value,"notes");
});

test("a real disk-to-revision restore can legitimately confirm an unchanged draft revision",async t=>{
  const workspace={path:"source.tex",filekey:"a",sha:"edited"};
  const ui=await editor(t,{"research-desk":()=>({...base,workspace,workspaceDirty:true}),
    "save-draft":()=>({rev:3,workspace:{...workspace,sha:"restored"}})});
  await ui.edit("original revision");
  await ui.click("编译");
  assert.equal(ui.calls("compile-draft")[0].args.rev,3);
  assert.equal(ui.warns(),false);
});

for (const [name,props] of [
  ["write access revoked",{writable:false}],
  ["reader role",{project:{id:"p",role:"reader"}}],
  ["read-only project",{writable:false,project:{id:"p",role:"reader"}}]
]) test("no local split text while reading, failing or displaying server data with "+name,async t=>{
  const held=Promise.withResolvers();
  let reply=base;
  const ui=await editor(t,{"research-desk":()=>reply},
    {writable:true,project:{id:"p",role:"owner"},session:{id:"c",actor:"a",generation:1}});
  await ui.edit("private prose");
  await ui.click("BibTeX");
  await ui.edit("private references",ui.bib());
  function checkHidden() {
    const contents=ui.box.all().map(el=>el.value).join(" ")+ui.box.textContent;
    assert.doesNotMatch(contents,/private prose|private references/);
    assert.ok(ui.warns());
  }
  reply=held.promise;
  await ui.show(props);
  checkHidden();
  held.reject(Error("offline"));
  await tick();
  assert.match(ui.box.textContent,/offline/);
  checkHidden();
  reply=base;
  await ui.click("重新读取");
  await ui.click("BibTeX");
  assert.equal(ui.source().value,base.source);
  assert.equal(ui.bib().value,base.bibtex.source);
  checkHidden();
  await ui.click("Typst");
  await ui.show();
  assert.equal(ui.source().value,"private prose");
  assert.equal(ui.bib().value,"private references");
  assert.equal(ui.calls("save-auto-draft").length,0);
});

test("a reader neither opens nor replaces the writer's selected project file",async t=>{
  const ui=await editor(t);
  await ui.choose("论文 1.tex");
  await ui.edit("private file");
  await ui.show({writable:false,project:{id:"p",role:"reader"}});
  assert.equal(ui.calls("host-edit-source").length,1);
  assert.equal(ui.source().value,base.source);
  await ui.click("Typst");
  await ui.show();
  assert.equal(ui.source().value,"private file");
});
