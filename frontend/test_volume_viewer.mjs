import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import test from "node:test";
import { h, mount, loadShell, tick } from "./tests/shell_dom.mjs";

const [{ ScientificFileViewer }] = await loadShell("components/science-viewers-open.js");
async function loadLegacy() {
  const hooks = registerHooks({
    resolve(id, context, next) {
      return id === "./sciauto-mrc-volume.js" ? next("./mrc-volume.mjs", context) : next(id, context);
    },
  });
  try {
    const [viewers] = await loadShell("../ui/science-viewers.js?volume-test");
    return viewers.ScientificFileViewer;
  } finally {
    hooks.deregister();
  }
}
const LegacyViewer = await loadLegacy();
const path = "非等距.mrc";
const sha = "a".repeat(64);
const fixture = {
  path, category: "volume", member: {path, ticket:"v1"}, sourceSha256: sha,
  dimensions: [100, 3, 4], spacing: [2, 3, 4], unit: "Å", worldSpace: "XYZ",
  affine: [[2, 0, 0, 6], [0, 3, 0, 12], [0, 0, 4, 20]],
  frames: 2, frame: 0, sliceIndices: {x: 1, y: 1, z: 2}, selectedValue: 112,
  slices: {xy: [[2, 9902], [22, "+Inf"]], xz: [[10, 9910], [13, "-Inf"]], yz: [[100,120], [103, "NaN"]]},
  sampleCoordinates: {
    xy: {cols: [0, 99], rows: [0, 2]},
    xz: {cols: [0, 99], rows: [0, 3]},
    yz: {cols: [0, 2], rows: [0, 3]},
  },
};

async function preview(t, data = fixture, Viewer = ScientificFileViewer) {
  const { root, box, find } = mount(t);
  const calls = [];
  function request(op, args, signal) {
    if (op === "host-download") return Promise.reject(new Error("模拟下载不可用"));
    assert.equal(op, "science-inspect");
    return new Promise(resolve => {
      calls.push({...args, signal, resolve});
      if (calls.length === 1) resolve(data);
    });
  }
  root.render(h(Viewer, {project:"p", file:{path}, request}));
  await tick();
  const label = name => find("aria-label", name);
  const read = () => label("体素读数")?.textContent;
  const input = (name, value) => {
    const field = label(name);
    field.value = String(value);
    field.fire("input");
  };
  const hit = (plane, event = "mousemove") => {
    const svg = label(plane + " 正交切面");
    if (svg.events[event]) svg.fire(event, {target:{dataset:{row:"1", col:"1"}}});
  };
  return {box, find, calls, input, label, read, hit};
}

test("legacy viewer coalesces axes and frames, invalidates stale probes and keeps the 3D bridge", async t => {
  const ui = await preview(t, fixture, LegacyViewer);
  const bridge = () => ui.find("data-webgl-3d-bridge", "volume");
  assert.match(bridge().textContent, /切换 3D WebGL/);
  ui.hit("XY");
  await tick();
  assert.equal(ui.read(), "IJK (99, 2, 2) = +Inf");
  ui.input("X 轴切片", 4);
  ui.input("Y 轴切片", 2);
  ui.input("时间帧", 1);
  await tick();
  assert.match(ui.read(), /加载/);
  assert.doesNotMatch(ui.read(), /112|Inf/);
  assert.equal(ui.label("物理坐标"), undefined);
  ui.hit("YZ", "click");
  await tick(110);
  assert.equal(ui.calls.length, 2);
  assert.deepEqual(ui.calls[1].options, {sliceX:4, sliceY:2, sliceZ:2, frame:1});
  assert.deepEqual(ui.calls[1].item, {path, ticket:"v1", sha256:sha});
  ui.input("Z 轴切片", 0);
  await tick(110);
  ui.calls[2].resolve({...fixture, frame:1, sliceIndices:{x:4,y:2,z:0}, selectedValue:420});
  await tick();
  ui.calls[1].resolve({...fixture, frame:1, sliceIndices:{x:4,y:2,z:2}, selectedValue:422});
  await tick();
  assert.equal(ui.read(), "IJK (4, 2, 0) = 420");
  ui.hit("XY");
  await tick();
  assert.equal(ui.read(), "IJK (99, 2, 0) = +Inf");
  ui.hit("XY","mouseleave");
  await tick();
  assert.equal(ui.read(), "IJK (4, 2, 0) = 420");
  bridge().all().find(el => el.tagName === "BUTTON").fire("click");
  await tick();
  assert.match(bridge().textContent, /模拟下载不可用/);
});

