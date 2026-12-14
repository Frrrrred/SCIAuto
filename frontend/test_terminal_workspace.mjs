import test from "node:test";
import assert from "node:assert/strict";
import {loadShell,h,tick,mount} from "./tests/shell_dom.mjs";

const [{HostTerminal,parseAnsiSegments,normalizeTerminalBuffer}]=await loadShell("terminal-open.js");
const settle=async()=>{await tick();await tick();};

function fixture(t) {
  const events=[], leases=new Map();
  let generation=0;
  const f={ids:["A"], text:"original", closed:true, events,
    handlers:{}, list:op=>events.filter(e=>e.op===op)};
  const request=async(op,p)=>{
    events.push({op,...p});
    if (f.handlers[op]) return f.handlers[op](p);
    if (op==="terminal-workspace") return {sessions:f.ids.map((id,i)=>({id,number:i+1}))};
    if (op==="terminal-attach") {
      const connection=p.session+"-"+(++generation);
      leases.set(p.session,connection);
      return {connection,sequence:0};
    }
    if (op==="terminal-detach") {
      for (const [id,lease] of leases) if(lease===p.connection) leases.delete(id);
      return {detached:true};
    }
    if (op==="terminal-close") return {closed:true};
    assert.ok([...leases.values()].includes(p.session),"stale connection");
    if(op==="terminal-read") return {text:f.text,cursor:p.cursor+1,closed:f.closed};
    return {sequence:p.sequence};
  };
  f.panel=async(props={})=>{
    const {box,root,find}=mount(t);
    const render=async opts=>{root.render(h(HostTerminal,{request,...props,...opts}));await settle();};
    await render();
    const button=label=>find("aria-label",label)||box.all().find(n=>n.tagName==="BUTTON"&&n.textContent===label);
    const click=async label=>{assert.ok(button(label),label);button(label).fire("click");await settle();};
    return {box,root,find,render,click,button,screen:()=>find("aria-label","终端输出回显区")};
  };
  return f;
}

test("an empty terminal offers one retry action and still supports host selection",async t=>{
  const f=fixture(t);
  f.ids=[];
  f.handlers["terminal-create"]=()=>{throw Error("连接中断");};
  const v=await f.panel({sshHosts:[{alias:"node"}]});
  assert.ok(v.find("aria-label","选择终端目标主机"));
  assert.equal(v.button("同步"),undefined,"同步和启动终端不能重复触发同一操作");
  assert.equal(v.box.all().filter(el=>el.tagName==="BUTTON" && /连接终端|启动终端/.test(el.textContent)).length,1);
  assert.equal(f.list("terminal-create").length,1);
  f.handlers["terminal-create"]=()=>{f.ids=["B"];return {session:"B"};};
  await v.click("启动终端");
  assert.equal(f.list("terminal-create").length,2);
  assert.ok(v.screen());
});

test("HTTP errors during inventory refresh keep the shell, draft and a single recovery action",async t=>{
  const f=fixture(t);f.closed=false;
  const v=await f.panel();
  const input=()=>v.find("aria-label","终端命令输入");
  input().value="pending"; input().fire("input"); await settle();
  for (const status of [500,404]) {
    f.handlers["terminal-workspace"]=()=>{throw Object.assign(Error("无法读取终端列表"),{status});};
    await v.click("同步");
    assert.match(v.box.textContent,/无法读取终端列表/);
    assert.doesNotMatch(v.box.textContent,/PTY|重新检测|启动终端/);
    assert.match(v.screen().textContent,/original/);
    assert.equal(input().value,"pending");
  }
  delete f.handlers["terminal-workspace"];
  await v.click("同步");
  assert.doesNotMatch(v.box.textContent,/无法读取/);
  assert.equal(input().value,"pending");
  assert.equal(f.list("terminal-create").length,0);
});

test("a disappeared SSH target can be left explicitly without silently starting a local shell",async t=>{
  const f=fixture(t);
  const v=await f.panel({project:{id:"p"},sshHosts:[{alias:"node",version:"1"}]});
  const choose=async value=>{
    const picker=v.find("aria-label","选择终端目标主机");
    assert.ok(picker);
    picker.value=value;
    picker.fire("change");
    await settle();
  };
  f.handlers["ssh-terminal"]=()=>{throw Object.assign(Error("远程会话暂不可用"),{status:500});};
  await choose("ssh:node");
  assert.match(v.box.textContent,/远程会话暂不可用/);
  assert.doesNotMatch(v.box.textContent,/本机未启用|PTY/);
  await v.render({sshHosts:[]});
  assert.equal(f.list("terminal-workspace").length,1);
  assert.match(v.box.textContent,/node.*不可用/);
  assert.ok(!v.button("同步") && !v.button("启动终端"));
  await choose("__local__");
  assert.equal(f.list("terminal-workspace").length,2);
  assert.match(v.screen().textContent,/original/);
});

