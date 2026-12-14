import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {runInNewContext} from "node:vm";
import {join} from "node:path";
function moduleText(name){
  const path=process.env.SCIAUTO_TEST_RENDERER?join(process.env.SCIAUTO_TEST_RENDERER,"sciauto-"+name+".js"):new URL("./ui/"+name+".js",import.meta.url);
  return readFileSync(path,"utf8");
}
const files=moduleText("manuscript-files").replace(/^import .*$/mg,"").replace(/^export /mg,"");
const {versionText}=runInNewContext(files+";({versionText})",{react:()=>({})});
const sheet=moduleText("research");
const actions=sheet.slice(sheet.indexOf("function preview("),sheet.indexOf("async function selectedFile("));
const sourceActions=moduleText("document-devices");
const savedSource=sourceActions.slice(sourceActions.indexOf("const call="),sourceActions.indexOf("export function Conflict")).replace("export async function","async function");
const storage=new Map();
const host={sessionStorage:{getItem:key=>storage.get(key)??null,setItem:(key,value)=>storage.set(key,value),removeItem:key=>storage.delete(key)},crypto:{randomUUID:()=>"mock-operation"}};
const {saveVersion,receiveBuild,draftStatus,recordAvailable}=runInNewContext(savedSource+"\n"+actions+";({saveVersion,receiveBuild,draftStatus,recordAvailable})",host);
function model(api,refresh){
  return {api,refresh,project:{id:"paper"},chat:"test-chat",setConflict(){},files:{bundle:null},kind:"tex",text:"A's edited chapter",draft:{rev:1},state:{rev:2,source:"B's newer chapter"},setDraft(){},setCompare(){},tell(){}};
}
test("compare a former child with its own revision after a switch of main file",()=>{
  const diff={beforePackage:{folder:"paper",entry:"old.tex",files:{"next.tex":"original child"}},afterPackage:{folder:"paper",entry:"next.tex",files:{}},original:"unrelated old main",modified:"new main"};
  assert.equal(versionText(diff,"next.tex","main.tex").original,"original child");
  assert.equal(versionText(diff,"next.tex","main.tex").modified,"new main");
  diff.beforePackage.folder="other";assert.equal(versionText(diff,"next.tex","main.tex").original,"");
});
test("a metadata refresh cannot rebase unsaved edits onto another window's revision",async()=>{
  let submitted,reads=0;
  let conflict;
  const m=model(async(_,args)=>{submitted=args.args.base;return submitted===2?{accepted:true,rev:3}:{accepted:false,rev:2};},async()=>{reads++;return {rev:2};});
  m.setConflict=value=>{conflict=value;};
  assert.equal(draftStatus(m).clean,false);
  await assert.rejects(saveVersion(m),/文稿版本已改变/);
  assert.equal(conflict.rev,2);assert.equal(m.draft.rev,1);assert.equal(m.text,"A's edited chapter");
  assert.equal(submitted,1);assert.equal(reads,1);
});
test("a superseded build completion cannot change the editor or PDF",async()=>{
  let shown=0;
  const m={alive:{current:true},refresh:async()=>({rev:2}),present:()=>shown++,tell:()=>{throw Error("stale status");}};
  await receiveBuild(m,1,{ok:true,pdf:"earlier"},()=>true,()=>true);
  assert.equal(shown,0);
});

test("opening a failed historical build preserves the PDF on screen",async()=>{
  const fragment=sheet.slice(sheet.indexOf("async function openBuiltVersion("),sheet.indexOf("function draftStatus("));
  const {openBuiltVersion}=runInNewContext(fragment+";({openBuiltVersion})",{sciautoText:value=>value});
  const requests=[],shown=[];
  const m={kind:"typ",alive:{current:true},show:x=>shown.push(x),api:async(op,args)=>{
    requests.push([op,args.kind,args.rev]);
    return args.rev===1?{ok:true,pdf:"old-pdf"}:{ok:false,error:{message:"unknown variable"}};
  }};
  await openBuiltVersion(m,1);await assert.rejects(openBuiltVersion(m,2),/v2.*unknown variable/);
  assert.deepEqual(requests,[["saved-build","typ",1],["saved-build","typ",2]]);
  assert.equal(shown.length,1);assert.equal(shown[0].rev,1);assert.equal(shown[0].pdf,"old-pdf");
});

test("late snapshot preserves the known PDF without replacing a newer diagnostic",()=>{
  const state={rev:3,lastPdf:1,error:{line:9}};
  assert.equal(recordAvailable(state,2).lastPdf,2);
  assert.equal(recordAvailable(state,2).error,state.error);
  assert.equal(recordAvailable(state,4),state);
});
