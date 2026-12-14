import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
const R=react(),h=R.createElement;

export function renamedPath(path,prior,next){
  if(prior.length>path.length||prior.some((part,i)=>path[i]!==part))return path;
  return [...next,...path.slice(prior.length)];
}
export function RenameForm({target,request,done,close}){
  const ref=R.useRef(null),lock=R.useRef(false);
  const [name,setName]=R.useState(target.item.name),[busy,setBusy]=R.useState(false),[error,fail]=R.useState("");
  R.useLayoutEffect(()=>{ref.current.showModal();const input=ref.current.querySelector("input");input.focus();input.select();},[]);
  async function submit(event){
    event.preventDefault();
    if(lock.current)return;
    lock.current=true;setBusy(true);fail("");
    try{
      const result=await request("rename-member",{...target,name});done(result);
    }catch(e){fail(e.message);}
    finally{lock.current=false;setBusy(false);}
  }
  return h("dialog",{ref,"aria-label":"重命名",onCancel:e=>{e.preventDefault();if(!lock.current)close();},className:"m-auto w-96 max-w-full rounded-xl border bg-background p-4 text-foreground shadow-lg"},
    h("form",{className:"space-y-3",onSubmit:submit},h("h2",{className:"font-medium"},"重命名"),
      h("p",{className:"break-all text-sm text-muted-foreground"},target.item.path),
      h("label",{className:"block text-sm"},"新名称",h("input",{"aria-label":"新名称",value:name,required:true,disabled:busy,onChange:e=>setName(e.target.value),className:"block w-full rounded border bg-background px-2 py-1"})),
      error&&h("p",{role:"alert",className:"text-sm text-destructive"},error),
      h("div",{className:"flex justify-end gap-2"},h(Button,{type:"button",size:"sm",variant:"ghost",disabled:busy,onClick:close},"取消"),
        h(Button,{type:"submit",size:"sm",disabled:busy||!name.trim()||name===target.item.name},"保存新名称"))));
}
