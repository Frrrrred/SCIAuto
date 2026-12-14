import assert from "node:assert/strict";
import test from "node:test";
import { registerHooks } from "node:module";
import { loadShell, mount, h, tick } from "./tests/shell_dom.mjs";

// The compatibility renderer supplies these visual shells. Both paths use
// the production state machines, diff rows, buttons and event handlers.
const shells = {
  "./CheckListIcon-BvuMuQeM.js":"export const t=()=>null;",
  "./sciauto-actions.js":"export const ToolCard=p=>p.children;",
  "./sciauto-edit-conflict.js":"export const EditDialog=()=>null,DiffRows=()=>null,HunkReviewList=()=>null,SemanticDiffSummary=()=>null;",
  "./sciauto-review-comments.js":"export const InlineCommentComposer=()=>null;",
  "./sciauto-member-picker.js":"export const MemberPicker=()=>null;",
};
const hooks=registerHooks({resolve(id,ctx,next){
  if (id==="./sciauto-split-diff-reviewer.js")
    return {url:new URL("./ui/split-diff-reviewer.js",import.meta.url).href,shortCircuit:true};
  if (id in shells) return {url:"data:text/javascript,"+encodeURIComponent(shells[id]),shortCircuit:true};
  return next(id,ctx);
}});
const [{OpenSessionChangesSummaryBar:Summary},{FileChangeCard:Card}]=
  await loadShell("../ui/split-diff-reviewer.js","../ui/file-changes.js");
hooks.deregister();

const event={id:"e1",status:"pending",oldsha:"A",newsha:"B",path:"paper.md"};
const done={event:event.id,status:"done",checkpointId:"cp",remainingHunks:0};
function page({page:i,row,column},count=2) {
  return {path:event.path,baseSha:"A",proposedSha:"B",page:i,row,column,count,
    next:i+1<count?[i+1,0,0]:null,
    hunks:[{index:i,id:"part"+i,added:1,removed:0,header:"change"+i,
      lines:[{type:"add",oldLine:null,newLine:10+i,text:"paragraph "+i}]}]};
}

async function panel(t,Component,{read=page,write=()=>done,version,refresh,row=event}={}) {
  const {root,box,find}=mount(t),calls=[],applied=[],opened=[];
  const request=async(op,payload,signal)=>{
    const {args}=payload;
    const action=payload.op || op;
    calls.push({action,args:args||payload,signal});
    if(action==="r12-hunk-diff")return read(args);
    if(action==="r12-hunk-apply" || action==="edit-apply")return write(args||payload);
    if(action==="edit-version")return version?.(payload);
    if(action==="r12-comment-manage")return {comments:[],comment:{id:"c"}};
    throw Error(op);
  };
  const sync=async result=>{applied.push(result);await refresh?.();};
  const show=async (change=row,chat="chat",writable=true)=>{
    const common={request,writable};
    const props=Component===Summary?{project:"p",chat,fileChanges:[change],onApplied:sync}:
      {scope:{project:"p",chat},row:change,open:r=>opened.push(r),refresh:sync};
    root.render(h("main",null,h(Component,{...common,...props})));
    await tick();
  };
  const button=label=>box.all().find(n=>n.tagName==="BUTTON" && n.textContent.includes(label));
  const click=async node=>{assert.ok(node,"expected control");node.fire("click");await tick();};
  await show();
  if(Component===Summary)await click(button("双栏审阅"));
  return {box,find,button,click,show,opened,applied,actions:op=>calls.filter(r=>r.action===op),
    apply:()=>Component===Summary?find("data-apply-selected-hunks","e1"):button("确认所选块"),
    reject:()=>Component===Summary?find("data-revert-all-hunks","e1"):button("全部回退")};
}

