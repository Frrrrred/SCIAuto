import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import {OpenAttachment} from "./sciauto-paper-attachments.js";
import {decodeBase64Bytes} from "./sciauto-downloads.js";

const R=react(),h=R.createElement;
const button=(text,click,disabled)=>h(Button,{type:"button",size:"sm",variant:"outline",onClick:click,disabled},text);

function Results({data,openNote,openFile,openMark,busy}){
  if(!data)return null;
  return h("div",{"aria-label":"工程文献结果","data-doi":data.doi},
    h("p",null,data.doi+" · "+data.notes.length+" 条阅读笔记 · "+data.marks.length+" 个批注版本 · "+data.files.length+" 条附件版本记录"),
    data.notes.map(n=>h("article",{key:n.id,"data-reading-note":n.id},
      h("p",null,n.note),h("blockquote",null,n.claim),button("打开笔记原文",()=>openNote(n),busy))),
    data.marks.map(m=>h("article",{key:m.chat+m.sha+m.rev,"data-reading-mark":m.digest},
      h("p",null,"PDF 第 "+m.page+" 页 · "+m.note),button("打开批注 PDF v"+m.rev,()=>openMark(m),busy))),
    data.files.map(f=>h("article",{key:f.chat+f.url+f.sha+(f.edition||""),"data-reading-file":f.sha,"data-rev":f.rev},
      h("p",null,f.name+" · "+f.bytes+" 字节"),h("a",{href:f.url,target:"_blank",rel:"noreferrer"},"出版社附件"),
      button(f.rev?"打开附件 v"+f.rev:"打开旧存档附件",()=>openFile(f),busy))));
}

function Opened({value,CitationText}){
  if(value?.passage)return h(CitationText,{value});
  if(value?.bytes)return h(OpenAttachment,{file:value});
  return null;
}

function History({items,choose,busy}){
  return h("details",null,h("summary",null,"工程文献查找记录"),h("ol",{"aria-label":"工程文献查找记录"},
    items.map(row=>h("li",{key:row.seq},button(row.doi,()=>choose(row.doi),busy)," · "+row.at+" · "+row.notes+" 条笔记 · "+row.files+" 条附件记录"))));
}

export function ProjectReading({api,run,show,busy,locate,CitationText}){
  const [doi,input]=R.useState(""),[data,found]=R.useState(null),[value,display]=R.useState(null);
  const [history,record]=R.useState([]),[error,fail]=R.useState("");
  R.useEffect(()=>{let active=true;api("reading-history",{}).then(v=>{if(active)record(v.items);})
    .catch(e=>{if(active)fail(e.message);});return ()=>{active=false;};},[]);
  async function search(id){
    found(null);display(null);show({});input(id);
    const next=await api("reading-lookup",{value:id});found(next);record(next.history);
  }
  async function openNote(n){
    display(null);show({});
    const result=await api("reading-note",{value:data.doi,origin:n.chat,identity:n.id});
    const mark=await locate(result.pdf,result.passage);
    show({pdf:result.pdf,label:data.doi+" · PDF 第 "+result.passage.page+" 页",mark});
    display({...result,mark});
  }
  async function openFile(f){
    display(null);show({});
    const result=await api("reading-file",{value:data.doi,origin:f.chat,url:f.url,sha:f.sha,edition:f.edition});
    const bytes=decodeBase64Bytes(result.data);
    const text=[".txt",".csv",".tsv"].includes(result.kind)?new TextDecoder().decode(bytes.subarray(0,8192)):"";
    display({...result,bytes,text});
    if(result.kind===".pdf")show({pdf:result.data,label:result.name});
  }
  async function openMark(m){
    display(null);show({});
    const result=await api("reading-mark",{value:data.doi,origin:m.chat,sha:m.sha,rev:m.rev});
    show({pdf:result.pdf,label:data.doi+" · 批注 v"+m.rev});
  }
  return h("details",{className:"border-b py-2"},h("summary",null,"个人工程文献库"),
    h("form",{onSubmit:e=>{e.preventDefault();run(()=>search(doi));}},h("label",null,"论文 DOI",
      h("input",{"aria-label":"文献库 DOI",className:"w-full rounded border px-2",value:doi,onChange:e=>input(e.target.value)})),
      h(Button,{type:"submit",size:"sm",disabled:busy||!doi.trim()},"查找工程文献")),
    error&&h("p",{role:"alert"},error),
    h(Results,{data,busy,openNote:n=>run(()=>openNote(n)),openFile:f=>run(()=>openFile(f)),openMark:m=>run(()=>openMark(m))}),
    h(Opened,{value,CitationText}),h(History,{items:history,choose:id=>run(()=>search(id)),busy}));
}
