import assert from "node:assert/strict";
import test from "node:test";
import * as inventory from "./open_shell/api/workbench-loader.js";
import {createScopedRpcClient} from "./open_shell/api/rpc-client.js";
import {createWorkbenchStore} from "./open_shell/store/workbench-store.js";
import {createDraftStore} from "./open_shell/store/draft-store.js";
import {h, loadShell, mount, tick} from "./tests/shell_dom.mjs";

function fixture(route = {}, projects = [{id:"first"}]) {
  const store=createWorkbenchStore(null,route), drafts=createDraftStore(), calls=[];
  const open={id:"first",chats:[{id:"neighbor"},{id:"target"}]};
  async function request(op,args) {
    calls.push([op,args]);
    if (op==="projects") return projects;
    if (op==="ensure-project") return {id:"first"};
    if (op==="open") return open;
    if (op==="conversation") return {id:args.chat,project:args.project,archived:open.chatArchived};
    if (op==="models") return {version:"v",items:[]};
    return {};
  }
  const loader=inventory.createWorkbenchLoader(createScopedRpcClient(request),store,drafts);
  const start=()=>inventory.loadInitialSelection({store,request,loader,isCurrent:()=>true,applyThemeDom(){}});
  return {store,open,calls,drafts,loader,start};
}

test("explicit stale chat cannot inherit a different chat or its draft; retry keeps the exact target",async()=>{
  const {store,open,calls,drafts,loader,start}=fixture({projectId:"first",chatId:"missing"});
  drafts.setDraft("","","unclaimed");
  await start();
  assert.equal(store.getSnapshot().session,null);
  assert.equal(loader.current.cid,"missing");
  assert.match(store.getSnapshot().errorBanner,/会话/);
  assert.equal(drafts.getDraft("",""),"unclaimed");
  assert.deepEqual(calls.map(([op])=>op),["appearance","projects","open"]);
  open.chats.push({id:"missing"});
  await loader.retryCatalog();
  assert.equal(store.getSnapshot().session.id,"missing");
  assert.equal(drafts.getDraft("first","missing"),"unclaimed");
});

test("explicit stale project cannot create a default or open a neighboring session",async()=>{
  for (const projects of [[],[{id:"first"}]]) {
    const {store,calls,start}=fixture({projectId:"gone",chatId:"missing"},projects);
    await start();
    assert.equal(store.getSnapshot().session,null);
    assert.match(store.getSnapshot().errorBanner,/工程/);
    assert.equal(calls.some(([op,args])=>op==="ensure-project" || args.project==="first"),false);
  }
});

test("a direct archived project is rejected while a personal chat remains addressable",async()=>{
  for (const archived of [false,true]) {
    const {store,calls,start,open}=fixture({projectId:"p",chatId:"target"},[]);
    Object.assign(open,{id:"p",archived,personal:!archived});
    await start();
    assert.equal(calls.some(([op])=>op==="ensure-project"),false);
    if (archived) {
      assert.match(store.getSnapshot().errorBanner,/归档/);
      assert.equal(store.getSnapshot().session,null);
    } else assert.equal(store.getSnapshot().session.id,"target");
  }
});

test("default selection uses visible order, a changed selection clears stale filters, same selection retains them",async()=>{
  const {store,start,loader}=fixture({},[{id:"hidden",archived:true},{id:"first"},{id:"other"}]);
  await start();
  assert.equal(store.getSnapshot().session.id,"neighbor");
  store.patch({chatFilter:"attention",chatSearch:"stale"});
  await loader.open("first","neighbor");
  assert.equal(store.getSnapshot().chatSearch,"stale");
  await loader.open("first","target",true);
  assert.equal(store.getSnapshot().chatSearch,"");
  assert.equal(store.getSnapshot().chatFilter,"all");
});

test("incomplete mission coverage is distinct from a confirmed empty inbox",()=>{
  const partial={complete:false,unavailableProjects:2,unavailableSources:["tasks"]};
  assert.deepEqual(inventory.inboxSnapshot({inboxCount:2},partial),{inboxCount:2,inboxCoverage:partial});
  assert.deepEqual(inventory.inboxSnapshot({inboxCount:0}),{inboxCount:0,inboxCoverage:null});
  assert.deepEqual(inventory.inboxSnapshot({}),{inboxCount:null,inboxCoverage:null});
  assert.deepEqual(inventory.inboxSnapshot({inboxCount:"0"},partial),{inboxCount:null,inboxCoverage:null});
});

test("a cached session-only switch cannot open a chat archived in another window",async()=>{
  const {store,open,start,loader}=fixture();
  await start();
  open.chatArchived=true;
  await loader.open("first","target",true);
  assert.equal(store.getSnapshot().session,null);
  assert.match(store.getSnapshot().errorBanner,/归档/);
  assert.equal(loader.current.verified,false);
});

