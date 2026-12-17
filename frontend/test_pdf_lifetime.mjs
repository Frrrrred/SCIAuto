import assert from "node:assert/strict";
import test from "node:test";
import { h, mount, loadShell, tick } from "./tests/shell_dom.mjs";

const [{ScientificFileViewer: Office},{SplitLatexPaperStudio:Studio}] =
  await loadShell("components/science-viewers-open.js","components/split-workbench.js");
const pdf=btoa("%PDF-1.7\nfixture");
const blob=new Blob(["%PDF-1.7\nfixture"],{type:"application/pdf"});

async function preview(t, Component, overrides={}) {
  const {root,box,find}=mount(t), active=new Set(), calls=[];
  let count=0;
  t.mock.method(URL,"createObjectURL",()=>{const key="blob:"+(++count);active.add(key);return key;});
  t.mock.method(URL,"revokeObjectURL",key=>assert.ok(active.delete(key)));
  const routes={
    "science-inspect":({item})=>({category:"office",format:"docx",path:item.path,member:item,sourceSha256:"d".repeat(64)}),
    "host-office-pdf":()=>({blob}),members:()=>({items:[]}),
    "research-desk":()=>({rev:1,source:"initial",bibtex:{rev:0,source:""}}),
    "save-draft":()=>({rev:2}),"compile-draft":()=>({rev:2,ok:true,pdf}),
    "lab-resources":()=>null,...overrides
  };
  async function request(op,args,signal){
    calls.push({op,args,signal});
    return routes[op](args);
  }
  const show=async(id="A")=>{
    const props=Component===Office?{project:id,file:{path:id+".docx",name:id+".docx",ticket:id}}:
      {project:{id:"p"},session:{id}};
    root.render(h("main",null,h(Component,{...props,request})));
    await tick();
  };
  await show();
  return {box,show,find,active,created:()=>count,calls:op=>calls.filter(c=>c.op===op),
    start:()=>Component===Studio?find("data-compile-manuscript-btn","true"):
      box.all().find(n=>n.tagName==="BUTTON"&&n.textContent==="在线 PDF 预览"),
    close:()=>root.render(h("main"))};
}

test("a late office conversion cannot allocate a URL after switching files",async t=>{
  const hold=Promise.withResolvers();
  const ui=await preview(t,Office,{"host-office-pdf":()=>hold.promise});
  ui.start().fire("click");await ui.show("B");
  hold.resolve({blob});await tick();
  assert.equal(ui.created(),0);
  assert.ok(ui.calls("host-office-pdf")[0].signal.aborted);
  assert.ok(ui.calls("science-inspect")[0].signal.aborted);
});

test("only one office conversion runs, failed refresh revokes the old URL and reports an error",async t=>{
  let ok=true;
  const ui=await preview(t,Office,{"host-office-pdf":()=>ok?{blob}:{}});
  const start=ui.start();start.fire("click");start.fire("click");await tick();
  assert.equal(ui.calls("host-office-pdf").length,1);
  assert.equal(ui.active.size,1);
  ok=false;ui.start().fire("click");await tick();
  assert.equal(ui.active.size,0);
  assert.ok(ui.find("role","alert"));
  ok=true;ui.start().fire("click");await tick();
  ui.close();await tick();
  assert.equal(ui.active.size,0);
});

test("an old session cannot finish compiling into the current split editor",async t=>{
  const hold=Promise.withResolvers();
  const ui=await preview(t,Studio,{"compile-draft":()=>hold.promise});
  ui.start().fire("click");await tick();await ui.show("B");
  hold.resolve({rev:2,ok:true,pdf});await tick();
  assert.equal(ui.calls("lab-resources").length,0);
  assert.equal(ui.created(),0);
  assert.equal(ui.find("data-inline-pdf-viewer","true"),undefined);
});

test("a late page rendering fallback cannot retain a PDF after the panel is closed",async t=>{
  const hold=Promise.withResolvers();
  const ui=await preview(t,Studio,{"lab-resources":()=>hold.promise});
  ui.start().fire("click");await tick();ui.close();await tick();
  hold.resolve(null);await tick();
  assert.equal(ui.created(),0);
});

test("split compilation is exclusive, edits and failed rebuilds retire prior output",async t=>{
  let fail=false;
  let source="initial";
  const ui=await preview(t,Studio,{
    "save-draft":({base,content})=>{
      const rev=content===source ? base : base+1;
      source=content;
      return {rev};
    },
    "compile-draft":({rev})=>{if(fail)throw Error("failed");return {ok:true,pdf,rev};}
  });
  const start=ui.start();start.fire("click");start.fire("click");await tick();
  assert.equal(ui.calls("save-draft").length,1);
  assert.equal(ui.active.size,1);
  const input=ui.find("aria-label","LaTeX 源码编辑器");
  input.value="new";input.fire("input");await tick();
  assert.equal(ui.active.size,0);
  assert.equal(ui.find("data-inline-pdf-viewer","true"),undefined);
  ui.start().fire("click");await tick();
  assert.equal(ui.active.size,1);
  fail=true;ui.start().fire("click");await tick();
  assert.equal(ui.active.size,0);
  assert.ok(ui.find("data-compile-error-panel","true"));
});

test("an invalid PDF response cannot go to the page renderer or download link",async t=>{
  const ui=await preview(t,Studio,{"compile-draft":()=>({ok:true,pdf:btoa("not a PDF file"),rev:2})});
  ui.start().fire("click");await tick();
  assert.equal(ui.calls("lab-resources").length,0);
  assert.ok(ui.find("data-compile-error-panel","true"));
  assert.doesNotMatch(ui.box.textContent,/导出 PDF/);
});

test("a mismatched revision is refused before requesting page images",async t=>{
  const ui=await preview(t,Studio,{"compile-draft":()=>({ok:true,pdf,rev:1})});
  ui.start().fire("click");await tick();
  assert.equal(ui.calls("lab-resources").length,0);
  assert.ok(ui.find("data-compile-error-panel","true"));
});
