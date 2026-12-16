import test from "node:test";
import assert from "node:assert/strict";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{ EcosystemHubPanel }] = await loadShell("../ui/ecosystem-manager.js");

async function panel(t, initialZone) {
  const {root, find} = mount(t);
  const calls = [];
  const request = async (route, payload) => {
    if (route === "lab-catalog") return {items:Array.from({length:10},(_,i)=>({slug:"s"+i}))};
    calls.push({route,...payload});
    if (payload.op === "discover") return {installedPlugins:[
      {slug:"legacy", needsReview:true}, {slug:"current", installationId:"install-1", enabled:true}]};
    if (payload.op === "inspect_plugin") return {preview:{name:"demo", sha256:"abc", previewToken:"token"}};
    return {ok:true};
  };
  const connectors = Array.from({length:9},(_,i)=>({name:"m"+i}));
  root.render(h(EcosystemHubPanel,{project:{id:"p"}, request, connectors, initialZone}));
  await tick(); await tick();
  async function fire(element, event="click", target) {
    assert.ok(element);
    element.fire(event, target ? {target} : {});
    await tick(); await tick();
  }
  const action = key => find("data-eco-action",key);
  return {action,find,fire,calls};
}

test("exporting only MCP never includes unchecked skills or project instructions",async t=>{
  const {action,find,fire,calls} = await panel(t,"create");
  assert.ok(action("export-plugin").disabled);
  assert.ok(!find("data-eco-export-rules","project").checked);
  assert.ok(find("data-eco-export-skill","s9"));
  await fire(find("data-eco-export-mcp","m8"),"input",{checked:true});
  await fire(action("export-plugin"));
  const {args} = calls.find(p=>p.op==="export_plugin");
  assert.deepEqual(args.skillSlugs,[]);
  assert.deepEqual(args.mcpNames,["m8"]);
  assert.equal(args.includeProjectRules,false);
  assert.ok(find("data-eco-banner","error"),"missing archive cannot be reported as success");
});

test("changing repository invalidates preview and the accepted preview is submitted",async t=>{
  const {action,find,fire,calls} = await panel(t,"manual");
  const type = value=>fire(find("data-eco-input","plugin-git-url"),"input",{value});
  await type("https://github.com/example/one");
  await fire(action("inspect-git-plugin"));
  assert.ok(action("confirm-install-plugin"));
  await type("https://github.com/example/two");
  assert.ok(!action("confirm-install-plugin"));
  await fire(action("inspect-git-plugin"));
  await fire(action("confirm-install-plugin"));
  assert.equal(calls.find(p=>p.op==="install_plugin").args.previewToken,"token");
});

test("legacy installations are read only and current actions identify the installation",async t=>{
  const {find,fire,calls} = await panel(t,"manual");
  assert.ok(find("data-eco-uninstall-plugin","legacy").disabled);
  assert.ok(find("data-eco-toggle-plugin","legacy").disabled);
  await fire(find("data-eco-toggle-plugin","current"));
  assert.equal(calls.find(p=>p.op==="toggle_plugin").args.installationId,"install-1");
});