test("both viewers require a valid digest and ticket before exposing a voxel", async t=>{
  for (const Viewer of [ScientificFileViewer,LegacyViewer]) {
    for (const altered of [{sourceSha256:"malformed"}, {member:{path,ticket:""}}]) {
      const ui = await preview(t, {...fixture,...altered}, Viewer);
      assert.equal(ui.read(), undefined);
      assert.match(ui.find("role","alert")?.textContent || "", /版本|引用/);
    }
  }
});

test("legacy viewer rejects a stale or replaced volume instead of displaying a wrong reading", async t => {
  const ui = await preview(t, fixture, LegacyViewer);
  ui.input("Y 轴切片", 2);
  await tick(110);
  ui.calls[1].resolve({...fixture, sourceSha256:"b".repeat(64), sliceIndices:{x:1,y:2,z:2}});
  await tick();
  assert.match(ui.find("role","alert")?.textContent || "", /版本/);
  assert.equal(ui.read(), undefined);
});

test("the latest complete slice and frame win, even when the server ignores abort", async t => {
  const ui = await preview(t);
  ui.hit("XY");
  ui.input("X 轴切片", 4);
  ui.input("Y 轴切片", 2);
  ui.input("时间帧", 1);
  await tick();
  assert.match(ui.read(), /加载/);
  assert.doesNotMatch(ui.read(), /112|Inf/);
  assert.equal(ui.label("物理坐标"), undefined);
  ui.hit("XY");
  ui.hit("XY", "click");
  await tick(110);
  assert.equal(ui.calls.length, 2);
  const first = ui.calls[1];
  assert.deepEqual(first.options, {sliceX: 4, sliceY: 2, sliceZ: 2, frame: 1});
  assert.deepEqual(first.item, {path, ticket:"v1", sha256:sha});
  ui.input("Z 轴切片", 0);
  await tick();
  assert.equal(first.signal.aborted, true);
  await tick(110);
  assert.deepEqual(ui.calls[2].options, {sliceX: 4, sliceY: 2, sliceZ: 0, frame: 1});
  ui.calls[2].resolve({...fixture, frame:1, sliceIndices:{x:4,y:2,z:0}, selectedValue:420});
  await tick();
  assert.equal(ui.read(), "IJK (4, 2, 0) = 420");
  first.resolve({...fixture, frame:1, sliceIndices:{x:4,y:2,z:2}, selectedValue:422});
  await tick();
  assert.equal(ui.read(), "IJK (4, 2, 0) = 420");
  ui.hit("XY");
  await tick();
  assert.equal(ui.read(), "IJK (99, 2, 0) = +Inf");
});

test("probes use original indices, affine coordinates and nonfinite values, then reset on leave", async t => {
  const ui = await preview(t);
  for (const [plane, ijk, value] of [["XY","99, 2, 2","+Inf"], ["XZ","99, 1, 3","-Inf"], ["YZ","1, 2, 3","NaN"]]) {
    ui.hit(plane);
    await tick();
    assert.equal(ui.read(), "IJK (" + ijk + ") = " + value);
    if (plane === "XY") assert.equal(ui.label("物理坐标").textContent, "XYZ (204, 18, 28) Å");
    ui.hit(plane, "mouseleave");
    await tick();
    assert.equal(ui.read(), "IJK (1, 1, 2) = 112");
  }
  ui.hit("XZ", "click");
  await tick(110);
  assert.deepEqual(ui.calls[1].options, {sliceX:99, sliceY:1, sliceZ:3, frame:0});
});

