import test from "node:test";
import assert from "node:assert/strict";
import {h, mount, loadShell} from "./tests/shell_dom.mjs";
import {setImmediate as tick} from "node:timers/promises";
const [{DynamicMcpBench:Bench}]=await loadShell("../ui/dynamic-mcp.js");

const row={name:"spectra",version:"1".repeat(32)}, other={name:"lab",version:"2".repeat(32)};
const schema=(name,properties={},required=[])=>({name,inputSchema:{type:"object",properties,required}});
const tools=[schema("summary",{count:{type:"integer"},flag:{type:"boolean"},ratio:{type:"number"},
  values:{type:"array"},meta:{type:"object"},label:{type:"string"}}),schema("read")];
const receipt=(tool="summary")=>({ok:true,tool,result:{tool,isError:false,content:[{type:"text",text:"done"}]}});
const catalog=(version=row.version,list=tools)=>({registrationVersion:version,catalogStatus:"complete",
  server:"offline",tools:list.map(t=>t.name),toolSchemas:list});

function fixture(t) {
  const {root,box,find}=mount(t), calls=[];
  const api={list:args=>catalog(args.version),call:args=>receipt(args.tool)};
  const request=async (action,body)=>{
    assert.equal(action,"lab-resources");
    calls.push(body);
    return api[body.op==="r15-mcp-tools"?"list":"call"](body.args);
  };
  const render=(patch={})=>root.render(h(Bench,{project:"p",items:[row,other],request,...patch}));
  const get=label=>find("aria-label",label) || box.all().find(el=>el.tagName==="BUTTON"&&el.textContent===label);
  const fill=async(label,value)=>{
    const el=get(label);
    assert.ok(el,label);
    el.value=value;el.fire(el.attrs.role==="combobox"?"change":"input");await tick();
  };
  const click=async label=>{const el=get(label);assert.ok(el,label);el.fire("click");await tick();};
  render();
  return {api,render,calls,get,fill,output:()=>get("MCP 调试输出")?.textContent,
    load:()=>click("加载工具 Schema"),call:()=>click("调用所选 MCP 工具")};
}

test("tool errors keep their details in both receipt formats and empty successes stay unverified", async t=>{
  const v=fixture(t);
  await v.load();
  for(const ok of [true,false]){
    v.api.call=()=>({ok,tool:"summary",result:{tool:"summary",isError:true,content:[{type:"text",text:"missing column"}]}});
    await v.call();
    assert.match(v.output(),/工具执行失败/);
    assert.match(v.output(),/missing column/);
  }
  v.api.call=()=>({ok:true,tool:"summary",result:{tool:"summary",isError:false,content:[]}});
  await v.call();
  assert.match(v.output(),/回执/);
  v.api.call=()=>({ok:true,tool:"summary",result:{tool:"summary",isError:false,content:[],structuredContent:{rows:0}}});
  await v.call();
  assert.match(v.output(),/"rows": 0/);
});

test("a pending discovery or invocation cannot be submitted twice, including callbacks from the same tick",async t=>{
  const v=fixture(t);
  assert.equal(v.calls.length,0);
  for(const [name,button,reply] of [["list","加载工具 Schema",catalog()],["call","调用所选 MCP 工具",receipt()]]){
    const wait=Promise.withResolvers();
    v.api[name]=()=>wait.promise;
    const click=v.get(button).events.click;
    click({});click({});await tick();
    assert.equal(v.calls.length,name==="list"?1:2);
    assert.ok(v.get("调试连接器选择").disabled);
    if(name==="call")assert.ok(v.get("MCP JSON 参数").disabled);
    wait.resolve(reply);await tick();
  }
  assert.match(v.output(),/done/);
});

test("late schema and tool replies stay in the originating project and registration",async t=>{
  const v=fixture(t), first=Promise.withResolvers();
  v.api.list=()=>first.promise;
  await v.load();
  v.render({project:"q"});
  first.resolve(catalog());await tick();
  assert.equal(v.get("MCP 工具名称"),undefined);
  assert.equal(v.output(),undefined);
  v.api.list=()=>catalog();
  await v.load();
  const pending=Promise.withResolvers();
  v.api.call=()=>pending.promise;
  await v.call();
  const updated={...row,version:other.version};
  v.render({project:"q",items:[updated]});
  pending.resolve(receipt());await tick();
  assert.equal(v.get("MCP 工具名称"),undefined);
  assert.equal(v.output(),undefined);
  v.api.list=()=>catalog(other.version);
  await v.load();
  assert.deepEqual(v.calls.at(-1),{op:"r15-mcp-tools",project:"q",args:updated});
  v.render({items:[]});
  assert.equal(v.get("动态 MCP 工具调试台"),undefined);
});

test("connector and tool changes clear all previous arguments, output and selection",async t=>{
  const v=fixture(t);
  await v.load();await v.fill("MCP JSON 参数",'{"secret":"project only"}');await v.call();
  await v.fill("MCP 工具名称","read");
  assert.equal(v.get("MCP JSON 参数").value,"{}");
  assert.equal(v.output(),undefined);
  await v.call();
  assert.deepEqual(v.calls.at(-1),{op:"r15-mcp-call",project:"p",args:{...row,tool:"read",arguments:{}}});
  await v.fill("MCP JSON 参数",'{"secret":"private"}');
  await v.fill("调试连接器选择","lab");
  assert.equal(v.get("MCP 工具名称"),undefined);
  await v.load();
  assert.equal(v.get("MCP JSON 参数").value,"{}");
  await v.call();
  assert.deepEqual(v.calls.at(-1).args,{...other,tool:"summary",arguments:{}});
});

