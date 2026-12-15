import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount } from "./tests/shell_dom.mjs";

const [{ ResearchComposerDock }, { stageAttachments }] = await loadShell("components/shell-chrome.js", "api/rpc-client.js");
const official = { id:"ccs-via-official--research", label:"Research" };
const other = { id:"other", label:"ChatGPT Official" };
const catalog = { items:[official,other], recommended:official.id, version:"synthetic" };

async function composer(t) {
  const { box, root, find } = mount(t);
  const edits = [];
  const files = ["补充材料.PDF","正文.pdf","图.png"].map(name=>({name,arrayBuffer:async()=>new ArrayBuffer(0)}));
  const { uploaded, failed } = await stageAttachments(async (op,{name})=>{
    assert.equal(op,"stage-attachment");
    return {attachment:{name,stagedPath:"uploads/"+name,stagedReceipt:"synthetic"}};
  },"synthetic",files);
  assert.deepEqual(failed,[]);
  const [paper,second,image] = uploaded;
  function render(props={}) {
    root.render(h(ResearchComposerDock,{ draft:"", catalog, catalogReady:true, writable:true,
      stagedFiles:[paper], onSetDraft:value=>edits.push(value), ...props }));
    return box.textContent;
  }
  return { render, input:()=>find("aria-label","研究指令输入框"), edits, paper, second, image };
}

test("home and follow-up show the PDF page example beside one staged paper without editing the draft",async t=>{
  const {render,input,edits,paper,image}=await composer(t);
  assert.match(render(),/PDF 实际页码.*@pages:2,4-6.*默认/);
  assert.equal(input().value,"");
  const draft="检查本文的数值与图表";
  const text=render({sessionId:"chat",sessionModel:official.id,draft,stagedFiles:[image,paper]});
  assert.match(text,/提取的论文正文/);
  assert.equal(text.split("@pages:2,4-6").length,2);
  assert.equal(input().value,draft);
  assert.deepEqual(edits,[]);
});

test("the example follows model and attachment changes, including unsupported goal submissions",async t=>{
  const {render,paper,second,image}=await composer(t);
  for (const props of [
    {sessionModel:other.id}, {sessionModel:"ccs-via-official--missing"}, {catalog:{...catalog,recommended:null}},
    {stagedFiles:[]}, {stagedFiles:[image]}, {stagedFiles:[paper,second]},
    {stagedFiles:[{name:"local.pdf",ref:{name:"local.pdf",text:"inline"}}]},
    {stagedFiles:[{name:paper.name,ref:{...paper.ref,stagedReceipt:""}}]},
    {stagedFiles:[{name:paper.name,ref:{...paper.ref,stagedPath:""}}]},
    {draft:"/goal "}, {draft:"/goal 对比实验"}, {agentMode:"multi"}, {switchingModel:true}, {preparingFiles:true},
    {sending:true}, {writable:false},
  ]) {
    assert.doesNotMatch(render({draft:"审阅论文",...props}),/@pages:/,JSON.stringify(props));
  }
  assert.match(render({sessionModel:official.id,stagedFiles:[second]}),/@pages:2,4-6/);
});