test("a missing local terminal component offers one retry without recommending unavailable SSH",async t=>{
  const f=fixture(t);f.ids=[];
  f.handlers["terminal-create"]=()=>{throw Error("本机终端运行组件不可用");};
  const v=await f.panel();
  assert.match(v.box.textContent,/本机终端运行组件不可用/);
  assert.doesNotMatch(v.box.textContent,/SSH|同步|启动终端/);
  f.ids=["restored"];await v.click("重新检测");
  assert.match(v.screen().textContent,/original/);
  assert.equal(f.list("terminal-create").length,1);
});

test("workspace keeps live buffers but discards removed sessions and their read positions",async t=>{
  const f=fixture(t),v=await f.panel();
  f.text="–next";
  await v.click("同步");
  assert.match(v.screen().textContent,/original–next/);
  f.ids=["B"]; f.text="other"; await v.click("同步");
  assert.doesNotMatch(v.screen().textContent,/original/);
  f.ids=["A"]; f.text="fresh"; await v.click("同步");
  assert.deepEqual(f.list("terminal-read").map(x=>x.cursor),[0,1,0,0]);
  assert.doesNotMatch(v.screen().textContent,/original|other/);
  assert.match(v.screen().textContent,/fresh/);
});

test("an invalid or ambiguous inventory never drops the active terminal or cursor",async t=>{
  const f=fixture(t),v=await f.panel();
  for (const ids of [["A","A"],[""],[1]]) {
    f.ids=ids; await v.click("同步");
    assert.match(v.box.textContent,/终端列表无效/);
    assert.match(v.screen().textContent,/original/);
  }
  assert.equal(f.list("terminal-attach").length,1);
  f.ids=["A"]; await v.click("同步");
  assert.deepEqual(f.list("terminal-read").map(r=>r.cursor),[0,1]);
});

test("simultaneous panels do not steal a lease, transfer explicitly, and resume on unmount",async t=>{
  const f=fixture(t); f.closed=false;
  const a=await f.panel({project:{id:"p"}}), b=await f.panel();
  assert.equal(f.list("terminal-attach").length,1);
  assert.match(b.box.textContent,/其他面板/);
  b.screen().fire("keydown",{key:"x"});
  await b.click("切换到此处");
  assert.ok(f.events.findIndex(r=>r.op==="terminal-detach")<f.events.findLastIndex(r=>r.op==="terminal-attach"));
  assert.equal(f.list("terminal-attach").length,2);
  a.screen().fire("keydown",{key:"y"});
  b.screen().fire("keydown",{key:"z"});await settle();
  assert.deepEqual(f.list("terminal-write").map(x=>[x.session,x.input]),[["A-2","z"]]);
  b.root.unmount();await settle();
  assert.equal(f.list("terminal-attach").length,3);
  assert.equal(f.list("terminal-read").at(-1).cursor,1);
  assert.doesNotMatch(a.box.textContent,/其他面板|stale/);
  a.root.unmount();await settle();
  assert.equal(f.list("terminal-detach").length,3);
});

test("failed sync leaves a pending stream intact, hiding it detaches and forgets output",async t=>{
  const f=fixture(t), v=await f.panel();
  f.handlers["terminal-workspace"]=()=>{throw Error("offline");};
  await v.click("同步");
  assert.match(v.box.textContent,/offline/);
  assert.match(v.screen().textContent,/original/);
  await v.render({visible:false});
  assert.equal(f.list("terminal-detach").length,1);
  delete f.handlers["terminal-workspace"];
  f.text="fresh";await v.render({visible:true});
  assert.doesNotMatch(v.screen().textContent,/original/);
  assert.equal(f.list("terminal-read").at(-1).cursor,0);
});

test("a refresh by the current owner cannot transfer control to a waiting view",async t=>{
  const f=fixture(t); f.closed=false;
  const a=await f.panel(), b=await f.panel();
  await a.click("同步");
  assert.match(b.box.textContent,/其他面板/);
  assert.doesNotMatch(a.box.textContent,/其他面板/);
  a.screen().fire("keydown",{key:"a"});await settle();
  assert.equal(f.list("terminal-write").at(-1)?.input,"a");
});

