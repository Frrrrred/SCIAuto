import test from "node:test";
import assert from "node:assert/strict";
import {h, loadShell, mount, tick} from "./tests/shell_dom.mjs";

const [{createProjectDownloads,DownloadPanel},{rpcRequest}] =
  await loadShell("components/project-downloads.js","api/rpc-client.js");
const file = name => ({path:"sub/"+name,ticket:"t",name});
const folder = {path:"C:\\Output",version:"first"};
const settle = async () => {await tick(); await tick();};
const delivered = {name:"A (1).txt",size:2};

test("queue serializes and deduplicates requests, preserves filters across remounts and retries once",async t=>{
  let release, fail=true;
  const {box,root}=mount(t), calls=[], locations=[];
  const q=createProjectDownloads("p",async (op,args)=>{
    if(op==="download-folder")return folder;
    if(op==="save-download")return {...delivered,name:args.name==="A.txt"?delivered.name:args.name};
    calls.push(args.item.name);
    assert.equal(args.project,"p");
    if(calls.length===1)await new Promise(done=>release=done);
    if(fail && calls.length===2)throw Error("连接中断");
    return {blob:new Blob(["ab"])};
  },{isDesktopApp:true,revealPath:path=>{locations.push(path);return true;}});
  const panel=()=>root.render(h(DownloadPanel,{queue:q}));
  const click=label=>{
    const el=box.all().find(el=>el.tagName==="BUTTON" && el.textContent===label);
    assert.ok(el,label+" missing in "+box.textContent);
    el.fire("click");
  };
  panel();
  q.enqueue(file("A.txt")); q.enqueue(file("A.txt")); q.enqueue(file("B.txt"));
  await settle();
  assert.deepEqual(calls,["A.txt"]);
  assert.match(box.textContent,/排队/);
  release(); await settle();
  assert.deepEqual(calls,["A.txt","B.txt"]);
  assert.match(box.textContent,/连接中断/);
  click("定位"); await settle();
  assert.deepEqual(locations,["C:\\Output\\A (1).txt"]);
  click("失败"); await settle();
  root.render(null); await settle(); panel(); await settle();
  assert.doesNotMatch(box.textContent,/A \(1\)/);
  fail=false;
  click("重试"); await settle();
  assert.deepEqual(calls,["A.txt","B.txt","B.txt"]);
  assert.match(box.textContent,/已保存/);
  click("清除已处理"); await settle();
  assert.doesNotMatch(box.textContent,/B.txt/);
});

test("disposal before a delayed read cancels every pending save, even when transport ignores abort",async()=>{
  let resolve, signal;
  const calls=[];
  const q=createProjectDownloads("p",async(op,args,s)=>{
    calls.push(op);
    if(op==="download-folder")return folder;
    signal=s;
    return new Promise(done=>resolve=done);
  },{isDesktopApp:true});
  q.enqueue(file("A")); q.enqueue(file("B")); await settle();
  q.dispose();
  resolve({blob:new Blob(["xx"])});
  await settle();
  assert.equal(signal.aborted,true);
  assert.equal(calls.filter(x=>x==="host-download").length,1);
  assert.ok(!calls.includes("save-download"));
});

test("save validates byte count and filename and retry reads the new folder version",async()=>{
  const versions=[];
  let version=1;
  const q=createProjectDownloads("p",async(op,args)=>{
    if(op==="host-download")return {base64:"YWI="};
    if(op==="download-folder")return {...folder,version:String(args.op==="choose"?++version:version)};
    versions.push(args.version);
    assert.equal(await args.blob.text(),"ab");
    return [{name:"..\\unsafe",size:2},{name:"A",size:3},delivered][versions.length-1];
  },{isDesktopApp:true});
  q.enqueue(file("A"));await settle();
  for(let i=0;i<2;i++){
    const [row]=q.getSnapshot().rows;
    assert.equal(row.status,"failed");
    assert.equal(row.location,undefined);
    await q.configure("choose");
    q.retry(row.id);await settle();
  }
  assert.deepEqual(versions,["1","2","3"]);
  assert.equal(q.getSnapshot().rows[0].status,"saved");
});

