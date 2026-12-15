import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import {StudioSelect} from "./studio-primitives.js";
const R=react(), h=R.createElement;
const record=x=>x!==null && typeof x==="object" && !Array.isArray(x);
const named=x=>typeof x==="string" && !!x.trim();
const inputClass="rounded-lg border bg-background px-2 py-1";
const checks={integer:Number.isSafeInteger,number:Number.isFinite,boolean:x=>typeof x==="boolean",
  object:record,array:Array.isArray,string:x=>typeof x==="string",null:x=>x===null};

function validProperty(item) {
  if(typeof item==="boolean") return true;
  if(!record(item)) return false;
  if(item.description!==undefined && typeof item.description!=="string") return false;
  if(item.type===undefined) return true;
  const types=[].concat(item.type);
  return types.length>0 && types.every(type=>named(type) && Object.hasOwn(checks,type));
}

function toolSchema(entry,name) {
  const input=entry?.inputSchema ?? entry?.input_schema;
  if(entry?.name!==name || input?.type!=="object") throw Error("MCP 工具目录中的工具与定义不符");
  const {properties={},required=[]}=input;
  if(!validFields(properties,required)) throw Error("MCP 工具目录中的参数定义无效");
  return {name,properties,required};
}

function validFields(properties,required) {
  return record(properties) && Object.values(properties).every(validProperty) &&
    Array.isArray(required) && required.every(named);
}

function schemasFor({tools,toolSchemas}) {
  if(!Array.isArray(tools) || !tools.every(named) || new Set(tools).size!==tools.length)
    throw Error("MCP 工具目录无效");
  if(toolSchemas===undefined) return tools.map(name=>({name,properties:{},required:[]}));
  if(!Array.isArray(toolSchemas) || tools.length!==toolSchemas.length)
    throw Error("MCP 目录回执与参数定义不一致");
  return tools.map((tool,i)=>toolSchema(toolSchemas[i],tool));
}

export function readCatalogue(reply,{name,version}) {
  if(reply?.registrationVersion!==version || reply.catalogStatus!=="complete")
    throw Error("MCP 目录探测回执不完整或连接器版本不符，请刷新");
  const schemas=schemasFor(reply), {tools}=reply;
  const message=tools.length ? "已发现 "+tools.length+" 项工具（"+(reply.server || name)+"）" : "连接器未公开可调用工具";
  return {schemas,tool:tools[0],output:[message,reply.closeWarning].filter(Boolean).join(" · ")};
}

// Inspect source tokens before the RPC serializes an already rounded integer or a nonzero value as zero.
function safeNumber(token) {
  const n=Number(token);
  if(!Number.isFinite(n)) return false;
  if(n===0) return !/[1-9]/.test(token.split(/[eE]/,1)[0]);
  return !/^-?\d+$/.test(token) || Number.isSafeInteger(n);
}

function parseJson(text,name) {
  let value;
  try {value=JSON.parse(text);} catch {throw Error("参数 "+name+" 需要有效的 JSON 值");}
  // Skip quoted strings, including escaped quotes and digits in object keys.
  for(const [,number] of text.matchAll(/"(?:[^"\\]|\\.)*"|(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)/g)) {
    if(number && !safeNumber(number)) throw Error("参数 "+name+" 的数值超出可精确传输范围，请核对");
  }
  return value;
}

function fieldValue(types,text,name) {
  return !types.length || types.includes("string") ? text : parseJson(text,name);
}

function argument(name,definition,fields,args) {
  const types=[].concat(definition?.type ?? []);
  if(!args.has(name)) {
    if(!Object.hasOwn(fields,name) || fields[name]==="") return;
    args.set(name,fieldValue(types,fields[name],name));
  }
  if(definition===false || (types.length && !types.some(type=>checks[type](args.get(name)))))
    throw Error("参数 "+name+" 与声明的类型不符");
}

function toolArgs({properties,required},fields,raw) {
  const extra=parseJson(raw.trim() || "{}","JSON");
  if(!record(extra)) throw Error("附加 JSON 参数必须是对象");
  const args=new Map(Object.entries(extra));
  for(const [name,definition] of Object.entries(properties)) argument(name,definition,fields,args);
  for(const name of required) if(!args.has(name)) throw Error("请填写必需参数 "+name);
  return Object.fromEntries(args);
}

function callResult(reply,tool) {
  const result=reply?.result;
  const structured=result?.structuredContent;
  if(typeof reply?.ok!=="boolean" || reply.tool!==tool || result?.tool!==tool ||
     typeof result.isError!=="boolean" || !Array.isArray(result.content) ||
     (!reply.ok && !result.isError) ||
     (!result.isError && !result.content.length && (!structured || typeof structured!=="object" || Array.isArray(structured))))
    throw Error("MCP 调用回执不完整或工具不符，请先核对执行状态");
  return {output:(result.isError?"MCP 工具执行失败\n":"")+JSON.stringify(result,null,2)};
}

