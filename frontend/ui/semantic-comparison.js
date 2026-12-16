import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { StudioSelect } from "./studio-primitives.js";

const React=react(), h=React.createElement;
const roles=[["id","样本 ID"],["group","分组"],["time","时间点"]];
const columns=["columns","addedColumns","removedColumns"];
const samples={changes:"changedCells",added:"addedRows",removed:"removedRows"};
const totals=["beforeRows","afterRows","matchedRows","movedRows","addedRows","removedRows",
  "changedRows","changedCells","comparedColumns"];
const digest=s=>typeof s==="string" && /^[a-f0-9]{64}$/.test(s);
const token=s=>typeof s==="string" && /^[a-f0-9]{32}$/.test(s);
const natural=n=>Number.isSafeInteger(n) && n>=0;
const count=n=>n.toLocaleString("zh-CN");
const quoted=value=>JSON.stringify(value);
const mismatch="对齐记录与所选表格或字段不符，请重新核对。";

function validHeaders(data){
  return digest(data.beforeSha256) && digest(data.afterSha256) &&
    columns.every(c=>Array.isArray(data[c]) && data[c].every(v=>typeof v==="string" && v.trim()));
}

function sameMapping(data,fields,keys,actual=data.keys){
  if (data.beforeSha256!==fields.beforeSha256 || data.afterSha256!==fields.afterSha256) return false;
  if (!columns.every(c=>quoted(fields[c])===quoted(data[c]))) return false;
  return !!actual && roles.every(([key])=>keys[key]===actual[key]);
}

function validKeys(keys,names){
  if(!keys?.id)return false;
  const values=Object.values(keys);
  return new Set(values).size===values.length && values.every(name=>names.includes(name)) &&
    Object.keys(keys).every(role=>roles.some(([k])=>k===role));
}

function checkpointDeadline(remaining){
  if(remaining===undefined)return undefined;
  if(!natural(remaining) || remaining>900000)throw Error(mismatch);
  return Date.now()+remaining;
}

function verifiedPoint({checkpoint:point,columns,canTrack,keys,checkpointRemainingMs}){
  if(canTrack!==true || keys!==null || !validKeys(point?.keys,columns))throw Error(mismatch);
  if (!token(point?.id) || !["indexing","matching"].includes(point.stage) ||
      !natural(point.rows) || !point.rows || typeof point.temporaryIndex!=="boolean") throw Error(mismatch);
  return {...point,deadline:checkpointDeadline(checkpointRemainingMs)};
}

function validCounts(row){
  if (!totals.every(name=>natural(row[name]))) return false;
  return row.beforeRows===row.matchedRows+row.removedRows && row.afterRows===row.matchedRows+row.addedRows &&
    row.movedRows<=row.matchedRows && row.changedRows<=row.matchedRows && row.changedCells>=row.changedRows &&
    row.changedCells<=row.changedRows*row.comparedColumns;
}

const record=(n,size)=>natural(n) && n>0 && n<=size;

function pair(example,width){
  return Array.isArray(example?.key) && example.key.length===width &&
    example.key.every(v=>typeof v==="string" && v.trim());
}

function completeSamples(data,width){
  let partial=false;
  for (const [name,total] of Object.entries(samples)){
    const items=data[name];
    if (!Array.isArray(items) || items.length>data[total] || !items.every(item=>pair(item,width))) return false;
    if (items.length<data[total]) partial=true;
  }
  return partial===data.truncated;
}

function validCell(item,data,columns){
  return columns.includes(item.column) && record(item.beforeRow,data.beforeRows) && record(item.afterRow,data.afterRows) &&
    typeof item.before==="string" && typeof item.after==="string" && item.before!==item.after &&
    (item.delta===null || typeof item.delta==="string");
}

function validExamples(data,keys){
  const names=Object.values(keys), metrics=data.columns.filter(name=>!names.includes(name));
  return metrics.length===data.comparedColumns && completeSamples(data,names.length) &&
    data.added.every(item=>record(item.row,data.afterRows)) &&
    data.removed.every(item=>record(item.row,data.beforeRows)) &&
    data.changes.every(item=>validCell(item,data,metrics));
}

function validComparison(data,fields,keys){
  return data.status==="compared" && sameMapping(data,fields,keys) && validCounts(data) && validExamples(data,keys);
}

