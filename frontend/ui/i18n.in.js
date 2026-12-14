import {r as override} from "./runtime-CyHsNJvg.js";
import {t as locales,n as names,i as match} from "./locale-DQF4XGgK.js";
const words=/* DICTIONARY */;
const languages=["en","zh-TW","ja","ko","de","es","fr","pt-BR","ru"];
const coreEnFallback={
  "工作区":"Studio",
  "科研工作区":"Research Studio",
  "会话脉络与领航":"Session Context & Pilot",
  "文稿与文献":"Manuscript & Literature",
  "数据与分析":"Data & Analysis",
  "图件与重绘":"Figures & Redraw",
  "文件与变更":"Files & Changes",
  "驾驭与契约":"Harness & Contracts",
  "终端抽屉":"Terminal Drawer",
  "排队纠偏":"Queue Steer",
  "审稿回复信":"Peer-Review Rebuttal",
  "上下文 ≥80% 全自动开启净窗续跑":"Auto-handoff to clean window at ≥80% context"
};
export function isExperimentalLocale(locale=document.documentElement.lang){
  return Boolean(locale && !["zh-CN","en"].includes(locale));
}
export function applyLocale(choice){
  const locale=choice||match(navigator.languages,"zh-CN");
  override(()=>locale);
  document.documentElement.lang=locale;
}
export function tr(text){
  const lang=document.documentElement.lang;
  const mapped=words[text]?.[languages.indexOf(lang)];
  if(mapped)return mapped;
  if(lang==="en"&&coreEnFallback[text])return coreEnFallback[text];
  return text;
}
globalThis.sciautoText=tr;
applyLocale(sessionStorage.getItem("sciauto.locale"));
export {locales,names};

