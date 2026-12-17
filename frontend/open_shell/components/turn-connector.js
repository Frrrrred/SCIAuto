import {n as react} from "./sciauto-jsx-runtime.js";
import {connectorRows,modeWarning,sameRegistration} from "../api/turn-connector.js";

const React=react(),h=React.createElement;

function currentChoice(rows,selected,issue) {
  if (issue) return ["",issue];
  if (rows===undefined) return ["","正在读取连接器…"];
  if (!rows) return ["","无法读取连接器，请在设置中核对"];
  if (selected && !sameRegistration(rows,selected))
    return ["","连接器已变更，请重新选择"];
  return [selected?.version||"",rows.length ? "不使用" : "未登记，请在设置中添加"];
}

function useChoices(projectId,request,issue) {
  const [rows,setRows]=React.useState();
  React.useEffect(()=>{
    if (issue || !projectId) return;
    const controller=new AbortController();
    const publish=result=>{if (!controller.signal.aborted) setRows(result);};
    setRows(undefined);
    connectorRows(request,projectId,controller.signal).then(publish,()=>publish(null));
    return ()=>controller.abort();
  },[projectId,request,issue]);
  return issue ? null : rows;
}

export function TurnConnector({projectId,request,disabled,mode,blocked,selected,onSelect}) {
  const issue=blocked || modeWarning(mode);
  const rows=useChoices(projectId,request,issue);
  const [value,message]=currentChoice(rows,selected,issue);
  return h("label",{className:"sciauto-composer-menu-row"},
    h("span",{className:"shrink-0"},"本轮 MCP"),
    h("select",{"aria-label":"本轮 MCP",disabled:disabled || !rows?.length,
      value,className:"min-w-0 flex-1 truncate bg-transparent text-xs",
      onChange:e=>onSelect(rows?.find(r=>r.version===e.target.value)||null)},
      h("option",{value:""},message),
      rows?.map(r=>h("option",{key:r.version,value:r.version},r.name+" · "+r.type))));
}

export function ConnectorNotice({selected,onSelect,mode}) {
  return h("div",{className:"sciauto-compose-guidance"},
    h("span",{className:"min-w-0 truncate", "data-sciauto-tip":selected.name},
      modeWarning(mode) || "仅本轮 MCP · "+selected.name),
    h("button",{type:"button","aria-label":"取消本轮 MCP 授权",className:"sciauto-session-opt-link shrink-0",
      onClick:()=>onSelect(null)},"取消"));
}
