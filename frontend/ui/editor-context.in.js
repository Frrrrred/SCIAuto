import {n as react,t as jsx} from "./sciauto-jsx-runtime.js";
import {r as g,t as _} from "./sciauto-button-primitive.js";
import {t as N} from "./HugeiconsIcon-DCG0XTol.js";
import {t as nt} from "./FolderOpenIcon-CdS9YTFE.js";
import {t as Laptop} from "./LaptopIcon-bfM_4rhY.js";
import {t as et} from "./Cancel01Icon-BeNMMUFU.js";
import {t as Ht} from "./platform-DfkQbzFd.js";
import {a as Pt,c as Ft,h as It,i as Lt,l as Rt,o as zt,r as Bt,t as Vt} from "./dropdown-menu-Dargi7P8.js";
import {t as Ot} from "./spinner-B9rM7y48.js";
const G=react(), K=jsx(), O=K, $e=nt, p=host=>host.name;
const H=()=>K.jsx(N,{icon:Laptop,strokeWidth:2,className:"size-3.5"});
const Xc=()=>"当前主机",ue=()=>"云端",A=()=>"本地",oc=()=>"选择项目",Ys=()=>"选择文件夹";
const _t=()=>"项目",ke=()=>"无法加载项目",_c=()=>"暂无可选项目",Oc=()=>"移除文件夹",zc=()=>"移除项目";
/* CONTEXT */
export function ContextStrip({host,projects,project,folder,pickProject,pickFolder,clearFolder,disabled}) {
  const machine={name:host,projects,kind:"local",id:"local"};
  const choose=K.jsx(Oy,{host:machine,workdir:folder?.path || (folder && project?.title),canPickFolder:true,
    disabled,onPickFolder:pickFolder,onClearFolder:clearFolder,onPickProject:pickProject});
  return K.jsxs(hx,{children:[K.jsx(Dy,{host:machine}), project && K.jsx(ky,{host:machine,project,
    onPick:pickProject,onRemove:()=>pickProject(""),disabled}),
    project && !folder ? K.jsx(_,{type:"button",disabled,variant:"ghost",className:wy,onClick:pickFolder,
      children:[K.jsx(N,{icon:nt,className:"size-3.5",strokeWidth:2},"icon"),Ys()]}) : choose]});
}
