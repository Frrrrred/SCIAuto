import test from "node:test";
import assert from "node:assert/strict";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";

const [{CapabilitiesAndSettingsWorkspace:Settings}]=await loadShell("workspaces/settings-workspace.js");
const packet=values=>({format:"sciauto.preferences",schemaVersion:1,values});
const filename="SCIAuto-preferences.json";

async function settings(t, writable=true) {
  const view=mount(t), calls=[];
  const state={snapshot:{locale:null,sound:"marimba",notifications:false,version:null,
    autoHandoff:true,account:"private-account",token:"private-token",folder:"private-folder"}};
  async function request(op,args) {
    if (op==="preferences") {
      calls.push([op,args]);
      if (state.read) return state.read();
      return structuredClone(state.snapshot);
    }
    if (op==="import-preferences") {
      calls.push([op,args]);
      if (state.save) return state.save(args);
      if (args.version!==state.snapshot.version) throw Object.assign(Error("private-token"),{status:409});
      state.snapshot={...state.snapshot,...args.transfer.values,version:"v2"};
      return structuredClone(state.snapshot);
    }
    if (args?.op==="r16-doctor") return {platform:"win32",containerMode:false,safeMode:false,
      checks:[{id:"python",label:"Python 环境",status:"ok"}]};
    return {items:[],sessions:[],pools:{}};
  }
  const render=async writable=>{
    view.root.render(h(Settings,{request,project:{id:"demo"},open:true,writable,initialSection:"environment"}));
    await tick();await tick();
  };
  await render(writable);
  const action=key=>view.find("data-preference-action",key);
  const field=key=>view.find("data-preference-field",key);
  const click=async key=>{
    assert.equal(action(key)?.tagName,"BUTTON",key);
    action(key).fire("click");
    await tick();await tick();
  };
  const file=async (value,patch={})=>{
    const input=action("file");
    const raw=typeof value==="string" ? value : JSON.stringify(value);
    input.files=[{name:"迁移 1.json",size:raw.length,text:async()=>raw,...patch}];
    input.fire(input.events.change?"change":"input");
    await tick();await tick();
  };
  const choose=async (key,selected)=>{
    const input=field(key);
    input.checked=selected;
    input.fire(input.events.change?"change":"input");
    await tick();
  };
  return {...view,state,action,field,click,file,choose,calls,render,
    panel:()=>view.find("aria-label","偏好迁移"),writes:()=>calls.filter(([op])=>op==="import-preferences")};
}

test("settings loads personal options on demand and exports only checked portable fields",async t=>{
  const v=await settings(t);
  assert.deepEqual(v.calls,[]);
  v.state.snapshot.version="private-revision";
  await v.click("open");
  assert.equal(v.field("locale").disabled,true);
  assert.doesNotMatch(v.panel().textContent,/private-|autoHandoff/);
  await v.choose("notifications",false);
  let blob,link;
  const doc=globalThis.document;
  globalThis.document={createElement:()=>({click(){link=this;}})};
  t.mock.method(URL,"createObjectURL",b=>{blob=b;return "blob:fixture";});
  t.mock.timers.enable({apis:["setTimeout"]});
  try { v.action("export").fire("click"); } finally {
    if(doc)globalThis.document=doc;else delete globalThis.document;
  }
  assert.equal(link.download,filename);
  assert.deepEqual(JSON.parse(await blob.text()),packet({sound:"marimba"}));
  assert.equal(v.writes().length,0);
});

test("review, opt out and confirm once, then independently verify the committed selection",async t=>{
  const v=await settings(t);
  await v.click("open");
  let opened=false;
  v.action("file").click=()=>{opened=true;};
  await v.click("choose");
  assert.equal(opened,true);
  await v.file(packet({locale:"zh-CN",sound:"bell",notifications:true}));
  assert.equal(v.writes().length,0);
  assert.match(v.panel().textContent,/未设置.*zh-CN/);
  assert.match(v.panel().textContent,/marimba.*bell/);
  assert.match(v.panel().textContent,/系统权限/);
  await v.choose("notifications",false);
  const save=v.action("confirm");
  save.fire("click");save.fire("click");await tick();await tick();
  assert.deepEqual(v.writes(),[["import-preferences",{version:null,transfer:packet({locale:"zh-CN",sound:"bell"})}]]);
  assert.equal(v.calls.at(-1)[0],"preferences");
  assert.match(v.panel().textContent,/已核对.*2/);
  assert.equal(v.state.snapshot.notifications,false);
  assert.equal(v.state.snapshot.autoHandoff,true);
  assert.equal(v.action("confirm"),undefined);
});

test("an empty selection disables export and a blocked download does not report success",async t=>{
  const v=await settings(t);
  await v.click("open");
  await v.choose("sound",false);
  await v.choose("notifications",false);
  assert.equal(v.action("export").disabled,true);
  await v.choose("notifications",true);
  await v.click("export");
  assert.match(v.panel().textContent,/未能发起下载/);
  assert.doesNotMatch(v.panel().textContent,/已请求下载/);
  await v.click("close");
  assert.ok(v.action("open"));
});

