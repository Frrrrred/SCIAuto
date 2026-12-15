import test from "node:test";
import assert from "node:assert/strict";
import { agentControls, dispatchWorkbenchPrompt as submit, requiresModelCatalog, readOnlyPrompt } from "./open_shell/api/turn-submit.js";
import { createDraftStore } from "./open_shell/store/draft-store.js";
import { createWorkbenchStore } from "./open_shell/store/workbench-store.js";
import {readFileSync} from "node:fs";
import {runInNewContext} from "node:vm";
const source=readFileSync(new URL("./ui/home.js",import.meta.url),"utf8");

function composer(cid = "c") {
  const draftStore = createDraftStore(), store = createWorkbenchStore();
  const files = [{ name: "file.csv", ref: { stagedReceipt: "abc" } }];
  const data = {
    overrideText: null, curPid: "p", curCid: cid, session: cid ? {id:cid, model:"a"} : null,
    catalog: { version: "v", recommended: "a", items: [{id:"a"},{id:"b"}] },
    store, draftStore, stagedFiles: files, agentMode: "dual", stagedFolder: null,
    setStagedFiles(update) { data.stagedFiles = update(data.stagedFiles); },
    setDraft(text) { draftStore.setDraft("p", cid, text); },
    followProject() {}, loadSession() {},
  };
  data.setDraft("my prompt");
  const draft = () => draftStore.getDraft("p", cid);
  return { data, draft, send: req => submit({ ...data, rawText: draft(), req }) };
}

function adaptiveComposer(cid="c",maxAgents=3,models=["b"]) {
  const flow=composer(cid),{data}=flow;
  data.agentMode="multi";
  data.store.patch({agentMode:"multi",routeState:{projectId:"p",chatId:cid}});
  const controls=(extra={})=>agentControls({...data,writable:true,ownsSelection:()=>true,canUseCatalog:()=>true,...extra},
    data.store.getSnapshot());
  controls().onSelectAdaptive({maxAgents,models});
  Object.assign(data,controls());
  data.setDraft("/goal 请核查实验、统计、图件及结论");
  return {...flow,controls};
}

test("adaptive goals transmit exactly this turn's grant once, never transferring it into the new chat",async()=>{
  for(const cid of ["","c"]) for(const maxAgents of [2,3,4]){
    const models=maxAgents===2?[]:["b"];
    const {data,controls,send}=adaptiveComposer(cid,maxAgents,models);
    assert.equal(controls({curPid:"other"}).teamSelection,null);
    assert.equal(controls({curCid:"other"}).teamSelection,null);
    const calls=[];
    await send(async(action,body)=>{
      calls.push(body.reviewer);
      assert.equal(data.store.getSnapshot().teamSelection,null);
      return {project:"p",id:"new",status:cid?"accepted":"running"};
    });
    assert.deepEqual(calls,[{mode:"adaptive",models,maxAgents}]);
    assert.equal(controls({curCid:cid||"new"}).teamSelection,null);
    data.setDraft("/goal 第二轮");
    Object.assign(data,controls());
    await send(async(action,body)=>{calls.push(body.reviewer);return {project:"p",id:"new",status:cid?"accepted":"running"};});
    assert.deepEqual(calls[1],undefined);
  }
});

test("a failed attempt cannot reuse a previous adaptive grant or overwrite a newer one",async()=>{
  const {data,controls,draft,send}=adaptiveComposer();
  let attempts=0;
  const request=async()=>{attempts++;throw Error("回执中断");};
  await send(request);
  assert.equal(controls().teamSelection,null);
  assert.match(draft(),/核查实验/);
  controls().onSelectAdaptive({maxAgents:2,models:[]});
  await send(request); // stale submit callback
  assert.equal(attempts,1);
  assert.equal(controls().teamSelection.maxAgents,2);
  assert.match(data.store.getSnapshot().errorBanner,/重新/);
});

