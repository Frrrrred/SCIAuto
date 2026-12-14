import {n as react} from "./sciauto-jsx-runtime.js";
import {ToolCard} from "./sciauto-actions.js";
import {TerminalBody} from "./sciauto-terminal-body.js";
import {t as FileIcon} from "./CheckListIcon-BvuMuQeM.js";
const h=react().createElement;

function quoteArgument(value){
  return /^[a-z0-9_./:@%+=,-]+$/i.test(value)?value:"'"+value.replaceAll("'",`'"'"'`)+"'";
}

function streams({stdout,stderr}){
  if(stdout && stderr)return ["标准输出",stdout,"标准错误",stderr].join("\n");
  return stdout || stderr;
}

function streamLabel({stdout,stderr}){
  if(stderr && stdout)return "标准输出与标准错误";
  if(stderr)return "标准错误";
  return stdout?"标准输出":"无输出";
}

function legacyOutput(result){
  if(result.output)return {label:"历史结构化结果",text:JSON.stringify(result.output,null,2)};
  return {label:"历史错误摘要",text:result.error||""};
}

function receiptOutput(result){
  const capture=result.transcript;
  if(!capture)return legacyOutput(result);
  return {label:streamLabel(capture),text:streams(capture)};
}

function commandLine(detail){
  const argv=detail.result.command ?? detail.args?.argv;
  return argv?argv.map(quoteArgument).join(" "):"未记录";
}

function workingDirectory(result){
  return result.transcript?.cwd ?? result.output?.cwd ?? "未记录";
}

function adapterError(result){
  if(!result.transcript || !result.error)return null;
  if(result.transcript.stderr.endsWith(result.error))return null;
  return h("p",{role:"status"},result.error);
}

export function CommandCard({detail,title}){
  const {result,call}=detail;
  const view=receiptOutput(result);
  const status="退出码 "+(result.exit ?? "未记录");
  return h("div",{id:"command-"+call,"data-command-call":call},
    h(ToolCard,{icon:FileIcon,label:title+" · "+status},
      h("p",{className:"text-xs text-muted-foreground"},"工作目录 "+workingDirectory(result)+" · "+status),
      !result.command && h("p",null,"申请的命令（执行未确认）"),
      h("p",{className:"text-xs text-muted-foreground"},view.label),
      h(TerminalBody,{command:commandLine(detail),output:view.text,error:!result.ok}),
      adapterError(result)));
}

export function locateCommand(call){
  const target=document.getElementById("command-"+call);
  const button=target?.querySelector("button[aria-expanded]");
  if(!button)return;
  if(button.getAttribute("aria-expanded")==="false")button.click();
  target.scrollIntoView({block:"center"});
  button.focus({preventScroll:true});
}
