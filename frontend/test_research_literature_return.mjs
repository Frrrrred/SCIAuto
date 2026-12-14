import assert from "node:assert/strict";
import {registerHooks} from "node:module";
import test from "node:test";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";

// Only replace the host controls, PDF renderer and unrelated public search.
const controls={
  tabs:'export const t="nav",r="div",i="button";',
  select:'export const t="select",i="div",a=()=>null,n="div",r="option";',
  monacoTypst:'export const i=()=>{};',
  CodeEditor:'export const CodeEditor="textarea";',
  GitDiffEditor:'export const GitDiffEditor="pre";',
  "sciauto-inline-selection-edit":'export {};',
  "sciauto-public-literature":'export const PublicLiterature=()=>null,pdfMark=()=>null;',
  "sciauto-host-pdf":'export default "div";',
  toast:'export const n=()=>{};',
};
const hooks=registerHooks({resolve(id,ctx,next){
  const source=controls[id.slice(2).replace(/(-\w{8})?\.js$/,"")];
  if(source)return {url:"data:text/javascript,"+encodeURIComponent(source),shortCircuit:true};
  return next(id.replace(/^\.\/sciauto-/,"./"),ctx);
}});
const [{ResearchDesk}]=await loadShell("../ui/research.js");
hooks.deregister();

const hit={path:"paper.pdf",sha:"abc",page:2,start:15,offset:15,box:[1,2,3,4],quote:"result excerpt"};
async function desk(t,replies={}){
  const {root,box,find}=mount(t),calls=[];
  async function request(op,args){
    calls.push({op,args});
    if(op in replies)return replies[op];
    if(op==="research-desk")return {source:"Draft",rev:1,bibtex:{rev:0},versions:[1],papers:[hit],batches:[]};
    if(op==="paper-search")return {hits:[hit]};
    if(op==="source-pdf")return {pdf:"YWJj"};
    if(op==="paper-citation")return {snippet:"[Smith]",reference:"Smith"};
    throw Error(op);
  }
  async function draw(overrides={}){
    root.render(h(ResearchDesk,{embedded:true,initialResources:"whisper",project:{id:"p",role:"owner"},chat:"c",request,...overrides}));
    await tick();
  }
  const label=name=>find("aria-label",name);
  const tag=name=>box.all().find(el=>el.tagName===name);
  const result=()=>box.all().find(el=>el.tagName==="BUTTON"&&el.textContent.includes(hit.quote));
  async function submit(){
    const input=label("文献检索词");
    input.value="Smith";
    input.fire("input");await tick();
    tag("FORM").fire("submit");await tick();
  }
  await draw();
  return {box,draw,label,tag,result,submit,calls,close:()=>root.render(null)};
}

test("returning from a project PDF preview preserves the selected passage for insertion without re-querying",async t=>{
  const v=await desk(t);
  await v.submit();
  v.result().fire("click");await tick();
  assert.match(v.box.textContent,/paper.pdf · PDF 第 2 页/);
  assert.equal(v.label("文献检索词"),undefined);
  v.tag("NAV").events.valuechange("literature");await tick();
  assert.equal(v.label("文献检索词").value,"Smith");
  assert.equal(v.result().attrs["aria-pressed"],"true");
  v.label("插入所选引文").fire("click");await tick();
  assert.equal(v.tag("TEXTAREA").value,"Draft\n[Smith]\n");
  assert.deepEqual(v.calls.map(c=>c.op),["research-desk","paper-search","source-pdf","paper-citation"]);
});

test("an in-flight project search completes while editing and is discarded with its desk",async t=>{
  const pending=Promise.withResolvers();
  const v=await desk(t,{"paper-search":pending.promise});
  await v.submit();
  v.tag("NAV").events.valuechange("editor");await tick();
  pending.resolve({hits:[hit]});await tick();
  assert.equal(v.result(),undefined);
  v.tag("NAV").events.valuechange("literature");await tick();
  assert.ok(v.result());
  assert.equal(v.calls.filter(c=>c.op==="paper-search").length,1);
  v.close();await tick();await v.draw();
  assert.equal(v.label("文献检索词").value,"");
  assert.equal(v.result(),undefined);
});

for(const [scope,change] of Object.entries({
  project:v=>v.draw({project:{id:"other"}}),
  conversation:v=>v.draw({chat:"other"}),
  role:v=>v.draw({project:{id:"p",role:"reader"}}),
  format:async v=>{v.tag("SELECT").events.valuechange("typ");await tick();},
})){
  test("a delayed project search cannot follow a change of "+scope,async t=>{
    const pending=Promise.withResolvers();
    const v=await desk(t,{"paper-search":pending.promise});
    await v.submit();
    await change(v);
    pending.resolve({hits:[hit]});await tick();
    assert.equal(v.label("文献检索词").value,"");
    assert.equal(v.result(),undefined);
    if(scope==="role")assert.ok(v.tag("FORM").all().find(el=>el.tagName==="BUTTON").disabled);
  });
}

test("a slow PDF response never takes focus back from the editor",async t=>{
  const pending=Promise.withResolvers();
  const v=await desk(t,{"source-pdf":pending.promise});
  await v.submit();
  v.result().fire("click");await tick();
  v.tag("NAV").events.valuechange("editor");await tick();
  pending.resolve({pdf:"YWJj"});await tick();
  assert.equal(v.tag("TEXTAREA")?.value,"Draft");
  v.tag("NAV").events.valuechange("literature");await tick();
  assert.equal(v.result().attrs["aria-pressed"],"true");
});

test("opening a passage in split view keeps annotations scoped to the selected PDF",async t=>{
  const v=await desk(t,{"markup-state":{versions:[]}});
  await v.submit();
  v.result().fire("click");await tick();
  v.tag("NAV").events.valuechange("split");await tick();
  assert.equal(v.tag("TEXTAREA").value,"Draft");
  v.box.all().find(el=>el.tagName==="BUTTON"&&el.textContent==="PDF 高亮与批注").fire("click");
  await tick();
  assert.equal(v.calls.at(-1).args.key,"local:abc");
  assert.equal(v.calls.at(-1).args.sha,hit.sha);
});

test("a pending citation cannot edit a draft after write access is revoked",async t=>{
  const pending=Promise.withResolvers();
  const v=await desk(t,{"paper-citation":pending.promise});
  await v.submit();
  v.result().fire("click");await tick();
  v.tag("NAV").events.valuechange("literature");await tick();
  v.label("插入所选引文").fire("click");await tick();
  await v.draw({project:{id:"p",role:"reader"}});
  pending.resolve({snippet:"[Smith]",reference:"Smith"});await tick();
  assert.equal(v.label("插入所选引文"),undefined);
  v.tag("NAV").events.valuechange("editor");await tick();
  assert.equal(v.tag("TEXTAREA").value,"Draft");
});