test("enter before the next render cannot send via an old reviewer after a fresh adaptive selection",async()=>{
  const {data,send}=composer("c");
  data.store.patch({agentMode:"dual"});
  const controls=()=>agentControls({...data,writable:true,ownsSelection:()=>true,canUseCatalog:()=>true},data.store.getSnapshot());
  controls().onChangeReviewer("b");
  Object.assign(data,controls());
  data.setDraft("/goal 分析图件");
  controls().onSelectAdaptive({maxAgents:2,models:[]});
  let calls=0;
  await send(async()=>{calls++;});
  assert.equal(calls,0);
  assert.equal(controls().teamSelection.mode,"adaptive");
  assert.equal(controls().reviewerModel,"");
  Object.assign(data,controls());
  const sent=[];
  await send(async(action,body)=>{sent.push(body.reviewer);return {status:"accepted",id:"g"};});
  assert.deepEqual(sent,[{mode:"adaptive",maxAgents:2,models:[]}]);
});

test("a delayed mode-save acknowledgement cannot restore a consumed adaptive grant",async()=>{
  const {data,send,controls}=adaptiveComposer();
  const deferred=Promise.withResolvers();
  const before=controls({lock:{current:false},session:{...data.session,options:{mode:"plan"}},req:()=>deferred.promise});
  const saving=before.onChangeAgentMode("multi");
  await send(async()=>({status:"accepted",id:"g"}));
  assert.equal(controls().teamSelection,null);
  deferred.resolve({options:{mode:"research"}});
  await saving;
  assert.equal(controls().teamSelection,null);
});

test("editing a slash goal into a normal dual turn cannot leak its grant or prompt to another provider",async()=>{
  const {data,controls,send,draft}=adaptiveComposer();
  data.agentMode="dual";
  data.setDraft("已改为普通会话");
  let calls=0;
  await send(async()=>{calls++;});
  assert.equal(calls,0);
  assert.equal(controls().teamSelection,null);
  assert.equal(draft(),"已改为普通会话");
  assert.match(data.store.getSnapshot().errorBanner,/组队.*取消/);
});

test("adaptive grants do not survive navigation out and back, or stale model catalogues",async()=>{
  for(const change of ["version","retired","primary","navigate"]){
    const {data,send,draft,controls}=adaptiveComposer();
    if(change==="version") data.catalog.version="other";
    if(change==="retired") data.catalog.items=[{id:"a"},{id:"different"}];
    if(change==="primary") data.session.model="b";
    if(change==="navigate"){
      data.store.patch({routeState:{projectId:"p",chatId:"different"}});
      data.store.patch({routeState:{projectId:"p",chatId:"c"}});
      assert.equal(controls().teamSelection,null);
    }
    let calls=0;
    await send(async()=>{calls++;});
    assert.equal(calls,0,change);
    assert.match(draft(),/核查实验/);
    assert.match(data.store.getSnapshot().errorBanner,/重新/);
  }
});

test("adaptive role and model limits are enforced before submission, with no substitution",async()=>{
  for(const [count,models] of [[1,[]],[5,[]],[2.5,[]],[3,["a"]],[2,["b","b"]],[3,["unknown"]],[3,Array.from({length:9},(_,i)=>"opt"+i)]]){
    const {data,send}=adaptiveComposer("c",count,models);
    data.catalog.items.push(...Array.from({length:9},(_,i)=>({id:"opt"+i})));
    let sent=false;
    await send(async()=>{sent=true;});
    assert.equal(sent,false);
    assert.match(data.store.getSnapshot().errorBanner,/重新/);
  }
});

test("adaptive learning, per-branch tokens and known prices bind to this request only",async()=>{
  const {data,controls,send}=adaptiveComposer();
  controls().onSelectAdaptive({models:["b"],maxAgents:4,learn:true,maxOutputTokens:"793",
    prices:[{model:"a",input:"0",output:"0.000001"},{model:"b",input:"1.25",output:"2.5"}]});
  Object.assign(data,controls());
  const calls=[];
  const req=async(op,body)=>{calls.push(body.reviewer);return {id:"g",status:"accepted"};};
  await send(req);
  assert.deepEqual(calls,[{mode:"adaptive",models:["b"],maxAgents:4,learn:true,maxOutputTokens:793,
    prices:[{model:"a",input:0,output:0.000001},{model:"b",input:1.25,output:2.5}]}]);
  controls().onSelectAdaptive({models:[],maxAgents:2});
  Object.assign(data,controls());
  data.setDraft("核查新图");
  await send(req);
  assert.deepEqual(calls[1],{mode:"adaptive",models:[],maxAgents:2});
});

