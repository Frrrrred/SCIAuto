import test from "node:test";
import assert from "node:assert/strict";
import {registerHooks} from "node:module";
import {setImmediate as tick} from "node:timers/promises";
import {h,mount} from "./tests/shell_dom.mjs";

// Resolve packaged widget names, keeping the real home module and its storage logic.
const url = new URL("./ui/home.js",import.meta.url).href;
const widgets = "export const n=()=>({}),commands=[]; export let HomeMenus,t,h,r,a,c,l,Editor,Suggestions,taskIcon,ContextStrip,MemberPicker;";
const hooks = registerHooks({
  resolve(id,ctx,next) {
    if(ctx.parentURL===url&&id==="./sciauto-jsx-runtime.js")
      return {shortCircuit:true,url:new URL("./open_shell/jsx-runtime.js",import.meta.url).href};
    return ctx.parentURL === url ? {shortCircuit:true,url:"data:text/javascript,"+encodeURIComponent(widgets)} : next(id,ctx);
  },
});
const {submitDraft,followStart,useHome} = await import(url).finally(()=>hooks.deregister());
const key = "sciauto.intent.home";
const done = {project:"p", id:"chat",status:"done"};

function fixture(t, draft="paper") {
  const setup = {target:"p",model:"m",folder:null,files:[],skills:[]};
  const data = new Map([["sciauto.draft.home",draft]]);
  const opened=[], calls=[], events=[];
  const state = {
    scope:"home",setup,catalog:{items:[],version:"v1"},commandChat:"c",
    operation:{run:(_,fn)=>fn(()=>state.active), inform:m=>events.push(m)},active:true,
    update(patch){Object.assign(setup,patch);data.set("sciauto.home.home",JSON.stringify(setup));},
    reload:async()=>{calls.push(["reload"]);},
  };
  state.update({});
  const props = {
    draft,openChat:r=>opened.push(r),onDraft:text=>data.set("sciauto.draft.home",text),
    request:async(op,args)=>{calls.push([op,args]);return props.handle(op,args);},
    handle:()=>done,
  };
  const globals = {
    sessionStorage:{getItem:k=>data.get(k)??null, setItem:(k,v)=>data.set(k,v),removeItem:k=>data.delete(k)},
    window:{dispatchEvent:e=>events.push(e),addEventListener(){},removeEventListener(){}},
    CustomEvent:class {constructor(type,{detail}){Object.assign(this,{type,detail});}},
  };
  for(const [k,v] of Object.entries(globals)){
    const desc=Object.getOwnPropertyDescriptor(globalThis,k);
    Object.defineProperty(globalThis,k,{value:v,configurable:true});
    t.after(()=>desc?Object.defineProperty(globalThis,k,desc):delete globalThis[k]);
  }
  return {submit:()=>submitDraft(state,props),state,props,data,calls,opened,events,draft:()=>data.get("sciauto.draft.home")};
}

test("a late status result cannot reopen a completed, stopped or rejected send",async()=>{
  for (const status of ["done","failed","stopped","disconnect"]) {
    const send=Promise.withResolvers(), lookup=Promise.withResolvers(), started=Promise.withResolvers(), opened=[];
    const request=op=>{if(op==="start-home-turn")return send.promise;started.resolve();return lookup.promise;};
    const result=followStart(request,{project:"p"},{id:"intent"},()=>true,r=>opened.push(r.id));
    await started.promise;
    if(status==="disconnect"){
      send.reject(Error("offline"));
      await assert.rejects(result,/offline/);
    }else{
      send.resolve({...done,status});
      await result;
    }
    lookup.resolve({...done,status:"sent"});
    await tick();
    assert.deepEqual(opened,status==="done"?["chat"]:[]);
  }
});

test("changed files after an uncertain receipt get their own intent and payload",async t=>{
  const f=fixture(t);
  f.props.handle=()=>{throw Error("offline");};
  await assert.rejects(f.submit(),/offline/);
  const first=f.calls[0][1];
  f.state.update({files:[{name:"note",text:"new"}]});
  f.props.handle=op=>op==="home-status"?{}:done;
  await f.submit();
  const last=f.calls.at(-1)[1];
  assert.deepEqual(last.files,[{name:"note",text:"new"}]);
  assert.notEqual(last.intent,first.intent);
  assert.equal(f.draft(),"");
});

test("an exact retry checks status, keeps the initial version and retires the intent only on success",async t=>{
  const f=fixture(t,"/plan paper");
  f.props.handle=()=>{throw Error("offline");};
  await assert.rejects(f.submit());
  f.state.catalog.version="v2";
  f.props.handle=op=>op==="home-status"?{}:done;
  await f.submit();
  assert.deepEqual(f.calls.map(([op])=>op),["start-home-turn","reload","home-status","start-home-turn"]);
  assert.deepEqual(f.calls.at(-1)[1],f.calls[0][1]);
  assert.equal(f.calls[0][1].options.mode,"plan");
  assert.deepEqual(f.opened,[done]);
  assert.equal(f.data.has(key),false);
});