test("no-op and cancelled previews never write, and read-only settings cannot import",async t=>{
  const v=await settings(t);
  await v.click("open");
  await v.file(packet({notifications:false}));
  assert.match(v.panel().textContent,/一致/);
  assert.ok(!v.action("confirm") || v.action("confirm").disabled);
  await v.file(packet({sound:"chime"}));
  await v.click("cancel");
  assert.equal(v.action("confirm"),undefined);
  await v.file(packet({notifications:true}));
  await v.render(false);
  assert.ok(!v.action("confirm") || v.action("confirm").disabled);
  assert.ok(!v.action("file") || v.action("file").disabled);
  assert.equal(v.writes().length,0);
});

test("empty, unsafe, ambiguous and incompatible files cannot replace a validated preview",async t=>{
  const v=await settings(t);
  const valid=packet({sound:"ding"});
  await v.click("open");
  for(const content of ["{",null,[],{},packet({}),packet({sound:"private-token"}),packet({locale:null}),
    packet({notifications:1}),packet({notifications:"true"}),packet({sound:"off",autoHandoff:true}),
    {...valid,version:"private-revision"},{...valid,schemaVersion:2},{...valid,schemaVersion:0},
    {...valid,format:"unknown"},{...valid,account:"private-account"},{...valid,values:["bell"]},
    '{"format":"sciauto.preferences","schemaVersion":1,"values":{"sound":"off","sound":"ding"}}']) {
    await v.file(content);
    assert.equal(v.action("confirm"),undefined);
    assert.match(v.panel().textContent,/不支持|无效/);
    assert.doesNotMatch(v.panel().textContent,/private-/);
  }
  let read=false;
  await v.file(valid,{size:1000000,text:()=>{read=true;}});
  assert.equal(read,false);
  await v.file(valid,{name:"private-path.txt"});
  assert.equal(v.action("confirm"),undefined);
  await v.file(valid);
  await v.file("{");
  assert.equal(v.action("confirm"),undefined);
  assert.equal(v.writes().length,0);
});

test("a concurrent preference change invalidates confirmation and requires a new review",async t=>{
  const v=await settings(t);
  await v.click("open");
  await v.file(packet({locale:"de"}));
  v.state.snapshot={...v.state.snapshot,version:"other",locale:"fr"};
  await v.click("confirm");
  assert.equal(v.state.snapshot.locale,"fr");
  assert.equal(v.action("confirm"),undefined);
  assert.match(v.panel().textContent,/已变化.*重新核对/);
  assert.doesNotMatch(v.panel().textContent,/private-|已核对/);
  assert.equal(v.writes().length,1);
});

test("a lost receipt or mismatching readback never silently succeeds or automatically retries",async t=>{
  const v=await settings(t);
  await v.click("open");
  for(const save of [()=>{throw Error("private-token");},()=>({...v.state.snapshot,sound:"chime",version:"next"})]){
    v.state.save=save;
    const count=v.writes().length;
    await v.file(packet({sound:"chime"}));
    await v.click("confirm");
    assert.match(v.panel().textContent,/未能确认/);
    assert.doesNotMatch(v.panel().textContent,/private-|已核对/);
    assert.equal(v.writes().length,count+1);
    assert.equal(v.action("confirm"),undefined);
  }
});

test("enabling task notifications is opt-in and never requests system permissions",async t=>{
  const v=await settings(t);
  const previous=globalThis.Notification;
  let asked=false;
  globalThis.Notification={requestPermission(){asked=true;}};
  t.after(()=>{ if(previous)globalThis.Notification=previous;else delete globalThis.Notification; });
  await v.click("open");
  await v.file(packet({notifications:true}));
  assert.equal(v.action("confirm").disabled,true);
  await v.choose("notifications",true);
  await v.click("confirm");
  assert.equal(asked,false);
  assert.equal(v.writes().length,1);
  assert.equal(v.state.snapshot.notifications,true);
});

test("a failed destination read is distinct from an invalid file and cannot leave a stale confirmation",async t=>{
  const v=await settings(t);
  await v.click("open");
  v.state.read=()=>{throw Error("private-token");};
  await v.file(packet({sound:"bell"}));
  assert.match(v.panel().textContent,/未能读取个人偏好/);
  assert.doesNotMatch(v.panel().textContent,/文件无效|private-/);
  assert.equal(v.action("confirm"),undefined);
  v.state.read=()=>({locale:"en",sound:"bell",notifications:true});
  await v.click("refresh");
  assert.match(v.panel().textContent,/未能读取个人偏好/);
  assert.equal(v.action("export"),undefined);
  assert.equal(v.writes().length,0);
});

test("access changes cancel an in-flight review even if a late read resolves after permission returns",async t=>{
  const v=await settings(t);
  await v.click("open");
  const pending=Promise.withResolvers();
  v.state.read=()=>pending.promise;
  await v.file(packet({sound:"chime"}));
  await v.render(false);await v.render(true);
  pending.resolve(v.state.snapshot);
  await tick();await tick();
  assert.equal(v.action("confirm"),undefined);
  assert.equal(v.writes().length,0);
});
