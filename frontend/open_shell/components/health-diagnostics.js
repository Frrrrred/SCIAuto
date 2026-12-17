import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { failedHealth, healthInput, healthReport } from "../api/health-report.js";

const React = react(), h = React.createElement;
const LABEL = {ok:"正常", warning:"需关注", error:"异常", unknown:"未核实"};
const btn = (action, text, onClick, disabled = false) => h(Button, {
  size:"sm", variant:"ghost", "data-health-action":action, onClick, disabled,
}, text);

function layerView(row) {
  return h("details", {
    key:row.id, "data-health-layer":row.id, "data-health-status":row.status, open:row.status === "error",
  },
    h("summary", {className:"cursor-pointer"}, row.label, " · ", LABEL[row.status],
      row.detail && h("span", {className:"text-muted-foreground"}, "　", row.detail)),
    h("div", {className:"pl-3 text-muted-foreground"},
      row.impact && h("p", null, "影响　", row.impact),
      h("p", null, "已做　", row.attempted || "未取得此项检查记录。"),
      row.action && h("p", null, "建议　", row.action)));
}

function componentView(row) {
  return h("div", {key:row.id, "data-health-component":row.id, "data-health-status":row.status},
    row.label, " · ", LABEL[row.status], row.version && " · " + row.version,
    h("span", {className:"text-muted-foreground"}, "　", row.source || "来源未核实", row.detail && " · " + row.detail));
}

function reportView(report) {
  const count = report.layers.filter(row => row.status === "ok").length;
  const issues = report.components.filter(row => ["warning", "error"].includes(row.status));
  const unknown = report.components.filter(row => row.status === "unknown").length;
  return h(React.Fragment, null,
    h("p", {className:"text-muted-foreground"},
      "本次检查 ", report.checkedAt || "时间未核实", " · 服务检查最近通过 ", report.lastSuccessAt || "无记录",
      report.port && " · 服务监听端口 " + report.port),
    h("div", null, "已通过 ", count, "/8 层", count < 8 && " · 未核实项不能用于判断任务成败"),
    ...report.layers.map(layerView),
    h("details", {className:"sciauto-disclosure", open:issues.length > 0},
      h("summary", {className:"cursor-pointer"}, "组件版本与来源", issues.length > 0 && " · " + issues.length + " 项需关注",
        unknown > 0 && " · " + unknown + " 项未核实",
        report.components.some(row => !row.verified) && " · 组件信息不完整"),
      h("div", {className:"pl-3 space-y-1"}, ...report.components.map(componentView))));
}

function check(request, project, setReport) {
  const controller = new AbortController();
  const finish = report => {
    if (controller.signal.aborted) return;
    clearTimeout(timer);
    setReport(report);
  };
  const timer = setTimeout(() => {
    finish(failedHealth({timeout:true}));
    controller.abort();
  }, 8000);
  Promise.resolve().then(() => {
    if (!controller.signal.aborted) return request("health", healthInput(project), controller.signal);
  }).then(payload => finish(healthReport(payload))).catch(error => finish(failedHealth(error)));
  return () => { clearTimeout(timer); controller.abort(); };
}

function ActiveCheck({request, project, close, refresh}) {
  const [report, setReport] = React.useState(null);
  React.useEffect(() => check(request, project, setReport), [request, project]);
  return h("section", {
    className:"space-y-1 border-b px-4 py-2 text-xs",
    style:{maxHeight:"44vh", overflowY:"auto", overflowWrap:"anywhere", minWidth:0, width:"100%"},
    "aria-label":"工作台健康检查",
  },
    h("div", {className:"flex flex-wrap items-center gap-2"},
      h("strong", {role:"status", "data-health-report":report?.status || "loading"},
        "工作台健康检查 · ", report ? LABEL[report.status] : "只读检查中…"),
      btn("refresh","重新检查",refresh,!report), btn("close","收起",close)),
    report && reportView(report));
}

export function HealthDiagnostics({request, project, compact, autoOpen, onClose}) {
  const [run, setRun] = React.useState(autoOpen ? 1 : 0);
  const start = () => setRun(n => n + 1);
  if (run) return h(ActiveCheck, {
    key:JSON.stringify([run, project]), request, project, refresh:start,
    close:() => { setRun(0); onClose?.(); },
  });
  const button = btn("open", "工作台健康检查", start);
  if (compact) return button;
  return h("div", {className:"sciauto-env-build text-xs"},
    h("div", null, "只读核对本机连接、窗口身份、项目数据与组件版本。"), button);
}
