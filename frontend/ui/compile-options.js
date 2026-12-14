import {n as react} from "./sciauto-jsx-runtime.js";
import {Builds,SaveTimers} from "./sciauto-save-build.js";

const R=react(),h=R.createElement;
const key=kind=>"sciauto.manuscript.autoCompile."+kind;
function preference(kind){try{return localStorage.getItem(key(kind))!=="off";}catch{return true;}}
function storePreference(kind,value){
  try{localStorage.setItem(key(kind),value?"on":"off");}catch{}
}
export function useCompileOptions(m,commit){
  const [enabled,setEnabled]=R.useState(()=>preference(m.kind));
  const [builds]=R.useState(()=>new Builds()),[timers]=R.useState(()=>new SaveTimers());
  const lastEdit=R.useRef(0),latest=R.useRef(null);latest.current={m,enabled};
  R.useEffect(()=>()=>timers.clear(),[timers]);
  function dispatch(mode){
    const {m,enabled}=latest.current;
    if(!m.alive.current||!m.writable)return;
    if(m.gate.current){timers.ready(()=>dispatch(mode));return;}
    m.run(()=>commit(m,mode,enabled,builds),true);
  }
  function request(mode){timers.clear();dispatch(mode);}
  function save(manual){request(manual?"manual":"explicit");}
  function changed(){lastEdit.current++;timers.edit(dispatch,latest.current.enabled,m.kind==="tex"?2000:1000);}
  function set(value){
    storePreference(m.kind,value);
    setEnabled(value);
    if(!latest.current.m.state?.pendingBuild)clearTimeout(timers.build);
  }
  return {enabled,set,save,clean:()=>request("clean"),changed,builds,timers,lastEdit};
}
export function CompileOptions({options,disabled,latex,compiling}){
  return h("details",{className:"relative text-sm"},h("summary",{className:"cursor-pointer",title:"编译选项"},"编译选项"),
    h("div",{className:"absolute z-10 grid w-max gap-2 rounded border bg-background p-2 shadow"},
      h("label",{className:"flex items-center gap-2"},h("input",{type:"checkbox",checked:options.enabled,disabled,onChange:e=>options.set(e.target.checked)}),"自动编译"),
      latex&&h("button",{type:"button",className:"border-t pt-1 text-left",disabled:disabled||compiling,onClick:options.clean},"从头重新编译")));
}
export function CleanHistory({runs=[]}){
  if(!runs.length)return null;
  return h("details",null,h("summary",null,"从头编译记录"),h("ol",null,runs.map(r=>
    h("li",{key:r.id},"v"+r.rev+" · "+(r.ok?"成功":"失败")+" · "+new Date(r.execution.finishedMs).toLocaleString()))));
}
