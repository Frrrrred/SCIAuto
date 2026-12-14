import test from "node:test";
import assert from "node:assert/strict";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";
const [{OpenWorkbenchApp}]=await loadShell("open-workbench.js");

test("file drawer and main workspace share one project download history across navigation",async t=>{
  const {root,box}=mount(t);
  const file={name:"one.txt",path:"one.txt",ticket:"a".repeat(64),directory:false};
  const initialSnapshot={activeProject:{id:"p",role:"owner",chats:[{id:"c"}]},
    session:{id:"c",messages:[]},catalog:{version:"1",items:[]}};
  let downloads=0;
  const customRequest=async op=>{
    if(op==="members")return {items:[file],folder:{path:"",ticket:"b".repeat(64)}};
    if(op==="host-download"){downloads++;throw Error("文件暂时不可读");}
    return {items:[],canWrite:true,content:"",version:"1",sessions:[]};
  };
  const settle=async()=>{await tick();await tick();};
  const count=()=>box.all().filter(el=>el.attrs["aria-label"]==="项目下载").length;
  async function click(label){
    const b=box.all().find(el=>el.tagName==="BUTTON" && (el.textContent===label || el.attrs["aria-label"]===label));
    assert.ok(b,label);b.fire("click");await settle();
  }
  root.render(h(OpenWorkbenchApp,{initialSnapshot,customRequest}));await settle();
  await click("图像与矢量");
  assert.equal(count(),1);
  await click("打开项目文件");
  assert.equal(count(),1);
  await click("下载 one.txt");
  assert.match(box.textContent,/文件暂时不可读/);
  for (const name of ["主机与终端","文稿","图像与矢量"]) {
    await click(name);
    assert.equal(count(),1,name);
    assert.match(box.textContent,/文件暂时不可读/);
  }
  assert.equal(downloads,1);
});
