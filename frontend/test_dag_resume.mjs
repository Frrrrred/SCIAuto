import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{ InlineWorkflowsPanel, DagTopologyGraph }] = await loadShell("../ui/dag-workflow.js");

test("submitted work refreshes locally and next batch needs an explicit click", async t=>{
  const {root,box}=mount(t), operations=[];
  let wf={id:"wf",status:"blocked",workflowRevision:"r1",unsettledNodes:{job:{state:"accepted"}},
    doneCount:1,totalCount:4,pendingNodes:["job","next","save"]};
  const request=async(_,{args})=>{
    if(args.action==="workflows-list")return {workflows:[wf]};
    const topology={workflowId:wf.id,nodes:[],edges:[]};
    if(args.action!=="workflow-node")return topology;
    operations.push([args.nodeOp,args.workflowRevision]);
    if(operations.length===1)return {ok:true,recovery:{state:"waiting",restored:[]},topology};
    wf={...wf,status:"ready",workflowRevision:"r2",unsettledNodes:{},doneCount:2,pendingNodes:["next","save"]};
    return {ok:true,recovery:{state:"ready",restored:["job"]},topology};
  };
  root.render(h(InlineWorkflowsPanel,{project:{id:"p"},session:{id:"c"},request,writable:true}));
  const button=text=>box.all().find(el=>el.tagName==="BUTTON" && el.textContent.includes(text));
  await tick(); await tick();
  assert.deepEqual(operations,[["recover_checkpoint","r1"]]);
  assert.match(box.textContent,/已提交/);
  assert.equal(button("运行就绪步骤"),undefined);
  button("刷新进度").fire("click");
  await tick(); await tick();
  assert.match(box.textContent,/已完成 2\/4/);
  assert.equal(operations.length,2);
  button("仅运行一批").fire("click");
  await tick(); await tick();
  assert.deepEqual(operations.slice(1),[["recover_checkpoint","r1"],["run_next_wave","r2"]]);
});

test("a saved unconfirmed write cannot show a resume action while waiting for the node graph",async t=>{
  const {root,box}=mount(t),pending=Promise.withResolvers();
  const wf={id:"wf",status:"blocked",unsettledNodes:{publish:{state:"effect_unknown"}}};
  const request=async(_,{args})=>args.action==="workflows-list"?{workflows:[wf]}:pending.promise;
  root.render(h(InlineWorkflowsPanel,{project:{id:"p"},request,writable:true}));
  await tick();
  assert.doesNotMatch(box.textContent,/运行就绪步骤/);
  assert.match(box.textContent,/确认不会重复/);
  pending.resolve({nodes:[{id:"publish",status:"effect_unknown"}],edges:[]});
  await tick();
  assert.doesNotMatch(box.textContent,/运行就绪步骤/);
});

test("unconfirmed results require review before an explicit requeue", async t=>{
  const {root,box}=mount(t), operations=[];
  const nodes=[{id:"done",status:"done"},{id:"pending",status:"effect_unknown"}];
  root.render(h(DagTopologyGraph,{topology:{nodes,edges:[]},workflowRevision:"rev1",writable:true,onNodeAction:(...args)=>operations.push(args)}));
  await tick();
  const button=text=>box.all().find(el=>el.tagName==="BUTTON" && el.textContent===text);
  assert.equal(button("重试"),undefined);
  assert.deepEqual(operations,[]);
  button("核对后重新排队").fire("click");
  assert.deepEqual(operations,[["pending","requeue_reviewed",{executeNow:false,workflowRevision:"rev1"}]]);
});

test("interrupted write shows one actionable message and one label per node", async t=>{
  const {root,box}=mount(t);
  const topology={workflowId:"wf",nodes:[{id:"sample",title:"sample",status:"effect_unknown",writeScope:["*"]}],edges:[]};
  let status="running";
  const request=async(_,{args})=>{
    if(args.action==="workflows-list")return {workflows:[{id:"wf",status,workflowRevision:"a".repeat(64)}]};
    if(args.action==="workflow-node"){
      status="blocked";
      return {ok:true,recovery:{state:"review",restored:["read"]},topology};
    }
    return topology;
  };
  root.render(h(InlineWorkflowsPanel,{project:{id:"p"},session:{id:"c"},request,writable:true}));
  await tick(); await tick();
  assert.match(box.textContent,/已自动恢复 1 个步骤/);
  assert.match(box.textContent,/确认不会重复/);
  assert.doesNotMatch(box.textContent,/sample · sample|writeScope|独立写盘|没有自动重跑/);
  assert.match(box.textContent,/写入范围：整个项目/);
  assert.doesNotMatch(box.textContent,/运行就绪步骤/);
});

for (const writable of [true,false]) {
  test("Reopen interrupted workflow, writable="+writable, async t=>{
    const {root,box}=mount(t), operations=[];
    let status="running";
    const request=async(_,{args})=>{
      if(args.action==="workflows-list")return {workflows:[{id:"wf",status,workflowRevision:"a".repeat(64)}]};
      if(args.action==="workflow-node"){
        operations.push(args);
        status="complete";
        return {ok:true,recovery:{state:"complete",restored:["first"]},topology:{workflowId:"wf",status,nodes:[],edges:[]}};
      }
      return {workflowId:"wf",status,nodes:[],edges:[]};
    };
    root.render(h(InlineWorkflowsPanel,{project:{id:"p"},session:{id:"c"},request,writable}));
    await tick(); await tick();
    assert.deepEqual(operations.map(op=>op.nodeOp),writable?["recover_checkpoint"]:[]);
    if(writable){
      assert.equal(operations[0].workflowRevision,"a".repeat(64));
      assert.match(box.textContent,/已自动恢复 1 个步骤/);
      assert.doesNotMatch(box.textContent,/运行就绪步骤/);
    }
  });
}

for (const [status, writable, hasCompletedOutputs, warn] of [
  ["ready", true, true, true],
  ["blocked", true, false, false],
  ["ready", false, true, false],
  ["complete", true, true, false],
]) {
  test(`DAG resume notice status=${status} writable=${writable} outputs=${hasCompletedOutputs}`, async t => {
    const { root, box } = mount(t);
    const workflow = { id: "wf", status, hasCompletedOutputs };
    const actions = [];
    const request = async (_, { args }) => {
      if (args.action === "workflow-node") actions.push(args.nodeOp);
      return args.action === "workflows-list" ? { workflows: [workflow] } : null;
    };
    root.render(h(InlineWorkflowsPanel, { project: { id: "p" }, request, writable }));
    await tick();
    const button = box.all().find(el => el.tagName === "BUTTON" && el.textContent.includes("运行就绪步骤"));
    assert.equal(Boolean(button), writable && status !== "complete");
    assert.equal(box.textContent.includes("覆盖手动修改"), warn);
    assert.deepEqual(actions, []);
    if (button) {
      button.fire("click");
      await tick();
      assert.deepEqual(actions, ["resume_workflow"]);
    }
  });
}
