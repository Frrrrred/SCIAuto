import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {runInNewContext} from "node:vm";

test("the live quota card separates unverified CC Switch routes from admitted routes",()=>{
  const file=readFileSync(new URL("./ui/hosts.in.js",import.meta.url),"utf8");
  const part=file.slice(file.indexOf("function TriHostQuotaAndCatalogCard"),file.indexOf("function HostSummary"));
  const rows=[{status:"admitted",label:"Verified fixture",group:"Local",id:"m1"},
              {status:"unverified",label:"Channel unverified",group:"CC Switch",id:"m2"}];
  const quota={catalog:rows,a6apiCount:0,countSource:"process ledger",pools:{}};
  const h=(tag,attrs,...children)=>({tag,attrs,children:children.flat()});
  const Q={useState:initial=>[initial===null?quota:initial,()=>{}],useEffect:()=>{}};
  const render=runInNewContext(part+";TriHostQuotaAndCatalogCard",{h,Q,GaugeMeterSvg:"svg",QuotaObservation:"quota-observation"});
  const tree=render({});
  const groups=tree.children.filter(c=>c?.tag==="details");
  assert.equal(groups.length,2);
  assert.match(JSON.stringify(groups[0]),/Verified fixture/);
  assert.doesNotMatch(JSON.stringify(groups[0]),/Channel unverified/);
  assert.match(JSON.stringify(groups[1]),/Channel unverified/);
  assert.doesNotMatch(JSON.stringify(groups[1]),/Verified fixture/);
});

test("a partially reported zero is visibly a lower bound",()=>{
  const file=readFileSync(new URL("./ui/hosts.in.js",import.meta.url),"utf8");
  const part=file.slice(file.indexOf("function TriHostQuotaAndCatalogCard"),file.indexOf("function HostSummary"));
  const quota={catalog:[],a6apiCount:0,pools:{agy_claude:{label:"Claude",usedTokens:0,rounds:1,partialRounds:1,unreportedRounds:0}}};
  const h=(tag,attrs,...children)=>({tag,attrs,children:children.flat()});
  const Q={useState:x=>[x===null?quota:x,()=>{}],useEffect:()=>{}};
  const render=runInNewContext(part+";TriHostQuotaAndCatalogCard",{h,Q,GaugeMeterSvg:"svg",QuotaObservation:"quota-observation"});
  const displayed=JSON.stringify(render({}));
  assert.match(displayed,/至少 0 tok/);
  assert.match(displayed,/1 个回合仅报告单边用量/);
});
