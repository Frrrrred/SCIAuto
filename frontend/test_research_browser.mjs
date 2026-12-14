import test from "node:test";
import assert from "node:assert/strict";
import {fileURLToPath} from "node:url";
import {observe} from "./research-browser.mjs";

const doi="10.1371/journal.pone.0000308", section="Results", noCancel=fileURLToPath(new URL("./absent-cancel-marker",import.meta.url));
function tab(wrong=false,heading="Results and Discussion"){
 const url="https://journals.plos.org/plosone/article?id="+doi;
 const p={innerText:"We observed 42 cases.",previousElementSibling:{id:"article.p2"},closest:()=>null};
 const h={textContent:heading,innerText:heading,parentElement:{querySelectorAll:()=>[p]}};
 globalThis.location={href:""};
 globalThis.document={title:"Example",querySelector:()=>({href:wrong?"else":url,innerText:"Article"}),
    querySelectorAll:s=>s==="button"?[{offsetWidth:1,innerText:"Save Selected Preferences and Close"}]:[h]};
 const actions=[],page={label:"p1",goto:async u=>{location.href=u;},waitForSelector:async()=>{},
    evaluate:async(fn,arg)=>fn(arg),focus:async sel=>actions.push(sel),
    keyboard:{press:async()=>{if(actions.at(-1)==="a.article-tab-1")location.href=url;}}};
 globalThis.taskSpace=async()=>({spaceId:2,page:()=>page,finish:async()=>actions.push("closed")});
 return actions;
}
test("activate the published Article control and bind the observed paragraph",async()=>{
 const actions=tab();
 const result=await observe(doi,section,noCancel);
 assert.equal(result.paragraphs[0].anchor,"article.p2");
 assert.equal(result.space,2);assert.equal(result.heading,"Results and Discussion");
 assert.equal(result.before.label,"Article");assert.equal(actions.at(-1),"closed");
 assert.ok(actions.includes("a.article-tab-1"));
});
test("changed destinations, missing headings and revoked access produce no invented quote",async()=>{
 const actions=tab(true);await assert.rejects(observe(doi,section,noCancel),/目的地/);assert.equal(actions.at(-1),"closed");
 tab(false,"Methods");const result=await observe(doi,section,noCancel);assert.deepEqual(result.paragraphs,[]);
 await assert.rejects(observe(doi,section,fileURLToPath(import.meta.url)),/停止/);
});
