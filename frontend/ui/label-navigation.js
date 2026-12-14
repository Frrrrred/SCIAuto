import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import {labelIndex,targetAt} from "./sciauto-tex-labels.js";

const R=react(),h=R.createElement,empty=[];
export function useLabels(m,reveal){
  const data=R.useMemo(()=>m.kind==="tex"?labelIndex(m.files.entry,m.text,m.files.bundle?.files):null,
    [m.kind,m.files.entry,m.text,m.files.bundle]);
  const editor=R.useRef(null),state=R.useRef(null);
  state.current={m,data,reveal};
  const go=position=>followReference(state.current,editor.current,position);
  function mount(instance,api){
    editor.current=instance;bindNavigation(instance,api,go);
  }
  function jump(){if(!go(editor.current?.getPosition()))m.tell("请先将光标置于交叉引用的标签名上");}
  return {keys:data?.keys||empty,issues:data?.issues||empty,mount,jump};
}
function followReference({data,m,reveal},instance,position){
  const model=instance?.getModel();
  if(!data||!model||!position)return false;
  const ref=targetAt(data,m.files.active,model.getOffsetAt(position));
  if(!ref)return false;
  navigate(ref,m,reveal);return true;
}
function bindNavigation(instance,api,go){
  instance.addAction({id:"sciauto.gotoLabel",label:"跳转到标签定义",keybindings:[api.KeyCode.F12],
    contextMenuGroupId:"navigation",run:()=>go(instance.getPosition())});
  instance.onMouseDown(e=>{
    if(e.event.ctrlKey||e.event.metaKey)go(e.target.position);
  });
}
function navigate(ref,m,reveal){
  const [first]=ref.targets;
  if(!first){m.tell("找不到标签 "+ref.key);return;}
  if(ref.targets.length>1){m.tell("标签重名 "+ref.key+"，请核对定义位置");return;}
  reveal(m,first);m.tell(ref.key+" → "+first.file+" · 第 "+first.line+" 行");
}
export function LabelIssues({issues,open}){
  if(!issues.length)return null;
  return h("details",{className:"max-h-32 overflow-auto text-sm"},h("summary",null,"标签诊断 · "+issues.length),
    issues.map(issue=>h("div",{key:issue.key},h("strong",null,(issue.type==="missing"?"找不到标签 ":"标签重名 ")+issue.key),
      issue.locations.map((spot,i)=>h(Button,{key:i,type:"button",size:"sm",variant:"ghost",onClick:()=>open(spot)},spot.file+" · 第 "+spot.line+" 行")))));
}
