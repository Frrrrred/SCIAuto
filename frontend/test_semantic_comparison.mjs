import assert from "node:assert/strict";
import test from "node:test";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";

const [{SemanticComparison}]=await loadShell("../ui/semantic-comparison.js");
const path="report.csv";
const fields={status:"fields",path,keys:null,columns:["id","arm","visit","value"],
  addedColumns:["newField"],removedColumns:["oldField"],beforeSha256:"a".repeat(64),afterSha256:"b".repeat(64)};
const keys={id:"id",group:"arm",time:"visit"};
const result={...fields,keys,status:"compared",beforeRows:4,afterRows:4,matchedRows:3,movedRows:2,
  addedRows:1,removedRows:1,changedRows:1,changedCells:1,comparedColumns:1,truncated:false,
  added:[{key:["S4","A","2"],row:4}],removed:[{key:["S5","B","3"],row:1}],
  changes:[{key:["001","A","1"],column:"value",beforeRow:2,afterRow:3,before:"9",after:"6",delta:"-3"}]};

const ready=async()=>{await tick();await tick();};
async function setup(t,query=arg=>arg?result:fields,control,manage){
  const {box,root,find}=mount(t),calls=[];
  const draw=async(name=path,busy=false)=>{
    root.render(h(SemanticComparison,{table:{path:name},query:(arg,temporary)=>{calls.push(temporary?[arg,temporary]:arg);return Promise.resolve(query(arg,temporary));},busy,control,manage}));
    await ready();
  };
  const button=name=>box.all().find(el=>el.tagName==="BUTTON" && el.textContent===name);
  const click=async name=>{const el=button(name);assert.ok(el,name);el.fire("click");await ready();};
  const choose=async(label,value)=>{
    const pick=find("aria-label",label);
    assert.ok(pick,label);
    pick.fire("click");await ready();
    const option=find("data-option-value",value);
    assert.ok(option,value);
    option.fire("click");await ready();
  };
  const select=async()=>{
    await choose("样本 ID","id");
    await choose("分组","arm");
    await choose("时间点","visit");
  };
  await draw();
  return {draw,box,calls,button,click,select,choose};
}

test("requests only verified columns first, then compares explicitly selected roles and examples",async t=>{
  const ui=await setup(t);
  assert.deepEqual(ui.calls,[]);
  await ui.click("按样本对齐");
  assert.deepEqual(ui.calls,[null]);
  await ui.click("核对样本差异");
  assert.deepEqual(ui.calls,[null]);
  await ui.select();
  const run=ui.button("核对样本差异");
  run.fire("click");run.fire("click");await ready();
  assert.deepEqual(ui.calls,[null,keys]);
  for(const text of ["匹配 3","位置变化 2","新增 1","移除 1","001","S4","S5","-3","oldField","newField"])
    assert.ok(ui.box.textContent.includes(text),text);
  await ui.choose("分组","");
  assert.ok(!ui.box.textContent.includes("001"));
});

test("temporary indexing is selected for one comparison and defaults back to memory",async t=>{
  const ui=await setup(t,(arg,temp)=>arg?(temp?{...result,indexMode:"temporary"}:result):fields);
  await ui.click("按样本对齐");await ui.select();
  await ui.click("使用临时索引");
  await ui.click("核对样本差异");
  assert.deepEqual(ui.calls.at(-1),[keys,true]);
  assert.match(ui.box.textContent,/临时索引已关闭/);
  await ui.click("关闭对齐");await ui.click("按样本对齐");await ui.select();
  await ui.click("核对样本差异");assert.deepEqual(ui.calls.at(-1),keys);
});

test("shows full row counts for large reordered tables alongside difference examples",async t=>{
  const many={...result,beforeRows:1000000,afterRows:1000000,matchedRows:999999,movedRows:999999};
  const ui=await setup(t,arg=>arg?many:fields);
  await ui.click("按样本对齐");await ui.select();await ui.click("核对样本差异");
  assert.match(ui.box.textContent,/旧表 1,000,000 条.*新表 1,000,000 条/);
  assert.match(ui.box.textContent,/匹配 999,999/);
});

test("an interrupted request cannot deliver results to another table",async t=>{
  const waiting=Promise.withResolvers();
  const ui=await setup(t,arg=>arg?waiting.promise:fields);
  await ui.click("按样本对齐");await ui.select();await ui.click("核对样本差异");
  await ui.draw("other.tsv");
  waiting.resolve(result);await ready();
  assert.ok(!ui.box.textContent.includes("001"));
  assert.ok(ui.button("按样本对齐"));
});

