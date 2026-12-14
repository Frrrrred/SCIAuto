import assert from "node:assert/strict";
import test from "node:test";
import { loadShell } from "./tests/shell_dom.mjs";

const [lab, editor, manuscript] = await loadShell(
  "workspaces/lab-suite.js", "workspaces/manuscript-suite.js", "workspaces/manuscript-workspace.js",
);

test("cleaning uses the selected historical revision and the field's actual storage", () => {
  const fields = [{name:"id", storage:"string"}, {name:"value", storage:"numeric"}];
  const src = {version:4, versions:[{n:0},{n:2},{n:4}], fields};
  const decision = {action:"restore", reason:" restore saved version ", target:"2"};
  assert.deepEqual(lab.cleanRule(src, decision), {action:"restore", reason:"restore saved version", target:2});
  for (const target of ["", "1", "4"]) assert.throws(() => lab.cleanRule(src, {...decision, target}));
  const edit = {action:"impute", field:"id", value:"001", reason:"manual", code:"-999"};
  assert.deepEqual(lab.cleanRule(src, edit), edit);
  assert.deepEqual(lab.cleanRule(src, {...edit,field:"value"}), {...edit,field:"value",value:1,code:-999});
  for (const value of ["", "NaN","Infinity"]) assert.throws(() => lab.cleanRule(src, {...edit,field:"value",value}));
});

test("running cells expose the in-flight intent and stop a batch after a failed cell", async () => {
  const active=[], calls=[], cells=[{id:"a"},{id:"b"},{id:"c"}];
  const result = await lab.runNotebookCells(async (op, args) => {
    assert.equal(active.at(-1), args.intent);
    assert.equal(op, "run");
    calls.push([args.cell, args.revision]);
    return {revision:args.revision+1,events:[{id:args.intent,result:{status:args.cell==="a"?"ok":"error"}}]};
  }, {revision:4}, cells, id=>active.push(id), () => "token-" + calls.length);
  assert.equal(result.revision, 6);
  assert.deepEqual(calls, [["a",4],["b",5]]);
  assert.equal(active.at(-1), "");
});

test("dictionary and cleaning requests bind the selected file to a verified checksum", async () => {
  const item = {path:"survey.sav", name:"survey.sav", ticket:"test"}, scope = {project:"p",chat:"c"};
  for (const action of ["data-dictionary","clean-start"]) {
    const calls = [], sha256 = "b".repeat(64);
    const result = await lab.requestDataFile(async (op, args) => {
      calls.push([op,args]);
      return op === "data-fields" ? {path:item.path,sha256} : {ok:true};
    }, action, scope, item);
    assert.deepEqual(calls, [["data-fields",{...scope,item}], [action,{...scope,item,checksum:sha256}]]);
    assert.ok(result.ok);
    await assert.rejects(lab.requestDataFile(async () => ({path:"other",sha256}), action, scope, item));
    await assert.rejects(lab.requestDataFile(async () => ({path:item.path}), action, scope, item));
  }
});

test("gate percentages require measured numerators and denominators", () => {
  const gate = {passed:false, violations:[{},{}]};
  const report = {prose:{passed:false,totalViolations:2}, integ:{findingCount:3}, gate};
  const unknown = manuscript.releaseMetrics(report);
  assert.deepEqual(unknown.map(row => row.score), [null,null,null]);
  report.integ.inputCoverage = {a:true,b:false,c:false};
  gate.coverage = {requiredClaims:3, checkedClaims:2, requiredFigures:1, checkedFigures:0};
  const metrics = manuscript.releaseMetrics(report);
  assert.deepEqual(metrics.map(row => row.score), [null,33,50]);
  assert.match(metrics[0].meta, /2/);
  assert.match(metrics[1].meta, /1\/3/);
  assert.match(metrics[2].meta, /2\/4/);
});

test("both editors keep their own source version and workspace identity", async () => {
  const scope = {project:"p",chat:"c"};
  const files = {
    typ:{rev:1,source:"typ source",workspace:{path:"a.typ"}},
    tex:{rev:5,source:"tex source",workspace:{path:"b.tex"},
         bibtex:{rev:3, source:"@book{k}",workspace:{path:"b.bib"}}},
  };
  const state = await editor.loadSources(async (op,args) => {
    assert.equal(args.project,"p");
    assert.equal(args.chat,"c");
    return op === "bib-keys" ? [{key:"k"}] : files[args.kind];
  },scope);
  for (const kind of ["typ","tex"]) {
    const payload = editor.draftPayload(state[kind], "edited");
    assert.deepEqual(payload, {source:"edited",workspace:files[kind].workspace});
    assert.equal(state[kind].rev, files[kind].rev);
  }
  assert.deepEqual(state.bib.keys,["k"]);
  assert.deepEqual(state.bib.workspace, files.tex.bibtex.workspace);
  await assert.rejects(editor.loadSources(async () => ({}),scope));
});
