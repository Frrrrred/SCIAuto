import test from "node:test";
import assert from "node:assert/strict";
import { h,loadShell,mount,tick } from "./tests/shell_dom.mjs";

const [{ EnvironmentChecks, useEnvironment }]=await loadShell("../ui/environment-checks.js");

test("a startup warning opens only its storage card even when opening the project failed", async t=>{
  const [{OpenWorkbenchApp}]=await loadShell("open-workbench.js");
  const {root,box,find}=mount(t), checks=[];
  const report={id:"personal_storage",status:"error",label:"个人设置与兼容性",detail:"个人设置无法写入",guidance:"请确认数据卷可写。"};
  const customRequest=async (op,args)=>{
    if (op==="projects") throw Error("工程暂时不可用");
    if (op==="storage-preflight") { checks.push(op); return report; }
    if (args.op==="r16-doctor") { checks.push(args.op); return {checks:[report]}; }
    return {items:[],version:"1"};
  };
  root.render(h(OpenWorkbenchApp,{customRequest}));
  const action=()=>box.all().find(el=>el.tagName==="BUTTON" && el.textContent==="检查个人设置");
  await tick(); await tick(); await tick();
  assert.ok(action());
  assert.match(box.textContent,/个人设置无法写入/);
  assert.deepEqual(checks,["storage-preflight"]);
  action().fire("click"); await tick(); await tick();
  assert.equal(find("data-environment-check","personal_storage")?.attrs["aria-expanded"],"true");
  assert.match(box.textContent,/请确认数据卷可写/);
  assert.equal(action(),undefined);
  assert.deepEqual(checks,["storage-preflight","r16-doctor"]);
});

test("the environment card explains profile recovery and rechecks in place without offering installs", async t=>{
  const {root,box,find}=mount(t), calls=[];
  const request=async (op,{args})=>{
    calls.push(args);
    const card={id:"personal_storage", label:"个人设置与兼容性", status:"error", detail:"SSH 主机格式不兼容",
      guidance:"请备份后使用兼容版本。"};
    if (args.refresh) Object.assign(card,{status:"ok",detail:"检查通过",guidance:"保留原有设置。"});
    return {containerMode:true,checks:[card]};
  };
  function Settings() {
    return h(EnvironmentChecks,{environment:useEnvironment(request,"p"),writable:true});
  }
  root.render(h(Settings)); await tick(); await tick();
  const card=find("data-environment-check","personal_storage");
  assert.match(card.textContent,/SSH 主机格式不兼容/);
  card.fire("click"); await tick();
  const panel=()=>find("data-environment-detail","true");
  assert.match(panel().textContent,/请备份后使用兼容版本/);
  assert.equal(panel().all().some(el=>el.tagName==="A"),false);
  box.all().find(el=>el.tagName==="BUTTON" && el.textContent.includes("重新检测")).fire("click");
  await tick(); await tick();
  assert.deepEqual(calls,[{}, {refresh:true}]);
  assert.match(panel().textContent,/检查通过/);
  assert.doesNotMatch(panel().textContent,/不兼容/);
});