test("invalid per-role output limits or ambiguous prices never consume the grant or send the prompt",async()=>{
  const badPrices=[
    {model:"a",input:0,output:""},{model:"a",input:0.1234567,output:0},
    {model:"outsider",input:"1",output:"1"},{model:"b",input:0,output:-1},
    {model:"b",input:"bad",output:"0"},{model:"b",input:1000001,output:0},
  ];
  const row={model:"b",input:"1",output:"1"};
  for(const setting of [...badPrices.map(p=>({prices:[p]})),{prices:[row,row]},
    ...[255,4097,"1000.5","",true].map(maxOutputTokens=>({maxOutputTokens})),{learn:"false"}]){
    const {data,send,controls,draft}=adaptiveComposer();
    controls().onSelectAdaptive({models:["b"],maxAgents:3,...setting});
    Object.assign(data,controls());
    let sent=false;
    await send(async()=>{sent=true;});
    assert.equal(sent,false,JSON.stringify(setting));
    assert.match(data.store.getSnapshot().errorBanner,/单价|Token|历史/);
    assert.equal(controls().teamSelection.maxAgents,3);
    assert.match(draft(),/核查/);
  }
});

test("a multi-agent goal binds the selected analyst and reviewer on home and in chat",async()=>{
  for(const cid of ["","c"]){
    const {data,send}=composer(cid);
    data.agentMode="multi";
    data.catalog.items.push({id:"other"});
    data.reviewerModel="b";
    data.teamSelection={analyst:"other",review:"b",primary:"a",version:"v",project:"p",chat:cid};
    data.store.patch({teamSelection:data.teamSelection});
    const calls=[];
    await send(async (action,body)=>{
      calls.push([action,body]);
      return {status:cid?"accepted":"running",project:"p",id:"goal"};
    });
    assert.equal(calls[0][0],cid?"start-goal":"start-home-turn");
    assert.deepEqual(calls[0][1].reviewer,{mode:"team",analyst:"other",model:"b"});
    assert.equal(data.store.getSnapshot().teamSelection.chat,cid||"goal");
  }
});

test("a slash goal does not inherit an automatic dual-mode model, but keeps an explicit reviewer",async()=>{
  for(const cid of ["","c"]) for(const reviewer of ["","b"]){
    const {data,send}=composer(cid);
    data.reviewerModel=reviewer;
    data.setDraft("/goal 请并行核查实验方法和绘图结果");
    const calls=[];
    await send(async(action,body)=>{
      calls.push([action,body]);
      return {status:cid?"accepted":"running",project:"p",id:"goal"};
    });
    assert.equal(calls[0][0],cid?"start-goal":"start-home-turn");
    assert.deepEqual(calls[0][1].reviewer,reviewer?{mode:"model",model:"b"}:undefined);
    assert.equal(data.store.getSnapshot().reviewerSelection,null);
  }
});

test("ordinary auto pairing does not become an explicit reviewer for later goals",async()=>{
  const {data,send}=composer();
  let reviewer;
  await send(async(action,body)=>{reviewer=body.reviewer;return {id:"c",status:"done"};});
  assert.deepEqual(reviewer,{mode:"model",model:"b"});
  assert.equal(data.store.getSnapshot().reviewerSelection,null);
});

test("explicit reviewers follow their first turn only into the matching chat and project",async()=>{
  const {data,send}=composer("");
  const ctx={...data,writable:true,ownsSelection:()=>true,canUseCatalog:()=>true};
  const controls=(scope={})=>agentControls({...ctx,...scope},data.store.getSnapshot());
  controls().onChangeReviewer("b");
  assert.equal(controls().reviewerModel,"b");
  assert.equal(controls({curPid:"foreign"}).reviewerModel,"");
  assert.equal(controls({curCid:"foreign"}).reviewerModel,"");
  Object.assign(data,controls());
  data.setDraft("/goal 并行核查方法和结果");
  await send(async(action,body)=>{
    assert.deepEqual(body.reviewer,{mode:"model",model:"b"});
    return {project:"p",id:"new",status:"running"};
  });
  assert.equal(controls({curCid:"new"}).reviewerModel,"b");
  assert.equal(controls().reviewerModel,"");
  controls({curCid:"new"}).onChangeReviewer("");
  assert.equal(controls({curCid:"new"}).reviewerModel,"");
});

