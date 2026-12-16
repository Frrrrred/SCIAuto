import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";

const React=react(), h=React.createElement;
const nonempty=value=>typeof value==="string" && value.trim().length>0;
const paths=value=>Array.isArray(value) && value.every(nonempty);
const routeNames={host:"本机 Python",project_rpc:"项目沙箱",staged_docker:"临时 Docker"};
const digest=value=>typeof value==="string" && /^[a-f0-9]{64}$/.test(value);

export function validExecution(node) {
  const spec=node.execution;
  if (spec===undefined) return true; // Older desktop bridges carry only the environment.
  if (!spec || !Object.hasOwn(routeNames,spec.transport) || !digest(spec.identity)) return false;
  const {transport,timeoutSec,requestedSec,imageDigest}=spec;
  if (!Number.isSafeInteger(timeoutSec) || !Number.isSafeInteger(requestedSec) ||
      timeoutSec<=0 || timeoutSec>requestedSec || (transport==="project_rpc" && timeoutSec>600)) return false;
  if (imageDigest!==undefined && (transport!=="staged_docker" || !digest(imageDigest))) return false;
  return transport==="host" ? node.environment==="local" && node.language!=="r" &&
    node.launcherStamp===spec.identity : node.environment==="sandbox";
}

export function ExecutionDetails({node,recompute=false}) {
  if (!node.execution) return null;
  const {transport,identity,timeoutSec,requestedSec,imageDigest}=node.execution;
  const local=transport==="host";
  const evidence=local?"解释器标识 "+identity.slice(0,12):transport==="project_rpc"?
    "按当前项目配置连接，运行前未探测服务或镜像版本":
    imageDigest?"镜像摘要 "+imageDigest.slice(0,12):"镜像引用 "+identity.slice(0,12)+"，未验证镜像内容";
  const replay=local && node.outputs.length>0?"支持在副本中选择性重算，届时需核对输入与环境。":
    local?"未声明输出文件，无法单独生成重算结果。":"当前不支持在此环境选择性重算，不会改用本机执行。";
  return h("div",{className:"space-y-1 text-muted-foreground"},
    h("p",null,routeNames[transport]+" · 每次超时 "+timeoutSec+" 秒"+
      (timeoutSec!==requestedSec?"（请求 "+requestedSec+" 秒，受环境上限限制）":"")),
    h("p",null,evidence+(transport==="staged_docker"?" · 2 GiB 内存 · 禁用网络":"")),
    recompute ? h("p",null,(node.originalVersion?"原运行 Python "+node.originalVersion+"，确认后先核对版本。":
      "原回执未记录 Python 版本，请人工核对。")+(node.originalLauncherVerified?"":"原回执缺少解释器文件标识。")):
      h("p",null,replay));
}

function validScript(node) {
  return nonempty(node?.id) && nonempty(node.code)
    && ["local","sandbox"].includes(node.environment)
    && ["python","r"].includes(node.language)
    && validExecution(node)
    && [0,1,2].includes(node.retries)
    && typeof node.checkpointId==="string" && paths(node.inputs) && paths(node.outputs);
}

export function scriptReview(data) {
  const {workflowRevision,reviewId,nodes}=data;
  if (!nonempty(workflowRevision) || typeof reviewId!=="string" || !/^[0-9a-f]{32}$/i.test(reviewId) || !Array.isArray(nodes)
      || !nodes.length || !nodes.every(validScript))
    throw Error("脚本确认信息不完整，请刷新流程后重试。");
  const ids=nodes.map(n=>n.id);
  if (new Set(ids).size!==ids.length) throw Error("待确认的步骤编号重复，请刷新流程后重试。");
  return {nodes,approval:{reviewId,workflowRevision,nodes:ids}};
}

function Script({node,selected,toggle}) {
  const {id,title,language,environment,code,checkpointId,retries}=node;
  return h("article",{"data-review-script":id,className:"space-y-1.5 break-words"},
    h("div",{className:"flex flex-wrap items-center gap-2"},
      h("strong",null,nonempty(title)&&title!==id?title+" · "+id:id),
      h("span",{className:"sciauto-chip"},language==="r"?"R":"Python"),
      !node.execution && h("span",null,environment==="local"?"本机":"沙箱"),
      checkpointId && h("span",{className:"text-muted-foreground"},"断点 "+checkpointId)),
    h(ExecutionDetails,{node}),
    h("p",{className:"break-all"},"输入文件　",node.inputs.join("、") || "未声明"),
    h("p",{className:"break-all"},"输出文件　",node.outputs.join("、") || "未声明"),
    h("pre",{tabIndex:0,"aria-label":id+" 脚本原文",
      className:"max-h-64 overflow-auto whitespace-pre-wrap break-all rounded-lg border bg-background p-2 font-mono text-[11px]"},code),
    node.canRecoverInterrupted===true && h("label",{className:"flex items-start gap-2"},
      h("input",{type:"checkbox","aria-label":"中断后自动续算 "+id,checked:selected,
        onChange:e=>toggle(id,e.target.checked)}),
      "后台意外退出后，重新打开流程时从已核验的断点自动续算一次。仅适用于可重复启动的纯计算。"),
    h("p",{className:retries?"text-amber-500":"text-muted-foreground"},
      retries ? "脚本请求重试且批次已保存时，最多自动重启 "+retries+" 次。重复执行有副作用的脚本请勿确认。" :
        node.canRecoverInterrupted ? "计算报错、超时或手动停止时不会自动重试。" : "不自动重启。"));
}

export function ProgramReview({review,confirm,cancel}) {
  const [selected,setSelected]=React.useState([]);
  function toggle(id,checked) {
    setSelected(ids=>checked?[...ids,id]:ids.filter(value=>value!==id));
  }
  const panel=React.useRef(null);
  React.useLayoutEffect(()=>{panel.current?.scrollIntoView?.({block:"nearest"});},[review]);
  return h("section",{ref:panel,"aria-label":"本批次脚本确认",className:"space-y-2.5 rounded-xl border bg-card p-2.5 text-xs"},
    h("strong",null,"确认本批次的 "+review.nodes.length+" 个脚本"),
    h("p",{className:"text-muted-foreground"},"仅授权当前项目的本批就绪步骤。请核对脚本原文及文件范围，后续批次需要重新确认。"),
    review.nodes.map(node=>h(Script,{node,key:node.id,selected:selected.includes(node.id),toggle})),
    h("div",{className:"flex flex-wrap justify-end gap-2"},
      h(Button,{size:"sm",variant:"outline",onClick:cancel},"取消"),
      h(Button,{size:"sm","data-confirm-program":true,onClick:()=>confirm(selected)},"确认运行脚本")));
}
