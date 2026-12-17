// Render the shipped workflow panel against raw Library.lab_resources replies from a temporary local project.
import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {createHash} from "node:crypto";
import {createInterface} from "node:readline";
import test from "node:test";
import {fileURLToPath} from "node:url";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";

const [{InlineWorkflowsPanel}]=await loadShell("../ui/dag-workflow.js");
const root=fileURLToPath(new URL("../",import.meta.url));

async function localProject(t) {
  const child=spawn(process.env.SCIAUTO_PYTHON || "python",
    ["-B","-X","utf8","frontend/tests/experiment_ui_fixture.py"],{cwd:root,windowsHide:true});
  let errors="";
  child.stderr.on("data",chunk=>{errors+=chunk.toString();});
  const stopped=new Promise(resolve=>child.once("close",resolve));
  try {
    await new Promise((resolve,reject)=>child.once("spawn",resolve).once("error",reject));
  } catch (error) {
    if (error.code!=="ENOENT")throw error;
    t.skip("Python interpreter unavailable");
    return;
  }
  const lines=createInterface({input:child.stdout,crlfDelay:Infinity})[Symbol.asyncIterator]();
  t.after(async()=>{
    child.stdin.end();
    assert.equal(await stopped,0,errors);
  });
  async function read() {
    const reply=await lines.next();
    if(reply.done)throw Error(errors || "Desktop fixture closed without a reply");
    return JSON.parse(reply.value);
  }
  const target=await read(),calls=[];
  let pending=Promise.resolve();
  function request(name,payload) {
    assert.equal(name,"lab-resources");
    pending=pending.then(async()=>{
      child.stdin.write(JSON.stringify(payload)+"\n");
      const result=await read();
      calls.push({args:payload.args,result});
      return result;
    });
    return pending;
  }
  // A receipt can immediately enqueue a second read, such as refreshing the workflow list.
  async function settled() {
    for(let i=0;i<12;i++) {
      await tick();
      const last=pending;
      await last;
      await tick();
      if(last===pending)return;
    }
    assert.fail("Desktop reads did not reach an idle state");
  }
  return {target,calls,request,settled};
}

