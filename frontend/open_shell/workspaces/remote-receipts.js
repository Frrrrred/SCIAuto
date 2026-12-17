// The server verifies content hashes. Only render a conclusion for the bound attempt and declarations.
const digest=value=>typeof value==="string" && /^[0-9a-f]{64}$/.test(value);
export const validId=value=>typeof value==="string" && /^[a-f0-9]{32}$/.test(value);
const normalized=path=>path.normalize("NFC").toLowerCase();
const checks=new Set(["nonempty","json"]);
export const outputLabels = Object.freeze({
  new:"新增",updated:"已更新",missing:"缺失",empty:"空文件",unchanged:"同名旧文件，内容未变",
  invalid:"格式无效",unavailable:"无法核验",
});

function validPart(part) {
  return part && part===part.trim() && !part.startsWith(".") && !part.endsWith(".");
}

function validPath(path) {
  return typeof path==="string" && Array.from(path).length<=500 &&
    !/[\\:\x00-\x1f]/.test(path) && path.split("/").every(validPart);
}

function uniquePaths(paths,script) {
  if (!paths.every(validPath)) return false;
  const keys=[script,...paths].map(normalized);
  return new Set(keys).size===keys.length;
}

function resumedPlan(copy,hostname) {
  const {checkpoint,remoteId}=copy;
  const {proof}=outputReport(checkpoint,remoteId,hostname);
  if (!proof) return {error:"断点的输出契约与执行回执不符，请重新核对断点。"};
  const outputs=proof.outputs.map(({path,check})=>({path,check}));
  return {outputs,frozen:true};
}

export function outputPlan(copy,hostname) {
  const {checkpoint}=copy;
  if (checkpoint?.available && checkpoint.verification?.outputs?.length) return resumedPlan(copy,hostname);
  return manualPlan(copy);
}

function manualPlan({declaration="",check="auto",script,files=[]}) {
  const paths=declaration.split(/\r?\n/).filter(Boolean);
  if (paths.length>16) return {error:"最多声明 16 个输出文件。"};
  if (!uniquePaths(paths,script)) return {error:"请逐行填写不重复的相对路径，不含隐藏目录、首尾空格或脚本本身。"};
  const declared=new Set(paths.map(normalized));
  if (paths.length && files.some(name=>declared.has(normalized(name)))) return {error:"预期输出不能覆盖同步输入，请更换输出路径。"};
  const choose=path=>/\.json$/i.test(path)?"json":"nonempty";
  return {outputs:paths.map(path=>({path,check:check==="auto"?choose(path):check}))};
}

function sameReceipt(previous,next) {
  if (!previous) return true;
  if (previous.attempt!==next.attempt) return false;
  if (previous.state!=="finished") return true;
  const old=previous.verification?.evidenceSha256, current=next.verification?.evidenceSha256;
  return previous.exitCode===next.exitCode && !(old && current && old!==current);
}

export function commandState(previous,next) {
  if (!next && !previous) return null;
  if (previous?.conflict) return previous;
  if (!validId(next?.attempt) || !sameReceipt(previous,next))
    return {...previous,state:"unknown",conflict:previous?.state==="finished"};
  return mergedReceipt(previous,next);
}

function mergedReceipt(previous,next) {
  const status={...previous,attempt:next.attempt};
  if (next.state!=="finished" || !Number.isInteger(next.exitCode)) return {...status,state:"unknown"};
  return {...status,state:"finished",exitCode:next.exitCode,verification:next.verification ?? status.verification};
}

export function waitingCheckpoint(pending) {
  return {completed:0,total:null,attempt:pending?.attempt,
    reason:pending?"分批脚本状态未知，请刷新断点核对本次尝试，暂不重复提交。":"请刷新断点，核对上次执行状态后再继续。"};
}

export function settledBatch(row) {
  if (row.running || !Number.isInteger(row.exitCode)) return false;
  if (row.exitCode===0 && !completeBatch(row)) return false;
  return row.verification?.attempt===row.attempt && row.verification?.exitCode===row.exitCode;
}

