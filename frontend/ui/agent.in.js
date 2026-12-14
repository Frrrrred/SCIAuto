import {n as react,t as jsx} from "./sciauto-jsx-runtime.js";
import {i as Qn,r as er,s as tr,t as nr} from "./dialog-BEGGaoOE.js";
import {a as fn,d as pn,f as mn,i as hn,l as gn,n as _n,o as vn,p as yn,t as bn} from "./sidebar-dwq0w3K0.js";
import {t as U} from "./HugeiconsIcon-DCG0XTol.js";
import {t as wt} from "./AiScanIcon-BesHSapH.js";
import {Connectors,Subagents,SSHDirectory} from "./sciauto-subagents.js";
import {AgentSkills} from "./sciauto-agent-skills.js";
import {AgentInstructions} from "./sciauto-agent-instructions.js";
const React=react(), Q=jsx(), h=React.createElement;
const CS=()=>"身份", PS=()=>"能力", tS=()=>"智能体", fS=()=>"配置智能体的人格、指令与外部能力";
const rw=()=>"人格与指令", mw=()=>"Prompt", GS=()=>"技能", nC=()=>"Skills", sz=()=>"子智能体", vz=()=>"Subagents";
const pC=()=>"连接器", wC=()=>"MCP", FC=()=>"服务器", KC=()=>"SSH";
/* ORIGINAL_AGENT */

function Panel({section,model}){
  if(section==="subagents")return h(Subagents,{request:model.request});
  if(section==="mcp")return h(Connectors,{request:model.request});
  if(section==="instructions")return h(AgentInstructions,{request:model.request});
  if(section==="skills")return h(AgentSkills,{model});
  if(section==="servers")return h(SSHDirectory,{request:model.request});
  return null;
}
export function AgentDialog({model,close,initialSection="instructions"}){
  const [section,setSection]=React.useState(initialSection);
  return h(J$,{open:true,onOpenChange:open=>{if(!open)close();},section,onSectionChange:setSection,hostId:model});
}
