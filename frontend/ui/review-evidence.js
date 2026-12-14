import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;

const R=react(),h=R.createElement;
const button=(label,click,disabled)=>h(Button,{size:"sm",type:"button",variant:"outline",onClick:click,disabled},label);
const option=(value,label)=>h("option",{key:value,value},label);
const decisions=["待判读","支持","与原文冲突","证据不足"];
const textDraft=rows=>rows.map(row=>row.claim).join("\n");
const select=(label,value,change,options)=>h("label",{className:"block"},label,
  h(StudioSelect,{"aria-label":label,value,onChange:e=>change(e.target.value),className:"block w-full border"},options));

function BlockPicker({data,anchor,pickBlock}){
  if(!data)return null;
  const block=data.blocks.find(item=>item.anchor===anchor);
  const choices=data.blocks.map(item=>option(item.anchor,item.number+" · "+item.text.slice(0,120)));
  return h(R.Fragment,null,select("PDF 文字块",anchor,pickBlock,[option("","选择文字块"),...choices]),
    block&&h("blockquote",{"data-selected-block":anchor,className:"max-h-44 overflow-auto"},block.text));
}

function SourcePicker({books,api,run,busy,choose}){
  const [key,setKey]=R.useState(""),[page,setPage]=R.useState("1"),[data,loaded]=R.useState(null),[anchor,selected]=R.useState("");
  const book=books.find(item=>item.key===key);
  function reset(){loaded(null);selected("");choose(null);}
  function pick(key){reset();setKey(key);setPage("1");}
  function pickPage(page){reset();setPage(page);}
  function pickBlock(value){selected(value);choose(value?{key:data.key,page:data.page,anchor:value}:null);}
  async function read(){
    reset();
    const result=await api("review-page",{key,page:Number(page)});
    loaded(result);
  }
  return h("fieldset",{disabled:busy},h("legend",null,"出版原文"),
    select("出版 PDF",key,pick,[option("","选择工程内的出版原件"),...books.map(item=>option(item.key,item.title+" · "+item.key))]),
    book&&select("PDF 物理页",page,pickPage,Array.from({length:book.pages},(_,i)=>option(i+1,"第 "+(i+1)+" 页"))),
    button("读取本页原段",()=>run(read),!book||busy),
    h(BlockPicker,{data,anchor,pickBlock}));
}

function Assess({state,api,run,busy,apply}){
  const [index,setIndex]=R.useState("0"),[ref,choose]=R.useState(null);
  const [decision,decide]=R.useState("待判读"),[reason,explain]=R.useState("");
  async function save(){
    const next=await api("review-bind",{base:state.rev,index:Number(index),...ref,decision,reason});
    apply(next);
  }
  const disabled=busy||!ref||(decision!=="待判读"&&!reason.trim());
  return h("fieldset",{disabled:busy,className:"my-2 space-y-1"},h("legend",null,"逐条核对（人工判读）"),
    select("选择论断",index,setIndex,state.rows.map((row,i)=>option(i,row.claim))),
    h(SourcePicker,{books:state.books,api,run,busy,choose}),
    select("原文与论断的关系",decision,decide,decisions.map(value=>option(value,value))),
    h("label",{className:"block"},"判读理由",h("textarea",{"aria-label":"判读理由",value:reason,onChange:e=>explain(e.target.value),className:"w-full border"})),
    button("保存来源判读",()=>run(save),disabled));
}

function EvidenceRows({rows,open,busy}){
  return h("table",{"aria-label":"跨文献证据表",className:"w-full text-left"},h("caption",null,"综述逐条核查"),
    h("tbody",null,rows.map((row,i)=>h("tr",{key:row.claim,"data-review-row":i},h("td",{className:"border-b py-2"},
      h("p",{"data-claim":true},row.claim),h("strong",{"data-verdict":true},row.status),
      row.refs.map(ref=>h("div",{key:ref.anchor,"data-review-ref":ref.anchor},
        h("p",null,ref.decision+" · "+(ref.reason||"尚未填写判读")),
        button(ref.key+" · 第 "+ref.page+" 页 · 文字块 "+ref.number,()=>open(i,ref),busy))))))));
}

function Original({value}){
  if(!value)return null;
  return h("article",{"aria-label":"综述引用原文","data-anchor":value.anchor,"data-sha":value.sha,
    "data-page":value.page,"data-number":value.number,"data-key":value.key},
    h("blockquote",{className:"max-h-48 overflow-auto"},value.text),h("p",null,value.key+" · PDF 第 "+value.page+" 页 · 文字块 "+value.number),
    h("code",{className:"break-all"},"SHA-256 "+value.sha),h("a",{href:value.source,target:"_blank",rel:"noreferrer",className:"block underline"},"出版原件来源"));
}

function Versions({state,switchTo,busy}){
  return h("details",null,h("summary",null,"综述版本与执行记录"),h("ol",{"aria-label":"综述执行记录"},
    state.events.map(event=>h("li",{key:event.rev},button("v"+event.rev,()=>switchTo(event.rev),busy)," · "+event.action+" · "+event.at))));
}

function DraftField({state,text,edit,editable,busy,save}){
  return h(R.Fragment,null,h("label",{className:"block"},"综述正文（每行一条论断）",h("textarea",{"aria-label":"综述正文",className:"w-full border",value:text,
    disabled:busy||!editable,onChange:e=>edit(e.target.value)})),button("保存综述",save,busy||!editable||text===textDraft(state.rows)||!text.trim()));
}

function LoadReview(props){
  const [initial,loaded]=R.useState(null),[error,fail]=R.useState("");
  R.useEffect(()=>{let active=true;props.api("review-state",{rev:null}).then(v=>{if(active)loaded(v);})
    .catch(e=>{if(active)fail(e.message);});return ()=>{active=false;};},[]);
  return initial?h(ReviewEditor,{...props,initial}):h("p",{role:"status"},error||"正在读取综述…");
}

function ReviewEditor({api,run,show,busy,writable,initial}){
  const [state,stored]=R.useState(initial),[text,edit]=R.useState(()=>textDraft(initial.rows)),[opened,display]=R.useState(null);
  function apply(next){stored(next);edit(textDraft(next.rows));display(null);}
  const editable=writable&&state.rev===state.latest,dirty=text!==textDraft(state.rows);
  async function switchTo(rev){show({});apply(await api("review-state",{rev}));}
  async function open(index,ref){
    display(null);show({});
    const v=await api("review-open",{rev:state.rev,index,anchor:ref.anchor});
    show({pdf:v.pdf,label:v.key+" · PDF 第 "+v.page+" 页",mark:{page:v.page,box:v.box,seq:Date.now()}});
    display(v);
  }
  return h("section",{"data-review-version":state.rev,className:"space-y-2"},
    h(DraftField,{state,text,edit,editable,busy,save:()=>run(async()=>apply(await api("review-draft",{base:state.rev,text})))}),
    editable&&state.rows.length>0&&h(Assess,{key:textDraft(state.rows),state,api,run,busy:busy||dirty,apply}),
    h(EvidenceRows,{rows:state.rows,busy,open:(i,r)=>run(()=>open(i,r))}),h(Original,{value:opened}),
    h(Versions,{state,busy:busy||dirty,switchTo:rev=>run(()=>switchTo(rev))}));
}

export function ReviewEvidence(props){
  const [loaded,load]=R.useState(false);
  return h("details",{className:"border-b py-2",onToggle:e=>{if(e.currentTarget.open)load(true);}},
    h("summary",null,"跨文献证据表与综述"),loaded&&h(LoadReview,props));
}