test("archiving the active chat navigates away from its obsolete deep link",async()=>{
  const opened=[], visits=[];
  const actions=inventory.projectActions({curPid:"first",curCid:"target",ownsSelection:()=>true,
    loader:{open:(...args)=>opened.push(args)},navigateProject:(...args)=>visits.push(args)});
  await actions.onMutateChats("other");
  await actions.onMutateChats("target");
  assert.deepEqual(opened,[["first","target"]]);
  assert.deepEqual(visits,[["first",""]]);
});

test("restoring an archived deep link retries only that failed selection and never an adjacent chat",async()=>{
  for (const restoredChat of ["","target"]) {
    const {store,open,start,loader}=fixture({projectId:"first",chatId:"target"},[]);
    if (!restoredChat) open.archived=true;
    else open.chats.pop();
    await start();
    assert.equal(store.getSnapshot().session,null);
    open.archived=false;
    if (restoredChat) open.chats.push({id:"target"});
    const actions=inventory.projectActions({store,loader,ownsSelection:()=>false,curPid:"",curCid:"",
      request:async()=>[{id:"first"}]});
    await actions.onMutateProjects("first","another");
    assert.equal(store.getSnapshot().session,null);
    await actions.onMutateProjects("first",restoredChat);
    assert.equal(store.getSnapshot().session.id,"target");
    assert.equal(store.getSnapshot().projects[0].id,"first");
  }
});

test("a late restore response cannot take the user back to an old failed deep link",async()=>{
  const {store,loader,open,start}=fixture({projectId:"first",chatId:"missing"});
  await start();
  const request=async()=>{await loader.open("first","neighbor");return [{id:"first"}];};
  open.chats.push({id:"missing"});
  const actions=inventory.projectActions({store,loader,ownsSelection:()=>false,curPid:"",curCid:"",request});
  await actions.onMutateProjects("first","missing");
  assert.equal(store.getSnapshot().session.id,"neighbor");
});

test("folder opening requires a launch receipt matching this project and ignores a superseded selection",async()=>{
  let response, owns=true;
  const store=createWorkbenchStore(), calls=[];
  const open=inventory.projectActions({store,curPid:"first",ownsSelection:()=>owns,
    request:async (op,args)=>{calls.push([op,args]);return response;}}).onOpenProjectFolder;
  for (response of [{project:"first",worker:{state:"verified"}},{project:"second",requested:true},{project:"first",requested:true,ok:false}]) {
    store.patch({errorBanner:""});
    await open("first");
    assert.match(store.getSnapshot().errorBanner,/目录/);
  }
  response={project:"first",requested:true};
  await open("first");
  assert.match(store.getSnapshot().noticeBanner.text,/已请求/);
  assert.equal(store.getSnapshot().errorBanner,"");
  assert.deepEqual(calls[0],["open-project-folder",{project:"first"}]);
  const before=calls.length;
  owns=false;
  await open("first");
  assert.equal(calls.length,before);
});

test("all three folder buttons use the same project and report failed and accepted requests",async t=>{
  const [{OpenWorkbenchApp}]=await loadShell("open-workbench.js");
  const {root,box}=mount(t);
  const project={id:"p",title:"实验甲",role:"owner",chats:[{id:"c"}]}, calls=[];
  const initialSnapshot={activeProject:project,projects:[project],session:{id:"c",messages:[]},catalog:{version:"1",items:[]}};
  const customRequest=async (op,args)=>{
    if(op==="open-project-folder" || op==="host-open"){
      calls.push([op,args]);
      if(calls.length%2) throw Error("文件管理器不可用");
      return {project:"p",requested:true};
    }
    if(op==="members") return {items:[],folder:{path:"",ticket:"b".repeat(64)}};
    return {items:[],canWrite:true,content:"",version:"1",sessions:[]};
  };
  async function click(label){
    const btn=box.all().find(el=>el.tagName==="BUTTON" && (el.textContent===label || el.attrs["aria-label"]===label));
    assert.ok(btn,label);
    btn.fire("click");
    await tick(); await tick();
  }
  async function check(label,menu){
    for (const expected of [/文件管理器不可用/,/已请求本机文件管理器/]) {
      if (menu) await click(menu);
      await click(label);
      assert.match(box.textContent,expected);
    }
  }
  root.render(h(OpenWorkbenchApp,{initialSnapshot,customRequest}));
  await tick(); await tick();
  await check("打开目录","切换研究空间与工程");
  await click("知道了");
  await click("主机与终端");
  await check("打开本地目录");
  await click("图像与矢量");
  await click("打开项目文件");
  await check("在操作系统文件管理器中打开课题目录");
  assert.deepEqual(calls,Array(6).fill(["open-project-folder",{project:"p"}]));
});