function completeBatch(row) {
  return row.finished===true && row.completed===row.total && row.total>0;
}

function boundScript(proof,run) {
  if (!proof.script || typeof proof.script!=="string") return false;
  return !run.script || proof.script===run.script;
}

function boundAttempt(proof,run,remoteId) {
  if (proof.remoteId!==remoteId || proof.attempt!==run.attempt || !validId(proof.attempt)) return false;
  if (!Number.isSafeInteger(proof.generation) || proof.generation<0) return false;
  return boundScript(proof,run) && proof.exitCode===run.exitCode && Number.isInteger(run.exitCode);
}

function boundLocation({host,cwd},remoteId,hostname) {
  if (!hostname || host!==hostname || typeof cwd!=="string") return false;
  const full=cwd.replaceAll("\\","/");
  return /^(?:[A-Za-z]:)?\//.test(full) && full.endsWith("/sciauto-r3-"+remoteId+"/files");
}

function validRows(outputs,script) {
  if (!Array.isArray(outputs) || outputs.length>16) return false;
  if (!outputs.every(row=>checks.has(row?.check) && Object.hasOwn(outputLabels,row.state))) return false;
  return uniquePaths(outputs.map(row=>row.path),script);
}

function matchesPlan({outputs,script},expected) {
  if (!validRows(outputs,script)) return false;
  // A reopened receipt has already been checked against its local reservation by the server.
  if (!expected) return true;
  return outputs.length===expected.length &&
    outputs.every((row,i)=>row.path===expected[i].path && row.check===expected[i].check);
}

function validSize(row) {
  return Number.isSafeInteger(row.bytes) && row.bytes>0 && (row.check!=="json" || row.bytes<=4*1024*1024);
}

function changedFile(row) {
  if (row.valid!==true || !digest(row.sha256) || !validSize(row)) return false;
  if (row.state==="new") return row.beforeSha256==null;
  return row.state==="updated" && digest(row.beforeSha256) && row.sha256!==row.beforeSha256;
}

function verified(proof) {
  return proof.status==="verified" && proof.exitCode===0 && proof.inputsStable===true &&
    [proof.scriptSha256,proof.inputsSha256,proof.evidenceSha256].every(digest) && proof.outputs.every(changedFile);
}

const undeclared="未声明预期输出，结果未核验。";

function outcome(proof) {
  if (!proof.outputs.length) return undeclared;
  if (verified(proof)) return "当次输出核验通过，仅确认所声明的文件检查。";
  if (proof.exitCode!==0) return "脚本异常结束，已有文件仅作部分产物保留。";
  if (proof.status==="failed") return "输出核验未通过。"+(proof.reason||"");
  return "核验依据不足，结果未核验。";
}

export function outputReport(run,remoteId,hostname) {
  const proof=run.verification;
  if (!proof) return {message:run.expected?.length===0 ? undeclared : "未收到输出核验回执，结果未核验。"};
  if (!boundAttempt(proof,run,remoteId) || !boundLocation(proof,remoteId,hostname) || !matchesPlan(proof,run.expected))
    return {message:"输出回执与本次尝试、主机、目录或声明不符，结果未核验。"};
  return {message:outcome(proof),proof};
}

export function listingConflict(proof,sizes) {
  if (!sizes || proof?.status!=="verified") return false;
  return proof.outputs.some(row=>{
    const key="files/"+row.path;
    const bytes=sizes.get(key);
    return !sizes.has(key) || (Number.isSafeInteger(bytes) && bytes!==row.bytes);
  });
}

export function recordedSha(copy,hostname) {
  const run=copy.checkpoint || copy.commandStatus;
  if (!run || run.state==="unknown") return;
  const {proof}=outputReport(run,copy.remoteId,hostname);
  const file=proof?.outputs.find(row=>"files/"+row.path===copy.path);
  if (digest(file?.sha256)) return file.sha256;
}