test("binary save uses the existing desktop API and passes the unmodified Blob",async t=>{
  const blob=new Blob(["xx"]), controller=new AbortController();
  t.mock.method(globalThis,"fetch",async(url,options)=>{
    assert.equal(url,"/local/save-download");
    assert.equal(options.body,blob);
    assert.equal(options.signal,controller.signal);
    assert.equal(options.headers["X-SCIAuto-Folder"],folder.version);
    assert.equal(options.headers["X-SCIAuto-Name"],encodeURIComponent("甲.txt"));
    assert.equal(options.headers["Content-Type"],"application/octet-stream");
    return Response.json(delivered);
  });
  assert.deepEqual(await rpcRequest("save-download",{name:"甲.txt",blob,version:folder.version},controller.signal),delivered);
});

test("browser handoff never claims a local save or offers to reveal the file",async t=>{
  const names=[];
  const old=globalThis.document;
  globalThis.document={createElement:()=>({click(){names.push(this.download);}})};
  t.after(()=>{if(old)globalThis.document=old;else delete globalThis.document;});
  t.mock.method(globalThis,"setTimeout",(fn,ms,...args)=>ms===15000?fn():setImmediate(fn,...args));
  const q=createProjectDownloads("p",async(op,args)=>{
    assert.equal(op,"host-download");
    return {blob:new Blob([]),name:args.item.name};
  });
  for(let i=0;i<23;i++)q.enqueue(file("result"+i));
  await settle();
  assert.equal(names.length,23);
  const {rows}=q.getSnapshot();
  assert.equal(rows.length,20);
  assert.ok(rows.every(r=>r.status==="browser" && !r.location && !r.item));
});

test("choosing a directory pauses waiting files, and publishing to a changed folder requires a new click",async()=>{
  let choose;
  const ops=[];
  const q=createProjectDownloads("p",async(op,args)=>{
    ops.push(op);
    if(op==="download-folder"){
      if(args.op==="choose")return new Promise(done=>choose=done);
      return ops.length>2?{...folder,version:"updated"}:folder;
    }
    if(op==="host-download")return {blob:new Blob(["xx"])};
    throw Error("目录已改变");
  },{isDesktopApp:true});
  const pending=q.configure("choose");
  await settle(); q.enqueue(file("A")); await settle();
  assert.deepEqual(ops,["download-folder","download-folder"]);
  choose({...folder,version:"updated"}); await pending; await settle();
  assert.equal(q.getSnapshot().rows[0].error,"目录已改变");
  assert.equal(ops.filter(op=>op==="save-download").length,1);
});

test("another window changing the destination cannot redirect the rest of a batch",async()=>{
  const moved={path:"D:\\Changed",version:"second"},saved=[];
  const q=createProjectDownloads("p",async(op,args)=>{
    if(op==="download-folder")return saved.length?moved:folder;
    if(op==="host-download")return {blob:new Blob(["ab"])};
    saved.push(args.version);
    return delivered;
  },{isDesktopApp:true});
  q.enqueue(file("A"));q.enqueue(file("B"));q.enqueue(file("C"));
  await settle();
  assert.deepEqual(saved,["first"]);
  const [,b,c]=q.getSnapshot().rows;
  assert.equal(b.status,"failed");
  assert.equal(c.status,"failed");
  assert.match(b.error,/目录已改变/);
  q.retry(b.id);await settle();
  assert.deepEqual(saved,["first","second"]);
});

test("a cancelled or failed chooser must not drain pending downloads into the previous path",async()=>{
  for(const fail of [true,false]){
    const q=createProjectDownloads("p",async(op,args)=>{
      assert.equal(op,"download-folder");
      if(args.op==="choose" && fail)throw Error("选择失败");
      return folder;
    },{isDesktopApp:true});
    const choosing=q.configure("choose");q.enqueue(file("A"));
    await choosing;await settle();
    assert.match(q.getSnapshot().rows[0].error,/目录未确认/);
  }
});

test("a late reveal failure cannot restore a cleared file path",async()=>{
  let finish;
  const q=createProjectDownloads("p",async op=>op==="download-folder"?folder:
    op==="host-download"?{blob:new Blob(["ab"])}:delivered,
    {isDesktopApp:true,revealPath:()=>new Promise(done=>finish=done)});
  q.enqueue(file("A"));await settle();
  const pending=q.reveal(q.getSnapshot().rows[0]);
  q.clear();finish(false);await pending;
  assert.equal(q.getSnapshot().message,"");
});
