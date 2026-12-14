import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
const R=react(),h=R.createElement;
const measures={scale:"标度",nominal:"名义",ordinal:"有序",unknown:"未知"};
const scalar=value=>JSON.stringify(value);
const entry=(name,value)=>h("div",{key:name,className:"grid grid-cols-[6rem_1fr] gap-2"},
  h("dt",{className:"text-muted-foreground"},name),h("dd",{className:"break-words"},value));

function CodeLabels({values}){
  if(!values.length)return h("p",null,"未声明值标签");
  return h("table",{"aria-label":"分类编码与值标签",className:"w-full text-left"},
    h("thead",null,h("tr",null,h("th",null,"原始编码"),h("th",null,"值标签"))),
    h("tbody",null,values.map(([code,label])=>h("tr",{key:scalar(code)},h("td",null,h("code",null,scalar(code))),h("td",null,label)))));
}

function Missing({field}){
  const rules=field.missing.map(([lo,hi])=>lo===hi?scalar(lo):scalar(lo)+" 至 "+scalar(hi)+"（含端点）");
  return h("dl",null,entry("用户定义缺失",rules.join("、")||"未声明"),
    entry("系统缺失",field.storage==="string"?"字符串无数值型系统缺失标记":"数值型支持 SYSMIS"));
}

function unitText(field,warning){
  if(warning)return field.unit?"待核 · 标签："+field.unit:"未知（属性未核实）";
  if(field.unit)return field.unit+"（"+field.unitSource+"声明）";
  if(field.unitSource==="声明冲突")return "待核 · 属性："+(field.attributeUnits.join("、")||"无")+"；标签："+(field.labelUnits.join("、")||"无");
  return "未知";
}

function Field({field,warning}){
  return h("section",{"aria-label":"字段声明","data-field":field.name,className:"space-y-1"},
    h("dl",null,entry("变量标签",field.label??"未声明"),entry("存储类型",field.storage),
      entry("显示格式",field.format),entry("测量级别",(measures[field.measure]||field.measure)+" ("+field.measure+")"),
      entry("单位",unitText(field,warning))),
    h(CodeLabels,{values:field.values}),h(Missing,{field}));
}

function Dictionary({receipt}){
  const [index,choose]=R.useState(0),table=receipt.table;
  return h("section",{"aria-label":"SAV 数据字典","data-source-sha":receipt.sha256,"data-dictionary-digest":receipt.digest,
    className:"space-y-2 rounded border p-2"},
    h("dl",null,entry("文件标签",table.label??"未声明"),entry("文件编码",table.encoding??"未知"),
      entry("数据规模",table.rows+" 行 · "+table.fields.length+" 个字段")),
    h("label",null,"字典字段",h(StudioSelect,{"aria-label":"字典字段",value:index,onChange:e=>choose(Number(e.target.value)),className:"ml-2 rounded border"},
      table.fields.map((f,i)=>h("option",{key:f.name,value:i},f.name)))),
    table.attributeWarning&&h("p",{role:"status"},table.attributeWarning),h(Field,{field:table.fields[index],warning:table.attributeWarning}),
    h("details",null,h("summary",null,"字典读取记录"),h("dl",null,entry("工程文件",receipt.path),entry("源 SHA-256",receipt.sha256),
      entry("读取时间",receipt.inspected),entry("读取器",table.engine),entry("字典 SHA-256",receipt.digest))));
}

export function SavDictionary({load}){
  const [value,setValue]=R.useState(null),[open,setOpen]=R.useState(false);
  const [pending,wait]=R.useState(false),[error,fail]=R.useState("");
  async function toggle(){
    if(value){setOpen(!open);return;}
    wait(true);fail("");
    try{const receipt=await load();setValue(receipt);setOpen(true);}
    catch(err){fail(err.message);}
    finally{wait(false);}
  }
  return h("div",{className:"space-y-1"},h(Button,{type:"button",variant:"outline",disabled:pending,onClick:toggle},
    pending?"正在读取字典…":open?"收起 SAV 数据字典":"查看 SAV 数据字典"),
    error&&h("p",{role:"alert"},error),open&&h(Dictionary,{receipt:value}));
}
