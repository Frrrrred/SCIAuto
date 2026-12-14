import assert from "node:assert/strict";
import test from "node:test";
import { h, mount, loadShell, tick } from "./tests/shell_dom.mjs";

const [{ScientificFileViewer}]=await loadShell("components/science-viewers-open.js");
const workbook={path:"c.xlsx",category:"office",format:"xlsx"};
const cell=(ref,extra={})=>({ref,rawValue:"0.001234567890123456789",displayedAs:"0.00",...extra});
const table=(displayDecimals=null)=>({category:"table",path:"c.csv",format:"csv",rows:4,columns:["a"],
  displayDecimals,sheets:[{name:"CSV",cells:[cell("A2")],truncated:true}]});

async function open(t,file,respond) {
  const {root,box,find}=mount(t),calls=[];
  const request=async (op,args,signal)=>{
    calls.push({op,...args,signal});
    return respond(op,args,signal);
  };
  async function show(item) {
    root.render(h(ScientificFileViewer,{project:"p",file:item,request}));
    await tick();
  }
  const button=text=>box.all().find(el=>el.tagName==="BUTTON"&&el.textContent.includes(text));
  await show(file);
  return {show,button,box,find,calls};
}

test("inspect the entire precision warning list, distinguish unavailable values and preserve raw digits",async t=>{
  const precisionWarnings=Array.from({length:12},(_,i)=>({sheet:"audit",cell:"Z"+i,rawValue:"0.000012",displayedAs:"0.00"}));
  const ui=await open(t,{path:workbook.path},()=>({...workbook,precisionWarnings,sheets:[{
    name:"audit",truncated:true,cells:[cell("B2",{formula:"SUM(A1:A2)",numberFormat:"#.00"}),
      cell("C2",{displayedAs:null,displayStatus:"uncached-formula",sharedFormulaSource:"B2",rawValue:""}),
      cell("D2",{displayedAs:null,displayStatus:"unsupported-format"}),
      cell("E2",{displayedAs:"",displayStatus:"formatted"})]
  }]}));
  assert.doesNotMatch(ui.box.textContent,/Z11/);
  ui.button("展开全部").fire("click");await tick();
  assert.match(ui.box.textContent,/Z11/);
  ui.button("收起告警").fire("click");await tick();
  assert.doesNotMatch(ui.box.textContent,/Z11/);
  for(const text of ["0.001234567890123456789","=SUM(A1:A2)","#.00","无缓存值","共享公式","格式未解析","格式隐藏","部分数据"])
    assert.ok(ui.box.textContent.includes(text),text);
});

test("CSV precision travels as 0–15 or source, scoped to the inspected member",async t=>{
  const member={path:"c.csv",ticket:"ref"};
  const ui=await open(t,{path:"c.csv"},(_,args)=>({...table(args.options.display_decimals),member}));
  const select=ui.find("aria-label","预览小数位");
  for(const option of ["15","0","source"]){
    select.value=option;select.fire("change");await tick();
    assert.deepEqual(ui.calls.at(-1).options,option==="source"?{}:{display_decimals:Number(option)});
    assert.equal(ui.find("aria-label","预览小数位").attrs["data-value"],option);
    assert.equal(ui.calls.at(-1).item.ticket,"ref");
  }
  assert.match(ui.box.textContent,/部分数据/);
});

test("the converted PDF must use the inspected attachment ticket",async t=>{
  const member={path:"uploads/123-c.xlsx",ticket:"verified"};
  const ui=await open(t,{name:"c.xlsx"},op=>op==="science-inspect"?
    {...workbook,path:member.path,member,sheets:[]}:{blob:new Blob(["%PDF-1.4"])});
  ui.button("在线 PDF 预览").fire("click");await tick();
  assert.deepEqual(ui.calls.at(-1).item,member);
  assert.ok(ui.find("data-office-pdf-viewer","true"));
});

test("a failed inspection can retry and cannot display data for an unrelated file",async t=>{
  let response={ok:false,error:"inspection failed"};
  const ui=await open(t,{path:"c.csv",ticket:"t"},()=>response);
  assert.match(ui.find("role","alert").textContent,/inspection failed/);
  for(const invalid of [{...table(),path:"other.csv"},{...table(),member:{path:"c.csv",ticket:"other"}},
      {...table(),sheets:[{name:"bad",cells:"invalid"}]}]) {
    response=invalid;
    ui.button("重试").fire("click");await tick();
    assert.ok(ui.find("role","alert"));
    assert.equal(ui.find("data-science-viewer","table"),undefined);
  }
  response={...table(),member:{path:"c.csv",ticket:"t"}};
  ui.button("重试").fire("click");await tick();
  assert.ok(ui.find("data-science-viewer","table"));
});

test("a sha mismatch cannot silently replace a pinned source",async t=>{
  const ui=await open(t,{path:"c.csv",sha256:"a".repeat(64)},()=>({...table(),sourceSha256:"b".repeat(64)}));
  assert.ok(ui.find("role","alert"));
  assert.equal(ui.find("data-science-viewer","table"),undefined);
});