test("handoff waits for an outstanding write without repeating it or leaking its acknowledgement",async t=>{
  const f=fixture(t); f.closed=false;
  const pending=Promise.withResolvers();
  f.handlers["terminal-write"]=()=>pending.promise;
  const a=await f.panel(), b=await f.panel();
  a.screen().fire("keydown",{key:"q"});await settle();
  await b.click("切换到此处");
  assert.equal(f.list("terminal-attach").length,1);
  assert.equal(f.list("terminal-detach").length,0);
  pending.resolve({sequence:1}); await settle();
  assert.equal(f.list("terminal-detach").length,1);
  assert.equal(f.list("terminal-attach").length,2);
  assert.equal(f.list("terminal-write").length,1);
  assert.match(a.box.textContent,/其他面板/);
});

test("a closed tab forgets its bytes, alternate tabs retain their history and clear respects position",async t=>{
  const f=fixture(t); f.ids=["A","B"];
  const v=await f.panel();
  f.text="bravo"; await v.click("终端 2");
  f.text="again"; await v.click("终端 1");
  assert.match(v.screen().textContent,/originalagain/);
  await v.click("清屏");
  assert.doesNotMatch(v.screen().textContent,/original/);
  f.text="second";await v.click("关闭终端 1");
  assert.match(v.screen().textContent,/bravosecond/);
  f.text="new";await v.click("同步");await v.click("终端 1");
  assert.equal(f.list("terminal-read").at(-1).cursor,0);
  assert.doesNotMatch(v.screen().textContent,/original|bravo/);
});

test("a late read completing after tab removal cannot refill a recycled session",async t=>{
  const f=fixture(t), pending=Promise.withResolvers();
  f.handlers["terminal-read"]=()=>pending.promise;
  const v=await f.panel();
  delete f.handlers["terminal-read"];
  f.ids=["B"];await v.click("同步");
  f.ids=["A"];f.text="new";await v.click("同步");
  pending.resolve({text:"stale",closed:true,cursor:999});await settle();
  assert.doesNotMatch(v.screen().textContent,/stale/);
  assert.match(v.screen().textContent,/new/);
  assert.equal(f.list("terminal-read").at(-1).cursor,0);
});

test("terminal drafts and command history belong only to the selected session",async t=>{
  const f=fixture(t);f.ids=["A","B"];f.closed=false;
  const v=await f.panel(), input=()=>v.find("aria-label","终端命令输入");
  function type(text) { input().value=text;input().fire("input"); }
  type("first");await tick();
  v.box.all().find(e=>e.tagName==="FORM").fire("submit");await settle();
  type("draft A");await tick();
  await v.click("终端 2");
  assert.equal(input().value,"");
  input().fire("keydown",{key:"ArrowUp"});await tick();
  assert.equal(input().value,"");
  type("draft B");await tick();
  await v.click("终端 1");
  assert.equal(input().value,"draft A");
  input().fire("keydown",{key:"ArrowUp"});await tick();
  assert.equal(input().value,"first");
  input().fire("keydown",{key:"ArrowDown"});await tick();
  assert.equal(input().value,"draft A");
  await v.click("终端 2");
  assert.equal(input().value,"draft B");
  assert.deepEqual(f.list("terminal-write").map(r=>r.input),["first\r"]);
});

test("an unconfirmed close keeps output, a confirmed close releases waiting views without reattaching",async t=>{
  const f=fixture(t);f.closed=false;
  const a=await f.panel(),b=await f.panel();
  f.handlers["terminal-close"]=()=>({closed:false});
  await a.click("关闭终端 1");
  assert.match(a.box.textContent,/关闭回执/);
  assert.match(a.screen().textContent,/original/);
  delete f.handlers["terminal-close"];
  const n=f.list("terminal-attach").length;
  await a.click("关闭终端 1");
  assert.equal(f.list("terminal-attach").length,n);
  assert.equal(a.screen(),undefined);
  assert.equal(b.screen(),undefined);
});