for (const Component of [Summary,Card]) {
  const name=Component===Summary?"open":"compatibility";
  test(name+" · reject all excludes unseen file changes and retires the completed event",async t=>{
    const ui=await panel(t,Component);
    await ui.click(ui.reject());
    assert.deepEqual(ui.actions("r12-hunk-apply").map(r=>r.args.excludedRanges),[[[0,1]]]);
    assert.equal(ui.applied.length,1);
    assert.equal(ui.reject(),undefined);
  });
  test(name+" · preserve choices through long-line continuations, forward and back",async t=>{
    const ui=await panel(t,Component,{read:args=>{
      const d=page(args);
      if(args.page===0 && !args.column)d.next=[0,0,1000];
      return d;
    }});
    await ui.click(ui.apply());
    assert.equal(ui.actions("r12-hunk-apply").length,0);
    await ui.click(ui.find("data-hunk-accept-toggle","part0"));
    await ui.click(ui.button("下一页"));
    assert.equal(ui.actions("r12-hunk-diff")[1].args.column,1000);
    await ui.click(ui.apply());assert.equal(ui.actions("r12-hunk-apply").length,0);
    await ui.click(ui.button("下一页"));await ui.click(ui.button("上一页"));
    assert.match(ui.box.textContent,/已跳过此块/);
    await ui.click(ui.apply());
    assert.deepEqual(ui.actions("r12-hunk-apply").map(r=>r.args),[
      {chat:"chat",event:"e1",baseSha:"A",proposedSha:"B",finishReview:true,excludedRanges:[[0,0]]}]);
  });
  test(name+" · reject changed page identity and surface a retry",async t=>{
    let bad=true;
    const ui=await panel(t,Component,{read:a=>({...page(a),proposedSha:a.page && bad?"wrong":"B"})});
    await ui.click(ui.button("下一页"));
    assert.ok(ui.find("role","alert"));
    if(ui.apply())await ui.click(ui.apply());
    assert.equal(ui.actions("r12-hunk-apply").length,0);
    bad=false;await ui.click(ui.button("重试"));
    assert.ok(ui.find("data-hunk-id","part1"));
  });
  test(name+" · lost write reply is never resent and a malformed result cannot report success",async t=>{
    for(const write of [()=>{throw Error("lost reply");},()=>({...done,event:"wrong"}),()=>({...done,remainingHunks:1})]){
      const ui=await panel(t,Component,{read:a=>page(a,1),write});
      await ui.click(ui.apply());
      assert.equal(ui.actions("r12-hunk-apply").length,1);
      assert.equal(ui.applied.length,0);assert.ok(ui.find("role","alert"));
    }
  });
  test(name+" · double clicks and failed refresh cannot repeat a committed write",async t=>{
    const wait=Promise.withResolvers();
    const ui=await panel(t,Component,{read:a=>page(a,1),write:()=>wait.promise,refresh:()=>{throw Error("refresh error");}});
    const button=ui.apply();button.fire("click");button.fire("click");await tick();
    assert.equal(ui.actions("r12-hunk-apply").length,1);
    wait.resolve(done);await tick();
    assert.match(ui.box.textContent,/刷新/);assert.equal(ui.apply(),undefined);
    await ui.click(ui.button("重试刷新"));
    assert.equal(ui.actions("r12-hunk-apply").length,1);
  });
  test(name+" · late reads cannot bleed across chats or same-length history updates",async t=>{
    const wait=Promise.withResolvers();
    const ui=await panel(t,Component,{read:a=>a.chat==="chat"?wait.promise:page(a,1)});
    await ui.show(event,"new-chat");
    if(ui.button("双栏审阅"))await ui.click(ui.button("双栏审阅"));
    wait.resolve({...page({page:1,row:0,column:0})});await tick();
    assert.ok(ui.actions("r12-hunk-diff")[0].signal.aborted);
    assert.ok(ui.find("data-hunk-id","part0"));
    await ui.show({...event,status:"conflict"},"new-chat");
    assert.equal(ui.apply(),undefined);
    assert.equal(ui.find("data-hunk-accept-toggle","part0"),undefined);
  });
}

