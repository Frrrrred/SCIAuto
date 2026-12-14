import {n as react} from "./sciauto-jsx-runtime.js";
import {i as setLatexCompletions} from "./monacoTypst-Bo7F6YWR.js";
import {t as Button} from "./sciauto-button-primitive.js";

const R=react(),h=R.createElement;
const filename="sciauto-library.bib";
const button=(label,click,disabled)=>h(Button,{type:"button",size:"sm",variant:"outline",onClick:click,disabled},label);

function draftLibraries(bundle){
  return Object.fromEntries(Object.entries(bundle?.files||{}).filter(([name])=>/\.bib$/i.test(name)));
}

function useCitations(m,files){
  const [result,update]=R.useState(null);
  R.useEffect(()=>{
    if(files==="{}")return;
    let current=true;
    m.api("bib-keys",{files:JSON.parse(files)}).then(rows=>{
      if(current)update({files,cites:rows.map(({key,path})=>({key,detail:path,filter:key}))});
    }).catch(e=>{if(current)update({files,warning:e.message});});
    return ()=>{current=false;};
  },[m.project.id,m.chat,files]);
  return result?.files===files?result:null;
}
export function useBibtex(m,labels){
  const files=R.useMemo(()=>JSON.stringify(draftLibraries(m.files.bundle)),[m.files.bundle]);
  const result=useCitations(m,files),[edit,setEdit]=R.useState(null);
  const active=m.kind==="tex"&&/\.tex$/i.test(m.files.active)&&!m.compare;
  R.useLayoutEffect(()=>{
    if(!active)return;
    setLatexCompletions({labels,cites:result?.cites||[]});
    return ()=>setLatexCompletions(null);
  },[active,labels,result]);
  return {edit,setEdit,warning:result?.warning};
}

function useEdition(m){
  const saved=m.state.bibtex,change=m.bib.edit;
  function edit(source){m.bib.setEdit({base:change?.base??saved.rev,workspace:change?.workspace??saved.workspace,source});}
  async function save(){
    try{
      const next=await m.api("bib-save",{base:change.base,source:{source:change.source,workspace:change.workspace}});
      m.bib.setEdit(null);m.tell("已保存工程参考库 v"+next.rev);
    }finally{await m.refresh();}
  }
  function attach(){
    const folder=m.files.bundle?.folder;
    m.files.add({path:(folder?folder+"/":"")+filename,value:saved.source});
    m.files.select(m.files.entry);
    m.tell("已加入工程参考库 v"+saved.rev+" · 在主文稿中使用 \\bibliography{sciauto-library}");
  }
  return {saved,change,edit,save,attach};
}

function AttachButton({m,edition}){
  const {saved,change,attach}=edition,current=m.files.bundle?.files[filename];
  const label=current===undefined?"加入当前文稿":"替换稿件中的 "+filename;
  return button(label,attach,m.locked||!!change||!saved.rev||current===saved.source);
}

export function ProjectBibtex(m){
  const edition=useEdition(m),{saved,change,edit,save}=edition;
  return h("details",{className:"space-y-2"},h("summary",{className:"cursor-pointer font-medium"},"工程参考库 · v"+saved.rev),
    h("label",null,"BibTeX 源文",h("textarea",{"aria-label":"工程 BibTeX 源文",className:"w-full border p-1 font-mono",rows:6,
      readOnly:m.locked,value:change?.source??saved.source,onChange:e=>edit(e.target.value)})),
    change&&saved.workspace?.stamp!==change.workspace?.stamp&&h("pre",{"aria-label":"磁盘参考库"},saved.source),
    h("div",{className:"flex flex-wrap gap-1"},
      button("从工程读取 .bib",()=>m.pick("bib"),m.locked),button("保存工程参考库",()=>m.run(save),m.locked||!change),
      change&&button("重新载入参考库",()=>m.run(async()=>{await m.refresh();m.bib.setEdit(null);}),m.busy),
      h(AttachButton,{m,edition})),
    h("small",null,"在主文稿使用 \\bibliography{sciauto-library}。加入文稿时保存该版副本。"));
}
