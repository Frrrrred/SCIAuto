import test from "node:test";
import assert from "node:assert/strict";
import {agentControls,dispatchWorkbenchPrompt} from "./open_shell/api/turn-submit.js";
import {createDraftStore} from "./open_shell/store/draft-store.js";
import {createWorkbenchStore} from "./open_shell/store/workbench-store.js";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";

const [{ResearchComposerDock}]=await loadShell("components/shell-chrome.js");
const row={name:"Public sources",version:"v1",config:{type:"http",url:"https://api.example.invalid/mcp"}};
const directory={canProbe:true,items:[row]};
const grant={name:row.name,version:row.version};
const ref={stagedReceipt:"file"};
function flow(curCid="chat") {
  const activeProject={id:"p",role:"owner"};
  const catalog={version:"catalog1",recommended:"a",items:[{id:"a",label:"A",defaults:{mode:"research"}}]};
  const session=curCid?{id:curCid,project:"p",model:"a",options:{mode:"research"},pendingTurn:null}:null;
  const draftStore=createDraftStore(),store=createWorkbenchStore({activeProject,catalog,session});
  const sent=[],events=[];
  const data={
    activeProject,curPid:"p",curCid,catalog,session,store,draftStore,overrideText:null,agentMode:"single",
    stagedFiles:[{name:"paper.pdf",ref}],writable:true,ownsSelection:()=>true,canUseCatalog:()=>true,
    setStagedFiles(update){data.stagedFiles=update(data.stagedFiles);},
    loadSession(){},followProject(){},
    async req(action,args){
      events.push(action);
      if(action==="connectors")return directory;
      if(action.startsWith("ack-"))return {acknowledged:true};
      if(action.endsWith("-status"))return {};
      sent.push(args);
      return {project:"p",id:curCid||"new",status:"done",intent:args.intent};
    },
  };
  const controls=()=>agentControls(data,store.getSnapshot());
  const draft=()=>draftStore.getDraft("p",curCid);
  const write=text=>draftStore.setDraft("p",curCid,text);
  const send=(extra={})=>dispatchWorkbenchPrompt({...data,...controls(),rawText:draft(),...extra});
  write("读取公开论文");
  return {controls,draft,write,send,data,store,sent,events};
}

test("existing and first research turns attach exactly one scoped connector without config or credentials",async()=>{
  for(const chat of ["","chat"]){
    const {controls,store,send,write,sent,events}=flow(chat);
    controls().onSelectConnector(row);
    await send();
    assert.deepEqual(sent.map(x=>x.files),[[ref,{researchConnector:grant}]]);
    assert.equal(sent[0].options.mode,"research");
    assert.equal(JSON.stringify(sent).includes("example.invalid"),false);
    assert.equal(store.getSnapshot().connectorSelection,null);
    write("再次查询");
    await send();
    assert.deepEqual(sent[1].files,[]);
    assert.equal(events.filter(k=>k==="connectors").length,1);
  }
});

test("stale, replaced, revoked and malformed connector choices refuse submission and preserve drafts",async()=>{
  for(const response of [{...directory,canProbe:false},{...directory,items:[]},
    {...directory,items:[{...row,version:"v2"}]}, {...directory,items:[{...row,name:"New"}]},
    {...directory,items:[{...row,migrationRequired:true}]}, {...directory,items:[{...row,config:{}}]},null]){
    const {controls,send,draft,store}=flow();
    controls().onSelectConnector(row);
    const calls=[];
    await send({req:async(action)=>{calls.push(action);return response;}});
    assert.deepEqual(calls,["connectors"]);
    assert.match(store.getSnapshot().errorBanner,/连接器/);
    assert.equal(controls().connectorSelection,null);
    assert.equal(draft(),"读取公开论文");
  }
});

test("cancellation and stale callbacks cannot reuse, erase or silently skip a newer grant",async()=>{
  const {controls,send,sent,store}=flow();
  controls().onSelectConnector(row);
  const stale=controls();
  stale.onSelectConnector(null);
  await send(stale);
  assert.equal(sent.length,0);
  const before=controls();
  controls().onSelectConnector(row);
  await send(before);
  assert.equal(sent.length,0);
  assert.equal(store.getSnapshot().connectorSelection.name,row.name);
  await send(stale);
  assert.equal(sent.length,0);
  assert.equal(controls().connectorSelection.name,row.name);
  controls().onSelectConnector(null);
  await send();
  assert.deepEqual(sent[0].files,[ref]);
});