test("missing or duplicate observations return no speculative counts and preserve selection",async t=>{
  const ui=await setup(t,arg=>arg?{path,status:"blocked",notice:"旧表第 1、2 条数据的匹配键重复。"}:fields);
  await ui.click("按样本对齐");await ui.choose("样本 ID","id");
  await ui.click("核对样本差异");
  assert.deepEqual(ui.calls,[null,{id:"id"}]);
  assert.match(ui.box.textContent,/匹配键重复/);
  assert.doesNotMatch(ui.box.textContent,/匹配 \d/);
  assert.ok(ui.button("核对样本差异"));
});

test("mismatched paths, summaries, source digests or roles are rejected",async t=>{
  for(const invalid of [{path:"wrong.csv"},{matchedRows:5},{beforeSha256:"e".repeat(64)},{keys:{id:"id"}},
                        {changes:null},{changedCells:0},{changedCells:2},{comparedColumns:0},{added:[{row:50,key:["A","B","2"]}]},
                        {changes:[{...result.changes[0],column:"id"}]},{changes:[{...result.changes[0],beforeRow:0}]}]){
    const ui=await setup(t,arg=>arg?{...result,...invalid}:fields);
    await ui.click("按样本对齐");await ui.select();await ui.click("核对样本差异");
    assert.doesNotMatch(ui.box.textContent,/001/);
    assert.match(ui.box.textContent,/重新核对/);
  }
});

test("closing before field lookup completes does not reopen the panel",async t=>{
  const delayed=Promise.withResolvers();
  const ui=await setup(t,()=>delayed.promise);
  await ui.click("按样本对齐");await ui.click("关闭对齐");
  delayed.resolve(fields);await ready();
  assert.ok(ui.button("按样本对齐"));
  assert.ok(!ui.button("核对样本差异"));
  await ui.draw("other.dat");
  assert.equal(ui.box.textContent,"");
});

const point={id:"c".repeat(32),stage:"indexing",rows:1024,keys,temporaryIndex:false};
const saved={...fields,canTrack:true,checkpoint:point};

const slotId="d".repeat(32);
const recovery={id:slotId,keys,stage:"matching",temporaryIndex:true,rows:1024,remainingMs:86400000};
const local={...fields,canTrack:true,canSaveCheckpoint:true,slotId,recovery};

test("an interrupted tracked comparison refreshes metadata before another run",async t=>{
  let reads=0;
  const ui=await setup(t,arg=>{
    if(arg)throw Error("连接中断");
    return ++reads===1?{...fields,canTrack:true}:saved;
  });
  await ui.click("按样本对齐");await ui.select();await ui.click("核对样本差异");
  assert.match(ui.box.textContent,/连接中断/);
  assert.ok(!ui.button("核对样本差异") && ui.button("刷新进度"));
  await ui.click("刷新进度");
  assert.ok(ui.button("继续核对"));
  assert.deepEqual(ui.calls,[null,keys,null]);
});

test("a local resume identifies index rebuilding and never silently retries a failed read",async t=>{
  const pending=Promise.withResolvers();
  const ui=await setup(t,arg=>arg?pending.promise:local);
  await ui.click("按样本对齐");await ui.click("从本地恢复");
  assert.match(ui.box.textContent,/正在从本地恢复.*重建索引/);
  pending.reject(Error("恢复记录已变化"));await ready();
  assert.match(ui.box.textContent,/恢复记录已变化/);
  assert.ok(!ui.button("从本地恢复") && !ui.button("核对样本差异"));
  await ui.click("刷新进度");
  assert.deepEqual(ui.calls,[null,[keys,true],null]);
  assert.ok(ui.button("从本地恢复"));
});

test("an uncertain local write survives collapse and can only be checked, never repeated",async t=>{
  const pending=Promise.withResolvers();
  let writes=0,removed=false;
  const ui=await setup(t,()=>removed?fields:local,null,()=>{writes++;return pending.promise;});
  await ui.click("按样本对齐");await ui.click("清除本地记录");await ui.click("确认清除");
  await ui.click("收起核对");
  removed=true;pending.reject(Error("未收到回执"));await ready();
  await ui.click("查看核对提示");
  assert.match(ui.box.textContent,/清除结果待核实.*未收到回执/);
  assert.ok(!ui.button("清除本地记录"));
  await ui.click("刷新进度");
  assert.equal(writes,1);
  assert.deepEqual(ui.calls,[null,null]);
  assert.ok(!ui.button("从本地恢复"));
});