test("plane bounds reflect source voxel extents and spacing, never the sampled grid", async t => {
  const ui = await preview(t);
  for (const [plane, ratio] of [["XY",200/9], ["XZ",200/16], ["YZ",9/16]]) {
    const {width, height} = ui.label(plane + " 正交切面").attrs;
    assert.ok(width <= 240 && height <= 200 && Math.abs(width/height - ratio) < 1e-6);
  }
  assert.match(ui.box.textContent, /抽样.*2 × 2.*100 × 3/);
});

test("unknown spacing is explicit and missing sample maps never invent a voxel", async t => {
  const ui = await preview(t, {...fixture, spacing: null, sampleCoordinates: null, affine: null});
  assert.match(ui.label("体素间距").textContent, /未知/);
  assert.match(ui.box.textContent, /索引比例/);
  ui.hit("XY");
  ui.hit("XY", "click");
  await tick(110);
  assert.equal(ui.calls.length, 1);
  assert.equal(ui.read(), "IJK (1, 1, 2) = 112");
});

test("the world readout preserves sub-micrometre positions even when expressed in metres", async t => {
  const ui = await preview(t, {...fixture, unit:"m", spacing:[1e-8, 2e-8, 3e-8],
    affine:[[1e-8,0,0,0], [0,2e-8,0,0], [0,0,3e-8,0]]});
  assert.equal(ui.label("物理坐标").textContent, "XYZ (1e-8, 2e-8, 6e-8) m");
});

test("an all nonfinite frame is explicit and a bad sampled coordinate cannot select a voxel", async t => {
  const ui = await preview(t, {...fixture, stats:null, selectedValue:"NaN",
    slices:{xy:[["NaN","NaN"],["NaN","+Inf"]], xz:[["NaN"]], yz:[["NaN"]]},
    sampleCoordinates:{xy:{cols:[0, 100], rows:[0, 2]}}});
  assert.match(ui.box.textContent, /无有限体素/);
  ui.hit("XY");
  ui.hit("XY","click");
  await tick(110);
  assert.equal(ui.calls.length, 1);
  assert.equal(ui.read(), "IJK (1, 1, 2) = NaN");
});

test("switching frames hides the preceding statistics and invalid requests can be retried", async t => {
  const ui = await preview(t, {...fixture, stats:{finiteCount:1200, min:0, max:9923, mean:4321}});
  assert.match(ui.box.textContent, /均值 4321/);
  ui.input("时间帧", 1);
  await tick();
  assert.doesNotMatch(ui.box.textContent, /4321/);
  assert.match(ui.box.textContent, /正在读取全帧统计/);
  await tick(110);
  ui.calls[1].resolve({...fixture, frame:1, slices:{xy:[[1]]}});
  await tick();
  ui.find("role", "alert").all().find(el => el.tagName === "BUTTON").fire("click");
  await tick(110);
  assert.deepEqual(ui.calls[2].options, ui.calls[1].options);
  ui.calls[2].resolve({...fixture, frame:1, selectedValue:1112});
  await tick();
  assert.equal(ui.read(), "IJK (1, 1, 2) = 1112");
});

for (const [reason, reply] of [
  ["wrong slice", {sliceIndices:{x:1, y:1, z:2}}],
  ["wrong frame", {sliceIndices:{x:4, y:1, z:2}, frame:1}],
  ["changed source", {sliceIndices:{x:4, y:1, z:2}, sourceSha256:"b".repeat(64)}],
]) test("do not display a reading after " + reason, async t => {
  const ui = await preview(t);
  ui.input("X 轴切片", 4);
  await tick(110);
  ui.calls[1].resolve({...fixture, ...reply});
  await tick();
  assert.match(ui.find("role", "alert")?.textContent || "", /重试/);
  assert.equal(ui.read(), undefined);
});
