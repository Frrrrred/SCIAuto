import assert from "node:assert/strict";
import test from "node:test";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";

const [{InlineWorkflowsPanel}]=await loadShell("../ui/dag-workflow.js");
const sample={id:"sample",title:"样本筛选",language:"python",code:"if a < b:\n    print('🧪')\n",
  inputs:["raw/input.csv","settings.toml"],outputs:["results/summary.tsv"],checkpointId:"screening",environment:"local",retries:2};
const plot={id:"plot",title:"绘图",language:"r",code:"print(1)",inputs:[],outputs:["chart.pdf"],
  checkpointId:"scatter",environment:"sandbox",retries:0};
const first={workflowRevision:"v1",reviewId:"1".repeat(32),nodes:[sample,plot]};
const second={workflowRevision:"v2",reviewId:"2".repeat(32),nodes:[{...plot,retries:1}]};
const review=programReview=>({ok:false,programReview});
const settle=async()=>{await tick();await tick();};

test("the review distinguishes the configured project sandbox and actual timeout",async t=>{
  const execution={transport:"project_rpc",timeoutSec:600,requestedSec:1200,identity:"5".repeat(64)};
  const v=await lab(t,()=>review({...first,nodes:[{...plot,execution}]}));
  await v.click("运行就绪步骤");
  const text=v.find("aria-label","本批次脚本确认").textContent;
  assert.match(text,/项目沙箱/);
  assert.match(text,/600 秒/);
  assert.match(text,/1200 秒/);
  assert.match(text,/选择性重算/);
});

async function lab(t,reply,initialNodes=[]){
  const v=mount(t),ops=[];
  const wf={id:"study",workflowRevision:"v1",pendingNodes:["sample","plot"],totalCount:2,doneCount:0,status:"ready"};
  const request=async(op,{args,project})=>{
    assert.equal(project,"p");assert.equal(args.chat,"c");
    if(args.action==="workflows-list")return {workflows:[{...wf},{id:"other"}]};
    if(args.action==="workflow-topology")return {workflowRevision:wf.workflowRevision,workflowId:args.workflowId,
      nodes:wf.workflowRevision==="v1"?initialNodes:[],edges:[]};
    if(args.action==="workflow-node"){ops.push(args);return reply(ops.length,wf);}
    throw Error(args.action);
  };
  async function draw(writable=true){
    v.root.render(h(InlineWorkflowsPanel,{project:{id:"p"},session:{id:"c"},writable,request}));
    await settle();
  }
  const button=text=>v.box.all().find(el=>el.tagName==="BUTTON"&&el.textContent.includes(text));
  const click=async text=>{assert.ok(button(text),text);button(text).fire("click");await settle();};
  await draw();
  return {...v,button,click,draw,ops};
}

for(const action of ["确认运行脚本","取消"]){
  test("a committed gate opens the next script review without replaying the gate or overrides: "+action,async t=>{
    const v=await lab(t,(n,wf)=>{
      if(n>1)return {ok:true};
      wf.workflowRevision="v2";
      return review({...second,continuation:"resume_workflow"});
    },[{id:"gate",title:"核对输入",status:"awaiting_human_gate"}]);
    await v.click("微调节点参数");
    for(const [name,value] of [["断点放行批注 gate","仅本次放行"],["覆盖节点参数 gate",'{"seed":42}']]){
      const input=v.find("aria-label",name);
      input.value=value;input.fire("input");await settle();
    }
    await v.click("批准放行并继续执行");
    assert.deepEqual(v.ops,[{action:"workflow-node",workflowId:"study",chat:"c",node:"gate",nodeOp:"approve_gate",
      steeringNote:"仅本次放行",overrideArgs:{seed:42},executeNow:true}]);
    assert.ok(v.find("data-review-script","plot"));
    await v.click(action);
    assert.deepEqual(v.ops.slice(1),action==="取消"?[]:[{action:"workflow-node",workflowId:"study",chat:"c",
      node:"",nodeOp:"resume_workflow",workflowRevision:"v2",
      programApproval:{reviewId:second.reviewId,workflowRevision:"v2",nodes:["plot"]}}]);
    assert.ok(!v.button("批准放行并继续执行"));
  });
}

test("a gate must never accept an arbitrary continuation",async t=>{
  const v=await lab(t,()=>review({...second,continuation:"approve_gate"}),
    [{id:"gate",title:"核对输入",status:"awaiting_human_gate"}]);
  await v.click("批准放行并继续执行");
  assert.ok(!v.button("确认运行脚本"));
  assert.ok(v.find("role","alert"));
  assert.equal(v.ops.length,1);
});

