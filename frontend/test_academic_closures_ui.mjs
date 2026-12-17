import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";
import { checkedIntegrity } from "./tests/integrity_fixture.mjs";

const [{AcademicClosuresCard:Card}] = await loadShell("../ui/context-rail-ext.js");
async function panel(t, reply=()=>({}), writable=true) {
  const {root,box,find}=mount(t), calls=[], changes=[];
  const props={project:{id:"project"},session:{id:"chat"},writable,onMutated:()=>changes.push(1),
    request:async(op,packet,signal)=>{calls.push({...packet,signal});return reply(packet.args);}};
  const show=async updates=>{Object.assign(props,updates);root.render(h(Card,props));await tick();};
  await show();
  const button=text=>box.all().find(n=>n.tagName==="BUTTON" && n.textContent===text);
  const click=async text=>{button(text).fire("click");await tick();};
  const input=name=>find("aria-label",name);
  const set=async(name,value)=>{
    const el=input(name);el.value=value;
    el.fire(el.tagName==="BUTTON"?"change":"input");await tick();
  };
  return {button,click,set,input,box,changes,calls,show,run:()=>click("立即执行"),alert:()=>find("role","alert")};
}

const preview="a".repeat(64),sourceSha256="b".repeat(64);
const manuscript=args=>({ok:true,path:args.path,preview,sourceSha256,applied:args.apply,cleanedText:"new text"});

test("editing a response invalidates its authorization and receipt, even if the UI button is forced",async t=>{
  const ui=await panel(t,a=>({ok:true,markdown:a.comments,savedPath:a.apply?"out.md":null}));
  await ui.set("学术闭环主输入 rebuttal","old response");
  await ui.run();
  await ui.set("学术闭环主输入 rebuttal","fresh response");
  assert.doesNotMatch(ui.box.textContent,/old response/);
  await ui.click("保存回复草稿");
  assert.equal(ui.calls.length,1);
  await ui.run();await ui.click("保存回复草稿");await ui.click("保存回复草稿");
  assert.equal(ui.calls.length,3);
  assert.equal(ui.calls[2].args.comments,"fresh response");
  assert.equal(ui.changes.length,1);
});

test("late previews cannot cross tabs or chat scopes, drafts survive switching tabs",async t=>{
  const hold=Promise.withResolvers();
  const ui=await panel(t,()=>hold.promise);
  await ui.set("学术闭环主输入 rebuttal","draft");
  await ui.run();await ui.click("复现审计");
  hold.resolve({ok:true,markdown:"stale"});await tick();
  assert.doesNotMatch(ui.box.textContent,/stale/);
  assert.equal(ui.calls[0].signal.aborted,true);
  await ui.click("审稿回复");
  assert.equal(ui.input("学术闭环主输入 rebuttal").value,"draft");
  await ui.show({session:{id:"next"}});
  assert.equal(ui.input("学术闭环主输入 rebuttal").value,"");
  await ui.click("保存回复草稿");
  assert.equal(ui.calls.length,1);
});

test("blind commitments require a writable scope, an explicit ID and a prediction",async t=>{
  const ui=await panel(t,args=>({ok:true,commitmentId:args.commitmentId,payloadSha256:preview}),false);
  await ui.click("7类缺陷门禁");
  await ui.set("科研诚信核验子模式","blind-commit");
  await ui.set("学术闭环主输入 integrity-gate","prediction");
  await ui.set("引文键或预承诺标识","case-A");
  await ui.run();
  assert.equal(ui.calls.length,0);
  await ui.show({writable:true});
  await ui.set("引文键或预承诺标识","");await ui.run();
  assert.equal(ui.calls.length,0);
  await ui.set("引文键或预承诺标识","case-A");await ui.run();
  assert.equal(ui.calls[0].args.commitmentId,"case-A");
  assert.equal(ui.changes.length,1);
});

