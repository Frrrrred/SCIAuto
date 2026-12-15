import assert from "node:assert/strict";
import test from "node:test";
import {registerHooks} from "node:module";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";

const dependencies = new Set([
  "./select-D0WNNTAV.js","./dialog-BEGGaoOE.js","./sciauto-python-analysis.js","./sciauto-data-clean.js",
  "./sciauto-sav-dictionary.js","./sciauto-use-read.js","./sciauto-downloads.js","./sciauto-conversation.js",
]);
const stub = "data:text/javascript," + encodeURIComponent(
  "export const t=0,i=0,a=0,n=0,r=0,o=0,s=0,AnalysisTool=0,CleanStart=0,CleanHistory=0,SavDictionary=0,LinkTransport=null,"+
  "useRead=()=>({}),decodeBase64Bytes=s=>Buffer.from(s,'base64'),downloadFile=(...args)=>globalThis.testFigureDownload(...args)");
const hooks=registerHooks({resolve(id,ctx,next){
  return dependencies.has(id)?{url:stub,shortCircuit:true}:next(id,ctx);
}});
const [{DataFigures},{PanelEditor}]=await loadShell("../ui/data-figures.js","../ui/panel-redraw.js").finally(()=>hooks.deregister());

async function view(t, editor=false) {
  const {box,root,find}=mount(t);
  const calls=[],downloads=[];
  const settings={save:true,patch:{}};
  globalThis.testFigureDownload=async(name,blob)=>{downloads.push({name,blob});return settings.save;};
  t.after(()=>{delete globalThis.testFigureDownload;});
  async function request(op,args){
    calls.push({op,args});
    if(op==="science-version")return {version:"v1",head:"v1",versions:[{version:"v1"}]};
    if(op==="figure-package")return {...args,base64:btoa("PK\x03\x04demo"),name:"plot.figure",...settings.patch};
    return {version:args.version,svgSha256:"a".repeat(64),...settings.patch};
  }
  const render=async(version="v1")=>{
    const image={id:"img",version,scienceChat:"owner",recipe:{},stats:{n:2}};
    root.render(editor?h(PanelEditor,{image,project:"project",request,Window:({addon})=>addon(false)}):
      h(DataFigures,{session:{project:"project",id:"owner",dataFigures:[image]},embedded:true,request}));
    await tick(10);
  };
  await render();
  async function click(label){
    find("aria-label",label).fire("click");
    // Web Crypto resolves off-thread. Wait for the UI outcome under load.
    const notice = Object.keys(settings.patch).length ? /不符/ : settings.save ? /复算一致/ : /下载失败/;
    await tick();
    for(let n=0;n<100&&!notice.test(box.textContent);n++)await tick(10);
  }
  return {box,calls,downloads,settings,render,click};
}

for(const editor of [false,true]){
  const label=editor?"导出此版复算包":"导出 .figure 复现包";
  test(label+" checks owner, version, integrity and actual download result",async t=>{
    const {box,click,calls,downloads,settings}=await view(t,editor);
    for(const patch of [{chat:"foreign"},{version:"other"},{sha256:"b".repeat(64)}]){
      settings.patch=patch;
      await click(label);
      assert.equal(downloads.length,0,JSON.stringify(patch));
      assert.match(box.textContent,/不符/);
    }
    settings.patch={};settings.save=false;
    await click(label);
    assert.equal(downloads.length,1);
    assert.match(box.textContent,/下载失败/);
    assert.doesNotMatch(box.textContent,/已导出/);
    assert.match(box.textContent,/原始数据/);
    assert.deepEqual(calls.at(-1).args,{project:"project",chat:"owner",image:"img",version:"v1"});
  });
}

test("session replay is bound to the visible version and expires after an edit",async t=>{
  const {box,click,calls,settings,render}=await view(t);
  assert.doesNotMatch(box.textContent,/undefined/);
  await click("按原数据复算");
  assert.equal(calls.at(-1).op,"science-replay");
  assert.equal(calls.at(-1).args.version,"v1");
  assert.match(box.textContent,/复算一致/);
  await render("v2");
  assert.doesNotMatch(box.textContent,/复算一致/);
  settings.patch={version:"v1"};
  await click("按原数据复算");
  assert.match(box.textContent,/不符/);
  assert.doesNotMatch(box.textContent,/复算一致/);
});