test("a changed or retired explicit reviewer blocks dual and goal turns until reconfirmed",async()=>{
  for(const cid of ["","c"]) for(const prompt of ["普通审校","/goal 并行核查方法和结果"]) for(const retired of [true,false]){
    const {data,send,draft}=composer(cid);
    const ctx={...data,writable:true,ownsSelection:()=>true,canUseCatalog:()=>true};
    const controls=()=>agentControls(ctx,data.store.getSnapshot());
    controls().onChangeReviewer("b");
    ctx.catalog=data.catalog=retired
      ? {...data.catalog,items:[{id:"a"},{id:"new-provider"}]}
      : {...data.catalog,version:"changed"};
    Object.assign(data,controls());
    data.setDraft(prompt);
    const calls=[];
    const request=async(action,body)=>{
      calls.push(body.reviewer);
      return {project:"p",id:"new",status:prompt.startsWith("/")?(cid?"accepted":"running"):"done"};
    };
    await send(request);
    assert.deepEqual(calls,[]);
    assert.equal(draft(),prompt);
    assert.equal(data.stagedFiles.length,1);
    assert.match(data.store.getSnapshot().errorBanner,/重新选择/);
    const next=retired?"new-provider":"b";
    controls().onChangeReviewer(next);
    Object.assign(data,controls());
    await send(request);
    assert.deepEqual(calls,[{mode:"model",model:next}]);
  }
});

test("a stale team selection keeps the draft and never silently sends on another channel",async()=>{
  const {data,send,draft}=composer("c");
  data.agentMode="multi";
  data.reviewerModel="b";
  data.teamSelection={analyst:"a",primary:"a",version:"old",project:"p",chat:"c"};
  let sent=false;
  await send(async()=>{sent=true;});
  assert.equal(sent,false);
  assert.equal(draft(),"my prompt");
  assert.match(data.store.getSnapshot().errorBanner,/重新选择/);
});

test("a slash goal with an unavailable explicit reviewer never changes channels silently",async()=>{
  const {data,send,draft}=composer("c");
  data.reviewerModel="retired";
  data.setDraft("/goal 请并行核查实验方法和绘图结果");
  let sent=false;
  await send(async()=>{sent=true;});
  assert.equal(sent,false);
  assert.equal(draft(),"/goal 请并行核查实验方法和绘图结果");
  assert.match(data.store.getSnapshot().errorBanner,/指定审校模型.*重新选择/);
});

test("an answer or approval continues the same turn without sending the pending draft, its files or a new goal", async () => {
  for (const kind of ["answer","proceed"]) {
    const {data, draft, send} = composer();
    data.agentMode = "multi";
    data.session.options = {mode:"plan", effort:"high"};
    data.decisionPayload = {kind, sourceJob:"pending", revision:3, callId:"q", digest:"current"};
    data.overrideText = "reviewed";
    const calls = [];
    await send(async (action, body) => { calls.push([action,body]); return {status:"done"}; });
    assert.deepEqual(calls.map(([name])=>name), ["send-turn"]);
    assert.deepEqual(calls[0][1].decision, data.decisionPayload);
    assert.equal(calls[0][1].options.mode, "plan");
    assert.deepEqual(calls[0][1].files, []);
    assert.equal(draft(), "my prompt");
    assert.equal(data.stagedFiles.length, 1);
  }
});

test("a transport acknowledgement is insufficient to discard a draft or its attachments", async () => {
  for (const cid of ["c", ""]) {
    for (const result of [{status:"failed",notice:"offline"}, {status:"unknown"}, {status:"stopped"},
                          {status:"queued"}, {}, null, ...(!cid ? [{status:"done",project:"wrong",id:"x"}] : [])]) {
      const { data, draft, send } = composer(cid);
      await send(async () => result);
      assert.equal(draft(), "my prompt");
      assert.equal(data.stagedFiles.length, 1);
      assert.ok(data.store.getSnapshot().errorBanner);
      assert.deepEqual(data.store.getSnapshot().sendingKeys, []);
    }
  }
});

