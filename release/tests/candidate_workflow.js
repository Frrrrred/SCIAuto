// Runs against the unmodified packaged workbench. Drive real controls, never replace requests.
(() => {
  "use strict";
  const {stage,chat,scripts,viewport,inspectDigests,inspectLineage,reviewDraft,variantCode,inspectSnapshot}=/*INPUT*/null;
  let sha=null,lineage,reuse,variant;
  const q=selector=>document.querySelector(selector);
  const action=name=>q('[data-experiment-action="'+name+'"]');
  const field=name=>q('[aria-label="'+name+'"]');
  const history=()=>q('[data-experiment-history="true"]');
  const select=()=>field("选择实验工作流");
  const steps=[],hitChecks=[],digests=[];
  const dimensions=()=>[innerWidth,innerHeight,devicePixelRatio];
  const frame=()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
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
  async function reachable(el,name) {
    el.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"});
    await frame();
    const box=el.getBoundingClientRect();
    check(!el.disabled && box.width>0 && box.height>0 &&
      el.contains(document.elementFromPoint(box.left+box.width/2,box.top+box.height/2)),
      "unreachable "+name);
  }
  async function click(name,get=()=>action(name)) {
    const el=await until(name,()=>get() && !get().disabled && get());
    if (viewport) {
      await reachable(el,name);
      hitChecks.push(name);
    } else el.scrollIntoView({block:"center"});
    el.click();
    steps.push(name);
  }
  async function snap(name,el) {
    await document.fonts.ready;
    el.scrollIntoView({block:"center",inline:"nearest"});
    await frame();
    check(el.scrollWidth<=el.clientWidth+1,"overflow");
    if (viewport) {
      check(dimensions().every((n,i)=>n===viewport[i]),"viewport");
      check(document.documentElement.scrollWidth<=innerWidth+1,"page width");
      check(field("科研工程与工作空间导航").offsetWidth===252,"rail width");
    }
    window.__c41={capture:name};
    await until("capture "+name,()=>window.__c41.captured===name);
  }
  async function enter() {
    await until("project",()=>q('[data-task-pill="'+chat+'"][data-active="true"]'));
    await click("lab",()=>q('[data-workspace-nav="/lab"]'));
    await until("loaded",select);
  }
  const runButton=()=>Array.from(q("[data-inline-dag-panel]").querySelectorAll("button"))
    .find(n=>n.textContent.includes("运行就绪步骤"));
  async function execute(name) {
    await click("run-"+name,runButton);
    const confirmation=await until("review "+name,()=>field("本批次脚本确认"));
    const source=confirmation.querySelectorAll("[data-review-script] pre");
    check(source.length===1 && source[0].textContent===scripts[name],"different source");
    check(confirmation.textContent.includes(name+".json") && confirmation.textContent.includes("cases.json"),
      "different scope");
    await snap(name,confirmation);
    await click("approve-"+name,()=>confirmation.querySelector("[data-confirm-program]"));
    await until("completed "+name,()=>select()?.textContent.includes("(2/2)"));
  }
  async function chooseWorkflow(name,step) {
    if (select().dataset.value!==name) {
      await click("choose",select);
      await click(step,()=>q('[role=option][data-option-value="'+name+'"]'));
      await until("selected",()=>select()?.dataset.value===name);
    }
  }
  async function record(name,label) {
    await chooseWorkflow(name,name);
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
    if (inspectDigests) await inspect(el);
    if (inspectLineage) await impact(el);
  }
  async function impact(el) {
    const panel=el.querySelector('details[data-experiment-impact="compared"]');
    const summary=panel?.querySelector("summary");
    check(summary?.innerText.includes("版本变更影响") && !panel.open,"impact initially closed");
    await click("impact-open",()=>summary);
    await until("impact expanded",()=>panel.open);
    for (const side of ["before","after"]) {
      const row=panel.querySelector('[data-impact-side="'+side+'"]');
      check(/直接变化.*evaluate.*verify.*潜在下游影响.*无/.test(row?.innerText),"wrong version impact");
    }
    await snap("impact",panel);
    await click("impact-close",()=>summary);
    await until("impact collapsed",()=>!panel.open);
  }
  async function inspect(el) {
    const details=el.querySelector('details[data-experiment-digests="true"]');
    check(details && !details.open,"collapsed digests");
    check(el.querySelector('[data-experiment-metric="true"]')?.textContent.includes("accuracy"),"metric row");
    await click("expand",()=>details.querySelector("summary"));
    await until("expanded",()=>details.open);
    const values=details.querySelectorAll('[data-experiment-digest="true"]');
    check(values.length>0,"missing hashes");
    for (const value of values) {
      const full=value.textContent.trim();
      const button=value.parentElement.querySelector('[data-experiment-action="copy-hash"]');
      check(/^[a-f0-9]{64}$/.test(full) && button,"full digest");
      check(value.getClientRects().length>0 && value.scrollWidth<=value.clientWidth+1,"hash clipped");
      digests.push([button.dataset.digestSide,full]);
      await reachable(button,"copy-hash"); // Confirm click target without writing the OS clipboard.
    }
    for (const path of ["base_run.json","variant_run.json"]) {
      const fields=Array.from(details.querySelectorAll('[data-experiment-field="true"]'));
      check(fields.some(f=>f.textContent.includes(path)),"full path");
    }
    check(el.scrollWidth<=el.clientWidth+1,"expanded overflow");
    await snap("digests",details);
    await click("collapse",()=>details.querySelector("summary"));
    await until("collapsed",()=>!details.open);
  }
  function lineageStatus(panel) {
    check(panel.isConnected && panel.open,"stale lineage");
    const evaluate=panel.querySelector('[data-lineage-node="evaluate"]');
    const verify=panel.querySelector('[data-lineage-node="verify"]');
    const parent=verify?.querySelector('[data-lineage-parent="evaluate"]');
    check(evaluate && parent && /步骤依赖.*文件传递.*variant_run\.json/.test(parent.innerText),"missing dependency");
    if (stage==="blocked") check(evaluate.innerText.includes("cases.json"),"wrong changed file");
    return {versionId:field("实验基准版本").dataset.value,status:panel.dataset.experimentLineage,
      states:[evaluate.dataset.lineageState,verify.dataset.lineageState]};
  }
  async function focusLineage(panel) {
    await click("focus-evaluate",()=>panel.querySelector('[data-lineage-focus="evaluate"]'));
    const selection=await until("selection",()=>panel.querySelector('[data-lineage-selection="evaluate"]'));
    check(selection.innerText.includes("verify"),"missing successor");
    if (stage==="blocked") check(selection.innerText.includes("variant_run.json"),"wrong affected output");
  }
  async function inspectLinks(panel) {
    check(!panel.querySelector("[data-lineage-links]"),"premature association");
    await click("links",()=>panel.querySelector('[data-experiment-action="links"]'));
    const links=await until("links result",()=>panel.querySelector("[data-lineage-links]"));
    check(panel.open && links.getClientRects().length>0,"links hidden");
    for (const name of ["图件","文稿","论断"]) {
      check(links.innerText.includes(name+" 0"),"unexpected links");
    }
    return links.dataset.lineageLinks;
  }
  async function metricHashes(panel) {
    const metric=panel.querySelector('details[data-lineage-metric="evaluate"]');
    check(metric && !metric.open,"metric details");
    await click("metric-open",()=>metric.querySelector("summary"));
    await until("metric expanded",()=>metric.open);
    const hashes={};
    for (const key of ["sample","split","datasetSha256","sourceSha256"]) {
      const el=metric.querySelector('[data-lineage-hash="'+key+'"]');
      const digest=el?.innerText.match(/[a-f0-9]{64}/g);
      check(digest?.length===1 && el.getClientRects().length>0 && el.scrollWidth<=el.clientWidth+1,"metric hash");
      hashes[key]=digest[0];
    }
    check(metric.scrollWidth<=metric.clientWidth+1,"metric overflow");
    return hashes;
  }
  async function evidence(el) {
    const panel=el.querySelector("details[data-experiment-lineage]");
    const summary=panel?.querySelector("summary");
    check(summary?.innerText.includes("证据与影响") && !panel.open,"lineage initially closed");
    await click("lineage-open",()=>summary);
    await until("lineage expanded",()=>panel.open);
    const verified=lineageStatus(panel);
    await focusLineage(panel);
    const links=await inspectLinks(panel);
    const afterLinks=lineageStatus(panel);
    await snap("lineage",panel);
    const hashes=await metricHashes(panel);
    lineage={...verified,afterLinks,links,hashes};
    await click("lineage-close",()=>summary);
    await until("lineage collapsed",()=>!panel.open);
    check(field("实验基准版本").dataset.value===verified.versionId,"version changed");
  }
  async function reference() {
    await click("verify");
    const el=await until("current",()=>q('[data-experiment-check="verified"]'));
    check(el.textContent.includes("accuracy"),"verified accuracy");
    if (inspectLineage) await evidence(el);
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
    if (inspectLineage) await evidence(el);
    for (const id of ["reuse","create"]) check(!action(id) || action(id).disabled,"unsafe control");
    check(!q("[data-experiment-reference]"),"stale reference");
    await snap("blocked",el);
  }
  function visibleHash(panel,key) {
    const item=panel.querySelector('[data-reuse-hash="'+key+'"]');
    check(item && item.getClientRects().length && /^[a-f0-9]{64}$/.test(item.innerText),"incomplete reuse hash");
    check(item.scrollWidth<=item.clientWidth+1,"reuse hash overflow");
    return item.innerText;
  }
  async function selectCandidate(versionId) {
    const panel=await until("auto candidates",()=>q('[data-experiment-reuse="candidates"]'));
    const button=panel.querySelector('[data-reuse-action="assess"][data-match="candidate"][data-version-id="'+versionId+'"]');
    check(button && !q("[data-reuse-reference]") && !q("[data-reuse-assessment]"),"wrong candidate");
    if (stage==="restored") await snap("candidates",panel);
    await click("reuse-assess",()=>button);
  }
  async function deniedDraft() {
    const review=await until("denied",()=>q('[data-reuse-assessment="changed"]'));
    check(!q("[data-reuse-reference]") && !q('[data-reuse-action="cite"]'),"unsafe citation");
    check(!q("[data-reuse-output]") && !q("[data-reuse-metric]") && !field("本批次脚本确认"),"unsafe evidence");
    await snap("denied",review.parentElement);
    return {draft:select().dataset.value,versionId:review.dataset.versionId,status:review.dataset.reuseAssessment};
  }
  async function assessDraft(versionId) {
    const review=await until("eligible",()=>q('[data-reuse-assessment="eligible"]'));
    check(review.dataset.versionId===versionId && !q("[data-reuse-reference]"),"wrong assessment");
    const output=review.querySelector('[data-reuse-output="variant_run.json"]');
    const source=output?.closest("details");
    check(source && !source.open,"original output details");
    await click("reuse-output",()=>source.querySelector("summary"));
    await until("original output",()=>source.open);
    check(source.innerText.includes(versionId),"wrong output version");
    const outputSha256=visibleHash(output,"sha256");
    const sourceWorkflowRevision=visibleHash(source,"sourceWorkflowRevision");
    check(outputSha256===sha,"wrong original result");
    const metric=review.querySelector('details[data-reuse-metric="evaluate"]');
    check(metric && !metric.open && metric.innerText.includes("accuracy"),"reuse metric");
    await click("reuse-scope",()=>metric.querySelector("summary"));
    await until("scope visible",()=>metric.open);
    const scope={};
    for (const key of ["datasetSha256","splitSha256","sampleSha256","sourceSha256"]) scope[key]=visibleHash(metric,key);
    const historicalCost=review.querySelector("[data-reuse-cost]").innerText;
    await snap("assessment",review);
    return {versionId:review.dataset.versionId,outputSha256,sourceWorkflowRevision,historicalCost,...scope};
  }
  async function citeDraft(assessment) {
    await click("reuse-cite",()=>q('[data-reuse-action="cite"]'));
    const panel=await until("cited",()=>q('[data-experiment-reuse="cited"]'));
    const ref=panel.querySelector('textarea[data-reuse-reference="true"]');
    check(ref?.readOnly && select().dataset.value===reviewDraft,"wrong cited draft");
    const text=ref.value;
    for (const token of ["待审流程 "+reviewDraft,"流程 variant_run","未独立复现","流程修订 "+assessment.sourceWorkflowRevision,
                         "数据 "+assessment.datasetSha256,"样本 "+assessment.sampleSha256,"划分 "+assessment.splitSha256,
                         "来源 "+assessment.sourceSha256]) check(text.includes(token),"missing scope");
    const citationVersion=text.match(/实验版本 ([a-f0-9]{64})/)?.[1];
    const citationSha256=text.match(/"variant_run\.json"\s+SHA-256 ([0-9a-f]{64})/)?.[1];
    check(citationVersion===assessment.versionId && citationSha256===sha,"wrong citation");
    await snap("citation",panel);
    check(!field("本批次脚本确认") && runButton(),"unexpected execution");
    if (q('[data-output-protection="blocked"]')) checkProtection();
    else await reachable(runButton(),"independent run"); // Packages predating output protection.
    return {...assessment,citationVersion,citationSha256,draft:select().dataset.value};
  }
  const variantAction=name=>q('[data-variant-action="'+name+'"]');
  const variantPanel=name=>q('[data-experiment-variant="'+name+'"]');
  function checkProtection() {
    const warning=q('[data-output-protection="blocked"]');
    const batch=Array.from(q("[data-inline-dag-panel]").querySelectorAll("button"))
      .find(el=>el.textContent.includes("仅运行一批"));
    check(warning?.innerText.includes("variant_run.json") && warning.getClientRects().length,"missing output warning");
    for (const el of [runButton(),batch]) {
      check(el?.disabled && el.getClientRects().length,"ordinary run not protected");
    }
    check(select().dataset.value===reviewDraft && !field("本批次脚本确认"),"unexpected draft dispatch");
    return warning;
  }
  async function editThreshold() {
    const start=await until("original preview",()=>variantPanel("preview"));
    const input=start.querySelector('[data-variant-param="evaluate.threshold"]');
    check(input?.value==="3" && start.querySelector('[data-variant-code="evaluate"]')?.textContent===scripts.variant_run,
      "wrong original code");
    await reachable(input,"threshold");
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value").set.call(input,"2");
    input.dispatchEvent(new Event("input",{bubbles:true}));
    await until("edited",()=>variantPanel("edited"));
    check(!variantAction("run"),"stale approval");
    await click("variant-preview",()=>variantAction("preview"));
    const preview=await until("changed preview",()=>variantPanel("preview"));
    const node=preview.querySelector('[data-variant-node="evaluate"]');
    const code=preview.querySelector('[data-variant-code="evaluate"]');
    check(code?.textContent===variantCode && code.getClientRects().length>0,"wrong approval code");
    check(/本机.*30.*秒/.test(node?.textContent) && node.textContent.includes("cases.json") &&
      node.textContent.includes("variant_run.json") && preview.querySelector('[data-variant-node="verify"]'),"approval scope");
    check(/3.*2/.test(preview.querySelector('[data-variant-change="evaluate.threshold"]')?.innerText) &&
      preview.querySelector('[data-variant-protected="variant_run.json"]'),"wrong approval change");
    checkProtection();
    await snap("preview",preview);
  }
  function visibleResult(el,versionId) {
    check(/^[a-f0-9]{32}$/.test(el.dataset.variantResult),"result identity");
    const metric=el.querySelector('[data-variant-metric="evaluate.accuracy"][data-variant-path="variant_run.json"]');
    check(/75.*100.*25/.test(metric?.innerText),"wrong measured difference");
    const duration=el.querySelector("[data-variant-cost]")?.innerText;
    const costText=duration?.match(/原实验 (?:\d+ 毫秒|未记录) · 副本 (?:\d+ 毫秒|未记录)/)?.[0];
    check(costText && duration.includes("步骤回执合计") && duration.includes("墙钟耗时未知"),"wrong duration scope");
    check(el.querySelector('[data-variant-output="variant_run.json"]'),"missing comparison");
    const result={id:el.dataset.variantResult,versionId,costText};
    for (const key of ["beforeSha256","afterSha256","archiveSha256"]) {
      const span=el.querySelector('[data-variant-hash="'+key+'"]');
      check(span && span.getClientRects().length && /^[a-f0-9]{64}$/.test(span.innerText),"missing result digest");
      result[key]=span.innerText;
    }
    return result;
  }
  function shownSnapshot(el,name) {
    check(el?.getClientRects().length && el.innerText,"missing "+name);
    return el.innerText;
  }
  function displayedEnvironment(details) {
    const {platform,pythonVersion,condaStatus,condaCount,cudaVisibility}=details.dataset;
    const env={platform,pythonVersion,condaStatus,condaCount:condaCount===""?null:Number(condaCount),cudaVisibility};
    const conda=condaStatus==="present"?condaCount+" 项":condaStatus==="absent"?"未检出":"未核实";
    const expected="环境快照 · Windows · Python "+pythonVersion+" · Conda "+conda+" · CUDA 未设置";
    check(shownSnapshot(details.querySelector("summary"),"runtime")===expected,"wrong environment summary");
    check(details.innerText.includes("GPU 可用性和独立复现均未验证"),"missing evidence limit");
    for (const key of ["environmentSha256","launcherStamp","launcherPathSha256","executableSha256",
                       "cudaConfigSha256","condaSha256"]) {
      const span=details.querySelector('[data-variant-hash="'+key+'"]');
      if (key==="condaSha256" && condaStatus!=="present") {
        check(!span,"unexpected Conda hash");
        env[key]=null;
      } else {
        env[key]=shownSnapshot(span,key);
        check(/^[a-f0-9]{64}$/.test(env[key]),"incomplete runtime hash");
      }
    }
    return env;
  }
  async function captureSnapshot(parent,stage) {
    const preview=stage==="preview";
    const panel=parent.querySelector('[data-variant-integrity="'+(preview?"preview":"result")+'"]');
    const checks=shownSnapshot(panel?.querySelector("[data-variant-checks]"),"isolation");
    check(checks===(preview?"将按":"已完成")+"流式 SHA-256 核对 · 输入只读 · 仅允许声明输出","wrong isolation");
    const details=panel.querySelector("details[data-variant-environment]");
    check(details && !details.open,"environment disclosure");
    const action="snapshot-"+stage;
    await click(action,()=>details.querySelector("summary"));
    await until(action,()=>details.open);
    const data=displayedEnvironment(details);
    data.chunkBytes=Number(panel.dataset.chunkBytes);
    for (const side of ["input","original"]) {
      const text=shownSnapshot(panel.querySelector('[data-variant-bytes="'+side+'"]'),"bytes");
      check(/^[1-9][0-9]*$/.test(text),"wrong byte count");
      data[side+"Bytes"]=Number(text);
    }
    await snap(action,panel);
    return data;
  }
  async function trial(versionId) {
    const assessment=await until("eligible for copy",()=>q('[data-reuse-assessment="eligible"]'));
    check(assessment.dataset.versionId===versionId,"wrong variant source");
    await snap("protection",checkProtection());
    await click("variant-open",()=>variantAction("open"));
    await editThreshold();
    const approved=inspectSnapshot && await captureSnapshot(variantPanel("preview"),"preview");
    await click("variant-run",()=>variantAction("run"));
    const result=await until("isolated result",()=>variantPanel("result"));
    const saved=visibleResult(result.querySelector("[data-variant-result]"),versionId);
    checkProtection();
    await snap("result",result);
    if (inspectSnapshot) {
      const executed=await captureSnapshot(result.querySelector("[data-variant-result]"),"result");
      check(JSON.stringify(executed)===JSON.stringify(approved),"changed environment or scope");
    }
    await click("variant-close",()=>variantAction("close"));
    await until("closed",()=>!variantPanel("result"));
    await click("variant-reopen",()=>variantAction("open"));
    const entry=await until("recent",()=>q('[data-variant-recent] details[data-variant-result="'+saved.id+'"]'));
    await click("variant-recent",()=>entry.querySelector("summary"));
    await until("recent detail",()=>entry.open);
    check(JSON.stringify(visibleResult(entry,versionId))===JSON.stringify(saved),"reopened comparison changed");
    checkProtection();
    await snap("recent",entry);
    if (inspectSnapshot) {
      const reopened=await captureSnapshot(entry,"recent");
      check(JSON.stringify(reopened)===JSON.stringify(approved),"reopened evidence changed");
      saved.snapshot=approved;
    }
    sha=saved.beforeSha256;
    variant=saved;
  }
  async function reviewOriginal() {
    const versionId=field("实验基准版本").dataset.value;
    await click("close");
    await chooseWorkflow(reviewDraft,"pick-draft");
    await selectCandidate(versionId);
    if (stage==="blocked") return deniedDraft();
    if (stage==="variant") return trial(versionId);
    return citeDraft(await assessDraft(versionId));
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
    else if (stage!=="variant") {
      await compare();
      await reference();
    }
    if (stage==="record") {
      await click("create");
      await until("draft",()=>/^wf_[0-9a-f]{32}$/.test(select()?.dataset.value) &&
        /待审.*未执行/.test(document.body.textContent));
      await snap("draft",q("[data-inline-dag-panel]"));
    }
    if (reviewDraft) reuse=await reviewOriginal();
    const rail=field("科研工程与工作空间导航").offsetWidth;
    window.__c41={done:true,result:{stage,rail,steps,sha,hitChecks,digests,lineage,reuse,variant,viewport:dimensions()}};
  }
  window.__c41={};
  run().catch(err=>{
    const reason=/^[a-zA-Z0-9 _-]{1,48}$/.test(err.message)?err.message:"error";
    window.__c41={error:"Failed stage "+stage+" at "+phase+" "+reason};
  });
})();