test("creating a session requires a fresh matching inventory and new inputs are isolated",async t=>{
  const f=fixture(t);f.closed=false;
  const v=await f.panel();
  f.handlers["terminal-create"]=()=>({session:"B"});
  await v.click("新建终端会话");
  assert.match(v.box.textContent,/已改变/);
  assert.equal(f.list("terminal-attach").length,1);
  f.handlers["terminal-create"]=()=>{f.ids.push("B");return {session:"B"};};
  await v.click("新建终端会话");
  const screen=v.screen();
  screen.fire("paste",{clipboardData:{getData:()=>"paste"}});
  screen.fire("keydown",{key:"l",ctrlKey:true});
  screen.fire("keydown",{key:"ArrowUp"});
  await settle();
  assert.deepEqual(f.list("terminal-write").map(r=>[r.session,r.input]),[["B-2","paste"],["B-2","\x0c"],["B-2","\x1b[A"]]);
  assert.match(f.list("terminal-create")[1].intent,/^[a-f0-9]{32}$/);
});

test("ANSI indexed and truecolor foreground/background and resets preserve all text",()=>{
  const a=parseAnsiSegments("\x1b[1;3;4;38;5;1;48;5;15mred\x1b[22;23;24;38;5;232;48;5;196mgray\x1b[38;2;4;5;6;48;2;1;2;3mcustom\x1b[0mplain");
  assert.deepEqual(a.map(x=>x.text),["red","gray","custom","plain"]);
  assert.deepEqual(a[0].style,{bold:true,italic:true,underline:true,fg:"#ef4444",bg:"#fafafa"});
  assert.deepEqual(a[1].style,{bold:false,italic:false,underline:false,fg:"rgb(8,8,8)",bg:"rgb(255,0,0)"});
  assert.equal(a[2].style.bg,"rgb(1,2,3)");
  assert.equal(a[2].style.fg,"rgb(4,5,6)");
  assert.equal(a[3].style,null);
  assert.equal(parseAnsiSegments("\x1b[31;44mtest\x1b[39;49mnormal")[1].styled,false);
  assert.equal(normalizeTerminalBuffer("abc\r","de\r\nx\r"),"dec\nx");
  assert.equal(normalizeTerminalBuffer("","x".repeat(70000)).length,56000);
});

test("an invalid read cursor cannot rewind or poison a later reconnect",async t=>{
  const f=fixture(t), v=await f.panel();
  for(const cursor of [-1,null,NaN,1.5,"bad"]) {
    f.handlers["terminal-read"]=()=>({cursor,text:"unverified",closed:true});
    await v.click("同步");
    assert.doesNotMatch(v.screen().textContent,/unverified/);
    assert.match(v.box.textContent,/游标/);
  }
  delete f.handlers["terminal-read"];await v.click("同步");
  assert.equal(f.list("terminal-read").at(-1).cursor,1);
});

test("terminal size changes reach the current lease and a failed resize is visible",async t=>{
  const f=fixture(t);f.closed=false;
  const v=await f.panel();
  const resize=async value=>{
    const select=v.find("aria-label","终端窗口行列尺寸");
    select.value=value;select.fire("change");await settle();
  };
  await resize("132x34");
  const sizes=f.list("terminal-resize");
  assert.equal(sizes.length,2);
  assert.deepEqual(sizes.at(-1),{op:"terminal-resize",session:"A-1",cols:132,rows:34});
  f.handlers["terminal-resize"]=()=>{throw Error("resize failed");};
  await resize("80x24");
  assert.match(v.box.textContent,/resize failed/);
});

test("tab completion clears only acknowledged input and a rejected write preserves the draft", async t=>{
  const f=fixture(t);f.closed=false;
  const v=await f.panel(),input=()=>v.find("aria-label","终端命令输入");
  input().value="draft";input().fire("input");await settle();
  input().fire("keydown",{key:"Tab"});await settle();
  assert.equal(f.list("terminal-write")[0].input,"draft\t");
  assert.equal(input().value,"");
  f.handlers["terminal-write"]=()=>({sequence:0});
  input().value="keep";input().fire("input");await settle();
  input().fire("keydown",{key:"Tab"});await settle();
  assert.match(v.box.textContent,/未确认输入/);
  assert.equal(input().value,"keep");
  await v.click("同步");
  assert.equal(f.list("terminal-write").length,2);
});

test("truncation notices stay visible and cannot defeat the output bound",async t=>{
  const f=fixture(t);
  f.handlers["terminal-read"]=()=>({cursor:200,truncated:true,closed:true,text:"x".repeat(70000)+"tail"});
  const v=await f.panel();
  assert.match(v.screen().textContent,/早期终端输出.*截断/);
  assert.match(v.screen().textContent,/tail/);
  assert.ok(v.screen().textContent.length<56100);
});
