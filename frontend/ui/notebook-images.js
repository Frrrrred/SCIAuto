import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import {MemberPicker} from "./sciauto-member-picker.js";
import {decodeBase64Bytes} from "./sciauto-downloads.js";
const R=react(),h=R.createElement;
const png="image/png";
async function inputCode(path,preview){
  if(preview.mime!==png || preview.size>16*1024*1024)throw Error("请选择不超过 16 MiB 的工程 PNG");
  const bytes=decodeBase64Bytes(preview.base64);
  if(bytes.length!==preview.size)throw Error("图像数据不完整");
  const digest=Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",bytes)),c=>c.toString(16).padStart(2,"0")).join("");
  return ['import base64, hashlib','project_png = globals().get("project_png", {})',
    'payload = base64.b64decode("'+preview.base64+'", validate=True)',
    'assert hashlib.sha256(payload).hexdigest() == "'+digest+'"',
    'project_png['+JSON.stringify(path)+'] = payload'].join("\n");
}
export function ImagePicker({actions,locked}){
  const [open,show]=R.useState(false),[error,fail]=R.useState("");
  const project={id:actions.project,title:"当前工程"};
  async function choose(row){
    try{
      const preview=await actions.request("host-preview",{project:project.id,item:row});
      await actions.addCode(await inputCode(row.path,preview));show(false);
    }catch(e){fail(e.message);}
  }
  return h(R.Fragment,null,h(Button,{type:"button",size:"sm",variant:"outline",disabled:locked,onClick:()=>{fail("");show(true);}},"插入工程 PNG"),
    open&&h(MemberPicker,{project,projects:[project],request:actions.request,mode:"png",onResource:choose,close:()=>show(false),errorMessage:error}));
}
export function ImageOutputs({cell,locked,save}){
  return (cell.outputs??[]).map((out,index)=>{
    const data=out.data?.[png],notice=out.metadata?.sciautoImageNotice;
    if(!data)return notice?h("p",{key:index,role:"status"},notice):null;
    return h("figure",{key:index,className:"my-2"},
      h("img",{src:"data:image/png;base64,"+data,alt:"单元 PNG 输出 "+(index+1),className:"max-w-full"}),
      h(Button,{type:"button",size:"sm",variant:"outline",disabled:locked,onClick:()=>save(cell.id,index)},"保存 PNG 到工程"));
  });
}