function check(data,path,fields,keys){
  if (data?.path!==path) throw Error(mismatch);
  if (data.status==="blocked") throw Error(data.notice || "无法完成对齐，请检查样本标识。");
  const valid=keys?validComparison(data,fields,keys):data.status==="fields" && validHeaders(data);
  if (!valid) throw Error(mismatch);
}

function FieldChoices({fields,selection,choose,locked}){
  const used=Object.values(selection);
  return h("div",{style:{display:"grid",gap:"8px",gridTemplateColumns:"repeat(auto-fit,minmax(min(125px,100%),1fr))"}},
    roles.map(([role,name])=>h("div",{key:role,className:"min-w-0 space-y-1"},
      h("span",null,name+(role==="id"?"":"（可选）")),
      h(StudioSelect,{"aria-label":name,value:selection[role],disabled:locked,className:"w-full",
        onChange:event=>choose(role,event.target.value)},
      h("option",{value:""},role==="id"?"选择字段":"不使用"),
      fields.columns.map(field=>h("option",{key:field,value:field,disabled:selection[role]!==field && used.includes(field)},
        field.trim()===field ? field : quoted(field)))))));
}

function observation(key,keys){
  return key.map((value,index)=>Object.values(keys)[index]+"="+quoted(value)).join(" · ");
}

function Change({row,keys}){
  return h("p",null,observation(row.key,keys)+"　旧表第 "+row.beforeRow+" 条 → 新表第 "+row.afterRow+
    " 条　"+row.column+"　"+quoted(row.before)+" → "+quoted(row.after)+(row.delta==null?"":"　差值 "+row.delta));
}

function Summary({data}){
  const {keys}=data;
  return h("section",{"aria-label":"样本差异结果",className:"min-w-0 space-y-1 break-all"},
    h("p",null,"旧表 "+count(data.beforeRows)+" 条 · 新表 "+count(data.afterRows)+" 条"),
    h("strong",null,"匹配 "+count(data.matchedRows)+" · 位置变化 "+count(data.movedRows)+
      " · 新增 "+count(data.addedRows)+" · 移除 "+count(data.removedRows)),
    h("p",null,"已匹配记录中 "+count(data.changedRows)+" 条有变化，共 "+count(data.changedCells)+" 个单元格。"),
    !data.comparedColumns && h("p",null,"没有其他共有字段，仅核对了匹配键。"),
    h("div",{className:"max-h-56 space-y-1 overflow-auto"},
      data.changes.map((row,i)=>h(Change,{key:"c"+i,row,keys})),
      data.added.map(row=>h("p",{key:"a"+row.row},"新增 · 新表第 "+row.row+" 条　"+observation(row.key,keys))),
      data.removed.map(row=>h("p",{key:"r"+row.row},"移除 · 旧表第 "+row.row+" 条　"+observation(row.key,keys)))),
    data.truncated && h("p",null,"计数覆盖全表。此处仅列部分差异，过长的值未展示。"));
}

function Schema({fields}){
  return h("div",{className:"break-all text-muted-foreground"},
    fields.addedColumns.length>0 && h("p",null,"新增列　"+fields.addedColumns.map(quoted).join("、")),
    fields.removedColumns.length>0 && h("p",null,"移除列　"+fields.removedColumns.map(quoted).join("、")),
    fields.columns.length===0 && h("p",null,"两份表格没有同名字段，无法对齐。"));
}

function matchingPoint(point){
  return token(point?.id) && point.stage==="matching" && point.temporaryIndex===true && record(point.rows,4194304);
}

function localRecord({slotId=null,recovery,columns,canTrack,canSaveCheckpoint}){
  if(slotId===null ? canSaveCheckpoint!==true : !token(slotId))return null;
  const local={slotId,writable:canSaveCheckpoint===true};
  if(canTrack===true && matchingPoint(recovery) && recovery.id===slotId && validKeys(recovery.keys,columns) &&
     natural(recovery.remainingMs) && recovery.remainingMs<=86400000)
    local.recovery={...recovery,deadline:Date.now()+recovery.remainingMs};
  return local;
}

