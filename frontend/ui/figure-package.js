export async function digest(bytes) {
  const hash=await crypto.subtle.digest("SHA-256",bytes);
  return Array.from(new Uint8Array(hash),b=>b.toString(16).padStart(2,"0")).join("");
}

export function decode(value) {
  return Uint8Array.fromBase64 ? Uint8Array.fromBase64(value) : Uint8Array.from(atob(value),c=>c.charCodeAt(0));
}

export const archiveNotice = "复算包包含完整原始数据，分享前请核对。";

function checkOwner(payload,scope) {
  for (const [field,value] of Object.entries(scope)) {
    if (payload[field]!=null && payload[field]!==value) throw Error("图件归属或版本不符，请刷新图库");
  }
}

async function archiveBlob(payload) {
  const blob=payload.blob || (payload.base64 && new Blob([decode(payload.base64)],{type:"application/zip"}));
  if (!blob || await blob.slice(0,4).text()!=="PK\u0003\u0004") throw Error("图件复算包内容无效");
  if (payload.sha256!=null && await digest(await blob.arrayBuffer())!==payload.sha256)
    throw Error("图件复算包摘要不符，请重新导出");
  return blob;
}

export async function packageFile(scope,send) {
  checkScope(scope);
  let payload=await send("figure-package",scope);
  if (payload?.blob?.type?.includes("json")) payload=JSON.parse(await payload.blob.text());
  if (!payload || payload.ok===false) throw Error(payload?.error || "未取得图件复算包");
  checkOwner(payload,scope);
  const blob=await archiveBlob(payload);
  return {name:payload.name?.endsWith(".figure") ? payload.name : scope.image+".figure",data:blob};
}

function checkScope(scope) {
  if (!scope.project || !scope.image || !scope.chat || !scope.version)
    throw Error("无法确认图件来源或版本，请刷新图库");
}

export async function downloadPackage(scope,send,download) {
  const file=await packageFile(scope,send);
  if (!await download(file.name,file.data)) throw Error("复算包下载失败");
}

export async function replayVersion(kind,scope,send) {
  checkScope(scope);
  const result=await send(kind+"-replay",scope);
  if (result?.version!==scope.version || !/^[a-f0-9]{64}$/.test(result.svgSha256))
    throw Error("复算结果与所选版本不符，请刷新图库");
  return result;
}
