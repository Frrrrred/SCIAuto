function memoryQueryState(query, submitted, list, search) {
  if (!query) return list;
  return query === submitted ? search : {isPending:true};
}

function useMemoryDirectory(project, request, query, category, revision) {
  const [submitted, submit] = Z.useState("");
  Z.useEffect(() => {
    const timer = setTimeout(() => submit(query), 300);
    return () => clearTimeout(timer);
  }, [query]);
  const list = useRead(request, "memories", {project}, revision);
  const args = submitted && submitted === query ? {project, query, category} : null;
  const search = useRead(request, "search-memories", args, revision);
  return {data:memoryQueryState(query, submitted, list, search), canWrite:!!list.data?.canWrite};
}

function useMemoryChanges(project, request, refresh) {
  const [error, fail] = Z.useState(""), [pending, lock] = Z.useState(false), busy = Z.useRef(false);
  async function change(action, entry, fields, then) {
    if (busy.current) return;
    busy.current = true; lock(true); fail("");
    const args = {project, filename:entry?.filename ?? null, version:entry?.version ?? null};
    try { await request(action, fields ? {...args, fields} : args); if(typeof window!=="undefined")window.dispatchEvent(new Event("sciauto-context-updated")); then(); refresh(); }
    catch (problem) { fail(problem.message); }
    finally { busy.current = false; lock(false); }
  }
  return {change, error, pending};
}

function memoryControls(s,c,l,u,r,t,f) {
  const n=false, v=[{value:"all",label:Rh()}, ...n1.map(e=>({value:e,label:f1[e].label()}))];
  return /* ORIGINAL_CONTROLS */;
}

function memoryCard(e,t,f,m,query) {
  const summary=e.description || (query && e.body.slice(0,240));
  /* ORIGINAL_CARD */
}

function memoryEmpty(rows,query) {
  if(query) return by({query});
  return rows.length ? jy() : ly();
}

function memoryResults(data,category,query,card) {
  if(data.isPending) return Z.createElement(TZ);
  const rows=data.data?.entries ?? [];
  const shown=rows.filter(row=>category==="all" || row.type===category);
  if(data.isError || !shown.length)
    return Z.createElement("p",{className:"py-8 text-center text-[13px] text-muted-foreground"},
      data.isError ? ET() : memoryEmpty(rows, query));
  return Z.createElement("div",{className:"flex flex-col gap-2"},shown.map(card));
}

function memoryEditor(e,t,d,f,y,b) {
  return /* ORIGINAL_EDITOR */;
}

function memoryDelete(p,m,pending,remove) {
  return /* ORIGINAL_DELETE */;
}

function memoryStatus(notice,error) {
  return [notice && Z.createElement("p",{key:"notice",role:"status"},notice),
          error && Z.createElement("p",{key:"error",role:"alert"},error)];
}

function memoryToggle(label,caption,enabled,disabled,change) {
  return Z.createElement("button",{type:"button",role:"switch","aria-label":label,"aria-checked":enabled,
    disabled,className:"self-start text-xs text-muted-foreground hover:text-foreground",
    onClick:()=>change(!enabled)},caption+" · "+(enabled?"已启用":"未启用"));
}

function useAutoMemory(project,request,revision,refresh) {
  const result=useRead(request,"memory-policy",{project},revision);
  const [pending,setPending]=Z.useState(false),[error,fail]=Z.useState("");
  async function change(note,revision,enabled) {
    setPending(true);fail("");
    try {await request("set-memory-policy",{project,filename:note?.filename??"",version:note?.version??null,revision,enabled});if(typeof window!=="undefined")window.dispatchEvent(new Event("sciauto-context-updated"));refresh();}
    catch(e){fail(e.message);refresh();}finally{setPending(false);}
  }
  return {state:result.data,change,pending,error:error||(result.isError?"读取记忆授权失败":"")};
}

function autoMemoryCard(row,canWrite,edit,confirm,query,auto) {
  const grant=auto.state?.notes[row.filename],enabled=!!grant?.enabled && grant.version===row.version;
  return Z.createElement("div",{key:row.filename,className:"flex flex-col gap-1"},
    memoryCard(row,canWrite,edit,confirm,query),
    auto.state && canWrite && memoryToggle("自动采用 "+row.title,"自动采用此版本",enabled,auto.pending,
      value=>auto.change(row,grant?.revision??0,value)));
}