test("real local RPC: compare DAGs, cite, keep the draft pending and export a separate approved variant",
  {timeout:60000},async t=>{
    if(process.permission && !process.permission.has("child"))return t.skip("Local Python fixture needs subprocess access");
    const client=await localProject(t);
    if(!client)return;
    const {target,calls,request,settled}=client;
    const exports=[];
    const downloads={enqueueExport(...args){exports.push(args);return true;}};
    const {root,box,find}=mount(t);
    const replies=action=>calls.filter(c=>c.args.action===action).map(c=>c.result);
    async function click(id) {
      const el=find("data-experiment-action",id);
      assert.ok(el && !el.disabled,id+" unavailable: "+box.textContent.slice(0,320));
      el.fire("click");
      await settled();
      assert.ok(!find("data-experiment-history","true")?.all().some(n=>n.attrs.role==="alert"),
        box.textContent.slice(0,320));
    }
    for(const id of ["first","second"]) {
      root.render(h(InlineWorkflowsPanel,{project:{id:target.project},session:{id:target.chat},
        request,downloads,writable:true,showBuilder:true,initialWorkflowId:id}));
      await settled();
      await click("open");
      await click("record");
      assert.equal(replies("workflow-experiment-record").at(-1).item.workflowId,id);
    }
    const list=replies("workflow-experiment-list").at(-1);
    assert.equal(list.total,2);
    const [left,right]=list.items;
    await click("compare");
    const comparison=replies("workflow-experiment-compare").at(-1);
    assert.deepEqual([comparison.leftId,comparison.rightId],[left.id,right.id]);
    const panel=find("data-experiment-comparison","true");
    assert.match(panel.textContent,/accuracy.*seed.*17.*7/);
    assert.match(panel.textContent,/基准当前核对通过.*对照当前核对通过/);
    assert.equal(panel.textContent.split(comparison.left.reason).length,2,"show the shared verification limitations once");
    const digests=panel.all().filter(n=>n.attrs["data-experiment-digest"]==="true");
    const expected=comparison.differences.flatMap(d=>[d.before,d.after]).filter(v=>/^[a-f0-9]{64}$/.test(v));
    assert.ok(expected.length>0);
    assert.deepEqual(digests.map(n=>n.textContent),expected);
    assert.ok(find("data-experiment-impact","compared"));
    assert.deepEqual(comparison.impact.after,[{node:"calculate",state:"direct"}]);
    await click("verify");
    const checked=find("data-experiment-check","verified");
    assert.match(checked.textContent,/accuracy/);
    const lineage=find("data-experiment-lineage","verified");
    assert.ok(lineage);
    const first=replies("workflow-experiment-check").at(-1);
    assert.equal(first.lineage.links,null);
    assert.equal(first.lineage.versionId,left.id);
    for(const field of ["split","sample","datasetSha256"]) {
      assert.ok(lineage.textContent.includes(first.metrics[0].bindings[field]),field);
    }
    await click("links");
    assert.equal(calls.at(-1).args.includeLinks,true);
    const links=find("data-lineage-links","complete");
    assert.ok(links);
    const evidence=replies("workflow-experiment-check").at(-1).lineage.links;
    assert.equal(evidence.figures.length,1);
    assert.equal(evidence.manuscripts.length,1);
    const [attachment]=evidence.manuscripts[0].attachments;
    assert.equal(attachment.id,evidence.figures[0].id);
    assert.equal(attachment.version,evidence.figures[0].version);
    assert.equal(attachment.ambiguous,false);
    for(const token of [attachment.id,attachment.version,"data.csv","Typst"])assert.ok(links.textContent.includes(token));
    assert.equal(evidence.claims.length,0);
    await click("reuse");
    const reference=find("data-experiment-reference","true").value;
    const output=replies("workflow-experiment-reuse").at(-1).outputs[0];
    assert.equal(output.path,"second.json");
    for(const token of [left.id,left.workflowRevision,output.path,output.sha256])assert.ok(reference.includes(token));
    await click("create");
    const [draft]=replies("workflow-experiment-fork");
    assert.equal(draft.versionId,left.id);
    assert.equal(draft.status,"ready");
    const opened=replies("workflow-topology").at(-1);
    assert.equal(opened.workflowId,draft.workflowId);
    assert.equal(opened.workflowRevision,draft.workflowRevision);
    assert.match(box.textContent,/待审.*未执行/);
    assert.equal(opened.hasExperimentHistory,true);
    const preview=replies("workflow-experiment-candidates").at(-1);
    assert.equal(preview.workflowRevision,draft.workflowRevision);
    assert.equal(preview.scanned,2);
    const assess=find("data-version-id",left.id);
    assert.equal(assess?.attrs["data-match"],"candidate");
    assess.fire("click");
    await settled();
    assert.ok(find("data-reuse-assessment","eligible"),box.textContent.slice(-800));
    const assessment=replies("workflow-experiment-assess").at(-1);
    assert.equal(assessment.versionId,left.id);
    assert.equal(assessment.cost.historicalMs,12);
    assert.equal(assessment.outputs[0].sha256,output.sha256);
    assert.equal(replies("workflow-experiment-cite").length,0);
    find("data-reuse-action","cite").fire("click");
    await settled();
    const cited=find("data-reuse-reference","true").value;
    for (const token of [draft.workflowRevision,left.id,output.sha256,...["split","sample","datasetSha256"].map(k=>first.metrics[0].bindings[k])])
      assert.ok(cited.includes(token),token);
    assert.equal(replies("workflow-experiment-cite").length,1);
    assert.equal(replies("workflow-experiment-fork").length,1);
    assert.deepEqual(opened.outputProtection,{blocked:true,paths:["second.json"]});
    assert.ok(find("data-output-protection","blocked"));
    // Both the evidence digest and the ZIP digest settle after the HTTP response.
    const verified=async ready=>{
      const deadline=Date.now()+5000;
      while (!ready()) {
        if (Date.now()>deadline) throw Error(box.textContent.slice(-860));
        await new Promise(resolve=>setTimeout(resolve,10));
      }
    };
    const variant=async name=>{
      const control=find("data-variant-action",name);
      assert.ok(control && !control.disabled,name+" "+box.textContent.slice(-600));
      control.fire("click");
      await settled();
      if (name==="open" || name==="preview") {
        await verified(()=>find("data-variant-action","run") && !find("data-variant-action","run").disabled);
        assert.ok(find("data-variant-integrity","preview"));
        assert.ok(find("data-variant-environment","true"));
      }
    };
    await variant("open");
    const seed=find("data-variant-param","calculate.seed");
    assert.equal(String(seed.value),"17");
    seed.value="18";seed.fire("input");await settled();
    assert.ok(!find("data-variant-action","run"));
    await variant("preview");
    assert.match(find("data-variant-code","calculate").textContent,/seed = 18/);
    assert.equal(replies("workflow-experiment-variant-run").length,0);
    await variant("run");
    const [derived]=replies("workflow-experiment-variant-run");
    assert.equal(derived.result.outputs[0].beforeSha256,output.sha256);
    assert.equal(Number(derived.result.metrics[0].delta),0);
    assert.ok(find("data-variant-result",derived.result.id));
    assert.ok(find("data-variant-integrity","result"));
    await variant("close");
    await variant("open");
    assert.ok(find("data-variant-recent","true"));
    assert.equal(exports.length,0);
    await variant("download");
    await verified(()=>exports.length);
    assert.equal(exports.length,1);
    const [[name,blob,mime]]=exports;
    assert.equal(name,"variant-"+derived.result.id+".zip");
    assert.equal(mime,"application/zip");
    const bytes=Buffer.from(await blob.arrayBuffer());
    assert.deepEqual(Array.from(bytes.subarray(0,4)),[80,75,3,4]);
    assert.equal(createHash("sha256").update(bytes).digest("hex"),derived.result.archiveSha256);
    assert.equal(replies("workflow-experiment-variant-run").length,1);
    assert.ok(!calls.some(c=>c.args.action==="workflow-node"));
  });
