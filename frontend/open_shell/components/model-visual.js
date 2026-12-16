import { n as react } from "./sciauto-jsx-runtime.js";

const h = react().createElement;
const amount = new Intl.NumberFormat("en-US",{ maximumSignificantDigits:6, useGrouping:false });
const count = new Intl.NumberFormat("en-US");
const percent = new Intl.NumberFormat("en-US",{ style:"percent", maximumFractionDigits:1 });
const tokens = n=>Number.isSafeInteger(n) && n>=0;

function measures(receipts) {
  const known = receipts.filter(r=>r.status==="succeeded" || r.status==="failed");
  const succeeded = known.filter(r=>r.status==="succeeded").length;
  const cancelled = receipts.filter(r=>r.status==="cancelled").length;
  const complete = receipts.filter(r=>tokens(r.inputTokens) && tokens(r.outputTokens));
  const reported = complete.filter(r=>r.estimated===false);
  const estimated = complete.filter(r=>r.estimated===true).length;
  const sum = (items,field)=>items.reduce((n,r)=>n+r[field],0);
  const input = sum(reported,"inputTokens"), output = sum(reported,"outputTokens");
  const priced = reported.filter(r=>Number.isFinite(r.costUsd) && r.costUsd>=0);
  return {
    total:receipts.length, known:known.length, succeeded, cancelled, unknown:receipts.length-known.length-cancelled,
    reported:reported.length, estimated, input, output, usage:input+output,
    priced:priced.length, cost:sum(priced,"costUsd"),
  };
}

// A member's historyCount is a planning input. It may overlap with other members and these receipts.
function byModel(goals) {
  const groups = new Map();
  for (const goal of goals) {
    for (const {model,label,performance} of goal.team?.members || []) {
      if (!model || !performance) continue;
      if (!groups.has(model)) groups.set(model,{model,label,receipts:[]});
      groups.get(model).receipts.push(performance);
    }
  }
  return Array.from(groups.values(),({model,label,receipts})=>({model,label,...measures(receipts)}));
}

function bar(kind,scale,...parts) {
  return h("span",{className:"mv-bar","aria-hidden":"true","data-model-bar":kind},
    parts.map((n,i)=>h("span",{key:i,style:{width:(scale ? 100*n/scale : 0)+"%"}})));
}

function successCell(row) {
  const {known,succeeded,cancelled,unknown} = row;
  const outcomes = [unknown && "未确认 "+unknown,cancelled && "已取消 "+cancelled].filter(Boolean);
  return h("td",null,
    h("b",null,known ? percent.format(succeeded/known) : "成功率未知"),
    known>0 && h("span",null," · "+succeeded+"/"+known),
    known>0 && bar("success",known,succeeded),
    outcomes.length>0 && h("small",null,outcomes.join(" · ")));
}

function usageCell(row,peak) {
  const {reported,total,input,output,usage,estimated} = row;
  return h("td",null,
    h("b",null,reported ? count.format(usage)+" Token" : "实报用量未知"),
    h("span",null," · "+reported+"/"+total+" 实报"),
    reported>0 && bar("tokens",peak,input,output),
    reported>0 && h("small",null,h("span",{className:"mv-in"},"输入 "+count.format(input)),
      h("span",{className:"mv-out"},"输出 "+count.format(output))),
    estimated>0 && h("small",null,"另有估算 "+estimated+" 条"));
}

function costCell({total,priced,cost}) {
  return h("td",null,
    h("b",null,priced ? "$"+amount.format(cost) : "成本未知"),
    priced>0 && priced<total && h("small",null,"另有 "+(total-priced)+" 条未知"));
}

function comparisonRow(row,peak) {
  return h("tr",{key:row.model,"data-model-row":row.model},
    h("th",{scope:"row"},row.label || row.model,
      row.label && row.model!==row.label && h("small",null,row.model),
      h("small",null,row.total+" 条")),
    successCell(row),usageCell(row,peak),costCell(row));
}

export function ModelComparison({ goals }) {
  const rows = byModel(goals);
  const sum = field=>rows.reduce((n,r)=>n+r[field],0);
  const total = sum("total");
  if (total<2) return null;
  const known = sum("known"), peak = Math.max(...rows.map(r=>r.usage));
  return h("details",{className:"sciauto-model-comparison","data-model-comparison":"true"},
    h("summary",null,
      h("strong",null,"本会话 · 模型表现"),
      h("span",null,rows.length+" 个模型 · "+total+" 条记录"),
      h("span",null,known ? "成功 "+sum("succeeded")+"/"+known : "成功率未知"),
      h("span",null,"Token 实报 "+sum("reported")+"/"+total)),
    h("table",{"aria-label":"本会话子智能体模型对比"},
      h("thead",null,h("tr",null,["模型与样本","成功返回率","渠道实报用量","成本估算"].map(title=>h("th",{key:title,scope:"col"},title)))),
      h("tbody",null,rows.map(row=>comparisonRow(row,peak)))),
    h("p",null,"按本会话各角色的最新记录统计。成功率只计成功返回和失败。用量按输入、输出均有实报的记录合计，条长以最高用量为准。费用仅含已知部分。"));
}