function SupervisedMemoryFabricTray({project,request,canWrite,revision,onRefresh}) {
  const fabricState=useRead(request,"lab-resources",project?{project,op:"r12-memory-proposal",args:{action:"list"}}:null,revision);
  const [busy,setBusy]=Z.useState(false),[failure,fail]=Z.useState(""),[editing,edit]=Z.useState(null);
  if(!project)return null;
  if(!fabricState.data)return Z.createElement("section",{"aria-label":"受监督自动记忆审阅托盘",role:fabricState.error?"alert":"status"},
    fabricState.error?.message||fabricState.error||"正在读取记忆出处…",
    fabricState.error&&Z.createElement("button",{type:"button",onClick:onRefresh},"重试"));
  const {proposed=[],stale=[],negativeLedgerMd=""}=fabricState.data;

  async function decide(item,action){
    if(busy)return;
    setBusy(true);
    try{await request("lab-resources",{project,op:"r12-memory-proposal",args:{action,proposalId:item.id,expectedRevision:item.revision,revalidateStale:item.review_state==="stale"&&action==="approve",...(action==="edit"?{editedBody:editing.body,editedClaimType:editing.claimType}:{})}});if(typeof window!=="undefined")window.dispatchEvent(new Event("sciauto-context-updated"));edit(null);fail("");onRefresh();}
    catch(e){fail(e.message);}
    finally{setBusy(false);}
  }

  function formatProvenance(prov){
    if(!prov||typeof prov!=="object")return null;
    const entries=Object.entries(prov).filter(([,v])=>v!=null&&v!=="");
    if(!entries.length)return null;
    return Z.createElement("div",{className:"mt-1 flex flex-wrap gap-1"},
      entries.map(([k,v])=>{
        const raw=typeof v==="object"?JSON.stringify(v):String(v);
        const shortVal=/sha/i.test(k)&&raw.length>12?raw.slice(0,10)+"…":raw;
        return Z.createElement("code",{key:k,title:`${k}: ${raw}`,className:"rounded bg-muted/60 px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground"},`${k}: ${shortVal}`);
      }));
  }

  const ledgerDetails=Z.createElement("details",{className:"text-[11px] text-muted-foreground"},
    Z.createElement("summary",{className:"cursor-pointer select-none hover:text-foreground"},"阴性结论与证伪路径账本 (negative_result.md)"),
    Z.createElement("pre",{className:"mt-1.5 max-h-36 overflow-auto whitespace-pre-wrap rounded-lg border bg-background p-2 font-mono text-[11px]"},
      negativeLedgerMd||"当前工程尚无已入库的阴性结论记录。"));

  if(proposed.length===0&&stale.length===0&&!failure){
    return Z.createElement("section",{"aria-label":"受监督自动记忆审阅托盘","data-memory-tray-compact":"true",className:"space-y-1.5 rounded-xl border border-border/60 bg-muted/20 px-3 py-2 text-xs"},
      Z.createElement("div",{className:"flex flex-wrap items-center justify-between gap-2"},
        Z.createElement("span",{className:"font-medium text-foreground/90"},"待审记忆与溯源托盘"),
        Z.createElement("span",{className:"text-[11px] text-muted-foreground"},"当前无待批提案或失效预警")),
      ledgerDetails);
  }

  return Z.createElement("section",{"aria-label":"受监督自动记忆审阅托盘",className:"space-y-2 rounded-xl border bg-card/50 p-3 text-xs"},
    Z.createElement("div",{className:"flex flex-wrap items-center justify-between gap-2"},
      Z.createElement("strong",{className:"font-medium text-foreground"},`待审记忆与溯源托盘 · 待审提案 ${proposed.length} · 失效预警 ${stale.length}`)),
    ...stale.map(item=>Z.createElement("div",{key:item.id,role:"alert","data-stale-memory":item.id},
      Z.createElement("strong",null,item.title),Z.createElement("p",null,"失效记录 · "+item.staleReason),
      Z.createElement("p",null,"当前出处 · "+item.currentReason),
      canWrite&&item.sourceStatus==="restored"&&!item.needsClassification&&Z.createElement("button",{type:"button",disabled:busy,onClick:()=>decide(item,"approve")},"复核并重新批准"))),
    failure&&Z.createElement("p",{role:"alert",className:"text-destructive"},failure),
    proposed.length>0&&Z.createElement("ul",{className:"space-y-1.5"},
      proposed.map(item=>Z.createElement("li",{key:item.id,className:"flex items-start justify-between gap-2 rounded-xl border bg-background/70 p-2.5"},
        Z.createElement("div",{className:"min-w-0 flex-1 space-y-1"},
          Z.createElement("div",{className:"flex flex-wrap items-center gap-1.5 font-medium"},
            Z.createElement("span",null,item.title),
            item.claim_type&&Z.createElement("span",{className:"rounded-full border bg-muted/50 px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground"},item.claim_type)),
          Z.createElement("p",{className:"text-muted-foreground leading-relaxed"},item.body),
          formatProvenance(item.provenance),
          editing?.id===item.id&&Z.createElement(StudioSelect,{"aria-label":"记忆类型",value:editing.claimType||"",onChange:e=>edit({...editing,claimType:e.target.value})},
            Z.createElement("option",{value:""},"请选择类型"),...(fabricState.data.claimTypes||[]).map(t=>Z.createElement("option",{key:t,value:t},t))),
          editing?.id===item.id&&Z.createElement("textarea",{"aria-label":"修订记忆",rows:2,value:editing.body,onChange:e=>edit({...editing,body:e.target.value}),className:"mt-1 w-full rounded-lg border bg-background px-2.5 py-1.5 text-xs"})),
        canWrite&&Z.createElement("div",{className:"flex shrink-0 flex-wrap gap-1"},
          Z.createElement("button",{type:"button",disabled:busy||item.needsClassification,onClick:()=>decide(item,"approve"),className:"rounded-full border border-teal-500/40 bg-teal-500/10 px-2.5 py-0.5 text-[11px] font-medium text-teal-600 dark:text-teal-400"},"批准入库"),
          Z.createElement("button",{type:"button",disabled:busy,onClick:()=>editing?.id===item.id?decide(item,"edit"):edit({id:item.id,body:item.body,claimType:item.needsClassification?"":item.claim_type}),className:"rounded-full border px-2.5 py-0.5 text-[11px] text-foreground"},editing?.id===item.id?"修订并批准":"修订"),
          Z.createElement("button",{type:"button",disabled:busy,onClick:()=>decide(item,"reject"),className:"rounded-full border px-2.5 py-0.5 text-[11px] text-muted-foreground hover:text-destructive"},"驳回"))))),
    ledgerDetails);
}

