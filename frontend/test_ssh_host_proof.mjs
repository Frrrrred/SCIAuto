import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import test from "node:test";
import {verifyHostFile} from "./open_shell/workspaces/ssh-host-proof.js";

// Synthetic public fields. No network, SSH client, user profile or private key.
function sample(algorithm="ssh-ed25519",seed=1) {
  function field(bytes) {
    const length=Buffer.alloc(4);
    length.writeUInt32BE(bytes.length);
    return Buffer.concat([length,Buffer.from(bytes)]);
  }
  const value=Buffer.alloc(32,seed);
  const parts=algorithm==="ssh-ed25519"?[value]:algorithm==="ssh-rsa"?[Buffer.of(1,0,1),Buffer.alloc(256,seed)]:
    [algorithm.slice(11),Buffer.concat([Buffer.of(4),Buffer.alloc(2*Math.ceil(Number(algorithm.slice(16))/8),seed)])];
  const raw=Buffer.concat([algorithm,...parts].map(field));
  const key=algorithm+" "+raw.toString("base64"), offer={hostName:"node.invalid",port:22,algorithm,
    fingerprint:"SHA256:"+createHash("sha256").update(raw).digest("base64").replace(/=+$/,"")};
  return {key,offer};
}

const {key,offer}=sample();
const verify=(text,endpoint=offer)=>verifyHostFile(endpoint,new File([text],"public-file"));

test("host proof matches exact OpenSSH key algorithm and bytes for each supported key family",async()=>{
  for (const algorithm of ["ssh-ed25519","ssh-rsa","ecdsa-sha2-nistp256","ecdsa-sha2-nistp384","ecdsa-sha2-nistp521"]) {
    const {key,offer}=sample(algorithm);
    assert.equal(await verify("# trusted\r\n"+key+" administrator\r\n",offer),"public");
    await assert.rejects(verify(sample(algorithm,2).key,offer),/不匹配/);
  }
});

test("known_hosts binds hostname, port and optional aliases, with no implicit port on custom endpoints",async()=>{
  const other=sample("ssh-rsa").key;
  assert.equal(await verify("node.invalid "+other+"\nelse.invalid,NODE.INVALID\t"+key+" admin"),"known");
  assert.equal(await verify("[node.invalid]:2222 "+key,{...offer,port:2222}),"known");
  assert.equal(await verify("[2001:db8::1]:2222 "+key,{...offer,hostName:"2001:db8::1",port:2222}),"known");
  await assert.rejects(verify("node.invalid "+key,{...offer,port:2222}),/没有/);
  await assert.rejects(verify("[node.invalid]:2222 "+key),/没有/);
  await assert.rejects(verify("alternate.invalid "+key),/没有/);
});

test("conflicts, revoked keys, ambiguous files and unsupported rules all block approval",async()=>{
  const good="node.invalid "+key, alt=sample("ssh-ed25519",2).key;
  for (const bad of ["@revoked "+good, "@cert-authority "+good, "node.invalid "+alt,
    "!node.invalid,other.invalid "+key,"*.invalid "+key,"|1|fixture|fixture "+key,
    "node.invalid ssh-dss AAAA","node.invalid ssh-ed25519 invalid",key,"-----BEGIN OPENSSH PRIVATE KEY-----"]) {
    await assert.rejects(verify(good+"\n"+bad));
  }
  for (const bad of ["# empty","",key+"\n"+key,"ssh-rsa "+key.split(" ")[1],
    "ssh-ed25519 !!!",key.slice(0,-8),key+"\0comment"]) await assert.rejects(verify(bad));
});

test("oversize and unreadable proof files are never read or reflected in user messages",async()=>{
  let called=false;
  await assert.rejects(verifyHostFile(offer,{size:1048577,text:()=>{called=true;}}),/1 MiB/);
  assert.equal(called,false);
  await assert.rejects(verifyHostFile(offer,{size:12,text:async()=>{throw Error("hidden content");}}),
    error=>!error.message.includes("hidden content"));
});