test("an unexamined statistical check never appears as a passed audit",async t=>{
  const ui=await panel(t,()=>({ok:true,assessment:"unchecked",checks:{split:"unchecked"},passed:true,findings:[]}));
  await ui.click("7类缺陷门禁");await ui.set("学术闭环主输入 integrity-gate","x = 1");await ui.run();
  assert.match(ui.box.textContent,/未检查|未核验/);
  assert.doesNotMatch(ui.box.textContent,/全部通过/);
});

test("the academic panel and manuscript workspace require the same parsing evidence",async t=>{
  let result = {assessment:"checked",passed:true,findings:[]};
  const ui = await panel(t,()=>({ok:true,...result}));
  await ui.click("7类缺陷门禁");await ui.set("学术闭环主输入 integrity-gate","def broken(");await ui.run();
  assert.doesNotMatch(ui.box.textContent,/检查通过/);
  assert.match(ui.box.textContent,/旧报告/);
  result = {...checkedIntegrity, inputStatus:{...checkedIntegrity.inputStatus,
    analysisCode:{state:"syntax_error",parser:"failed",line:4}}};
  await ui.run();
  assert.match(ui.box.textContent,/语法错误.*第 4 行/);
  result = checkedIntegrity;
  await ui.run();
  assert.match(ui.box.textContent,/静态检查通过/);
});

test("source claims require user evidence instead of invented citation keys and page numbers",async t=>{
  const ui=await panel(t,a=>({ok:true,citationKey:a.citationKey,locator:a.locator,status:"grounded"}));
  await ui.click("7类缺陷门禁");await ui.set("科研诚信核验子模式","claim-entailment");
  await ui.set("学术闭环主输入 integrity-gate","our claim");
  await ui.set("原文或笔记","source");
  await ui.run();
  assert.equal(ui.calls.length,0);
  await ui.set("稿件修订凭据","Fig. 7");await ui.set("引文键或预承诺标识","key");
  await ui.run();assert.equal(ui.calls[0].args.locator,"Fig. 7");
  assert.match(ui.box.textContent,/grounded/);
});

test("only the currently selected file can be applied, once, using the exact preview",async t=>{
  let wrong=true;
  const ui=await panel(t,a=>({...manuscript(a),path:wrong?"wrong.md":a.path}));
  await ui.click("清洗残留");await ui.set("目标文稿路径","article.md");
  await ui.click("生成预览对比");await ui.click("一键写回文稿");
  assert.equal(ui.calls.length,1);
  assert.ok(ui.alert());
  wrong=false;
  await ui.click("生成预览对比");
  const write=ui.button("一键写回文稿");
  write.fire("click");write.fire("click");await tick();
  assert.equal(ui.calls.length,3);
  assert.equal(ui.calls.at(-1).args.preview,preview);
  assert.equal(ui.changes.length,1);
});

test("unchanged manuscript emits no write notification and an invalid response is visible",async t=>{
  let bad=false;
  const ui=await panel(t,a=>bad?{ok:false,error:"failed"}:{...manuscript(a),applied:false,revisedText:"same"});
  await ui.click("学术润色");await ui.set("目标文稿路径","test.md");
  await ui.click("生成预览对比");await ui.click("一键写回文稿");
  assert.equal(ui.changes.length,0);
  assert.match(ui.box.textContent,/未改变|无变化|无需写入/);
  bad=true;await ui.click("生成预览对比");
  assert.match(ui.alert().textContent,/failed/);
});

test("calendar request uses the timezone, capacity and buffer actually shown, not backend defaults",async t=>{
  const ui=await panel(t,()=>({milestones:[],feasible:true}));
  await ui.click("截稿倒排");
  await ui.set("学术闭环主输入 submission-plan","2030-01-01");
  await ui.run();
  const args=ui.calls[0].args;
  assert.equal(args.timezone_name,ui.input("投稿截稿时区").value);
  assert.equal(args.capacity.default,Number(ui.input("每日有效科研工时").value));
  assert.equal(args.buffer_days,Number(ui.input("反馈缓冲天数").value));
  await ui.set("团队人数","0");await ui.run();assert.equal(ui.calls.length,1);
});

