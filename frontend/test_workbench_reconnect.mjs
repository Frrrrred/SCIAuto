import test from "node:test";
import assert from "node:assert/strict";
import {rpcRequest} from "./open_shell/api/rpc-client.js";

const expired = () => Response.json({error:"请从本机 SCIAuto 启动窗口打开"},{status:403});

test("a dropped history refresh is distinguishable from denied access, without replay",async t=>{
  let network=true;
  const {calls}=setup(t,async()=>false,()=>{
    if(network) throw new TypeError("offline");
    return expired();
  });
  await assert.rejects(rpcRequest("conversation"),e=>e.transportFailure===true);
  network=false;
  await assert.rejects(rpcRequest("conversation"),e=>e.status===403 && !e.transportFailure);
  assert.equal(calls.length,2);
});

function setup(t, refreshSession, send) {
  let token="first";
  const calls=[];
  for(const key of ["fetch","window","sessionStorage"]) {
    const old=Object.getOwnPropertyDescriptor(globalThis,key);
    t.after(()=>old ? Object.defineProperty(globalThis,key,old) : delete globalThis[key]);
  }
  globalThis.window={sciautoDesktop:{refreshSession}};
  Object.defineProperty(globalThis,"sessionStorage",{value:{getItem:()=>token},configurable:true});
  globalThis.fetch=async(path,opts)=>{
    const key=opts.headers.Authorization;
    calls.push([path,key]);
    return send(key);
  };
  return {calls,rotate(){token="second";}};
}

test("session expiry joins one refresh, then retries only reads with the new identity",async t=>{
  let count=0;
  const win=setup(t,async()=>{count++;win.rotate();return true;},
    auth=>auth==="Bearer first"?expired():Response.json({items:["verified"]}));
  const [hosts,projects,save]=await Promise.allSettled([rpcRequest("ssh-hosts"),rpcRequest("projects"),rpcRequest("put-ssh")]);
  assert.deepEqual(hosts.value,{items:["verified"]});
  assert.deepEqual(projects.value,hosts.value);
  assert.equal(count,1);
  assert.equal(save.status,"rejected");
  assert.match(save.reason.message,/已重新连接.*重新提交/);
  assert.deepEqual(win.calls.filter(([p])=>p==="/local/put-ssh"),[["/local/put-ssh","Bearer first"]]);
});

test("ordinary permission denials and storage errors do not request a new session",async t=>{
  let count=0;
  for(const status of [403,503]) {
    const win=setup(t,async()=>{count++;return false;},()=>Response.json({error:"无权限或暂不可用"},{status}));
    await assert.rejects(rpcRequest("ssh-hosts"),{status,message:"无权限或暂不可用"});
    assert.equal(win.calls.length,1);
  }
  assert.equal(count,0);
});

test("lost replies never replay a write, even if reconnection succeeds",async t=>{
  const win=setup(t,async()=>{win.rotate();return true;},()=>{throw TypeError("Failed to fetch")});
  await assert.rejects(rpcRequest("drop-ssh"),/确认.*结果/);
  assert.equal(win.calls.length,1);
});

test("a cancelled read is not reissued while the desktop restores the session",async t=>{
  const controller=new AbortController();
  const win=setup(t,async()=>{controller.abort();win.rotate();return true;},expired);
  await assert.rejects(rpcRequest("projects",{},controller.signal),{name:"AbortError"});
  assert.equal(win.calls.length,1);
});

test("a second rejection and missing desktop bridge both terminate without loops",async t=>{
  const win=setup(t,async()=>{win.rotate();return true;},expired);
  await assert.rejects(rpcRequest("projects"),{status:403});
  assert.equal(win.calls.length,2);
  delete window.sciautoDesktop;
  await assert.rejects(rpcRequest("projects"),{status:403,message:"请从本机 SCIAuto 启动窗口打开"});
  assert.equal(win.calls.length,3);
});

test("a delayed rejection from before a heartbeat uses the renewed session without a second check",async t=>{
  let probes=0;
  const win=setup(t,async()=>{probes++;return false;},auth=>{
    if (auth==="Bearer second") return Response.json({ready:true});
    win.rotate();
    return expired();
  });
  assert.deepEqual(await rpcRequest("storage-preflight"),{ready:true});
  assert.equal(probes,0);
  assert.equal(win.calls.length,2);
});

test("an unconfirmed bridge reply does not trigger a retry",async t=>{
  for (const changed of [true,false]) {
    const win=setup(t,async()=>{
      if (!changed) return true;
      win.rotate();
      throw Error("bridge closed");
    },expired);
    await assert.rejects(rpcRequest("projects"),{status:403});
    assert.equal(win.calls.length,1);
  }
});

test("a transport failure while reading can retry once after a new session",async t=>{
  const win=setup(t,async()=>{win.rotate();return true;},auth=>{
    if(auth==="Bearer first") throw TypeError("Failed to fetch");
    return Response.json({projects:[]});
  });
  assert.deepEqual(await rpcRequest("projects"),{projects:[]});
  assert.equal(win.calls.length,2);
});