test("retry matches the same intent only for the same unresolved request", async () => {
  for (const cid of ["c",""]) {
    const { data, draft, send } = composer(cid);
    const calls = [];
    const req = async (name, body) => {
      calls.push(body);
      if (calls.length === 1) throw new Error("connection lost");
      if (calls.length === 2) return { status:"unknown", project:"p", id:"c" };
      if (calls.length === 3) return { status:"failed", project:"p", id:"c" };
      return {status:"done", id:"c", project:"p"};
    };
    await send(req);
    await send(req);
    assert.equal(calls[1].intent, calls[0].intent);
    data.setDraft("revised");
    await send(req);
    assert.notEqual(calls[2].intent, calls[1].intent);
    await send(req);
    assert.notEqual(calls[3].intent, calls[2].intent);
    assert.deepEqual(calls[3].reviewer, {mode:"model",model:"b"});
    assert.equal(draft(), "");
    assert.equal(data.stagedFiles.length, 0);
  }
});

test("edits typed during a first turn follow the confirmed conversation without overwriting an existing draft", async () => {
  for (const existing of ["", "already editing"]) {
    const {data, send, draft} = composer("");
    const opened = [];
    data.followProject = (pid,cid) => opened.push(data.draftStore.getDraft(pid,cid));
    await send(async () => {
      data.setDraft("follow-up");
      data.draftStore.setDraft("p","new",existing);
      return {status:"done",project:"p",id:"new"};
    });
    assert.deepEqual(opened, [existing || "follow-up"]);
    assert.equal(draft(), existing ? "follow-up" : "");
  }
});

test("a completed request leaves subsequent edits and new attachments intact", async () => {
  const { data, send, draft } = composer();
  const next = {name:"new.csv",ref:{stagedReceipt:"def"}};
  await send(async () => {
    data.setDraft("next prompt");
    data.stagedFiles = [...data.stagedFiles, next];
    return {status:"done"};
  });
  assert.equal(draft(), "next prompt");
  assert.deepEqual(data.stagedFiles, [next]);
});

test("remote commands keep unconfirmed drafts and ignore results from a previous selection", async () => {
  for (const [cmd, receipt] of [
    ["/clear", {project:"p", id:"next"}],
    ["/compact", {beforeBytes:140, afterBytes:100}],
    ["/vibe-init", {ok:true, created:["a"], updated:["b"], unchanged:[]}],
  ]) {
    const { data, send, draft } = composer();
    data.stagedFiles = [];
    data.setDraft(cmd);
    await send(async () => { throw Error("offline"); });
    assert.equal(draft(), cmd);
    assert.equal(data.store.getSnapshot().errorBanner,"offline");
    await send(async () => ({}));
    assert.equal(draft(), cmd);
    assert.ok(data.store.getSnapshot().errorBanner);
    let active = true;
    data.ownsSelection = () => active;
    const updates = [];
    data.loadSession = data.followProject = () => updates.push(cmd);
    await send(async () => {
      active = false;
      data.store.patch({rightCollapsed:true,noticeBanner:null,errorBanner:"other project"});
      data.setDraft("new text");
      return receipt;
    });
    const state = data.store.getSnapshot();
    assert.equal(draft(), "new text");
    assert.deepEqual(updates, []);
    assert.equal(state.rightCollapsed, true);
    assert.equal(state.noticeBanner, null);
    assert.equal(state.errorBanner, "other project");
  }
});

test("remote commands use verified receipts and never clear newer input", async () => {
  const {data, send, draft} = composer();
  data.stagedFiles = [];
  data.setDraft("/vibe-init");
  await send(async () => ({ok:true, created:["one"], updated:[], unchanged:["a","b"]}));
  assert.equal(draft(), "");
  assert.match(data.store.getSnapshot().noticeBanner.text, /新建 1.*更新 0.*未改动 2/);
  data.setDraft("/compact");
  await send(async () => ({beforeBytes:100,afterBytes:110}));
  assert.equal(draft(), "/compact");
  await send(async () => {
    data.setDraft("keep");
    return {beforeBytes:100,afterBytes:73};
  });
  assert.equal(draft(), "keep");
  assert.match(data.store.getSnapshot().noticeBanner.text, /27/);
  data.setDraft("/clear");
  const targets = [];
  data.followProject = (...target) => targets.push(target);
  await send(async () => ({project:"other", id:"unsafe"}));
  assert.deepEqual(targets, []);
  assert.equal(draft(), "/clear");
  await send(async () => ({project:"p", id:"next"}));
  assert.deepEqual(targets, [["p","next"]]);
  assert.equal(draft(), "");
});

