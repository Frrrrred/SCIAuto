import assert from "node:assert/strict";
import test from "node:test";
import {readFile} from "node:fs/promises";
const source=await readFile(new URL("./ui/command-card.js",import.meta.url),"utf8");
const mocks="const react=()=>({createElement:(type,props,...children)=>({type,props,children})}), ToolCard='original-card', TerminalBody='original-terminal', FileIcon='icon';";
const code=mocks+source.replace(/^import .*;$/gm,"");
const {CommandCard,locateCommand}=await import("data:text/javascript;base64,"+Buffer.from(code).toString("base64"));
function card(result){
  return CommandCard({detail:{call:"a",args:{argv:["requested"]},result},title:"计数"});
}
function propsOf(tree,type){
  if(tree?.type===type)return tree.props;
  return tree?.children?.map(n=>propsOf(n,type)).find(Boolean);
}
test("argv with a space or apostrophe stays one argument; exact streams and exit survive",()=>{
  const result={command:["tool","station id","it's",""],exit:1,ok:false,transcript:{cwd:"/project",stdout:"partial\n",stderr:"error\n"}};
  const body=propsOf(card(result),"original-terminal");
  assert.equal(body.command,`tool 'station id' 'it'"'"'s' ''`);
  assert.equal(body.error,true);
  assert.ok(body.output.indexOf("partial\n")<body.output.indexOf("error\n"));
  assert.match(JSON.stringify(card(result)),/退出码 1/);
});
test("old and incomplete receipts identify evidence actually available",()=>{
  const old=card({command:["tool"],exit:0,ok:true,output:{cwd:"/old",fields:["count"]}});
  assert.match(JSON.stringify(old),/结构化/);assert.match(JSON.stringify(old),/\/old/);
  const failure=card({command:["tool"],exit:2,ok:false,error:"old tail"});
  assert.match(JSON.stringify(failure),/历史错误摘要/);
  assert.match(JSON.stringify(failure),/未记录/);
  const unknown=card({ok:false,error:"未调度"});
  assert.match(JSON.stringify(unknown),/申请的命令/);
  assert.doesNotMatch(JSON.stringify(unknown),/退出码 0/);
});
test("locating an event opens only a closed target and focuses it",()=>{
  const clicks=[];const button={getAttribute:()=>opened?"true":"false",click:()=>{opened=true;clicks.push("click")},focus:()=>clicks.push("focus")};
  let opened=false;
  globalThis.document={getElementById:id=>id==="command-a"?{querySelector:()=>button,scrollIntoView:()=>clicks.push("scroll")}:null};
  locateCommand("missing");locateCommand("a");locateCommand("a");
  assert.deepEqual(clicks,["click","scroll","focus","scroll","focus"]);
});