for(const status of ["stopped","failed","done","sent"])test("recover "+status+" without repeating the send",async t=>{
  const f=fixture(t);
  f.props.handle=()=>{throw Error("offline");};
  await assert.rejects(f.submit());
  const result={...done,status};
  f.props.handle=()=>result;
  const failed=["failed","stopped"].includes(status);
  if(failed)await assert.rejects(f.submit(),/草稿/);else await f.submit();
  assert.deepEqual(f.opened,failed?[]:[result]);
  assert.equal(f.draft(),status==="done"?"":"paper");
  assert.equal(f.calls.at(-1)[0],"home-status");
});

for (const receipt of [{...done,id:" "},{...done,project:"q"},{...done,status:"?"},null]) {
  test("reject invalid send result "+JSON.stringify(receipt),async t=>{
    const f=fixture(t);
    f.props.handle=()=>receipt;
    await assert.rejects(f.submit(),/回执/);
    assert.deepEqual(f.opened,[]);
    assert.equal(f.draft(),"paper");
    assert.ok(JSON.parse(f.data.get(key)).uncertain);
  });
}
for(const cmd of ["/terminal","/permissions safe","/clear","/compact","/handoff text","/vibe-init topic","paper"]){
  test("switching while waiting for "+cmd+" cancels later effects",async t=>{
    const f=fixture(t,cmd);
    f.state.commandChat=cmd==="/terminal"?"":"c";
    f.props.handle=()=>{f.state.active=false;return {...done,bootstrapPrompt:"brief",toolPermissions:{policyVersion:1}};};
    await f.submit();
    assert.deepEqual(f.opened,[]);
    assert.equal(f.draft(),cmd);
    assert.equal(f.calls.length,1);
    assert.equal(f.data.has("sciauto.draft.chat"),false);
    assert.deepEqual(f.events,[]);
  });
}

test("a cancelled project initialization never starts a turn",async t=>{
  const f=fixture(t);
  f.state.update({target:""});
  f.props.handle=()=>{f.state.active=false;return {id:"p"};};
  await f.submit();
  assert.deepEqual(f.calls.map(([op])=>op),["ensure-project"]);
  assert.equal(f.state.setup.target,"");
});

test("foreign handoff cannot redirect or stage another project's prompt",async t=>{
  const f=fixture(t,"/handoff");
  f.props.handle=()=>({project:"q",sourceChat:"x",id:"z",bootstrapPrompt:"bad"});
  await assert.rejects(f.submit());
  assert.deepEqual(f.opened,[]);
  assert.equal(f.data.has("sciauto.draft.z"),false);
  assert.equal(f.draft(),"/handoff");
});

test("an in-flight status check cannot send after edits or cancellation",async t=>{
  const f=fixture(t);
  f.props.handle=()=>{throw Error("offline");};
  await assert.rejects(f.submit());
  f.props.handle=()=>{f.props.onDraft("other");return {};};
  await f.submit();
  assert.equal(f.calls.at(-1)[0],"home-status");
  assert.equal(f.draft(),"other");
});

test("malformed lookups cannot authorize another write or clear a draft",async t=>{
  const f=fixture(t);
  f.props.handle=()=>{throw Error("offline");};
  await assert.rejects(f.submit());
  for(const receipt of [null,[],{status:"done"},{...done,intent:"other"}]){
    f.props.handle=()=>receipt;
    await assert.rejects(f.submit(),/回执/);
    assert.equal(f.calls.at(-1)[0],"home-status");
    assert.equal(f.draft(),"paper");
  }
});

test("an edit during a command survives a valid reply",async t=>{
  const f=fixture(t,"/clear");
  f.props.handle=()=>{f.props.onDraft("new");return done;};
  await f.submit();
  assert.equal(f.draft(),"new");
  assert.deepEqual(f.opened,[]);
});

async function routedHome(t){
  const f=fixture(t);
  const {root}=mount(t);
  const send=Promise.withResolvers();
  let model="m";
  f.state.update({stage:"balanced"});
  f.props.nav={projects:[{id:"p"}],tasks:[]};
  f.props.handle=op=>{
    if(op==="draft-models")return {version:model,items:[{id:model}],recommendations:{balanced:{model}}};
    if(op==="start-home-turn")return send.promise;
    if(op==="home-status")return done;
    return {items:[]};
  };
  function Editor(){ f.state=useHome(f.props);return null; }
  const render=()=>root.render(h(Editor,{}));
  render();
  await tick();
  f.submit=()=>submitDraft(f.state,f.props);
  f.changeRecommendation=async()=>{model="m2";await f.state.reload();await tick();};
  return {f,send,render};
}