test("a research topic and source use the local scaffold API without sending either to a model", async () => {
  const {data, send, draft} = composer();
  const cmd = "/vibe-init  研究课题 A\n比较两组样本";
  const source = {name:"paper.tex", stagedReceipt:"receipt", sha256:"digest", stagedPath:"ref/paper.tex"};
  const selected = {name:source.name,ref:source};
  data.setDraft(cmd);
  data.stagedFiles = [selected];
  assert.equal(requiresModelCatalog(cmd, data.session), false);
  assert.equal(readOnlyPrompt(cmd), false);
  const calls = [], extra = {name:"another"};
  await send(async (op,body) => {
    calls.push([op,body]);
    data.stagedFiles = [selected,extra];
    return {ok:true, created:["ref-papers/paper/paper.tex"], updated:[], unchanged:[], extractedRefFiles:["paper.tex"]};
  });
  assert.deepEqual(calls, [["lab-resources",{project:"p",op:"r16-handoff",
    args:{action:"vibe-scaffold",topic:"研究课题 A\n比较两组样本",sourceAttachment:source}}]]);
  assert.deepEqual(data.stagedFiles,[extra]);
  assert.equal(draft(),"");
  assert.match(data.store.getSnapshot().noticeBanner.text,/来源文件 1/);
});

test("invalid scaffold selections or incomplete receipts keep both the draft and files", async () => {
  const {data, send, draft} = composer();
  const [file] = data.stagedFiles;
  data.setDraft("/vibe-init");
  let calls = 0;
  for (const files of [[file,file], [{ref:{path:"paper.tex"}}]]) {
    data.stagedFiles = files;
    await send(async () => { calls++; });
    assert.equal(calls,0);
    assert.equal(draft(),"/vibe-init");
    assert.deepEqual(data.stagedFiles,files);
  }
  data.stagedFiles = [file];
  for (const report of [{ok:true,created:["a"], updated:[], extractedRefFiles:["a"]},
    {ok:true,created:["a"], recoveryPaths:[null], extractedRefFiles:["a"]},
    {ok:true,created:["a"]}, {ok:true,created:["a"],extractedRefFiles:[]}]) {
    await send(async () => report);
    assert.equal(draft(),"/vibe-init");
    assert.deepEqual(data.stagedFiles,[file]);
    assert.match(data.store.getSnapshot().errorBanner,/工程初始化回执|未确认导入来源文件/);
  }
});

test("permission changes require an explicit preset and a confirmed revision", async () => {
  const { data, send, draft } = composer();
  data.session.toolPermissions = {preset:"ask",policyVersion:"v1"};
  data.store.patch({session:data.session,permPreset:"ask"});
  let calls = 0;
  const reject = async () => { calls++; throw Error("stale revision"); };
  for (const input of ["/permissions","/permissions typo"]) {
    data.setDraft(input);
    await send(reject);
    assert.equal(calls, 0);
    assert.equal(draft(), input);
  }
  data.setDraft("/permissions sandbox_auto");
  await send(reject);
  assert.equal(calls, 1);
  assert.equal(data.store.getSnapshot().permPreset,"ask");
  assert.equal(draft(), "/permissions sandbox_auto");
  await send(async (_, {args}) => {
    assert.equal(args.expected,"v1");
    return {preset:args.preset, policyVersion:"v2"};
  });
  assert.equal(draft(),"");
  assert.equal(data.store.getSnapshot().permPreset,"sandbox_auto");
  assert.equal(data.store.getSnapshot().session.toolPermissions.policyVersion,"v2");
});