test("switching files aborts the first request and preserves current SPSS missing value semantics",async t=>{
  const late=Promise.withResolvers();
  const ui=await open(t,{path:"c.xlsx"},(_,args)=>args.item.path==="c.xlsx"?late.promise:{
    path:"d.sav",category:"table",format:"sav",rows:2,columns:["code"],sheets:[{name:"SPSS",cells:[
      cell("A2",{rawValue:null,displayedAs:null,missing:"system"}),
      cell("A3",{rawValue:"-999",displayedAs:null,displayStatus:"field-width",missing:"user"})]}]});
  await ui.show({path:"d.sav"});
  late.resolve({...workbook,sheets:[]});await tick();
  assert.ok(ui.calls[0].signal.aborted);
  assert.match(ui.box.textContent,/系统缺失/);
  assert.match(ui.box.textContent,/超出显示宽度/);
  assert.match(ui.box.textContent,/-999.*用户缺失码/);
});

test("partial documents label the number of returned paragraphs and slides",async t=>{
  const ui=await open(t,{path:"a.docx"},(_,args)=>args.item.path==="a.docx"?
    {path:"a.docx",category:"office",format:"docx",paragraphs:["alpha"],totalParagraphs:8}:
    {path:"b.pptx",category:"office",format:"pptx",slides:[{slide:"幻灯片 1",lines:["beta"]}],slideCount:9});
  assert.match(ui.box.textContent,/1.*8.*段/);
  assert.match(ui.box.textContent,/alpha/);
  await ui.show({path:"b.pptx"});
  assert.match(ui.box.textContent,/1.*9.*页/);
  assert.match(ui.box.textContent,/beta/);
});

test("a partial drawio edge still displays its label, and disconnected endpoints are explicit",async t=>{
  const ui=await open(t,{path:"diagram.drawio"},()=>({path:"diagram.drawio",category:"office",format:"drawio",
    pages:[{name:"Plan",nodes:[{id:"a",label:"source"}],edges:[{source:"a",target:null,label:"condition"}]}]}));
  assert.match(ui.box.textContent,/source → 未连接 · condition/);
});

test("a stale table cannot replace the selected source after a precision change",async t=>{
  const sha="c".repeat(64);
  const ui=await open(t,{path:"c.csv"},(_,args)=>({...table(args.options.display_decimals),
    sourceSha256:args.options.display_decimals?"f".repeat(64):sha}));
  const select=ui.find("aria-label","预览小数位");
  select.value="2";select.fire("change");await tick();
  assert.equal(ui.calls.at(-1).item.sha256,sha);
  assert.ok(ui.find("role","alert"));
});

test("missing identity cannot silently downgrade a selected attachment to a path-only preview",async t=>{
  const sha="a".repeat(64),file={path:"c.csv",sha256:sha,ticket:"ref"};
  const current={...table(),sourceSha256:sha,member:{path:file.path,ticket:file.ticket}};
  let response={...current,member:null};
  const ui=await open(t,file,()=>response);
  for (const next of [{...current,path:undefined},{...current,sourceSha256:undefined},
                       {...current,sourceSha256:null,streamed:true},current]) {
    assert.ok(ui.find("role","alert"));
    assert.equal(ui.find("data-science-viewer","table"),undefined);
    response=next;
    ui.button("重试").fire("click");await tick();
  }
  assert.ok(ui.find("data-science-viewer","table"));
});

test("pinned Office previews require a matching source hash before offering PDF conversion",async t=>{
  const file={path:"c.xlsx",sha256:"e".repeat(64)};
  const ui=await open(t,file,()=>({...workbook,sheets:[]}));
  assert.ok(ui.find("role","alert"));
  assert.equal(ui.button("在线 PDF 预览"),undefined);
});

test("only streamed array and volume previews may omit a pinned digest",async t=>{
  const file={path:"scan.npy",ticket:"ref",sha256:"d".repeat(64)};
  const member={path:file.path,ticket:file.ticket};
  let response={path:file.path,category:"array",member,shape:[0],slice:[]};
  const ui=await open(t,file,()=>response);
  assert.ok(ui.find("role","alert"));
  response={...response,streamed:true,sourceSha256:"e".repeat(64)};
  ui.button("重试").fire("click");await tick();
  assert.ok(ui.find("role","alert"));
  delete response.sourceSha256;
  ui.button("重试").fire("click");await tick();
  assert.ok(ui.find("data-science-viewer","array"));
  assert.deepEqual(ui.calls.at(-1).item,file);
  response={path:"scan.mrc",category:"volume",member:{path:"scan.mrc",ticket:"v"},streamed:true,
    sliceIndices:{x:0,y:0,z:0},dimensions:[1,1,1],slices:{xy:[[1]],xz:[[1]],yz:[[1]]}};
  await ui.show({...response.member,sha256:file.sha256});
  assert.ok(ui.find("data-science-viewer","volume"));
});