function ProjectMemory({project,request}) {
  const [revision,refresh]=Z.useReducer(n=>n+1,0);
  const [text,setText]=Z.useState(""), [category,setCategory]=Z.useState("all");
  const [draft,edit]=Z.useState(null), [removal,confirm]=Z.useState(null);
  const query=text.trim(), {data,canWrite}=useMemoryDirectory(project,request,query,category,revision);
  const {change,error,pending}=useMemoryChanges(project,request,refresh);
  const auto=useAutoMemory(project,request,revision,refresh),scope=auto.state?.project;
  function save(fields){return change("save-memory",draft?.entry,fields,()=>edit(null));}
  function remove(){return change("drop-memory",removal,null,()=>{confirm(null);edit(null);});}
  return Z.createElement("div",{className:"flex flex-col gap-3","data-memory-query":data.data?query:undefined},
    Z.createElement(CZ,null,"可按含义搜索当前工程的记忆。在消息中输入 @memory:标题 即可精准引用（已废除隐式标题碰撞注入）。"),
    Z.createElement(SupervisedMemoryFabricTray,{project,request,canWrite,revision,onRefresh:refresh}),
    canWrite && scope && memoryToggle("本工程自动采用记忆","自动采用我允许的工程记忆",scope.enabled,auto.pending,
      value=>auto.change(null,scope.revision,value)),
    ...memoryStatus(data.data?.notice,error||auto.error),
    memoryControls(text,setText,category,setCategory,{isFetching:data.isPending,refetch:refresh},canWrite,edit),
    memoryResults(data,category,query,row=>autoMemoryCard(row,canWrite,edit,confirm,query,auto)),
    memoryEditor(project,canWrite,draft,edit,pending,save),memoryDelete(removal,confirm,pending,remove));
}