test("goals from home retry one reservation and active supplements never drop files", async () => {
  const { data, send, draft } = composer("");
  const operations = [];
  data.setDraft("/goal test");
  await send(async (op, body) => {
    operations.push([op, body.prompt]);
    return {project:"p", id:"c", status:"running"};
  });
  assert.deepEqual(operations, [["start-home-turn","/goal test"]]);
  assert.equal(draft(), "");
  const note = composer();
  note.data.session = {active:"sent",stopId:"job"};
  let calls = 0;
  await note.send(async () => { calls++; });
  assert.equal(calls, 0);
  assert.equal(note.draft(), "my prompt");
  assert.match(note.data.store.getSnapshot().errorBanner, /附件/);
});
const fragment=source.slice(source.indexOf("function sameDraft("),source.indexOf("function submitDraft("));
const pending=source.slice(source.indexOf("function usePendingHome("),source.indexOf("function canSend("));
function functions(bindings){return runInNewContext(fragment+pending+";({followStart,usePendingHome,settle})",bindings);}

test("a failed status read leaves the original submission authoritative",async()=>{
  const opened=[];let finish;
  const receipt={id:"chat",status:"done"};
  const send=new Promise(resolve=>{finish=resolve;});
  const api=async action=>{if(action==="start-home-turn")return send;finish(receipt);throw Error("temporary read outage");};
  const {followStart}=functions({delay:()=>Promise.resolve()});
  assert.equal(await followStart(api,{}, {id:"intent"},()=>true,x=>opened.push(x)),receipt);
  assert.deepEqual(opened,[receipt]);
});
test("a status read observing stopped never opens the cancelled task",async()=>{
  const opened=[],receipt={id:"chat",status:"stopped"};let finish;
  const start=new Promise(resolve=>{finish=resolve;});
  const api=async action=>{if(action==="start-home-turn")return start;setTimeout(()=>finish(receipt),1);return receipt;};
  const {followStart}=functions({delay:()=>new Promise(r=>setTimeout(r,1))});
  assert.equal(await followStart(api,{}, {id:"intent"},()=>true,x=>opened.push(x)),receipt);
  assert.deepEqual(opened,[]);
});
test("refresh before reservation polls the same intent and restores the committed chat",async()=>{
  const values=new Map([["sciauto.draft.home","sample"]]),entry={id:"intent",project:"a",setup:null,text:"sample"};
  const receipts=[{}, {project:"a",id:"chat",status:"done"}],opened=[],cleanup=[],cleared=[];
  let next,queries=0;
  const {usePendingHome}=functions({R:{useEffect:f=>cleanup.push(f())},setTimeout:f=>{next=f;},clearTimeout(){},
    saved:()=>entry,sessionStorage:{getItem:k=>values.get(k)??null,removeItem:k=>values.delete(k)},
    window:{dispatchEvent:e=>cleared.push(e.detail)},CustomEvent:class{constructor(name,options){this.detail=options.detail;}}});
  usePendingHome("home",{request:async(_,body)=>{assert.equal(body.intent,entry.id);queries++;return receipts.shift();},
    onDraft:value=>values.set("sciauto.draft.home",value),openChat:row=>opened.push(row.id)},assert.fail);
  await new Promise(resolve=>setImmediate(resolve));assert.equal(typeof next,"function");
  await next();assert.equal(queries,2);assert.deepEqual(opened,["chat"]);assert.deepEqual(cleared,["home"]);cleanup[0]();
});


test("home research mode, unbound defaults and saved chat options survive dispatch", async () => {
  const { dispatchWorkbenchPrompt } = await import("./open_shell/api/turn-submit.js");
  const defaults = { mode: "quick", effort: "max" };
  const custom = { mode: "solo", effort: "low" };
  const catalog = { version: "v", recommended: "m", items: [{ id: "m" }], capabilities: { m: { supportsEffort: true, defaults } } };
  for (const [cid, session, action, expected] of [
    ["", null, "start-home-turn", { mode: "research", effort: "high" }],
    ["c", { options: { mode: "quick", effort: "default" } }, "send-turn", defaults],
    ["c", { model: "m", options: custom }, "send-turn", custom],
  ]) {
    const calls = [];
    await dispatchWorkbenchPrompt({
      rawText: "fixture", curPid: "p", curCid: cid, session, catalog, stagedFiles: [],
      req: async (name, args) => { calls.push([name, args.model, args.options]); return { id: "c" }; },
      store: { patch() {} }, setStagedFiles() {}, followProject() {},
    });
    assert.deepEqual(calls, [[action, "m", expected]]);
  }
});
