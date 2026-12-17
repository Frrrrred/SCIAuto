// Only host-defined source names, status codes and counts belong on the collapsed row.
const SOURCES = new Map(Object.entries({
  crossref:"Crossref",openalex:"OpenAlex",arxiv:"arXiv",europepmc:"Europe PMC",
  pubmed:"PubMed",pmc:"PMC",acm:"ACM",semantic_scholar:"Semantic Scholar",openreview:"OpenReview",
  dblp:"DBLP",biorxiv:"bioRxiv",medrxiv:"medRxiv",zenodo:"Zenodo",doaj:"DOAJ",core:"CORE",
  openaire:"OpenAIRE",hal:"HAL",iacr:"IACR",chemrxiv:"ChemRxiv",base:"BASE",
  wiby:"Wiby",wikipedia:"Wikipedia","europepmc-xml":"Europe PMC","europepmc-abstract":"Europe PMC",
  "openaccess-web":"公开网页",
}));
const ERRORS = new Map(Object.entries({
  rate_limited:"限流",timeout:"超时",access_gate:"访问受限",access_denied:"访问受限",
  auth_required:"需授权",blocked:"访问受限",human_required:"需人工处理",unsupported:"不支持",
  tls_error:"证书或连接异常",dns_error:"域名解析失败",network_error:"连接失败",
  malformed_response:"响应格式异常",invalid_response:"响应格式异常",empty_page:"无可读正文",
  unsupported_content:"不支持此内容",unavailable:"不可用",failed:"失败",http_error:"请求失败",
  provider_error:"处理失败",
}));
const sourceName = key => SOURCES.get(typeof key==="string" && key.toLowerCase()) || "来源未确认";
const validCount = n => Number.isSafeInteger(n) && n>=0;

function issue(row) {
  const status = ERRORS.get(row.errorCode || row.state || row.status);
  if (!status) return "";
  const {httpStatus:code,retryAfterSeconds:retry} = row;
  const http = validCount(code) && code>=100 && code<=599 ? " "+code : "";
  const wait = validCount(retry) && retry>0 ? "（建议等待 "+retry+" 秒）" : "";
  return status + http + wait;
}

function observed(row) {
  const n = row.normalizedCount ?? row.count;
  if (!validCount(n)) return "未确认";
  if (row.state==="unknown") return n+" 条（覆盖未知）";
  if (row.state==="partial") return n+" 条（部分）";
  if (!["ok","empty","complete"].includes(row.state)) return "未确认";
  return n ? n+" 条" : "无结果";
}

function attempt(row, fallback) {
  const failure = issue(row);
  const name = sourceName(row.source);
  const via = row.provider && row.provider!==row.source ? "（经 "+sourceName(row.provider)+"）" : "";
  const suffix = fallback.has(row.source) ? "（补充）" : "";
  return {failed:!!failure, text:name+via+" "+(failure || observed(row))+suffix};
}

function searchState(coverage, attempts) {
  if (coverage.status==="failed" || attempts.every(a=>a.failed)) return "检索失败";
  if (attempts.some(a=>a.failed)) return "部分来源异常";
  if (coverage.status==="partial") return "部分记录";
  return coverage.status==="complete" ? "" : "覆盖未知";
}

function sourceRows(attempts) {
  // A capped response is still useful. Prioritize failures when space is limited.
  const all = attempts.sort((a,b)=>Number(b.failed)-Number(a.failed)).map(row=>row.text);
  const compact = all.slice(0,3);
  if (all.length>3) compact.push("另 "+(all.length-3)+" 源");
  return {summary:compact.join(" · "),details:all.join(" · ")};
}

function searchSources(coverage) {
  if (!Array.isArray(coverage?.attempts)) return [];
  const fallback = new Set(Array.isArray(coverage.fallbackSources) ? coverage.fallbackSources : []);
  return coverage.attempts.filter(row=>typeof row?.source==="string").map(row=>attempt(row,fallback));
}

function searchReceipt({count,coverage,cached,ok}) {
  const attempts = searchSources(coverage);
  if (!attempts.length) return {label:"文献检索",summary:ok===false ? "检索失败" : "无来源回执"};
  const total = validCount(count) && count>0 ? count+" 条" : "";
  const label = ["文献检索",total,searchState(coverage,attempts),cached===true && "缓存"].filter(Boolean).join(" · ");
  return {label,...sourceRows(attempts)};
}

function pageState(row) {
  if (typeof row.excerpt!=="string" || !row.excerpt.trim()) return "未确认";
  return row.truncated ? "已读取节选" : "已读取";
}

function webStatus(row, search) {
  if (row.needsHumanTakeover) return "需人工处理";
  const failure = issue(row);
  if (failure) return failure;
  if (row.status==="empty") return "无结果";
  if (row.ok!==true) return search ? "搜索失败" : "读取失败";
  if (!search) return pageState(row);
  return validCount(row.count) ? row.count+" 条" : "未确认";
}

function reading(record) {
  if (!record.ok) return "未读取到文献";
  const source = sourceName(record.source);
  const kind = ["OpenAlex","arXiv","EuropePMC-Abstract"].includes(record.source) ? "摘要" : "摘录";
  return source+" · "+kind+(record.warnings?.length ? " · 部分来源异常" : "");
}

function resolvedName(name, record) {
  if (name!=="sciauto_call_tool") return name;
  if (Array.isArray(record.sourcesQueried)) return "paper_search";
  if (["wiby","wikipedia"].includes(record.source)) return "sciauto_web_search";
  if (record.url && "needsHumanTakeover" in record) return "sciauto_browser_research";
}

export function networkReceipt(name, record) {
  if (!record || typeof record!=="object") return null;
  switch (resolvedName(name,record)) {
    case "sciauto_literature_search":
    case "paper_search": return searchReceipt(record);
    case "sciauto_web_search": return {label:"网页搜索",summary:sourceName(record.source)+" · "+webStatus(record,true)};
    case "sciauto_browser_research": return {label:"读取网页",summary:webStatus(record,false)};
    case "sciauto_literature_read": return {label:"读取文献",summary:reading(record)};
    default: return null;
  }
}

// Keep the stored receipt intact. Do not copy search inputs or signed URL arguments into the drawer.
function publicField(key, value) {
  if (/query|input|bookmark|token|password|secret|api[_-]?key|authorization|cookie|^(sourceErrors|error|message|warnings)$/i.test(key))
    return undefined;
  if (typeof value==="string" && /^https?:\/\//i.test(value)) {
    try {
      const url = new URL(value);
      return url.origin + url.pathname;
    } catch { return undefined; }
  }
  return value;
}

export function networkDetails(raw) {
  return JSON.stringify(typeof raw==="string" ? JSON.parse(raw) : raw,publicField);
}