test("deletion-only lines cannot attach a note to an unrelated proposal line",async t=>{
  const ui=await panel(t,Summary,{read:a=>{
    const d=page(a,1);
    d.hunks[0].lines=[{type:"del",oldLine:4,newLine:null,text:"old paragraph"}];
    return d;
  }});
  assert.ok(ui.find("data-hunk-id","part0"));
  assert.equal(ui.find("data-line-comment-plus","4"),undefined);
});

test("compatibility · version buttons refuse mismatched hashes and a later file cannot open an old reply",async t=>{
  const wait=Promise.withResolvers();
  const ui=await panel(t,Card,{version:p=>p.side==="before"?wait.promise:{text:"wrong",sha:"stale"}});
  await ui.click(ui.find("aria-label","打开拟写版本"));assert.equal(ui.opened.length,0);
  await ui.click(ui.find("aria-label","打开修改前"));
  await ui.show({...event,id:"e2"});wait.resolve({text:"old",sha:"A"});await tick();
  assert.equal(ui.opened.length,0);
});

test("finished proposals bind line comments to the original proposal and retain input on a bad receipt",async t=>{
  const row={...event,status:"done",newsha:"final"};
  const ui=await panel(t,Summary,{row,read:a=>page(a,1)});
  await ui.click(ui.find("data-line-comment-plus","10"));
  const field=ui.find("data-line-comment-input","true");
  field.value="check coefficient";field.fire("input");await tick();
  const submit=ui.find("data-line-comment-submit","true");
  submit.fire("click");submit.fire("click");await tick();
  const adds=ui.actions("r12-comment-manage").filter(r=>r.args.action==="add");
  assert.equal(adds.length,1);
  assert.equal(adds[0].args.anchor.side,"proposal");
  assert.equal(adds[0].args.anchor.sourceSha,"B");
  assert.ok(ui.find("role","alert"));
  assert.equal(ui.find("data-line-comment-input","true").value,"check coefficient");
});

test("collapsing an open review keeps exclusions and never fetches all comments per file",async t=>{
  const ui=await panel(t,Summary,{read:a=>page(a,1)});
  await ui.click(ui.find("data-hunk-accept-toggle","part0"));
  await ui.click(ui.button("收起审阅"));await ui.click(ui.button("双栏审阅"));
  assert.match(ui.box.textContent,/已跳过此块/);
  assert.equal(ui.actions("r12-hunk-diff").length,1);
  assert.equal(ui.actions("r12-comment-manage").length,1);
});

test("a compatibility whole-file save is explicit, validates disk identity and locks on success",async t=>{
  const ui=await panel(t,Card,{read:a=>page(a,1),version:()=>({added:1,removed:0,lines:[]}),write:()=>({...event,status:"done"})});
  assert.equal(ui.button("应用"),undefined);
  await ui.click(ui.button("整篇视图"));
  await ui.click(ui.find("aria-label","核对并继续保存"));
  assert.equal(ui.actions("edit-apply").length,1);
  assert.equal(ui.applied.length,1);
  assert.equal(ui.find("aria-label","核对并继续保存"),undefined);
});

test("read-only and malformed page data cannot expose a write path",async t=>{
  const ui=await panel(t,Summary,{read:a=>({...page(a),next:[0,0,0]})});
  assert.ok(ui.find("role","alert"));
  assert.equal(ui.apply(),undefined);
  await ui.show(event,"chat",false);
  assert.equal(ui.reject(),undefined);
});

test("a file list shares one conversation comment basket, even when several diffs are open",async t=>{
  const {root,box}=mount(t),actions=[];
  async function request(op,{op:action,args}) {
    actions.push(action);
    return action==="r12-hunk-diff"?page(args,1):{items:[]};
  }
  root.render(h(Summary,{project:"p",chat:"c",request,fileChanges:[event,{...event,id:"e2"}]}));
  box.all().find(n=>n.tagName==="BUTTON"&&n.textContent==="双栏审阅").fire("click");await tick();
  assert.equal(actions.filter(s=>s==="r12-hunk-diff").length,2);
  assert.equal(actions.filter(s=>s==="r12-comment-manage").length,1);
});
