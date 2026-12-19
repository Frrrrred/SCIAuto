// Only public host keys supplied independently by the user belong here.
// Neither the user's file nor its contents are sent to the backend.
const kinds = new Set(["ssh-ed25519","ssh-rsa","ecdsa-sha2-nistp256","ecdsa-sha2-nistp384","ecdsa-sha2-nistp521"]);
const maxBytes = 1024 * 1024;
const invalid = "文件不是有效的 OpenSSH 主机公钥或受支持的 known_hosts 文件。";
const unsupported = "仅支持明文地址和端口。请向管理员获取该主机的独立公钥文件。";
class ProofError extends Error {}

export const supportedHostKey = kind => kinds.has(kind);

function decodeKey(kind, encoded) {
  if (!kinds.has(kind) || !encoded || encoded.length>16384 || !/^[A-Za-z0-9+/]+={0,2}$/.test(encoded))
    throw new ProofError(invalid);
  const raw=atob(encoded);
  if (btoa(raw)!==encoded) throw new ProofError(invalid);
  const bytes=Uint8Array.from(raw, c=>c.charCodeAt(0)), view=new DataView(bytes.buffer);
  let offset=0;
  function field() {
    if (offset+4>raw.length) throw new ProofError(invalid);
    const size=view.getUint32(offset);
    offset+=4;
    if (!size || offset+size>raw.length) throw new ProofError(invalid);
    const start=offset;
    offset+=size;
    return raw.slice(start,offset);
  }
  if (field()!==kind) throw new ProofError(invalid);
  if (kind==="ssh-ed25519") {
    if (field().length!==32) throw new ProofError(invalid);
  } else if (kind==="ssh-rsa") {
    const exponent=field(), modulus=field();
    if (exponent.length+modulus.length<28) throw new ProofError(invalid);
  } else {
    const curve=field(), point=field();
    if ("ecdsa-sha2-"+curve!==kind || point.charCodeAt(0)!==4 ||
        point.length!==1+2*Math.ceil(Number(curve.slice(5))/8)) throw new ProofError(invalid);
  }
  if (offset!==raw.length) throw new ProofError(invalid);
  return bytes;
}

function matchesEndpoint(names,offer) {
  const host=offer.hostName.toLowerCase();
  let match=false;
  for (const name of names.toLowerCase().split(",")) {
    const ported=/^\[([a-z0-9._:-]+)\]:([1-9]\d{0,4})$/.exec(name);
    if (ported ? Number(ported[2])>65535 : !/^[a-z0-9._:-]+$/.test(name))
      throw new ProofError(unsupported);
    if ((ported?ported[1]:name)===host && (ported?Number(ported[2]):22)===offer.port) match=true;
  }
  return match;
}

function keyForOffer(text,offer) {
  if (/PRIVATE KEY|PuTTY-User-Key-File-/i.test(text))
    throw new ProofError("请勿选择私钥。需要服务器的主机公钥文件。");
  if (text.length>maxBytes || /[\x00-\x08\x0b\x0c\x0e-\x1f\ufffd]/.test(text)) throw new ProofError(invalid);
  const rows=text.split(/\r?\n/).map(line=>line.trim()).filter(line=>line && !line.startsWith("#"));
  if (!rows.length) throw new ProofError(invalid);
  let found;
  for (const row of rows) {
    const [first,second,third]=row.split(/[ \t]+/,3);
    if (first==="@revoked") throw new ProofError("文件含撤销记录。请联系管理员确认主机身份。");
    if (kinds.has(first)) {
      if (rows.length!==1 || first!==offer.algorithm) throw new ProofError(invalid);
      return {kind:"public",bytes:decodeKey(first,second)};
    }
    const matches=matchesEndpoint(first,offer);
    const bytes=decodeKey(second,third);
    if (!matches || second!==offer.algorithm) continue;
    if (found && found.encoded!==third) throw new ProofError("同一主机和端口存在冲突的公钥，请联系管理员。");
    found={encoded:third,bytes};
  }
  if (!found) throw new ProofError("文件中没有与此主机、端口和算法对应的公钥。");
  return {kind:"known",bytes:found.bytes};
}

export async function verifyHostFile(offer,file) {
  if (!file || !Number.isSafeInteger(file.size) || file.size<=0 || file.size>maxBytes)
    throw new ProofError("请选择不超过 1 MiB 的非空主机公钥文件。");
  if (!globalThis.crypto?.subtle) throw new ProofError("此页面无法安全校验公钥，请在桌面应用中重试。");
  try {
    const {kind,bytes}=keyForOffer(await file.text(),offer);
    const digest=await globalThis.crypto.subtle.digest("SHA-256",bytes);
    const encoded=btoa(String.fromCharCode(...new Uint8Array(digest))).replace(/=+$/,"");
    if ("SHA256:"+encoded!==offer.fingerprint) throw new ProofError("主机公钥不匹配，已停止连接。请联系管理员。");
    return kind;
  } catch (error) {
    // Do not display file contents, paths or native decoder diagnostics.
    throw error instanceof ProofError ? error : new ProofError(invalid);
  }
}
