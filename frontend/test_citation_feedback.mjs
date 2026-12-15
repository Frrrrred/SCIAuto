import assert from "node:assert/strict";
import test from "node:test";
import { registerHooks } from "node:module";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

test("reference review shows the conflicting provider and both DOI values", async t => {
  const hooks = registerHooks({resolve(id, context, next) {
    if (id === "./sciauto-member-picker.js")
      return {url:new URL("./ui/member-picker.js", import.meta.url).href, shortCircuit:true};
    return next(id, context);
  }});
  t.after(() => hooks.deregister());
  const [{ HarnessBoard }] = await loadShell("../ui/harness-board.js");
  const {root, box, find} = mount(t);
  box.constructor.prototype.showModal = function () { this.open = true; };
  const request = async (name, {op, args}) => {
    if (name === "members") return {items:[{name:"test.bib", path:"test.bib"}]};
    if (op === "harness-list") return {packages:[], contracts:[], specialists:[]};
    if (args.kind === "bind-source") return {ok:true, sha256:"test"};
    assert.equal(args.kind, "references");
    return {ok:true, results:[{
      key:"demo", verificationStatus:"Source conflict", authoritySource:"crossref", fields:{},
      receipts:[{provider:"openalex", url:"https://example.invalid", responseJsonSha256:"test",
        conflicts:{doi:{reference:"10.0000/primary", reported:"10.0000/secondary"}}}],
    }]};
  };
  root.render(h(HarnessBoard,{project:{id:"p"}, session:{id:"s"}, request}));
  await tick();
  for (const label of ["选择来源文件", "test.bib", "逐字段核验引文"]) {
    const button = box.all().find(n => n.tagName === "BUTTON" && n.textContent === label);
    assert.ok(button, label);
    button.fire("click");
    await tick();
  }
  const text = find("aria-label", "本轮学术交付结果").textContent;
  assert.match(text,/来源冲突/);
  assert.match(text,/openalex.*DOI.*10\.0000\/primary.*10\.0000\/secondary/i);
});