for(const [label,nodeOp] of [["运行就绪步骤","resume_workflow"],["仅运行一批","run_next_wave"]]){
  test("a one-time review displays every script before "+nodeOp+" and consumes only that approval",async t=>{
    const job=Promise.withResolvers(),v=await lab(t,n=>n===1?review(first):job.promise);
    await v.click(label);
    const panel=v.find("aria-label","本批次脚本确认");
    assert.ok(panel);
    assert.match(panel.textContent,/仅.*当前.*批次/);
    assert.match(panel.textContent,/样本筛选.*Python.*本机.*screening.*raw\/input.csv.*settings.toml.*results\/summary.tsv/s);
    assert.match(panel.textContent,/脚本请求重试.*批次已保存.*最多自动重启 2 次.*副作用/s);
    assert.match(panel.textContent,/绘图.*R.*沙箱.*scatter.*chart.pdf.*不自动重启/s);
    const codes=panel.all().filter(n=>n.tagName==="PRE");
    assert.deepEqual(codes.map(n=>n.textContent),[sample.code,plot.code]);
    const base={action:"workflow-node",workflowId:"study",chat:"c",node:"",nodeOp,workflowRevision:"v1"};
    assert.deepEqual(v.ops,[base]);
    const confirm=v.button("确认运行脚本");
    confirm.fire("click");confirm.fire("click");await settle();
    assert.deepEqual(v.ops,[base,{...base,programApproval:{reviewId:first.reviewId,workflowRevision:"v1",nodes:["sample","plot"]}}]);
    assert.ok(!v.button("确认运行脚本"));
    job.resolve({ok:true});await settle();
    await v.click(label);
    assert.deepEqual(v.ops.at(-1),base);
  });
}

test("an interrupted batch resumes only when its own checkbox was explicitly selected",async t=>{
  const nodes=[{...sample,canRecoverInterrupted:true},plot];
  const v=await lab(t,n=>n===1?review({...first,nodes}):{ok:true});
  await v.click("仅运行一批");
  assert.ok(!v.find("aria-label","中断后自动续算 plot"));
  const option=v.find("aria-label","中断后自动续算 sample");
  assert.ok(option);
  assert.ok(!option.checked);
  option.checked=true;
  option.fire(option.events.input?"input":"change");await settle();
  await v.click("确认运行脚本");
  assert.deepEqual(v.ops[1].programApproval.recoverInterrupted,["sample"]);
});

for(const drop of ["取消","切换流程","只读"]){
  test("a review expires on "+drop,async t=>{
    const v=await lab(t,()=>review(first));
    await v.click("运行就绪步骤");
    const old=v.button("确认运行脚本");
    assert.ok(old);
    const queued=old.events.click;
    if(drop==="取消")await v.click("取消");
    if(drop==="只读"){await v.draw(false);await v.draw(true);}
    if(drop==="切换流程"){
      for(const id of ["other","study"]){
        const select=v.find("aria-label","选择实验工作流");
        select.value=id;select.fire("change");await settle();
      }
    }
    queued({target:old});await settle();
    assert.equal(v.ops.length,1);
    assert.doesNotMatch(v.box.textContent,/确认运行脚本|screening/);
  });
}

test("the next batch requires a fresh review and revision, never carrying the previous approval",async t=>{
  const v=await lab(t,(n,wf)=>{
    if(n===1)return review(first);
    if(n===2){Object.assign(wf,{workflowRevision:"v2",doneCount:1});return review(second);}
    return {ok:true};
  });
  await v.click("运行就绪步骤");
  await v.click("确认运行脚本");
  assert.equal(v.ops.length,2);
  assert.match(v.box.textContent,/已完成 1\/2 个节点.*最多自动重启 1 次/s);
  assert.doesNotMatch(v.box.textContent,/screening/);
  await v.click("确认运行脚本");
  assert.equal(v.ops[2].workflowRevision,"v2");
  assert.deepEqual(v.ops[2].programApproval,{reviewId:second.reviewId,workflowRevision:"v2",nodes:["plot"]});
});

test("a stale or incomplete script response cannot grant approval",async t=>{
  const replies=[second,{...first,nodes:[]},{...first,nodes:[sample,sample]},{...first,reviewId:"bad"},{...first,reviewId:[first.reviewId]},
    {...first,workflowRevision:""},{...first,nodes:[null]},{...first,nodes:null},
    ...[{retries:3},{environment:"unknown"},{code:""},{inputs:null},{outputs:[123]},{language:"ruby"},
      {checkpointId:null},{id:""}].map(p=>({...first,nodes:[{...sample,...p}]}))];
  const v=await lab(t,n=>review(replies[n-1]));
  for(const _ of replies){
    await v.click("运行就绪步骤");
    assert.ok(!v.button("确认运行脚本"));
    assert.ok(v.find("role","alert"));
  }
  assert.ok(v.ops.every(args=>!args.programApproval));
});

test("a replacement review at the same revision must be approved separately",async t=>{
  const replacement={...first,reviewId:"3".repeat(32),nodes:[{...sample,title:"",checkpointId:"",code:"x",outputs:[]}]};
  const v=await lab(t,n=>n===1?review(first):n===2?review(replacement):{ok:true});
  await v.click("运行就绪步骤");
  await v.click("确认运行脚本");
  assert.equal(v.ops.length,2);
  assert.ok(v.find("data-review-script","sample"));
  assert.equal(v.box.all().find(n=>n.tagName==="PRE").textContent,"x");
  assert.match(v.box.textContent,/输出文件　未声明/);
  assert.doesNotMatch(v.box.textContent,/screening|scatter/);
  await v.click("确认运行脚本");
  assert.deepEqual(v.ops[2].programApproval,{reviewId:replacement.reviewId,workflowRevision:"v1",nodes:["sample"]});
});

test("reviewing a script temporarily hides editing controls without losing unsaved node changes",async t=>{
  const v=await lab(t,()=>review(first));
  await v.click("新增节点");
  const field=v.find("aria-label","节点标题");
  field.value="草稿";
  field.fire("input");await settle();
  await v.click("运行就绪步骤");
  assert.ok(!v.button("保存节点"));
  await v.click("取消");
  assert.equal(v.find("aria-label","节点标题").value,"草稿");
});
