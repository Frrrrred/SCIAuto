import test from "node:test";
import assert from "node:assert/strict";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";
const [ui]=await loadShell("workspaces/connection-fields.js");

test("cloud shortcuts resolve only explicit connection fields and never execute commands",()=>{
  const base={user:"root",hostName:"2001:db8::5",port:"20022"};
  for (const input of ["ssh -p 20022 root@[2001:db8::5]","ssh root@2001:db8::5 -p20022",
                       "ssh://root@[2001:db8::5]:20022","root@[2001:db8::5]:20022"])
    assert.deepEqual(ui.parseSshAddress(input),base);
  assert.equal(ui.sshLabel(base),"root@[2001:db8::5]:20022");
  assert.deepEqual(ui.parseSshAddress("ssh -J user@gate:2022 -i ~/.ssh/cloud.pem -p 445 alice@vm.example"),
    {user:"alice",hostName:"vm.example",port:"445",proxyJump:"user@gate:2022",identityName:"cloud.pem"});
  assert.deepEqual(ui.parseSshAddress("ssh worker@node.test"),{user:"worker",hostName:"node.test",port:"22"});
  assert.deepEqual(ui.parseSshAddress("Host lab\n  HostName node.test\n  User worker\n  Port 9922"),
    {alias:"lab",user:"worker",hostName:"node.test",port:"9922"});
});

test("no passwords, arbitrary OpenSSH options, invalid ports or trailing commands",()=>{
  for(const text of ["ssh -o StrictHostKeyChecking=no a@b","ssh root:x@foo","a@b:0","ssh -p 65536 root@foo",
    "ssh -p 22 a@b:2200","a@b;exit","ssh a@b ls","ssh -i ../bad a@b","ssh a@b -p 22 -p 33","ssh a@b\nssh c@d",
    "Host lab\n User secret\n HostName node\n ProxyCommand run", "ssh -J -F a@b", "ssh -J none a@b"])
    assert.throws(()=>ui.parseSshAddress(text),undefined,text);
});

test("a direct host save cannot silently acquire a jump route or key",async()=>{
  for (const patch of [{proxyJump:"relay"},{identityName:"another.pem"}])
    await assert.rejects(ui.putSshHost(async(op,{fields})=>({...fields,...patch,version:"id"}),
      {alias:"lab",user:"me",hostName:"vm.example",port:"22",note:""}),/回执/);
});

test("a saved OpenSSH block with a named key can be imported without weakening identity selection",()=>{
  const base="Host pod\n    HostName 2001:db8::2\n    User cloud-user\n    Port 33222\n    ProxyJump lab@relay.example:2244\n";
  const key="    IdentityFile ~/.ssh/cloud.pem\n";
  const strict="    IdentitiesOnly yes\n";
  assert.deepEqual(ui.parseSshAddress(base+key+strict),{
    alias:"pod",hostName:"2001:db8::2",user:"cloud-user",port:"33222",
    proxyJump:"lab@relay.example:2244",identityName:"cloud.pem"});
  for(const text of [base+strict,base+key+strict+strict,base+key+"IdentitiesOnly no"])
    assert.throws(()=>ui.parseSshAddress(text));
});

test("import previews in the shared form, save passes only reviewed fields",async t=>{
  const {box,root,find}=mount(t);
  let form=ui.emptyHost;
  const render=()=>root.render(h(ui.SshHostForm,{form,setForm:v=>{form=v;render();},busy:false,onSubmit:()=>{throw Error("unexpected save");}}));
  render();await tick();
  const editor=find("aria-label","粘贴 SSH 连接信息");
  editor.value="ssh -J bastion -p 4321 me@host.example";
  box.all().find(el=>el.tagName==="BUTTON" && el.textContent==="填入表单").fire("click");await tick();
  assert.equal(form.hostName,"host.example");
  assert.equal(form.port,"4321");
  assert.equal(form.proxyJump,"bastion");
  assert.equal(editor.value,"");
  await ui.putSshHost(async(op,{fields})=>{
    assert.equal(op,"put-ssh");
    assert.deepEqual(fields,{alias:"vm",user:"me",port:4321,hostName:"host.example",proxyJump:"bastion",note:""});
    return {...fields,version:"test"};
  },{...form,alias:"vm"});
});
