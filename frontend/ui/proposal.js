import {n as react} from "./sciauto-jsx-runtime.js";
import {MemberPicker} from "./sciauto-member-picker.js";
import {pdfMark} from "./sciauto-public-literature.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;

const R=react(),h=R.createElement;
const button=(text,fn,disabled=false)=>h("button",{type:"button",className:"rounded border px-2 py-1",onClick:fn,disabled},text);
const option=(value,label)=>h("option",{key:value,value},label);
const field=(name,props)=>h("label",{className:"block"},name,h("input",{className:"block w-full rounded border px-1","aria-label":name,...props}));
const select=(name,value,change,children)=>h("label",{className:"block"},name,h(StudioSelect,{className:"block w-full","aria-label":name,value,onChange:e=>change(e.target.value)},children));

function FileForm({m,category,choose}){
  const [picking,pick]=R.useState(false),[source,set]=R.useState(null),[first,start]=R.useState("1"),[last,end]=R.useState("1");
  async function read(item){
    pick(false);const data=await m.api("edit-source",{item});set({...data,item});start("1");end("1");
  }
  R.useEffect(()=>{
    choose(source?{type:"file",category,item:source.item,sha:source.sha,first:Number(first),last:Number(last)}:null);
  },[source,category,first,last,choose]);
  return h(R.Fragment,null,button("选择依据文件",()=>pick(true),m.busy),
    picking&&h(MemberPicker,{project:m.project,projects:[m.project],request:m.request,mode:"file",close:()=>pick(false),onResource:item=>m.run(()=>read(item))}),
    source&&h("div",null,h("strong",null,source.item.path),h("pre",{className:"max-h-32 overflow-auto whitespace-pre-wrap"},source.text.split(/\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]/).map((l,i)=>(i+1)+"  "+l).join("\n")),
      field("起始行",{type:"number",min:1,value:first,onChange:e=>start(e.target.value)}),field("结束行",{type:"number",min:1,value:last,onChange:e=>end(e.target.value)})));
}
function PaperForm({m,choose,spec}){
  const [query,set]=R.useState(""),[hits,show]=R.useState([]);
  async function search(){choose(null);show((await m.api("paper-search",{query})).hits);}
  return h(R.Fragment,null,field("开题原文检索词",{value:query,onChange:e=>{set(e.target.value);show([]);choose(null);}}),
    button("检索引文",()=>m.run(search),m.busy||!query.trim()),hits.map(hit=>h("button",{key:hit.sha+"/"+hit.page+"/"+hit.offset,type:"button",className:"block rounded border text-left",
      "aria-pressed":spec?.sha===hit.sha&&spec?.offset===hit.offset&&spec?.page===hit.page,onClick:()=>choose({type:"paper",sha:hit.sha,page:hit.page,offset:hit.offset,start:hit.start,quote:hit.quote})},
      h("strong",null,hit.path+" · 第 "+hit.page+" 页"),h("p",null,hit.quote))));
}
function OriginForm({m,bind,locked,refs}){
  const [category,categoryTo]=R.useState("可行性依据"),[spec,choose]=R.useState(null),[note,write]=R.useState("");
  return h("fieldset",{disabled:locked,className:"space-y-2"},select("依据类别",category,v=>{choose(null);categoryTo(v);},
    ["选题依据","可行性依据","导师反馈","文献引用"].map(v=>option(v,v))),
    category==="文献引用"?h(PaperForm,{m,choose,spec}):h(FileForm,{key:category,m,choose,category}),
    field("修订说明",{value:note,maxLength:320,onChange:e=>write(e.target.value)}),
    button("绑定来源并保存版本",()=>bind(spec,note),!spec||!note.trim()),
    refs.filter(r=>!r.valid).map(r=>h("div",{key:r.id},r.label,button("确认修订后的段落",()=>bind({type:"renew",id:r.id},note),!note.trim()))));
}
function Original({source}){
  return source&&h("section",{"aria-label":"已保存的来源原件",className:"rounded border p-2"},h("strong",null,source.label),
    h("blockquote",null,source.quote),h("code",{className:"break-all"},source.sha),
    source.type==="file"&&h("pre",{className:"max-h-48 overflow-auto whitespace-pre-wrap"},source.original));
}
function Paragraph({m,adopt,rev,file,index,row,current}){
  const [source,show]=R.useState(null);
  async function open(ref){
    const obj=await m.api("proposal-open",{kind:m.kind,rev,file,index,ref});show(obj);
    if(obj.type!=="paper")return;
    const mark=await pdfMark(obj.pdf,{page:obj.page,text:obj.quote})||{page:obj.page,pageOnly:true,seq:Date.now()};
    m.show({pdf:obj.pdf,label:obj.path+" · PDF 第 "+obj.page+" 页",mark});
  }
  async function bind(spec,note){await m.api("proposal-bind",{kind:m.kind,base:rev,file,index,spec,note});await adopt();}
  return h("section",{"aria-label":"已选开题段落",className:"space-y-2"},h("p",null,row.text),
    row.refs.map(r=>h("div",{key:r.id},button(r.label,()=>m.run(()=>open(r.id)),m.busy),h("p",null,(r.valid?"已核对":"待重新核对")+" · "+(r.note||"")))),
    h(Original,{source}),current&&m.writable&&h(OriginForm,{m,refs:row.refs,locked:!m.clean||m.busy||!!m.running,bind:(...args)=>m.run(()=>bind(...args))}));
}
function Version({m,adopt,rev,current}){
  const [name,fileTo]=R.useState(""),[index,selectRow]=R.useState(0),[reply,set]=R.useState({});
  const {kind,chat,request}=m,id=m.project.id;
  R.useEffect(()=>{
    let active=true;
    request("proposal-view",{project:id,chat,kind,rev,file:name}).then(data=>{if(active)set({name,data});},e=>{if(active)set({name,error:e.message});});
    return ()=>{active=false;};
  },[request,id,chat,kind,rev,name]);
  if(reply.name!==name)return h("p",null,"正在读取段落");
  if(reply.error)return h("p",{role:"alert"},reply.error);
  const v=reply.data,row=v.rows[index];
  return h(R.Fragment,null,select("开题源文件",v.file,v=>{fileTo(v);selectRow(0);},v.files.map(f=>option(f,f))),
    select("开题段落",index,v=>selectRow(Number(v)),v.rows.map((r,i)=>option(i,(i+1)+" · "+r.text.slice(0,65)))),
    row?h(Paragraph,{key:v.file+":"+index,m,adopt,rev,file:v.file,index,row,current}):h("p",null,"此文件没有可选正文段落"));
}
export function Proposal({m,adopt}){
  const [expanded,expand]=R.useState(false),[selected,choose]=R.useState("");
  const rev=Number(selected)||m.state.rev;
  return h("details",{"aria-label":"开题段落来源",onToggle:e=>expand(e.currentTarget.open)},h("summary",null,"开题文稿 · 段落来源"),
    expanded&&h("div",{className:"space-y-2"},select("开题稿版本",selected,choose,[option("","当前版本 v"+m.state.rev),...m.state.versions.filter(v=>v!==m.state.rev).map(v=>option(v,"v"+v))]),
      rev?h(Version,{key:rev,m,rev,adopt,current:!selected}):h("p",null,"请先保存文稿版本")));
}
