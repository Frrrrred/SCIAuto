import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{ MissionAndAutomationsHub }, { OpenContextFourCardRail }] =
  await loadShell("../ui/mission-and-automations.js", "../ui/live-execution-hud.js");
const project = { id: "p", role: "owner" };

test("the session-only client keeps its original navigation for workflow rows",async t=>{
  const {root,box}=mount(t),opened=[];
  const target={projectId:"other",chatId:"c",workflowId:"wf"};
  const request=async()=>({ok:true,summary:{},items:[],templates:[],
    missions:[{...target,id:"dag:wf",kind:"dag"}],inbox:[{...target,id:"gate",kind:"dag_breakpoint"}]});
  root.render(h(MissionAndAutomationsHub,{project,request,onOpenSession:(...keys)=>opened.push(keys),
    subscribeEvents:()=>()=>{}}));
  await tick();
  assert.doesNotMatch(box.textContent,/查看流程/);
  for(const label of ["打开会话","前往会话"])
    box.all().find(el=>el.tagName==="BUTTON" && el.textContent===label).fire("click");
  assert.deepEqual(opened,[["other","c"],["other","c"]]);
});

test("inbox submits revision zero and exactly the displayed workflow nodes", async t => {
  const { root, find } = mount(t);
  const decisions = [];
  const inbox = [
    { id: "perm", projectId: "p", kind: "tool_permission", requestId: "req", revision: 0 },
    { id: "gate", projectId: "p", kind: "dag_breakpoint", workflowId: "wf", workflowRevision: "version", gatedNodes: ["one"], staleNodes: ["two"] },
  ];
  const request = async (_, { op, args }) => {
    if (op === "resolve-inbox") decisions.push(args);
    return { ok: true, inbox, summary: {}, missions: [], items: [], templates: [] };
  };
  root.render(h(MissionAndAutomationsHub, { project, request, subscribeEvents: () => () => {} }));
  await tick();
  for (const { id } of inbox) {
    find("data-inbox-resolve", id).fire("click");
    await tick();
  }
  assert.equal(decisions[0].revision, 0);
  assert.equal(decisions[1].workflowRevision, "version");
  assert.deepEqual(decisions[1].gatedNodes, ["one"]);
  assert.deepEqual(decisions[1].staleNodes, ["two"]);
});

test("context rail distinguishes proposed memory from a change to an existing hypothesis", async t => {
  const { root, box } = mount(t);
  const memory = {
    fabric: { proposed: [{ id: "mem", title: "Observation" }] },
    hypothesisProposals: [{ proposalId: "hyp", memoryId: "original", memoryTitle: "Positive effect",
      proposedOutcome: "falsified", evidenceNote: "opposite direction", provenance: { file_line: "run.txt:L2" } }],
  };
  const decisions = [];
  const request = async (_, { args }) => decisions.push(args);
  root.render(h(OpenContextFourCardRail, { project, request, railSnap: { memory } }));
  await tick();
  assert.match(box.textContent, /Observation/);
  assert.match(box.textContent, /Positive effect/);
  assert.match(box.textContent, /证伪/);
  assert.match(box.textContent, /run.txt:L2/);
  assert.match(box.textContent, /opposite direction/);
  for (const index of [0, 1]) {
    const buttons = box.all().filter(el => el.tagName === "BUTTON" && el.textContent === "采纳");
    buttons[index].fire("click");
    await tick();
  }
  assert.deepEqual(decisions.map(d => [d.itemId, d.memoryId, d.proposalId]),
    [["inbox:mem_entry:p:mem", "mem", ""], ["inbox:hyp_prop:p:hyp", "", "hyp"]]);
});

test("context rail shows a rejected stale hypothesis approval", async t => {
  const { root, find, box } = mount(t);
  const memory = { hypothesisProposals: [{ proposalId: "P", memoryId: "H",
    proposedOutcome: "supported", provenance: { data_sha256: { "run.txt": "a".repeat(64) } } }] };
  const request = async () => { throw new Error("版本过期"); };
  root.render(h(OpenContextFourCardRail, { project, request, railSnap: { memory } }));
  await tick();
  assert.match(box.textContent, /支持→已核观测/);
  assert.match(box.textContent, /run.txt/);
  box.all().find(node => node.tagName === "BUTTON" && node.textContent === "采纳").fire("click");
  await tick();
  assert.equal(find("role", "alert").textContent, "版本过期");
});

test("a mission opens the relevant inbox row without approving it", async t => {
  const { root, find, box } = mount(t);
  const approved = [];
  const inbox = [{ id: "gate", kind: "dag_breakpoint", title: "Review changes" }];
  const missions = [{ id: "m", kind: "session", projectId: "p", pendingInboxId: "gate", status: "awaiting_human" }];
  const request = async (_, { op, args }) => {
    if (op === "resolve-inbox") approved.push(args);
    return { ok: true, inbox, summary: {}, missions, items: [], templates: [] };
  };
  root.render(h(MissionAndAutomationsHub, {
    project, request, initialSection: "missions", subscribeEvents: () => () => {},
  }));
  await tick();
  const card = find("data-mission-card", "m");
  card.all().find(el => el.tagName === "BUTTON").fire("click");
  await tick();
  assert.deepEqual(approved, []);
  assert.ok(find("data-inbox-item", "gate"));
  assert.match(box.textContent, /Review changes/);
});

test("memory category comes from the current review and is never selected by default", async t => {
  const { root, find, box } = mount(t);
  const decisions = [];
  const inbox = [{
    id: "proposal", kind: "memory_proposal", needsClassification: true, memoryRevision: 3,
    memoryId: "m", claimTypes: { working_hypothesis: "待验证工作假设" },
  }];
  const request = async (_, { op, args }) => {
    if (op === "resolve-inbox") decisions.push(args);
    return { ok: true, inbox, summary: {}, missions: [], items: [], templates: [] };
  };
  root.render(h(MissionAndAutomationsHub, { project, request, subscribeEvents: () => () => {} }));
  await tick();
  const approve = () => find("data-inbox-resolve", "proposal").fire("click");
  approve();
  assert.deepEqual(decisions, []);
  assert.match(box.textContent, /待验证工作假设/);
  find("data-inbox-claim-type", "working_hypothesis").fire("click");
  await tick();
  approve();
  await tick();
  assert.equal(decisions[0].claimType, "working_hypothesis");
  assert.equal(decisions[0].memoryRevision, 3);
});
