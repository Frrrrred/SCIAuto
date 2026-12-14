import {n as react} from "./sciauto-jsx-runtime.js";

export function QuotaObservation({record,failed=false}){
  const value=record?.a6apiCount;
  const known=!failed && Number.isSafeInteger(value) && value>=0;
  const text=failed?"本地出口账本读取失败":known?"本地出口观测 · "+value+" 次":"本地出口观测 · 待观测";
  const source=record?.countSource || record?.usageSource || "本进程账本，供应商账单未观测";
  const label=text+" · "+source;
  return react().createElement("span",{"data-a6api-count":known?String(value):"unknown",
    "data-observed-at":record?.observedAtMs,"data-observation-scope":record?.observationScope||"unknown",
    "aria-label":label,"data-sciauto-tip":label,className:"rounded-full border px-2 py-0.5 text-xs tabular-nums"},text);
}