function pausedView(reply,path,fields,keys,temporary){
  if(reply.path!==path || !validHeaders(reply))throw Error(mismatch);
  const checkpoint=verifiedPoint(reply);
  if(temporary!==checkpoint.temporaryIndex || !sameMapping(reply,fields,keys,checkpoint.keys))throw Error(mismatch);
  return {fields:{...fields,local:localRecord(reply)},checkpoint};
}

function checkedView(reply,path,fields,keys,temporary,point){
  check(reply,path,fields,keys);
  if ((reply.indexMode==="temporary")!==temporary) throw Error(mismatch);
  if(reply.checkpoint!==undefined && (keys || point))throw Error(mismatch);
  if(keys)return {fields,result:reply};
  return {fields:{...reply,local:localRecord(reply)},
    checkpoint:reply.checkpoint===undefined?undefined:verifiedPoint(reply)};
}

async function lookupView(path,query,fields,keys,temporary,requestId,point,restartId){
  let reply;
  try {
    if(keys && (point || restartId) && !token(requestId))throw Error("无法生成新的核对编号，未继续核对。");
    reply=await query(keys,temporary,requestId,point,restartId);
    if(requestId && reply?.status==="paused")return pausedView(reply,path,fields,keys,temporary);
    return checkedView(reply,path,fields,keys,temporary,point);
  } catch (error) {
    // A lost reply can hide a successful pause. Only refresh metadata until resolved.
    const uncertain=requestId && !error?.semanticRejected && !(reply?.path===path && reply.status==="blocked");
    return {fields,refresh:!!point || !!restartId || !keys || !!uncertain,
      error:error?.message || "对齐失败，请重新核对。"};
  }
}

function useLookup(path,query,busy,manage){
  const [view,setView]=React.useState(null);
  const generation=React.useRef(0), pending=React.useRef(false);
  React.useLayoutEffect(()=>()=>{++generation.current;},[]);
  const fields=view?.fields;
  function close(){
    ++generation.current;
    pending.current=false;
    setView(null);
  }
  async function run(keys,temporary=false,point,restartId){
    if (pending.current || busy) return;
    const stamp=++generation.current;
    pending.current=true;
    const requestId=keys && fields?.canTrack===true ? globalThis.crypto?.randomUUID?.().replaceAll("-","") : null;
    setView({fields,loading:true,requestId,recovering:!!point || !!restartId,restoring:!!restartId});
    const result=await lookupView(path,query,fields,keys,temporary,requestId,point,restartId);
    if (stamp!==generation.current) return;
    pending.current=false;
    setView(result);
  }
  async function edit(intent){
    if(pending.current || busy || !manage || !fields.local?.writable)return;
    const stamp=++generation.current;
    pending.current=true;
    const operation=intent==="forget"?"清除":fields.local.slotId?"替换":"保存";
    setView({fields,loading:true,editing:operation});
    try {
      const savedId=await manage({intent,confirmed:true,expectedId:fields.local.slotId,
        checkpointId:intent==="save"?view.checkpoint.id:null});
      if(stamp!==generation.current)return;
      const next=await lookupView(path,query,fields,null,false);
      if(stamp!==generation.current)return;
      if(next.error || next.fields.local?.slotId!==savedId)throw Error("本地记录状态待核实，请刷新进度。");
      setView({...next,notice:savedId?"本地进度已保存。":"本地记录已清除。"});
    } catch(error){
      if(stamp===generation.current)setView({fields,refresh:true,
        error:operation+"结果待核实。"+(error?.message || "请刷新进度，核实本地记录。")});
    } finally {
      if(stamp===generation.current)pending.current=false;
    }
  }
  return {view,fields,run,close,edit:manage && edit,clear:()=>setView({fields})};
}

const canCollapse=view=>view.loading && (view.requestId || view.editing);

function collapsedLabel(view){
  if(view.loading)return "查看核对进度";
  if(view.notice)return "查看核对提示";
  if(view.checkpoint)return "查看暂停进度";
  return view.error?"查看核对提示":"查看核对结果";
}

