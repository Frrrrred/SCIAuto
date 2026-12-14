import {downloadClick,decodeBase64Bytes} from "./sciauto-downloads.js";
import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
const R=react(),h=R.createElement;
const button=(label,act,disabled)=>h(Button,{type:"button",size:"sm",variant:"outline",onClick:act,disabled},label);
const link=(url,text)=>h("a",{href:url,target:"_blank",rel:"noopener noreferrer"},text);
const version=v=>v.rev?"工程 v"+v.rev:"旧工程原件";

function AttachmentHistory({events}){
  return h("details",null,h("summary",null,"附件执行记录"),h("ol",{"aria-label":"附件执行记录"},events.map((e,i)=>
    h("li",{key:i,"data-event":e.status},[e.date,e.doi,e.status,e.detail,e.url,e.sha,e.sourceSha].filter(Boolean).join(" · ")))));
}

function OriginalFiles({versions,open,busy}){
  return h("ul",{"aria-label":"已保存附件"},versions.map(v=>
    h("li",{key:v.url+v.sha+(v.legacy||""),"data-version-sha":v.sha,"data-version":v.rev},button("打开原件 · "+v.name+" · "+version(v),()=>open(v),busy),
      h("small",{className:"block break-all"},v.doi+" · "+v.bytes+" 字节 · SHA-256 "+v.sha),
      h("small",{className:"block break-all"},"来源文件 "+v.sourceFile+" · "+(v.receipt.date||"")+" · 清单 SHA-256 "+v.sourceSha),
      link(v.url,"附件来源")," · ",link(v.source,"论文来源"))));
}

export function OpenAttachment({file}){
  const [url,setUrl]=R.useState("");
  R.useEffect(()=>{
    const blob=URL.createObjectURL(new Blob([file.bytes],{type:"application/octet-stream"}));
    setUrl(blob);return ()=>URL.revokeObjectURL(blob);
  },[file]);
  return h("div",{"aria-label":"已打开附件","data-sha":file.sha,"data-version":file.rev},h("p",null,file.name+" · "+version(file)+" · "+file.doi),
    file.text&&h("pre",{className:"max-h-40 overflow-auto","aria-label":"附件文本预览"},file.text),
    url&&h("a",{href:url,download:file.name,onClick:e=>downloadClick(e,file.name,new Blob([file.bytes]))},"下载此版本原件"));
}

function Discovered({data,save,busy}){
  return h(R.Fragment,null,data.source&&link(data.source,"发现附件的出版社原文"),
    h("ul",{"aria-label":"出版社补充材料"},data.links.map(item=>h("li",{key:item.url,"data-attachment":item.url},
      button("保存附件 "+item.label,()=>save(item.url),busy)," · ",link(item.url,item.label)))));
}

export function Attachments({api,scope,show,run,busy}){
  const [data,setData]=R.useState({links:[],versions:[],events:[]}),[file,setFile]=R.useState(null),[error,fail]=R.useState("");
  const call=(name,args={})=>api("attachment-"+name,{...scope,...args});
  R.useEffect(()=>{let active=true;call("state").then(v=>{if(active)setData(v);}).catch(e=>{if(active)fail(e.message);});return ()=>{active=false;};},[scope.key,scope.doi]);
  async function change(name,args){try{await call(name,args);}finally{setData(await call("state"));}}
  async function open(v){
    const result=await call("open",{url:v.url,sha:v.sha,edition:v.legacy||null});
    const bytes=decodeBase64Bytes(result.data);
    const text=[".txt",".csv",".tsv"].includes(result.kind)?new TextDecoder().decode(bytes.subarray(0,8192)):"";
    setFile({...result,bytes,text});show(result.kind===".pdf"?{pdf:result.data,label:result.doi+" · "+result.name+" · "+version(result)}:{});
  }
  return h("section",{"aria-label":"论文补充材料","data-doi":scope.doi,className:"my-2 break-words"},h("strong",null,"补充材料"),
    button("从出版社发现附件",()=>run(()=>change("discover")),busy),error&&h("p",{role:"alert"},error),
    h(Discovered,{data,busy,save:url=>run(()=>change("save",{url}))}),
    h(OriginalFiles,{versions:data.versions,busy,open:v=>run(()=>open(v))}),
    file&&h(OpenAttachment,{file,key:file.url+file.sha+(file.legacy||"")}),h(AttachmentHistory,{events:data.events}));
}