test("empty polls keep one observer until the receipt is published",async()=>{
  const send=Promise.withResolvers();
  const opened=[];
  let polls=0;
  const api=async op=>{
    if(op==="start-home-turn")return send.promise;
    if(++polls<3)return {};
    return {...done,status:"sent"};
  };
  const receipt=await followStart(api,{project:"p"},{id:"sample"},()=>true,row=>{opened.push(row);send.resolve(done);});
  assert.equal(polls,3);
  assert.equal(receipt,done);
  assert.deepEqual(opened,[{...done,status:"sent"}]);
});

test("a catalogue recommendation resumes when the user replaces an uncertain draft",async t=>{
  const {f,send,render}=await routedHome(t);
  const running=f.submit();
  send.reject(Error("offline"));
  await running;
  await f.changeRecommendation();
  assert.equal(f.state.setup.model,"m");
  f.props.draft="revised";
  f.props.onDraft("revised");
  render();
  await tick();
  assert.equal(f.state.setup.model,"m2");
});

test("a changed route releases its failed intent",async t=>{
  const f=fixture(t);
  f.props.handle=()=>{throw Object.assign(Error("unavailable"),{status:409,code:"route_changed"});};
  await assert.rejects(f.submit(),/unavailable/);
  assert.equal(f.data.has(key),false);
  assert.equal(f.draft(),"paper");
});

test("a recommendation refresh never displaces an in-flight route",async t=>{
  const {f,send}=await routedHome(t);
  const running=f.submit();
  await f.changeRecommendation();
  assert.equal(f.state.setup.model,"m");
  send.resolve(done);
  await running;
  assert.deepEqual(f.opened,[done]);
  assert.equal(f.draft(),"");
});

test("truncated success plus a refreshed catalogue still reconciles the original intent",async t=>{
  const {f,send}=await routedHome(t);
  const running=f.submit();
  send.reject(Object.assign(new SyntaxError("truncated"),{status:200}));
  await running;
  await f.changeRecommendation();
  assert.equal(JSON.parse(f.data.get(key)).uncertain,true);
  await f.submit();
  assert.equal(f.calls.filter(([op])=>op==="start-home-turn").length,1);
  assert.deepEqual(f.opened,[done]);
});

test("an explicit change of model and options is never discarded during retry",async t=>{
  const f=fixture(t);
  f.state.update({stage:"balanced"});
  f.props.handle=()=>{throw Error("offline");};
  await assert.rejects(f.submit());
  f.state.update({model:"m2",options:{mode:"plan",effort:"low"}});
  f.props.handle=op=>op==="home-status"?{}:done;
  await f.submit();
  assert.equal(f.calls.at(-1)[1].model,"m2");
  assert.equal(f.calls.at(-1)[1].options.effort,"low");
  assert.notEqual(f.calls.at(-1)[1].intent,f.calls[0][1].intent);
});

test("activation while waiting records that the chat was opened even if the write times out",async t=>{
  const f=fixture(t);
  const send=Promise.withResolvers();
  f.props.handle=op=>op==="home-status"?{...done,status:"sent"}:send.promise;
  f.props.openChat=row=>{f.opened.push(row);send.reject(Error("offline"));};
  await assert.rejects(f.submit(),/offline/);
  const {opened,uncertain}=JSON.parse(f.data.get(key));
  assert.equal(opened,true);
  assert.equal(uncertain,true);
  assert.equal(f.opened.length,1);
});

test("initial project selection and a goal worker's completion clear the saved draft",async t=>{
  const f=fixture(t,"/goal read");
  f.state.update({target:""});
  f.props.handle=op=>op==="ensure-project"?{id:"p"}:{...done,status:"complete"};
  await f.submit();
  assert.equal(f.calls[1][1].project,"p");
  assert.equal(f.draft(),"");
  assert.equal(f.data.has(key),false);
});

for(const command of ["/btw research","/doctor","/compact","/terminal","/clear","/vibe-init topic","/permissions ask","/handoff note"]){
  test("command "+command+" accepts its real reply shape",async t=>{
    const f=fixture(t,command);
    f.props.handle=(op,args)=>{
      if(op==="new-chat")return done;
      if(op==="conversation")return {project:"p",id:"c",toolPermissions:{policyVersion:"previous"}};
      if(op==="compact-chat")return {beforeBytes:534,afterBytes:233};
      if(args.op==="r16-permission-preset"){
        assert.equal(args.args.expected,"previous");
        return {policyVersion:"next"};
      }
      if(args.args.action==="vibe-scaffold")return {ok:true,recoveryPaths:["folder"]};
      return {...done,sourceChat:"c",bootstrapPrompt:"start"};
    };
    await f.submit();
    assert.equal(f.draft(),"");
    if(command==="/handoff note")assert.equal(f.data.get("sciauto.draft.chat"),"start");
    if(command==="/terminal")assert.equal(f.events[0].type,"sciauto-toggle-terminal");
    if(command.startsWith("/btw"))assert.equal(f.events[0].detail.question,"research");
  });
}
