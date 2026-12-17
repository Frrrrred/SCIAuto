import test from "node:test";
import assert from "node:assert/strict";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";

const [{ConversationWorkspace}] = await loadShell("workspaces/conversation-workspace.js");

function timeline(t) {
  const {root,box} = mount(t);
  async function draw(name, value) {
    const tools=[{name,value}];
    const messages=[{role:"assistant",turn:"one",content:"文献核对",tools}];
    root.render(h(ConversationWorkspace,{session:{id:"c",messages},activeProject:{id:"p"}}));
    await tick();
    return box.textContent;
  }
  async function expand() {
    box.all().find(node=>node.className==="sciauto-worked-hit").fire("click");
    await tick();
    return box.textContent;
  }
  return {draw,expand};
}

test("the conversation distinguishes empty sources, timeouts, partial records and throttling", async t=>{
  const {draw,expand}=timeline(t);
  const value=JSON.stringify({ok:true,count:1,query:"private-query",coverage:{status:"partial",attempts:[
    {source:"Crossref",state:"ok",count:1},
    {source:"arXiv",state:"empty",count:0},
    {source:"EuropePMC",state:"timeout",count:0,error:"private-error"},
    {source:"OpenAlex",state:"rate_limited",httpStatus:429,retryAfterSeconds:32,count:0},
  ]},papers:[{title:"A real title",doi:"10.1016/example"}]});
  const summary=await draw("sciauto_literature_search",value);
  assert.match(summary,/文献检索.*1 条.*部分/);
  assert.match(summary,/Europe PMC 超时/);
  assert.match(summary,/OpenAlex 限流.*429/);
  assert.doesNotMatch(summary,/private-|A real title/);
  const expanded=await expand();
  assert.match(expanded,/Crossref 1 条.*arXiv 无结果/);
  assert.match(expanded,/32 秒/);
  assert.match(expanded,/A real title.*10\.1016\/example/);
  assert.doesNotMatch(expanded,/private-/);
});

test("zero matches are not failures and total failures are not zero matches",async t=>{
  const {draw}=timeline(t);
  const receipt=(status,state)=>({ok:false,count:0,coverage:{status,attempts:[{source:"arXiv",state,count:0}]}});
  const empty=await draw("sciauto_literature_search",receipt("complete","empty"));
  assert.match(empty,/arXiv 无结果/);
  assert.doesNotMatch(empty,/检索失败/);
  const failed=await draw("sciauto_literature_search",receipt("failed","dns_error"));
  assert.match(failed,/检索失败.*arXiv 域名解析失败/);
  assert.doesNotMatch(failed,/无结果/);
});

test("a discovered MCP search distinguishes capped, unknown, blocked and cached results",async t=>{
  const {draw,expand}=timeline(t);
  const receipt={ok:true,cached:true,count:2,sourcesQueried:["arxiv","pubmed","dblp"],items:[],coverage:{
    status:"partial",truncated:true,attempts:[
      {source:"arxiv",state:"partial",normalizedCount:1},
      {source:"pubmed",state:"unknown",normalizedCount:1},
      {source:"dblp",state:"failed",errorCode:"access_gate"},
    ]}};
  const text=await draw("sciauto_call_tool",receipt);
  assert.match(text,/文献检索.*2 条.*缓存/);
  assert.match(text,/DBLP 访问受限/);
  const details=await expand();
  assert.match(details,/arXiv 1 条（部分）/);
  assert.match(details,/PubMed 1 条（覆盖未知）/);
  assert.doesNotMatch(details,/检索失败/);
});