function Alignment({path,query,control,busy,manage}){
  const [selection,setSelection]=React.useState({id:"",group:"",time:""});
  const [collapsed,collapse]=React.useState(false);
  const lookup=useLookup(path,query,busy,manage);
  const {view,run}=lookup;
  if (!view) return h(Button,{type:"button",size:"sm",variant:"outline",disabled:busy,onClick:()=>run(null)},"按样本对齐");
  if(collapsed)return h(Button,{type:"button",size:"sm",variant:"outline",onClick:()=>collapse(false)},collapsedLabel(view));
  function close(){
    if(canCollapse(view)){
      collapse(true);
      return;
    }
    lookup.close();
    setSelection({id:"",group:"",time:""});
  }
  const locked=busy || view.loading;
  function choose(role,name){
    if (locked) return;
    setSelection(prev=>({...prev,[role]:name}));
    lookup.clear();
  }
  function resume({keys,temporaryIndex,id},restart=false){
    if(locked)return;
    setSelection({id:"",group:"",time:"",...keys});
    run(keys,temporaryIndex,restart?undefined:id,restart?id:undefined);
  }
  return h(Panel,{...lookup,path,locked,choose,selection,close,control,resume});
}

function RunButton({selection,columns,locked,run}){
  const keys=Object.fromEntries(Object.entries(selection).filter(([,value])=>value));
  const valid=validKeys(keys,columns);
  return h(Button,{type:"button",size:"sm",disabled:locked || !valid,onClick:()=>valid && run(keys)},"核对样本差异");
}

function IndexChoice({locked,temporary,change}) {
  return h("div",{className:"space-y-1"},
    h(Button,{type:"button",size:"sm",variant:"outline",disabled:locked,"aria-pressed":temporary,
      onClick:change},temporary?"已选临时索引 ✓":"使用临时索引"),
    h("p",{className:"text-muted-foreground"},temporary?
      "仅限此次核对。系统临时目录可保存带随机密钥的摘要、行号与偏移，数据库上限 256 MiB。核对结束后关闭。":
      "默认在内存中核对，索引上限 128 MiB。大表可按需使用临时索引。"));
}

const phases={checking:"正在校验归档",indexing:"已索引旧表",matching:"已核对新表",finishing:"正在汇总差异"};

function validProgress(value){
  return value && Object.hasOwn(phases,value.stage) && natural(value.rows) && token(value.cancelId) &&
    typeof value.stopping==="boolean" && [undefined,true,false].includes(value.pausing) &&
    !(value.stopping && value.pausing);
}

function checkProgress(value,intent){
  if(value===null && !intent)return;
  if(!validProgress(value))throw Error(mismatch);
  if(!intent)return;
  if(value.cancelId!==(intent.pauseId || intent.cancelId))throw Error(mismatch);
  if(!(intent.pauseId?value.pausing:value.stopping))throw Error(mismatch);
}

function progressError(intent){
  if(!intent)return "进度暂不可用，正在等待核对结果。";
  return (intent.pauseId?"未确认暂停":"未确认取消")+"，仍在等待核对结果。";
}

function activity(current,intent){
  const pending=intent?.pauseId?"pausing":intent?.cancelId?"stopping":null;
  return {pausing:pending==="pausing" || current?.pausing,stopping:pending==="stopping" || current?.stopping};
}

function useProgress(requestId,control){
  const [current,setCurrent]=React.useState(null),[intent,setIntent]=React.useState(null);
  const latest=React.useRef(control);
  latest.current=control;
  React.useEffect(()=>{
    let inactive=false,timer;
    async function update(){
      try {
        const value=await latest.current(requestId,intent);
        if(inactive)return;
        checkProgress(value,intent);
        setCurrent(value);
        if(!value?.stopping && !value?.pausing)timer=setTimeout(update,1000);
      } catch {
        if(inactive)return;
        setCurrent({error:progressError(intent)});
        if(intent)setIntent(null);
        else timer=setTimeout(update,2000);
      }
    }
    timer=setTimeout(update,intent?0:450);
    return ()=>{inactive=true;clearTimeout(timer);};
  },[requestId,intent]);
  return {current,setIntent,...activity(current,intent)};
}

function progressLabel(current,stopping,pausing){
  if(!current)return "正在核对样本…";
  if(current.error)return current.error;
  if(pausing)return "正在暂停核对，等待当前批次完成…";
  if(stopping)return "正在取消核对，等待索引关闭…";
  return phases[current.stage]+(current.rows?" "+count(current.rows)+" 条":"")+"…";
}

function progressHint(current,pause){
  if(current?.pauseUnavailable==="occupied")return "已有其他核对暂停。继续或放弃该进度后，本次核对才能暂停。";
  return "收起后核对继续。"+(pause?retention:"");
}

