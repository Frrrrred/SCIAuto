import assert from "node:assert/strict";
import test from "node:test";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";

const [{SplitNotebookStudio},{createEnvironmentView}]=await loadShell(
  "components/split-workbench.js","../ui/environment-checks.js");
const cli={id:"docker",status:"ok",detail:"Docker"};
const ready={state:"ready",imageId:"sha256:"+"a".repeat(64),detail:"verified"};
const missing={status:"unconfirmed",message:"内核执行未确认 · 缺少 Docker",dependency:"docker"};

async function desk(t,{failure=missing,receipt={},active=null,executing=false,first}={}) {
  const {root,box,find}=mount(t),calls=[],visits=[];
  const view=createEnvironmentView();
  const cells=[{id:"a",source:"x=3"},{id:"b",source:"write(x)"},{id:"c",source:"print(x)"}];
  let attempts=0;
  async function request(api,{project,op,args}) {
    calls.push({project,op,args});
    const result={epoch:"new",cells,revision:args.revision+1,events:[]};
    if (op==="open") return {...result,revision:4,epoch:"old"};
    assert.equal(api,"notebook");
    assert.equal(op,"run");
    const cell=cells.find(c=>c.id===args.cell);
    const failed=cell.id==="b" && ++attempts===1;
    const row={id:args.intent,cell:args.cell,epoch:"old",source:cell.source,result:failed?failure:{status:"ok"}};
    if (first && calls.length===2) await first;
    return {...result,active,executing,events:[{...row,...receipt}]};
  }
  async function show(props={}) {
    root.render(h("main",null,h(SplitNotebookStudio,{project:{id:"p"},request,environmentView:view,
      onManageEnvironment:id=>visits.push(id),...props})));
    await tick();
  }
  await show();
  const click=async button=>{button.fire("click");await tick();};
  const inspect=async(result=ready,project="p")=>{
    await view.inspect(async()=>result,project,cli);await tick();
  };
  return {box,view,show,click,find,calls,visits,inspect,
    run:()=>find("data-run-nb-cell","b"),review:()=>find("data-review-nb-cell","b"),
    confirm:()=>find("data-confirm-nb-cell","b"),input:n=>find("aria-label","Notebook 代码单元 "+n),
    batch:()=>box.all().find(el=>el.tagName==="BUTTON"&&el.textContent.includes("全部运行"))};
}

test("a verified image lets the user review only the interrupted notebook cell and run it once",async t=>{
  const ui=await desk(t);
  ui.input(3).fire("input",{target:{value:"unsaved()"}});
  await tick();
  await ui.click(ui.batch());
  assert.deepEqual(ui.calls.map(r=>r.args.cell),[undefined,"a","b"]);
  await ui.click(ui.find("data-manage-dependency","docker"));
  assert.deepEqual(ui.visits,["docker"]);
  await ui.inspect();
  assert.match(ui.box.textContent,/科学镜像已就绪/);
  assert.ok(ui.review());
  assert.equal(ui.confirm(),undefined);
  assert.ok(ui.batch().disabled);
  assert.ok(ui.run().disabled);
  let focused=false;
  ui.input(2).focus=()=>{focused=true;};
  await ui.click(ui.review());
  assert.equal(focused,true);
  assert.ok(ui.find("data-nb-cell-id","b").all().includes(ui.confirm()));
  assert.match(ui.box.textContent,/变量/);
  assert.match(ui.box.textContent,/重复/);
  assert.equal(ui.calls.length,3);
  const confirm=ui.confirm();
  confirm.fire("click");confirm.fire("click");await tick();
  assert.deepEqual(ui.calls.map(r=>[r.op,r.args.cell]),[["open",undefined],["run","a"],["run","b"],["run","b"]]);
  assert.equal(ui.calls[3].args.revision,6);
  assert.notEqual(ui.calls[3].args.intent,ui.calls[2].args.intent);
  assert.equal(ui.input(3).value,"unsaved()");
  assert.equal(ui.confirm(),undefined);
  assert.equal(ui.review(),undefined);
  assert.ok(!ui.batch().disabled);
});

test("Docker CLI, stale or other project image receipts cannot enable notebook recovery",async t=>{
  const ui=await desk(t);
  const delayed=Promise.withResolvers();
  const pending=ui.inspect(delayed.promise);
  await ui.click(ui.run());
  delayed.resolve(ready);await pending;
  assert.equal(ui.review(),undefined);
  const check=ui.view.beginProbe(true);
  ui.view.finishProbe("p",{checks:[cli],containerMode:false},check);await tick();
  assert.equal(ui.review(),undefined);
  assert.match(ui.box.textContent,/检查科学镜像/);
  for(const [result,project] of [[ready,"other"],[{...ready,imageId:"bad"}],[{...ready,state:"offline"}]]){
    await ui.inspect(result,project);
    assert.equal(ui.review(),undefined);
  }
  await ui.inspect();
  await ui.click(ui.review());
  const confirm=ui.confirm();
  ui.view.beginProbe(true);
  await ui.click(confirm);
  assert.equal(ui.calls.length,2);
  assert.equal(ui.confirm(),undefined);
  await ui.inspect();
  assert.equal(ui.confirm(),undefined);
  assert.ok(ui.review());
});

test("cell edits, read-only mode and project changes retire the notebook confirmation",async t=>{
  const ui=await desk(t);
  await ui.click(ui.run());
  await ui.inspect();
  await ui.click(ui.review());
  await ui.show({writable:false});
  assert.equal(ui.confirm(),undefined);
  assert.equal(ui.review(),undefined);
  await ui.show();
  assert.equal(ui.confirm(),undefined);
  await ui.click(ui.review());
  ui.input(2).fire("input",{target:{value:"changed()"}});await tick();
  assert.equal(ui.confirm(),undefined);
  assert.equal(ui.review(),undefined);
  await ui.show({project:{id:"q"}});
  await ui.inspect(ready,"q");
  assert.equal(ui.review(),undefined);
  assert.deepEqual(ui.calls.map(c=>c.op),["open","run","open"]);
});

test("only an idle kernel and a matching unconfirmed Docker execution may offer review",async t=>{
  for(const options of [{receipt:{source:"different"}},{receipt:{id:"stale"}},{active:"other"},{executing:true},
    {failure:{...missing,status:"error"}},{failure:{status:"unconfirmed",message:"syntax error"}}]){
    const ui=await desk(t,options);
    await ui.click(ui.run());
    await ui.inspect();
    assert.equal(ui.review(),undefined);
    assert.equal(ui.confirm(),undefined);
    assert.equal(ui.calls.length,2);
  }
});

test("double clicking a batch cannot start a second run while its receipt is pending",async t=>{
  const first=Promise.withResolvers();
  const ui=await desk(t,{first:first.promise});
  const batch=ui.batch();
  batch.fire("click");batch.fire("click");await tick();
  assert.equal(ui.calls.length,2);
  first.resolve();await tick();
  assert.deepEqual(ui.calls.map(c=>c.args.cell),[undefined,"a","b"]);
  await ui.click(ui.run());
  await ui.click(ui.batch());
  assert.equal(ui.calls.length,3);
});

test("a batch stops at an unrelated receipt without treating an old Docker failure as current",async t=>{
  const ui=await desk(t,{receipt:{id:"stale",result:missing}});
  await ui.click(ui.batch());
  assert.deepEqual(ui.calls.map(c=>c.args.cell),[undefined,"a"]);
  assert.equal(ui.find("data-manage-dependency","docker"),undefined);
  assert.match(ui.box.textContent,/已停止后续单元/);
});
