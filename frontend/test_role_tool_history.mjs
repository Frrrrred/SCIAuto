import test from "node:test";
import assert from "node:assert/strict";
import {registerHooks} from "node:module";

const react={useState:v=>[v,()=>{}],createElement(type,props,...children){
  return typeof type==="function"?type(props):{type,props,children:children.flat(Infinity)};
}};
globalThis.receiptReact=react;
const hooks=registerHooks({resolve(s,c,next){
  if(!c.parentURL?.endsWith("tool-permissions.in.js"))return next(s,c);
  if(s==="./sciauto-chat-state.js")return next("./chat-state.mjs",c);
  const stub=s.includes("jsx-runtime")?"export const n=()=>globalThis.receiptReact,t=()=>({})":s.includes("studio-primitives")?"export const StudioSelect='StudioSelect'":"export const t='button'";
  return {url:"data:text/javascript,"+encodeURIComponent(stub),shortCircuit:true};
}});
const {ToolPermissions,resolveEffectivePreset}=await import("./ui/tool-permissions.in.js");
hooks.deregister();
test("sandbox label requires a server-confirmed execution boundary",()=>{
  assert.equal(resolveEffectivePreset({preset:"sandbox_auto",tools:{}}),"custom");
  assert.equal(resolveEffectivePreset({preset:"custom",sandboxOnly:true}),"custom");
  assert.equal(resolveEffectivePreset({preset:"sandbox_auto",sandboxOnly:true}),"sandbox_auto");
});
function nodes(x){return x?.type?[x,...x.children.flatMap(nodes)]:[];}
function text(x){return typeof x==="string"?x:(x?.children||[]).map(text).join("");}
test("terminal decisions remain visible with their own model, job and role",()=>{
 const session={assignment:{name:"标定复核员"},model:"current",toolPermissions:{
   tools:{terminal:"科研终端"},policies:{},calls:[
     {id:"a",job:"work-a",tool:"terminal",model:"then-a",status:"denied"},
     {id:"b",job:"work-b",tool:"terminal",model:"then-b",status:"done"},
     {id:"c",job:"work-c",tool:"terminal",status:"running",revision:1}]}};
 const rows=nodes(ToolPermissions({session,writable:true})).filter(n=>n.props?.["data-tool-receipt"]);
 assert.deepEqual(rows.map(n=>n.props["data-tool-receipt"]),["a","b"]);
 assert.match(text(rows[0]),/标定复核员/);
 assert.equal(text(nodes(rows[0]).find(n=>n.type==="strong")),"科研终端 · 已拒绝");
 assert.match(text(rows[0]),/then-a/);assert.match(text(rows[0]),/work-a/);
 assert.match(text(rows[1]),/已完成/);assert.doesNotMatch(text(rows[0]),/current/);
 const parent={toolPermissions:session.toolPermissions};
 const parentRows=nodes(ToolPermissions({session:parent,writable:true})).filter(n=>n.props?.["data-tool-receipt"]);
 assert.match(text(parentRows[0]),/主会话/);
});

test("updating a rule and withdrawing a call refetch the selected conversation",async()=>{
  const scope={project:"p",id:"c"},sent=[],updates=[];
  const data={tools:{terminal:"科研终端"},policies:{},calls:[
    {id:"grant",job:"job",tool:"terminal",status:"running",revision:1}]};
  const session={...scope,toolPermissions:data};
  const request=async(name,args)=>{sent.push({name,args});return session;};
  const rows=nodes(ToolPermissions({session,request,update:s=>updates.push(s),writable:true}));
  await rows.find(n=>n.type==="StudioSelect").props.onChange({target:{value:"ask"}});
  await rows.find(n=>n.type==="button").props.onClick();
  assert.deepEqual(sent.map(r=>r.name),["tool-policy","conversation","answer-tool","conversation"]);
  assert.deepEqual(sent[2].args,{project:"p",chat:"c",requestId:"grant",decision:"revoke",revision:1});
  assert.deepEqual(updates,[session,session]);
});