function Progress({requestId,control}){
  const {current,stopping,pausing,setIntent}=useProgress(requestId,control);
  const active=!stopping && !pausing;
  const pause=active && current?.canPause===true;
  return h("div",{className:"flex flex-wrap items-center gap-2"},
    h("span",{role:"status"},progressLabel(current,stopping,pausing)),
    pause && h(Button,{type:"button",size:"sm",variant:"outline",
      onClick:()=>setIntent({pauseId:current.cancelId})},"暂停核对"),
    current?.cancelId && active && h(Button,{type:"button",size:"sm",variant:"outline",
      onClick:()=>setIntent({cancelId:current.cancelId})},"取消核对"),
    active && h("span",{className:"text-muted-foreground"},progressHint(current,pause)));
}

const retention="暂停后 15 分钟内可继续，退出应用后失效。暂停期间保留索引，放弃或过期后再次访问时释放。";

function useRemaining(deadline,interval=1000){
  const [now,update]=React.useState(Date.now);
  React.useEffect(()=>{
    if(deadline===undefined || deadline<=now)return;
    const timer=setTimeout(()=>update(Date.now()),Math.min(interval,deadline-now));
    return ()=>clearTimeout(timer);
  },[deadline,now,interval]);
  return deadline===undefined?null:Math.max(0,Math.ceil((deadline-now)/1000));
}

const mappingFor=keys=>roles.filter(([role])=>keys[role]).map(([role,label])=>label+" "+quoted(keys[role]));

function Checkpoint({point,locked,run,resume}){
  const seconds=useRemaining(point.deadline);
  if(seconds===0)return h("div",{className:"space-y-1"},
    h("p",{role:"status"},"暂停进度已过期。刷新后可重新核对。"),
    h(Button,{type:"button",size:"sm",variant:"outline",disabled:locked,onClick:()=>run(null)},"刷新进度"));
  const mapping=mappingFor(point.keys);
  return h("div",{className:"min-w-0 space-y-1 break-all"},
    h("strong",{role:"status"},"已暂停 · "+phases[point.stage]+" "+count(point.rows)+" 条"),
    h("p",null,[...mapping,point.temporaryIndex?"临时索引":"内存索引"].join(" · ")),
    h("p",{className:"text-muted-foreground"},seconds===null?retention:
      "剩余 "+Math.floor(seconds/60)+" 分 "+seconds%60+" 秒可继续。暂停期间保留索引，退出应用后失效。"),
    h("div",{className:"flex flex-wrap gap-2"},
      h(Button,{type:"button",size:"sm",disabled:locked,onClick:()=>resume(point)},"继续核对"),
      h(Button,{type:"button",size:"sm",variant:"outline",disabled:locked,onClick:()=>run(null,false,point.id)},"放弃进度")));
}

function LocalDetails({recovery,point,seconds}){
  if(!recovery)return h("p",null,"已有记录可能已过期，或属于其他表格或工作流。");
  if(!seconds)return h("p",{role:"status"},"本地记录已过期。");
  return h("div",null,
    h("p",null,"本地已核对 "+count(recovery.rows)+" 条 · "+mappingFor(recovery.keys).join(" · ")+
      " · 剩余约 "+count(Math.ceil(seconds/60))+" 分钟。"),
    h("p",null,point?"继续或放弃暂停进度均保留本地记录。":"恢复时重建索引，复核配对与数值。恢复后仍保留本地记录。"));
}

