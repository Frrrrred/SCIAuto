import {n as react} from "./sciauto-jsx-runtime.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
const R=react(),h=R.createElement;
const viewMime="application/vnd.jupyter.widget-view+json";
export function visibleOutputs(cell){
  const controls=cell.metadata?.sciauto?.widgets?.controls??[];
  const known=new Set(controls.map(c=>c.id));
  return (cell.outputs??[]).filter(o=>!known.has(o.data?.[viewMime]?.model_id));
}
function Slider({control,disabled,onValue}){
  const [value,set]=R.useState(control.value);
  R.useEffect(()=>set(control.value),[control.id,control.value,disabled]);
  function commit(event){
    const next=Number(event.currentTarget.value);
    if(next!==control.value)onValue(next);
  }
  return h("label",{className:"flex items-center gap-3"},control.description||control.name,
    h("input",{type:"range","aria-label":control.description||control.name,min:control.min,max:control.max,
      step:control.step,value,disabled,onChange:e=>set(Number(e.target.value)),onPointerUp:commit,onKeyUp:commit,
      onPointerCancel:()=>set(control.value)}),h("output",null,String(value)));
}
function Widget({control,disabled,change}){
  const label=control.description||control.name,onValue=value=>change(control.id,value);
  if(control.type==="LabelModel")
    return h("p",null,label,"　",h("output",{"aria-label":label},control.value));
  if(control.type==="IntSliderModel")
    return h(Slider,{control,disabled:disabled||control.disabled,onValue});
  return h("label",{className:"flex items-center gap-2"},label,
    h(StudioSelect,{"aria-label":label,disabled:disabled||control.disabled,value:control.value??"",className:"rounded border bg-background px-2",
      onChange:e=>onValue(Number(e.target.value))},control.value==null&&h("option",{value:"",disabled:true},"请选择"),
      control.options.map((text,i)=>h("option",{key:i,value:i},text))));
}
function CallbackOutput({rows}){
  if(!rows?.length)return null;
  return h("div",null,"本次控件回调输出",h("pre",null,rows.map(o=>o.text??o.data?.["text/plain"]??o.evalue??"").join("")));
}
export function WidgetGroup({cell,epoch,disabled,change}){
  const meta=cell.metadata?.sciauto;
  if(!meta?.widgets)return null;
  const stale=meta.epoch!==epoch||meta.widgetStale;
  const update=(id,value)=>change(cell.id,meta.epoch,id,value);
  return h("div",{"aria-label":"内核控件","data-widget-epoch":meta.epoch,className:"my-2 grid gap-2 rounded border p-2"},
    stale&&h("p",{className:"text-sm text-muted-foreground"},"上次保存的控件值。运行此单元可恢复交互。"),
    meta.widgets.controls.map(control=>h(Widget,{key:control.id,control,disabled:stale||disabled,change:update})),
    h(CallbackOutput,{rows:meta.widgetOutput}));
}
export function WidgetRecord({result}){
  if(result.kind!=="widget")return null;
  if(!result.input)return h("p",{"aria-label":"控件回执"},result.message);
  return h("div",{"aria-label":"控件回执"},h("p",null,result.input.name+"."+result.input.trait+" = "+result.input.value),
    result.widgets.controls.filter(c=>c.type==="LabelModel").map(c=>h("p",{key:c.id},(c.description||c.name)+"　"+c.value)));
}