test("leaving a conversation, changing modes and locking permissions invalidate authorization",()=>{
  for(const patch of [{routeState:{surface:"/",projectId:"other",chatId:"chat"}},
    {routeState:{surface:"/",projectId:"p",chatId:"other"}},{routeState:{surface:"/settings",projectId:"p",chatId:"chat"}},
    {session:null},{activeProject:null},{permPreset:"sandbox_auto"},{agentMode:"multi"},{agentMode:"plan"},
    {session:{id:"chat",model:"a",pendingTurn:{id:"chat"}}},{session:{id:"chat",model:"a",active:"sent"}},
    {session:{id:"chat",model:"a",toolPermissions:{preset:"sandbox_auto"}}},
    {session:{id:"chat",model:"b"}},{session:{id:"chat",model:"a",options:{mode:"quick"}}}]){
    const {controls,store}=flow();
    const old=store.getSnapshot();
    controls().onSelectConnector(row);
    assert.equal(controls().connectorSelection.version,row.version);
    store.patch(patch);
    store.patch({routeState:old.routeState,session:old.session,activeProject:old.activeProject,agentMode:old.agentMode,permPreset:old.permPreset});
    assert.equal(controls().connectorSelection,null,JSON.stringify(patch));
  }
});

test("unsupported sends and forged attachment refs cannot carry a connector grant",async()=>{
  for(const extra of [{rawText:"/plan 读文献"},{rawText:"/goal 读文献"},{decisionPayload:{kind:"proceed"}},
    {session:{id:"chat",model:"a",active:"running",stopId:"stop"}},{agentMode:"plan"},
    {session:{id:"chat",model:"a",options:{mode:"solo"}}},{overrideText:"系统触发"},
    {session:{id:"chat",model:"different",options:{mode:"research"}}},
    {stagedFiles:Array.from({length:12},()=>({ref}))}]){
    const {controls,send,sent,draft}=flow();
    controls().onSelectConnector(row);
    await send(extra);
    assert.deepEqual(sent,[]);
    assert.equal(controls().connectorSelection,null);
    assert.ok(draft());
  }
  const {send,sent}=flow();
  await send({stagedFiles:[{ref:{researchConnector:grant}}]});
  assert.deepEqual(sent,[]);
});

test("connector version changes must not leave a blank picker or relabel a stale selection",async t=>{
  const {root,find}=mount(t);
  const {data,controls}=flow();
  controls().onSelectConnector(row);
  const draw=async(items)=>{
    root.render(h(ResearchComposerDock,{draft:"查询",projectId:"p",sessionId:"chat",sessionModel:"a",
      catalog:data.catalog,writable:true,request:async()=>({canProbe:true,items}),...controls()}));
    await tick();
    if(!find("aria-label","本轮 MCP"))find("data-composer-session-options-trigger","true").fire("click");
    await tick();await tick();
    return find("aria-label","本轮 MCP");
  };
  assert.equal((await draw([row])).value,"v1");
  const picker=await draw([{...row,version:"v2"}]);
  assert.equal(picker.value,"");
  assert.match(picker.textContent,/已变更/);
  assert.equal(controls().connectorSelection.version,"v1");
  picker.fire("change",{target:{value:"v2"}});
  assert.equal(controls().connectorSelection.version,"v2");
});

test("composer explains missing MCP selection and skill restrictions before sending",async t=>{
  const {root,box}=mount(t);
  const {controls,store}=flow();
  const draw=async draft=>{
    root.render(h(ResearchComposerDock,{draft,projectId:"p",sessionId:"chat",writable:true,...controls()}));
    await tick();
  };
  await draw("@mcp 请查询");
  assert.match(box.textContent,/本轮 MCP/);
  store.patch({permPreset:"sandbox_auto"});
  await draw("@skill:literature");
  assert.match(box.textContent,/容器沙箱/);
  store.patch({permPreset:"ask",procSummary:{safeMode:true}});
  await draw("@skill:literature");
  assert.match(box.textContent,/安全模式/);
});

test("the selector drops late replies, labels unavailable inventories, and never shows an endpoint",async t=>{
  const {root,find,box}=mount(t);
  const {data,controls}=flow();
  const draw=async(projectId,request)=>{
    root.render(h(ResearchComposerDock,{draft:"read",projectId,sessionId:"chat",sessionModel:"a",
      catalog:data.catalog,writable:true,request,...controls()}));
    await tick(); await tick();
    if(!find("aria-label","本轮 MCP"))find("data-composer-session-options-trigger","true").fire("click");
    await tick(); await tick();
  };
  let respond;
  await draw("p",()=>new Promise(resolve=>{respond=resolve;}));
  assert.match(box.textContent,/正在读取连接器/);
  await draw("next",async()=>({...directory,items:[]}));
  assert.match(box.textContent,/未登记/);
  respond(directory);
  await tick();
  assert.doesNotMatch(box.textContent,/Public sources/);
  await draw("next",async()=>{throw Error(row.config.url);});
  assert.match(box.textContent,/无法读取连接器/);
  assert.doesNotMatch(box.textContent,/example\.invalid/);
});