test("read-only blind verification distinguishes a match, mismatch and incomplete receipt",async t=>{
  let result;
  const ui=await panel(t,a=>({ok:true,commitmentId:a.commitmentId,...result}),false);
  await ui.click("7类缺陷门禁");await ui.set("科研诚信核验子模式","blind-verify");
  await ui.set("学术闭环主输入 integrity-gate","prediction");
  await ui.set("引文键或预承诺标识","../wrong");await ui.run();
  assert.equal(ui.calls.length,0);
  await ui.set("引文键或预承诺标识","测试_1");
  await ui.run();assert.ok(ui.alert());
  result={verified:false,expectedSha256:preview,actualSha256:sourceSha256};
  await ui.run();assert.match(ui.box.textContent,/预测不匹配/);
  result={verified:true,expectedSha256:preview,actualSha256:preview};
  await ui.run();assert.match(ui.box.textContent,/预测匹配/);
  assert.equal(ui.calls.at(-1).args.mode,"blind-verify");
  assert.equal(ui.changes.length,0);
});

test("live paper search items disclose partial coverage and reject unrelated queries",async t=>{
  let query="dataset";
  const ui=await panel(t,()=>({ok:true,query,items:[{title:"Dataset paper",doi:"10.1000/a"}],coverage:{status:"partial"}}));
  await ui.click("文献与DOI核验");await ui.set("学术闭环主输入 lit-verify","dataset");await ui.run();
  assert.match(ui.box.textContent,/Dataset paper/);assert.match(ui.box.textContent,/部分/);
  query="other";await ui.run();assert.ok(ui.alert());assert.doesNotMatch(ui.box.textContent,/Dataset paper/);
});

test("search reports actual sources and separates unknown coverage from a complete zero",async t=>{
  const ui=await panel(t,()=>({ok:true,query:"sample",items:[],sourcesQueried:["openalex","semantic_scholar"],
    coverage:{status:"unknown"}}));
  await ui.click("文献与DOI核验");await ui.set("学术闭环主输入 lit-verify","sample");await ui.run();
  assert.match(ui.box.textContent,/semantic_scholar/);
  assert.match(ui.box.textContent,/覆盖未知/);
  assert.doesNotMatch(ui.box.textContent,/未检索到文献|CrossRef/);
});

test("a mismatched DOI response cannot serve as a verified record",async t=>{
  let response={ok:true,verified:true,doi:"10.1000/other"};
  const ui=await panel(t,()=>response);
  await ui.click("文献与DOI核验");await ui.set("学术检索与核验模式","verify_doi_bibtex");
  await ui.set("学术闭环主输入 lit-verify","10.1000/fixture");await ui.run();
  assert.ok(ui.alert());assert.doesNotMatch(ui.box.textContent,/已核实/);
  response={ok:true,doi:"10.1000/fixture"};await ui.run();assert.ok(ui.alert());
  response={...response,verified:true};await ui.run();
  assert.match(ui.box.textContent,/已核实/);assert.equal(ui.alert(),undefined);
  response={...response,verified:false};await ui.run();assert.match(ui.box.textContent,/未核实/);
});

test("reproduction run evidence must be complete and publishing requires a matching seed",async t=>{
  const ui=await panel(t,a=>({ok:true,published:a.apply,seed:9,status:"prepared",plannedFiles:["a.txt"]}));
  await ui.click("复现审计");await ui.set("已结束步骤 ID","step1");await ui.run();
  assert.equal(ui.calls.length,0);
  await ui.set("已结束步骤 ID","");await ui.set("配置种子","9");await ui.run();
  assert.match(ui.box.textContent,/a.txt/);
  await ui.set("配置种子","11");await ui.run();await ui.click("导出复现包");
  assert.equal(ui.calls.length,2);assert.equal(ui.changes.length,0);
});

test("the quiz response must match the requested topic",async t=>{
  const ui=await panel(t,()=>({ok:true,topic:"other",steps:[{step:1,prompt:"stale"}]}));
  await ui.click("费曼测验");await ui.set("学术闭环主输入 feynman-quiz","SVD");await ui.run();
  assert.ok(ui.alert());assert.doesNotMatch(ui.box.textContent,/stale/);
});
