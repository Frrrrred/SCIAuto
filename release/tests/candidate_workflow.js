// Runs against the unmodified packaged workbench. Drive real controls, never replace requests.
(() => {
  "use strict";
  const {stage,chat,scripts}=/*INPUT*/null;
  let sha=null;
  const q=selector=>document.querySelector(selector);
  const action=name=>q('[data-experiment-action="'+name+'"]');
  const field=name=>q('[aria-label="'+name+'"]');
  const history=()=>q('[data-experiment-history="true"]');
  const select=()=>field("选择实验工作流");
  const steps=[];
  let phase="startup";
  function check(ok,message) {
    if (!ok) throw new Error(message);
  }
  async function until(label,test) {
    phase=label;
    const start=performance.now();
    while (performance.now()-start<22500) {
      const value=test();
      if (value) return value;
      await new Promise(resolve=>setTimeout(resolve,60));
    }
    throw new Error("timeout");
  }
  async function click(name,get=()=>action(name)) {
    const el=await until(name,()=>get() && !get().disabled && get());
    el.scrollIntoView({block:"center"});
    el.click();
    steps.push(name);
  }
  async function snap(name,el) {
    await document.fonts.ready;
    el.scrollIntoView({block:"center",inline:"nearest"});
    await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
    check(el.scrollWidth<=el.clientWidth+1,"overflow");
    window.__c41={capture:name};
    await until("capture "+name,()=>window.__c41.captured===name);
  }
  async function enter() {
    await until("project",()=>q('[data-task-pill="'+chat+'"][data-active="true"]'));
    await click("lab",()=>q('[data-workspace-nav="/lab"]'));
    await until("loaded",select);
  }
  async function execute(name) {
    await click("run-"+name,()=>Array.from(q("[data-inline-dag-panel]").querySelectorAll("button"))
      .find(n=>n.textContent.includes("运行就绪步骤")));
    const confirmation=await until("review "+name,()=>field("本批次脚本确认"));
    const source=confirmation.querySelectorAll("[data-review-script] pre");
    check(source.length===1 && source[0].textContent===scripts[name],"different source");
    check(confirmation.textContent.includes(name+".json") && confirmation.textContent.includes("cases.json"),
      "different scope");
    await snap(name,confirmation);
    await click("approve-"+name,()=>confirmation.querySelector("[data-confirm-program]"));
    await until("completed "+name,()=>select()?.textContent.includes("(2/2)"));
  }
  async function record(name,label) {
    if (select().dataset.value!==name) {
      await click("choose",select);
      await click(name,()=>q('[role=option][data-option-value="'+name+'"]'));
      await until("selected",()=>select()?.dataset.value===name);
    }
    await execute(name);
    if (!history()) await click("open");
    const el=await until("label",()=>field("实验版本说明"));
    el.value=label;
    el.dispatchEvent(new Event("input",{bubbles:true}));
    await until("ready",()=>action("record") && !action("record").disabled);
    await click("record");
    await until("saved "+name,()=>history()?.innerText.includes("已记录实验版本") &&
      field("实验基准版本")?.textContent.includes(label));
  }
  async function compare() {
    await click("compare");
    const el=await until("compared",()=>q('[data-experiment-comparison="true"]'));
    check(/threshold.*3.*2/.test(el.textContent),"parameters");
    check(/accuracy.*75.*100.*差值 25/.test(el.textContent),"metrics");
    await snap("compare",el);
  }
  async function reference() {
    await click("verify");
    const el=await until("current",()=>q('[data-experiment-check="verified"]'));
    check(el.textContent.includes("accuracy"),"verified accuracy");
    await click("reuse");
    const ref=await until("reference",()=>q('[data-experiment-reference="true"]'));
    const id=field("实验基准版本").dataset.value;
    check(/^[0-9a-f]{64}$/.test(id) && ref.value.includes(id),"identity");
    sha=ref.value.match(/"variant_run\.json"\s+SHA-256 ([0-9a-f]{64})/)?.[1];
    check(sha,"output");
    await snap("reference",ref.parentElement);
  }
  async function changed() {
    await click("verify");
    const el=await until("changed",()=>q('[data-experiment-check="changed"]'));
    check(el.textContent.includes("cases.json"),"missing input");
    for (const id of ["reuse","create"]) check(!action(id) || action(id).disabled,"unsafe control");
    check(!q("[data-experiment-reference]"),"stale reference");
    await snap("blocked",el);
  }
  async function run() {
    await enter();
    if (stage==="record") {
      await record("base_run","阈值二");
      await record("variant_run","阈值三");
    } else await click("open");
    await until("both versions",()=>field("实验基准版本")?.textContent.includes("阈值三") &&
      field("实验对照版本")?.textContent.includes("阈值二"));
    if (stage==="blocked") await changed();
    else {
      await compare();
      await reference();
    }
    if (stage==="record") {
      await click("create");
      await until("draft",()=>/^wf_[0-9a-f]{32}$/.test(select()?.dataset.value) &&
        /待审.*未执行/.test(document.body.textContent));
      await snap("draft",q("[data-inline-dag-panel]"));
    }
    const rail=field("科研工程与工作空间导航").offsetWidth;
    window.__c41={done:true,result:{stage,rail,steps,sha}};
  }
  window.__c41={};
  run().catch(()=>{ window.__c41={error:"Failed stage "+stage+" at "+phase}; });
})();