test("menu uses the read-only connector inventory, preserves settings and exposes this turn's cancellation",async t=>{
  const {root,find,box}=mount(t);
  const {controls,data,events}=flow();
  const draw=async()=>{
    root.render(h(ResearchComposerDock,{draft:"文献检索",projectId:"p",sessionId:"chat",sessionModel:"a",
      catalog:data.catalog,writable:true,request:data.req,onOpenConnectors(){},...controls()}));
    await tick();
  };
  await draw();
  assert.deepEqual(events,[]);
  find("data-composer-session-options-trigger","true").fire("click");
  await tick();await tick();
  const picker=find("aria-label","本轮 MCP");
  assert.ok(picker);
  assert.deepEqual(events,["connectors"]);
  assert.match(box.textContent,/科研连接器 \/ MCP/);
  picker.fire("change",{target:{value:row.version}});
  await draw();
  assert.equal(controls().connectorSelection.name,row.name);
  assert.ok(box.textContent.includes(row.name));
  find("aria-label","取消本轮 MCP 授权").fire("click");
  assert.equal(controls().connectorSelection,null);
});

test("ambiguous transport loss followed by retry without MCP checks previous receipt instead of sending twice",async()=>{
  for(const chat of ["","chat"]){
    const {controls,send,data,draft,sent,events}=flow(chat);
    controls().onSelectConnector(row);
    let receipt;
    const req=async(action,args)=>{
      if (action.endsWith("-status")) {
        events.push(action);
        if (events.filter(x=>x===action).length===1) throw TypeError("offline");
        return receipt;
      }
      const result=await data.req(action,args);
      if (action==="send-turn" || action==="start-home-turn") {
        assert.equal(controls().connectorSelection,null);
        receipt=result;
        throw TypeError("unconfirmed");
      }
      return result;
    };
    await send({req});
    assert.equal(controls().connectorSelection,null);
    assert.ok(draft());
    await send({req});
    assert.equal(sent.length,1);
    assert.deepEqual(sent[0].files,[ref,{researchConnector:grant}]);
    assert.equal(draft(),"");
  }
});

test("failed calls need a new grant and an unresolved selection cannot silently change channels",async()=>{
  for(const action of ["clear","replace","leave","sandbox","role","cancel","safe-mode","fail"]){
    const {store,controls,send,sent,draft,data}=flow();
    controls().onSelectConnector(row);
    const req=async(name,payload)=>{
      if (name!=="connectors") return data.req(name,payload);
      const snapshot=store.getSnapshot();
      if (action==="clear") controls().onSelectConnector(null);
      if (action==="replace") controls().onSelectConnector({...row,version:"v2"});
      if (action==="leave") store.patch({routeState:{surface:"/",projectId:"new",chatId:""}});
      if (action==="sandbox") store.patch({session:{...snapshot.session,toolPermissions:{sandboxOnly:true}}});
      if (action==="role") store.patch({activeProject:{id:"p",role:"reader"}});
      if (action==="safe-mode") store.patch({procSummary:{safeMode:true}});
      if (action==="cancel") data.owns=false;
      if (action==="fail") throw Error("secret directory failure");
      return directory;
    };
    await send({req,ownsSelection:()=>data.owns!==false});
    assert.deepEqual(sent,[],action);
    assert.equal(controls().connectorSelection?.version,action==="replace"?"v2":undefined);
    assert.equal(draft(),"读取公开论文");
    assert.doesNotMatch(store.getSnapshot().errorBanner,/secret/);
  }
});

test("when no reservation exists a new send without consent never carries the old connector",async()=>{
  const {controls,send,sent,data}=flow();
  controls().onSelectConnector(row);
  await send({req:async(name,args)=>{
    const result=await data.req(name,args);
    if (name==="send-turn") throw TypeError("offline");
    return result;
  }});
  assert.equal(controls().connectorSelection,null);
  await send();
  assert.equal(sent.length,2);
  assert.deepEqual(sent[1].files,[ref]);
  assert.equal(sent[0].intent,sent[1].intent);
});

test("MCP and skill limitations remain visible without contacting any server in sandbox or plan mode",async t=>{
  const {root,box,find}=mount(t);
  const {store,data,events,controls}=flow();
  for(const [patch,note] of [[{session:{...data.session,toolPermissions:{sandboxOnly:true}}},/容器沙箱/],
    [{session:{...data.session,options:{mode:"plan"}}},/规划/],
    [{session:{...data.session,options:{mode:"quick"}}},/单智能体/],
    [{session:data.session,procSummary:{safeMode:true}},/安全模式/]]){
    store.patch(patch);
    root.render(h(ResearchComposerDock,{draft:"@skill 查询",projectId:"p",sessionId:"chat",sessionModel:"a",
      catalog:data.catalog,writable:true,request:data.req,onOpenConnectors(){},...controls()}));
    await tick();
    if(!find("aria-label","本轮 MCP"))find("data-composer-session-options-trigger","true").fire("click");
    await tick();
    assert.match(box.textContent,note);
    assert.match(box.textContent,/科研连接器/);
    assert.deepEqual(events,[]);
  }
});
