import {n as react} from "./sciauto-jsx-runtime.js";
const R=react(),h=R.createElement;

export function confidenceLabel(hit){
  if(hit.confidence===undefined)return "";
  const caution=hit.review?" · 低置信，请人工核对":"";
  return "OCR "+hit.confidence.toFixed(1)+" / 100"+caution;
}

function ScanPage({page,open}){
  const status=page.count?page.count+" 个词框":"未识别出可读文字";
  return h("li",{"data-scan-page":page.page},h("button",{type:"button",className:"underline",
    onClick:()=>open(page.page)},"打开第 "+page.page+" 页")," · "+status,
    page.review&&h("strong",null," · 请人工核对"),page.preview&&h("p",null,page.preview),
    page.uncertain.map(w=>h("button",{type:"button",key:w.start,className:"mr-1 underline",
      onClick:()=>open(page.page,w.box)},w.text+" · "+w.confidence.toFixed(1)+" / 100")));
}

function ScanReceipt({item,open}){
  return h("article",{"data-scan-sha":item.sha,className:"my-2 break-all rounded border p-2"},
    h("strong",null,item.path),h("p",null,item.engine+" · "+item.language+" · 低置信阈值 "+item.threshold),
    h("p",null,"索引完成 · "+item.at),h("p",null,"SHA-256 "+item.sha),
    h("ul",null,item.pages.map(page=>h(ScanPage,{key:page.page,page,open:(n,box)=>open(item,n,box)}))));
}

export function ScanReceipts({items,open}){
  if(!items?.length)return null;
  return h("details",{"aria-label":"扫描识别记录"},h("summary",null,"扫描识别记录（"+items.length+"）"),
    items.map(item=>h(ScanReceipt,{key:item.sha,item,open})));
}
