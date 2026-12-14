import {t as jsx} from "./sciauto-jsx-runtime.js";
import {n as ve,r as xe,t as Ce} from "./hover-card-D1id9XkS.js";
import {t as I} from "./HugeiconsIcon-DCG0XTol.js";
import {t as Lt} from "./Refresh04Icon-Dz62yKRq.js";
const K=jsx();
const hd=()=>"刷新 Git",vp=()=>"分离的 HEAD",sp=()=>"尚无提交",Am=()=>"未设置上游分支",Bp=()=>"上游分支已移除";
const cm=({count})=>"领先 "+count,ym=({count})=>"落后 "+count;
function Z({label,icon,onClick,spin}){
  return K.jsx("button",{type:"button",title:label,"aria-label":label,onClick,disabled:spin,
    className:"size-6 rounded-full text-muted-foreground",children:K.jsx(I,{icon,strokeWidth:2,className:"size-3.5"})});
}
const Gz={merge:()=>"合并中",rebase:()=>"变基中","cherry-pick":()=>"拣选中",revert:()=>"还原中"};