test("local recovery expires without running anything or disabling an independent comparison",async t=>{
  const ui=await setup(t,arg=>arg?result:{...local,recovery:{...recovery,remainingMs:150}});
  await ui.click("按样本对齐");
  assert.ok(ui.button("从本地恢复"));
  assert.match(ui.box.textContent,/重建索引.*复核.*配对.*数值/);
  assert.match(ui.box.textContent,/1,024.*样本 ID.*分组.*时间点/);
  assert.ok(!ui.button("清除本地记录"));
  await tick(200);await ready();
  assert.ok(!ui.button("从本地恢复"));
  assert.match(ui.box.textContent,/本地记录已过期/);
  assert.deepEqual(ui.calls,[null]);
  await ui.select();await ui.click("核对样本差异");
  assert.match(ui.box.textContent,/匹配 3/);
  assert.deepEqual(ui.calls,[null,keys]);
});

test("unverified local metadata never blocks a fresh comparison or enables restoration",async t=>{
  for(const bad of [{id:"1".repeat(32)},{stage:"indexing"},{temporaryIndex:false},{rows:4194305},
      {keys:{id:"missing"}},{remainingMs:86400001},{remainingMs:"1"}]){
    const ui=await setup(t,()=>({...local,recovery:{...recovery,...bad}}));
    await ui.click("按样本对齐");
    assert.ok(!ui.button("从本地恢复"));
    assert.ok(ui.button("核对样本差异"));
  }
});

test("the local save option needs both flags, a temporary matching index and a bounded row count",async t=>{
  const valid={...point,stage:"matching",temporaryIndex:true,savable:true};
  for(const patch of [{canSaveCheckpoint:false},{slotId:"invalid"},...[{savable:false},{stage:"indexing"},{rows:4194305},
      {temporaryIndex:false}].map(change=>({checkpoint:{...valid,...change}}))]){
    const ui=await setup(t,()=>({...saved,canSaveCheckpoint:true,checkpoint:valid,...patch}),null,assert.fail);
    await ui.click("按样本对齐");
    assert.ok(ui.button("继续核对"));
    assert.ok(!ui.button("保存本地进度") && !ui.button("替换本地记录"));
  }
});

test("a returned pause offers local saving only for a matching temporary index and ignores late writes",async t=>{
  const pending=Promise.withResolvers(),writes=[];
  const paused={...saved,status:"paused",canSaveCheckpoint:true,checkpoint:{...point,stage:"matching",temporaryIndex:true,savable:true}};
  const ui=await setup(t,arg=>arg?paused:{...fields,canTrack:true},null,args=>{writes.push(args);return pending.promise;});
  await ui.click("按样本对齐");await ui.select();await ui.click("使用临时索引");await ui.click("核对样本差异");
  await ui.click("保存本地进度");
  assert.equal(writes.length,0);
  const yes=ui.button("确认保存");
  yes.fire("click");yes.fire("click");await ready();
  assert.equal(writes.length,1);
  await ui.draw("other.csv");
  pending.resolve(slotId);await ready();
  assert.deepEqual(ui.calls,[null,[keys,true]]);
  assert.ok(ui.button("按样本对齐"));
});

test("collapsing a running comparison keeps its single request and eventual result",async t=>{
  const work=Promise.withResolvers();
  const ui=await setup(t,arg=>arg?work.promise:{...fields,canTrack:true},()=>null);
  await ui.click("按样本对齐");await ui.select();await ui.click("核对样本差异");
  await ui.click("收起核对");
  assert.ok(ui.button("查看核对进度"));
  await ui.click("查看核对进度");
  await ui.click("收起核对");
  work.resolve(result);await ready();
  await ui.click("查看核对结果");
  assert.match(ui.box.textContent,/匹配 3/);
  assert.deepEqual(ui.calls,[null,keys]);
});

test("reopening a checkpoint uses the remaining server lifetime and expires without a replay",async t=>{
  let header={...saved,checkpointRemainingMs:1400};
  const ui=await setup(t,()=>header);
  await ui.click("按样本对齐");
  assert.match(ui.box.textContent,/剩余.*2 秒/);
  await tick(1500);await ready();
  assert.ok(!ui.button("继续核对") && !ui.button("放弃进度"));
  assert.match(ui.box.textContent,/已过期/);
  assert.deepEqual(ui.calls,[null]);
  header=fields;
  await ui.click("刷新进度");
  assert.ok(ui.button("核对样本差异"));
  assert.deepEqual(ui.calls,[null,null]);
});