function LocalRecord({local,point,locked,edit,restart}){
  const [intent,confirm]=React.useState(null);
  const {slotId,recovery}=local;
  const seconds=useRemaining(recovery?.deadline,60000);
  const writable=local.writable && typeof edit==="function";
  const eligible=writable && point?.savable===true && matchingPoint(point);
  const live=useRemaining(eligible?point.deadline:undefined,60000);
  const save=eligible && live!==0;
  const clear=writable && slotId;
  if(!save && !clear && !recovery)return null;
  const action=(label,onClick)=>h(Button,{type:"button",size:"sm",variant:"outline",disabled:locked,onClick},label);
  const valid=intent==="save"?save:intent==="forget" && clear;
  const verb=intent==="forget"?"清除":slotId?"替换":"保存";
  function submit(){
    if(!valid || locked || (intent==="save" && point.deadline<=Date.now()))return;
    edit(intent);
  }
  return h("section",{"aria-label":"本地恢复",className:"space-y-1 break-all border-t pt-2"},
    slotId && h(LocalDetails,{recovery,point,seconds}),
    valid && h("p",null,"每个账户在每个工程限存 1 份，有效期 24 小时，到期不自动删除。"+
      (intent==="save"?"仅保存行号映射、列序号和校验信息，可能随工程备份。":"")+
      (slotId?verb+"后原记录无法恢复。":"")),
    h("div",{className:"flex flex-wrap gap-2"},
      valid ? [action("确认"+verb,submit),action("取消操作",()=>confirm(null))] : [
        !point && seconds>0 && action("从本地恢复",()=>{if(!locked && recovery.deadline>Date.now())restart(recovery);}),
        save && action(slotId?"替换本地记录":"保存本地进度",()=>confirm("save")),
        clear && action("清除本地记录",()=>confirm("forget"))]));
}

function Status({view,fields,control}){
  if(view.editing)return h("p",{role:"status"},"正在"+view.editing+"本地记录，收起后仍会核实结果。");
  if(view.notice)return h("p",{role:"status"},view.notice);
  if(view.loading && view.restoring)return h("div",{className:"space-y-1"},
    h("p",null,"正在从本地恢复，需重建索引并复核已配对的样本。"),
    control && h(Progress,{requestId:view.requestId,control}));
  if(view.loading && view.requestId && control)return h(Progress,{requestId:view.requestId,control});
  if(view.loading && view.recovering)return h("p",{role:"status"},"正在核实暂停进度…");
  if(view.loading) return h("p",{role:"status"},fields?
    "正在按样本核对两份表格，关闭面板不会取消本次核对。":"正在读取表头…");
  if(view.error) return h("p",{role:"alert",className:"text-destructive"},view.error);
  if(view.result?.indexMode==="temporary") return h("p",{role:"status"},"本次临时索引已关闭。");
  return null;
}

function Panel({path,view,fields,choose,locked,selection,run,close,clear,control,resume,edit}){
  const [temporary,setTemporary]=React.useState(false);
  const available=fields?.columns.length>0 && !view.checkpoint && !view.refresh && !view.recovering && !view.editing;
  return h("section",{className:"min-w-0 space-y-2 rounded-lg border p-2","aria-label":"按样本对齐"},
    h("strong",null,"按样本对齐 · "+path),
    h("p",{className:"text-muted-foreground"},"按原文精确匹配，保留前导零、空格和大小写。所选字段组合必须唯一。"+
      "键值改变计为移除与新增。只比较其余同名字段，差值为新值减旧值。"+
      "请核对计量单位。识别到 unit、单位、mass_unit 等明确单位列发生变化时会暂停比较，不自动换算。"),
    fields && h(Schema,{fields}),
    available && h(FieldChoices,{fields,selection,choose,locked}),
    available && h(IndexChoice,{temporary,locked,change:()=>{clear();setTemporary(!temporary);}}),
    h(Status,{view,fields,control}),
    view.checkpoint && h(Checkpoint,{point:view.checkpoint,locked,run,resume}),
    fields?.local && !view.loading && !view.refresh && !view.result && h(LocalRecord,{
      local:fields.local,point:view.checkpoint,locked,edit,restart:point=>{setTemporary(false);resume(point,true);}}),
    view.result && h(Summary,{data:view.result}),
    h("div",{className:"flex flex-wrap gap-2"},
      view.refresh && h(Button,{type:"button",size:"sm",variant:"outline",disabled:locked,onClick:()=>run(null)},"刷新进度"),
      available && h(RunButton,{selection,columns:fields.columns,locked,run:keys=>{run(keys,temporary);setTemporary(false);}}),
      h(Button,{type:"button",size:"sm",variant:"outline",onClick:close},canCollapse(view)?"收起核对":"关闭对齐")));
}

export function SemanticComparison({table,query,control,busy,manage}){
  const path=table?.path;
  if (typeof path!=="string" || !/\.(csv|tsv)$/i.test(path) || typeof query!=="function") return null;
  return h(Alignment,{key:path,path,query,control,busy,manage});
}