test("page, search and literature read labels track actual results without trusting raw titles or URLs",async t=>{
  const {draw,expand}=timeline(t);
  const page={ok:false,status:"human_required",needsHumanTakeover:true,title:"private-title",
    url:"https://user:private-pass@site.example/a?q=private-topic#private-mark",
    bookmark:"private-bookmark",token:"private-token",input:{q:"private-input"}};
  const summary=await draw("sciauto_browser_research",page);
  assert.match(summary,/读取网页.*需人工处理/);
  assert.doesNotMatch(summary,/private-/);
  const details=await expand();
  assert.doesNotMatch(details,/private-(pass|topic|mark|bookmark|token|input)/);
  assert.match(details,/https:\/\/site.example\/a/);
  assert.match(await draw("sciauto_web_search",{ok:true,status:"ok",source:"wiby",count:3}),/网页搜索.*Wiby.*3 条/);
  assert.match(await draw("sciauto_web_search",{ok:true,status:"empty",source:"wikipedia",count:0}),/Wikipedia.*无结果/);
  assert.match(await draw("sciauto_literature_read",{ok:true,source:"OpenAlex",excerpts:["abstract"]}),/读取文献.*OpenAlex.*摘要/);
});

test("unrecognized sources and stale tool results cannot invent successful remote access",async t=>{
  const {draw,expand}=timeline(t);
  assert.doesNotMatch(await draw("sciauto_literature_search",{ok:true,count:42,coverage:{attempts:[
    null,{source:"private-token",state:"bogus",count:-1},
  ]}}),/private-|成功|完成/);
  assert.doesNotMatch(await draw("sciauto_browser_research",{ok:true,excerpt:""}),/已读取|成功/);
  const other=await draw("sciauto_call_tool",{ok:true,coverage:{status:"complete"},other:"ordinary result"});
  assert.doesNotMatch(other,/文献检索/);
  assert.match(await expand(),/ordinary result/);
});

test("catalog aliases identify their real upstream, including fallback and empty limited coverage",async t=>{
  const {draw}=timeline(t);
  const text=await draw("paper_search",{ok:true,count:3,coverage:{status:"partial",fallbackSources:["crossref"],attempts:[
    {source:"base",provider:"openalex",state:"partial",normalizedCount:0},
    {source:"acm",provider:"crossref",state:"complete",normalizedCount:2},
    {source:"crossref",provider:"crossref",state:"complete",normalizedCount:1},
  ]}});
  assert.match(text,/BASE（经 OpenAlex） 0 条（部分）/);
  assert.match(text,/ACM（经 Crossref） 2 条/);
  assert.match(text,/Crossref 1 条（补充）/);
  assert.doesNotMatch(text,/无结果/);
});

test("tool errors never look like successful retrieval and never echo diagnostic text",async t=>{
  const {draw,expand}=timeline(t);
  assert.match(await draw("sciauto_call_tool",{ok:true,needsHumanTakeover:false,url:"https://example.org",excerpt:"Text",truncated:true}),
    /已读取.*节选/);
  assert.match(await draw("sciauto_call_tool",{ok:false,status:"timeout",source:"wiby",count:0}),/Wiby.*超时/);
  assert.match(await draw("sciauto_literature_read",{ok:false,error:"private-error"}),/未读取到文献/);
  assert.match(await draw("sciauto_literature_read",{ok:true,source:"EuropePMC-XML",excerpts:["text"],warnings:["raw"]}),
    /Europe PMC.*摘录.*部分来源异常/);
  assert.match(await draw("sciauto_web_search",{ok:false,source:"wiby",count:0}),/搜索失败/);
  assert.match(await draw("sciauto_literature_search",{ok:false,error:"private-error"}),/检索失败/);
  assert.doesNotMatch(await expand(),/private-error/);
  assert.match(await draw("sciauto_browser_research",{ok:true,excerpt:{trim:false}}),/未确认/);
  assert.match(await draw("sciauto_browser_research",{ok:true,excerpt:"Data"}),/已读取/);
  assert.match(await draw("sciauto_browser_research",{ok:false,status:"tls_error"}),/证书或连接异常/);
  assert.match(await draw("sciauto_browser_research",{ok:false}),/读取失败/);
  assert.match(await draw("sciauto_literature_search",{ok:true,count:1,coverage:{status:"complete",attempts:[
    {source:"Crossref",state:"ok",count:1},
  ]}}),/Crossref 1 条/);
});
