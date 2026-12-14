import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
const R=react(),h=R.createElement;
const button=(text,act,disabled)=>h(Button,{type:"button",size:"sm",variant:"outline",onClick:act,disabled},text);

function EventList({events}){
  return h("details",null,h("summary",null,"标识导入记录"),
    h("ol",{"aria-label":"标识导入记录",className:"max-h-40 overflow-auto break-words"},events.map(e=>h("li",{key:e.intent+":"+e.seq,"data-status":e.status},
      h("span",null,e.input+" · "+e.status+" · "+(e.id||e.detail)),h("small",{className:"block"},e.date)))));
}

function FullTextHistory({events}){
  if(!events.length)return null;
  return h("details",null,h("summary",null,"全文获取记录"),
    h("ol",{"aria-label":"全文获取记录",className:"max-h-48 overflow-auto break-words"},events.map((e,i)=>
      h("li",{key:i,"data-acquisition":e.id},[e.date,e.id,e.status,e.detail,e.rights?.label,e.sha].filter(Boolean).join(" · ")))));
}

function Rights({work}){
  const receipt=work.file?.receipt,rights=receipt?.rights;
  if(!rights)return null;
  const link=(url,text)=>h("a",{href:url,target:"_blank",rel:"noopener noreferrer"},text);
  return h("div",{"aria-label":"出版原件来源",className:"text-xs break-words"},
    rights.url?link(rights.url,rights.label):rights.label," · ",link(rights.source,"许可依据")," · ",
    link(receipt.url,"出版社 PDF")," · "+receipt.bytes+" 字节");
}

function VersionRow({work,works,open,locked,attempt}){
  const relatives=works.filter(other=>work.evidence.some(link=>link.id===other.id));
  return h("li",{"data-paper-id":work.id,className:"my-2"},h("strong",null,work.title),
    h("small",{className:"block"},work.label+" · "+work.id),
    h("a",{href:work.url,target:"_blank",rel:"noopener noreferrer"},"打开此版本来源页"),
    button(work.file||work.pdf?"打开此版本 PDF":"核对并获取全文",()=>open(work),locked),
    h(Rights,{work}),attempt?.detail&&h("p",{"data-access-status":attempt.status},attempt.detail),
    work.file&&h("small",{className:"block break-all","data-file-sha":work.file.sha},work.file.pages+" 页 · "+work.file.receipt.date+" · SHA-256 "+work.file.sha),
    relatives.map(r=>h("p",{key:r.id,"data-related":r.id},"相关版本 · "+r.label+" · "+r.id)));
}

function ImportForm({text,write,ingest,busy,writable}){
  return h(R.Fragment,null,h("label",null,"文献标识或论文 URL（每行一项）",
    h("textarea",{"aria-label":"文献标识或论文 URL",placeholder:"DOI、论文 URL、OpenAlex、arXiv、PMID 或 PMCID",value:text,onChange:e=>write(e.target.value),className:"block w-full rounded border bg-background px-2 py-1"})),
    button("导入所列文献",ingest,busy||!writable||!text.trim()));
}

function VersionList({data,open,busy,writable}){
  return h("ol",{"aria-label":"文献版本",className:"max-h-64 overflow-auto break-words"},data.works.map(work=>h(VersionRow,{key:work.id,work,works:data.works,
    attempt:data.acquisitions?.findLast(e=>e.id===work.id),open,locked:busy||(!writable&&!work.file)})));
}

export function PaperShelf({api,run,show,busy,writable,revision}){
  const [data,setData]=R.useState({works:[],events:[]}),[text,write]=R.useState(""),[error,fail]=R.useState("");
  R.useEffect(()=>{let active=true;api("paper-state",{}).then(v=>{if(active)setData(v);}).catch(e=>{if(active)fail(e.message);});return ()=>{active=false;};},[revision]);
  async function ingest(){setData(await api("paper-import",{text,intent:crypto.randomUUID()}));write("");}
  async function open(work){
    show({});
    try{const file=await api("paper-open",{key:work.id});
      show({pdf:file.pdf,edition:{key:file.id,sha:file.sha},label:work.label+" · "+work.id+" · "+file.pages+" 页"});
    }finally{setData(await api("paper-state",{}));}
  }
  return h("details",{"aria-label":"按标识整理文献"},h("summary",null,"按标识整理文献"),
    h(ImportForm,{text,write,ingest:()=>run(ingest),busy,writable}),error&&h("p",{role:"alert"},error),
    h(EventList,{events:data.events}),h(FullTextHistory,{events:data.acquisitions||[]}),
    h(VersionList,{data,open:w=>run(()=>open(w)),busy,writable}));
}