test("the same version losing its complete catalogue invalidates the current form",async t=>{
  const v=fixture(t);
  await v.load();
  v.render({items:[{...row,catalogue:{status:"stale"}}]});
  assert.ok(!v.get("调用所选 MCP 工具"));
  await v.load();
  assert.ok(v.get("调用所选 MCP 工具"));
});

test("property names are literal data, union types accept null and optional fields are omitted",async t=>{
  const v=fixture(t);
  const properties={constructor:{type:"integer"},["__proto__"]:{type:["boolean","null"]},untyped:true,optional:{},omitted:false};
  v.api.list=()=>catalog(row.version,[schema("read",properties)]);
  await v.load();
  for(const [name,value] of [["constructor","0"],["__proto__","null"],["untyped","review"]])
    await v.fill("参数 "+name,value);
  await v.call();
  assert.deepEqual(v.calls.at(-1).args.arguments,{constructor:0,["__proto__"]:null,untyped:"review"});
});

test("a legacy schema with no explicit properties accepts a JSON object under the user profile",async t=>{
  const v=fixture(t);
  v.render({project:null});
  v.api.list=()=>catalog(row.version,[{name:"read",input_schema:{type:"object"}}]);
  await v.load();
  await v.fill("MCP JSON 参数",'{"note":"ok"}');
  await v.call();
  assert.deepEqual(v.calls.at(-1),{project:"",op:"r15-mcp-call",args:{...row,tool:"read",arguments:{note:"ok"}}});
});

test("values retain JSON types, false, zero and whitespace, and explicit JSON overrides fields",async t=>{
  const v=fixture(t);await v.load();
  for(const [name,value] of Object.entries({count:"4",flag:"false",ratio:"0.05",values:'["a",2]',meta:'{"x":1}',label:" label "}))
    await v.fill("参数 "+name,value);
  await v.fill("MCP JSON 参数",'{"count":0,"extra":"x"}');
  await v.call();
  assert.deepEqual(v.calls.at(-1).args.arguments,{count:0,extra:"x",flag:false,ratio:0.05,values:["a",2],meta:{x:1},label:" label "});
  assert.match(v.output(),/done/);
});

test("invalid values never turn into false, rounded integers, null or stringified containers on the wire",async t=>{
  const v=fixture(t);await v.load();
  for(const [name,values] of Object.entries({count:["1.5","9007199254740993"],flag:["yes"],ratio:[" ","NaN","1e400"],values:["{}"],meta:["[]"],
    json:["{","[]","null",'{"flag":"yes"}','{"nested":[1e400]}']})){
    const label=name==="json"?"MCP JSON 参数":"参数 "+name;
    for(const value of values){
      await v.fill(label,value);await v.call();
      assert.equal(v.calls.length,1,name+"="+value);
      assert.match(v.output(),/参数|JSON/);
    }
    await v.fill(label,"");
  }
  await v.call();assert.equal(v.calls.length,2);
});

test("nested JSON rejects rounded integer and underflow tokens without altering valid strings or zeros",async t=>{
  const v=fixture(t);await v.load();
  for(const token of ["9007199254740993","-9007199254740993","1e-500","-1.2E-456"]){
    for(const field of ["MCP JSON 参数","参数 meta"]){
      await v.fill(field,'{"values":[{"x":'+token+'}]}');
      await v.call();
      assert.equal(v.calls.length,1,field+" "+token);
      assert.match(v.output(),/数值/);
      await v.fill(field,"");
    }
  }
  await v.fill("MCP JSON 参数",'{"values":[0.00e-500,"1e-500","9007199254740993",5e-324,1e25]}');
  await v.call();
  assert.deepEqual(v.calls.at(-1).args.arguments.values,[0,"1e-500","9007199254740993",5e-324,1e25]);
});

test("failed, stale and malformed refreshes revoke old tools until a complete matching catalogue arrives",async t=>{
  const v=fixture(t);await v.load();
  for(const bad of [null,{...catalog(),registrationVersion:other.version},{...catalog(),catalogStatus:"stale"},
    {...catalog(),tools:["other"]},catalog(row.version,[tools[0],tools[0]]),catalog(row.version,[schema("read",[])]),
    catalog(row.version,[schema("read",{property:{type:{}}})]),catalog(row.version,[schema("read",{invalid:null})]),
    catalog(row.version,[schema("read",{invalid:{description:42}})])]){
    v.api.list=()=>bad;await v.load();
    assert.equal(v.get("MCP 工具名称"),undefined);
    assert.match(v.output(),/回执|目录/);
  }
  v.api.list=()=>{throw Error("offline");};await v.load();assert.match(v.output(),/offline/);
  v.api.list=()=>catalog(row.version,[]);await v.load();assert.match(v.output(),/未公开/);
  v.api.list=()=>({...catalog(),closeWarning:"close failed"});await v.load();assert.match(v.output(),/close failed/);
  assert.equal(v.get("MCP 工具名称").attrs["data-value"],"summary");
});

test("a required missing parameter or mismatched reply cannot produce a successful tool result",async t=>{
  const v=fixture(t);
  v.api.list=()=>catalog(row.version,[schema("read",{value:{type:"integer"}},["value"])]);
  await v.load();await v.call();
  assert.equal(v.calls.length,1);
  assert.match(v.output(),/value/);
  await v.fill("参数 value","0");
  for(const bad of [null,{ok:true,tool:"read"},receipt("other"),{...receipt("read"),ok:false},{...receipt("read"),result:receipt().result}]){
    v.api.call=()=>bad;await v.call();
    assert.match(v.output(),/回执/);assert.doesNotMatch(v.output(),/done/);
    assert.equal(v.get("参数 value").value,"0");
  }
  v.api.call=()=>{throw Error("disconnect");};await v.call();assert.match(v.output(),/disconnect/);
  v.api.call=()=>receipt("read");await v.call();assert.match(v.output(),/done/);
});
