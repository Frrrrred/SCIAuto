import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
const R=react(),h=R.createElement;
const labels={file:"新建文件",directory:"新建目录"};
const action=(name,click,disabled=false)=>h(Button,{type:"button",variant:"ghost",size:"sm",onClick:click,disabled},name);

function CreateForm({target,request,close,done}){
  const [name,setName]=R.useState(""),[text,setText]=R.useState(""),[busy,setBusy]=R.useState(false),[error,fail]=R.useState("");
  const sending=R.useRef(false),dialog=R.useRef(null);
  R.useLayoutEffect(()=>{dialog.current.showModal();},[]);
  async function create(e){
    e.preventDefault();
    if(sending.current)return;
    sending.current=true;setBusy(true);fail("");
    try{
      const result=await request("create-member",{project:target.project,folder:target.folder,kind:target.kind,name,text});
      done(result);
    }catch(ex){fail(ex.message);}
    finally{sending.current=false;setBusy(false);}
  }
  const title=labels[target.kind],file=target.kind==="file";
  return h("dialog",{ref:dialog,"aria-label":title,onCancel:e=>{e.preventDefault();if(!sending.current)close();},
    className:"m-auto w-96 max-w-full rounded-xl border bg-background p-4 text-foreground shadow-lg"},
    h("form",{onSubmit:create,className:"space-y-3"},h("h2",{className:"font-medium"},title),
      h("p",{className:"break-all text-sm text-muted-foreground"},target.title+(target.folder.path?" / "+target.folder.path:"")),
      h("label",{className:"block text-sm"},"名称",h("input",{"aria-label":"名称",autoFocus:true,required:true,disabled:busy,value:name,onChange:e=>setName(e.target.value),className:"block w-full rounded border bg-background px-2 py-1"})),
      file&&h("label",{className:"block text-sm"},"文件内容",h("textarea",{"aria-label":"文件内容",rows:4,disabled:busy,value:text,onChange:e=>setText(e.target.value),className:"block w-full rounded border bg-background px-2 py-1"})),
      error&&h("p",{role:"alert",className:"text-sm text-destructive"},error),
      h("div",{className:"flex justify-end gap-2"},action("取消",close,busy),h(Button,{type:"submit",size:"sm",disabled:busy||!name.trim()},"创建"))));
}
export function CreateControls({project,folder,request,refresh,notify}){
  const [target,set]=R.useState(null);
  function show(kind){set({project:project.id,title:project.title,folder,kind});}
  function done(result){set(null);refresh();notify("已创建 "+result.name);}
  return h(R.Fragment,null,action(labels.file,()=>show("file")),action(labels.directory,()=>show("directory")),
    target&&h(CreateForm,{target,request,close:()=>set(null),done}));
}