test("invalid server lifetimes cannot enable resume",async t=>{
  for(const value of [-1,900001,NaN,"500"]){
    const ui=await setup(t,()=>({...saved,checkpointRemainingMs:value}));
    await ui.click("按样本对齐");
    assert.ok(!ui.button("继续核对"));
    assert.match(ui.box.textContent,/重新核对/);
  }
});

test("the occupied pause slot explains why cancel remains the only command",async t=>{
  const work=Promise.withResolvers();
  const ui=await setup(t,arg=>arg?work.promise:{...fields,canTrack:true},()=>({
    stage:"matching",rows:2048,cancelId:"a".repeat(32),stopping:false,canPause:false,pauseUnavailable:"occupied"
  }));
  await ui.click("按样本对齐");await ui.select();await ui.click("核对样本差异");
  for(let i=0;i<80&&!ui.button("取消核对");i++)await tick(15);
  assert.match(ui.box.textContent,/已有.*暂停/);
  assert.ok(ui.button("取消核对") && !ui.button("暂停核对"));
  work.resolve(result);await ready();
});

test("a reopened checkpoint shows its mapping and never silently restarts on expiry",async t=>{
  let live=true;
  const ui=await setup(t,arg=>{
    if(!arg)return live?saved:fields;
    live=false;
    throw Error("暂停进度已过期");
  });
  await ui.click("按样本对齐");
  assert.deepEqual(ui.calls,[null]);
  assert.match(ui.box.textContent,/旧表.*1,024/);
  for(const label of ["内存索引","样本 ID","分组","arm","visit","15 分钟"])assert.ok(ui.box.textContent.includes(label),label);
  assert.ok(!ui.button("核对样本差异"));
  await ui.click("继续核对");
  assert.match(ui.box.textContent,/进度已过期/);
  assert.deepEqual(ui.calls,[null,keys]);
  assert.ok(!ui.button("核对样本差异") && !ui.button("继续核对"));
  await ui.click("刷新进度");
  assert.deepEqual(ui.calls,[null,keys,null]);
  assert.ok(ui.button("核对样本差异"));
});

test("unverified checkpoints cannot be resumed or discarded",async t=>{
  for(const invalid of [{id:123},{id:"bad"},{stage:"finishing"},{rows:0},{rows:0.5},{keys:null},
      {keys:{id:"other"}},{keys:{id:"id",group:"id"}},{keys:{group:"id"}},{keys:{...keys,extra:"value"}},
      {temporaryIndex:1}]){
    const ui=await setup(t,()=>({...saved,checkpoint:{...point,...invalid}}));
    await ui.click("按样本对齐");
    assert.ok(!ui.button("继续核对") && !ui.button("放弃进度"));
    assert.match(ui.box.textContent,/重新核对/);
  }
});

test("a pause response must bind the submitted columns, keys and index mode",async t=>{
  const paused={...saved,status:"paused"};
  for(const invalid of [{beforeSha256:"f".repeat(64)},{columns:["id","arm","visit"]},{checkpoint:null},
      {checkpoint:{...point,keys:{id:"id"}}},{checkpoint:{...point,temporaryIndex:true}}]){
    const ui=await setup(t,arg=>arg?{...paused,...invalid}:{...fields,canTrack:true});
    await ui.click("按样本对齐");await ui.select();await ui.click("核对样本差异");
    assert.match(ui.box.textContent,/重新核对/);
    assert.ok(!ui.button("继续核对"));
  }
});

test("a finished comparison wins over a late pause reply",async t=>{
  const work=Promise.withResolvers(),signal=Promise.withResolvers();
  const progress={stage:"matching",rows:2,cancelId:"a".repeat(32),canPause:true,stopping:false};
  let requested=false;
  const ui=await setup(t,arg=>arg?work.promise:{...fields,canTrack:true},(id,intent)=>{
    if(!intent?.pauseId)return progress;
    requested=true;
    return signal.promise;
  });
  await ui.click("按样本对齐");await ui.select();await ui.click("核对样本差异");
  for(let i=0;i<100&&!ui.button("暂停核对");i++)await tick(15);
  await ui.click("暂停核对");
  assert.ok(requested);
  work.resolve(result);await ready();
  signal.resolve({...progress,pausing:true});await ready();
  assert.match(ui.box.textContent,/匹配 3/);
  assert.doesNotMatch(ui.box.textContent,/正在暂停|已暂停/);
  assert.ok(!ui.button("继续核对"));
});