function ToolFields({schema,busy,invoke,clear}) {
  const [fields,setFields]=R.useState({}), [raw,edit]=R.useState("{}");
  const entries=Object.entries(schema.properties);
  function field([name,definition]) {
    const value=Object.hasOwn(fields,name) ? fields[name] : "";
    return h("label",{key:name,className:"space-y-0.5"},
      h("span",{className:"block font-mono text-[11px] text-muted-foreground"},name+" ("+(definition?.type || "any")+")"),
      h("input",{"aria-label":"参数 "+name,placeholder:definition?.description || name,value,disabled:busy,
        onChange:e=>{setFields({...fields,[name]:e.target.value});clear();},className:"w-full "+inputClass}));
  }
  return h(R.Fragment,null,
    entries.length>0 && h("div",{className:"grid grid-cols-1 gap-1.5 sm:grid-cols-2"},entries.map(field)),
    h("label",{className:"block space-y-0.5"},
      h("span",{className:"text-[11px] text-muted-foreground"},"附加 JSON 参数（可选覆盖）"),
      h("input",{"aria-label":"MCP JSON 参数",value:raw,disabled:busy,
        onChange:e=>{edit(e.target.value);clear();},className:"w-full "+inputClass+" font-mono"})),
    h(Button,{size:"sm",disabled:busy,onClick:()=>invoke(()=>toolArgs(schema,fields,raw))},busy?"调用中…":"调用所选 MCP 工具"));
}

function Selection({label,value,items,disabled,onChange}) {
  return h(StudioSelect,{"aria-label":label,value,disabled,onChange:e=>onChange(e.target.value),
    options:items.map(item=>item.name),className:inputClass+" font-mono"});
}

async function execute({project,request,row},tool,build) {
  try {
    const args={name:row.name,version:row.version};
    if(build) Object.assign(args,{tool,arguments:build()});
    const reply=await request("lab-resources",{project:project || "",op:build?"r15-mcp-call":"r15-mcp-tools",args});
    return build ? callResult(reply,tool) : readCatalogue(reply,row);
  } catch(error) {return {output:error?.message || "MCP 请求未完成，请核对状态"};}
}

const direct=task=>task();

function useMcpSession(props) {
  const [state,set]=R.useState({schemas:[]});
  const {schedule=direct,disabled}=props;
  const busy=disabled || state.busy, current=R.useRef(null);
  // Consume the current render synchronously. A second click may arrive before disabled is painted.
  R.useLayoutEffect(()=>{current.current=state;return ()=>{current.current=null;};},[state]);
  async function perform(build) {
    const base=build ? state : {schemas:[]};
    const pending={...base,busy:true,output:build ? "正在执行动态 MCP 工具调用…" : "正在读取 MCP tools/list 与 JSON Schema…"};
    current.current=pending;
    set(pending);
    const next=await execute(props,state.tool,build);
    if(current.current!==pending) return;
    set({...base,...next});
    return next;
  }
  function run(build) {
    if(current.current!==state || busy) return;
    return schedule(()=>perform(build),build ? null : props.row.version);
  }
  return {...state,run,set,busy};
}

function McpSession(props) {
  const {row,items,choose}=props;
  const {schemas,tool,busy,output,run,set}=useMcpSession(props);
  const schema=schemas.find(item=>item.name===tool);
  return h("section",{"aria-label":"动态 MCP 工具调试台",className:"mt-3 space-y-2.5 rounded-2xl border border-border/60 bg-card/40 p-3 text-xs"},
    h("div",{className:"flex flex-wrap items-center justify-between gap-2"},
      h("strong",{className:"font-semibold text-foreground"},"动态 MCP 工具调试台（tools/list · JSON-Schema）"),
      h("div",{className:"flex flex-wrap items-center gap-1.5"},
        h(Selection,{label:"调试连接器选择",value:row.name,items,disabled:busy,onChange:choose}),
        h(Button,{size:"sm",variant:"outline",disabled:busy,onClick:()=>run()},busy && !schema?"读取中…":"加载工具 Schema"))),
    schema && h("div",{className:"space-y-2"},
      h("label",{className:"flex items-center gap-2"},
        h("span",{className:"text-muted-foreground"},"选择工具"),
        h(Selection,{label:"MCP 工具名称",value:tool,items:schemas,disabled:busy,onChange:tool=>set({schemas,tool})})),
      h(ToolFields,{key:tool,schema,busy,invoke:run,clear:()=>{if(output)set({schemas,tool});}})),
    output && h("pre",{"aria-label":"MCP 调试输出","aria-live":"polite",className:"max-h-48 overflow-auto whitespace-pre-wrap rounded-xl border bg-background/70 p-2 font-mono text-[11px]"},output));
}

export function DynamicMcpBench({project,request,items,schedule,disabled,probeRevisions}) {
  const [selected,choose]=R.useState("");
  const rows=items.filter(row=>named(row?.name) && named(row.version));
  const row=rows.find(item=>item.name===selected) || rows[0];
  if(!row) return null;
  const key=JSON.stringify([project,row.name,row.version,row.catalogue?.status,probeRevisions?.[row.version]]);
  return h(McpSession,{key,project,request,items:rows,row,choose,schedule,disabled});
}
