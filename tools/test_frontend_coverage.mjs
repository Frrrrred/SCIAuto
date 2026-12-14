import assert from "node:assert/strict";
import test from "node:test";
import report, { mergeLineCoverage } from "./frontend_coverage.mjs";

function record(file, counts) {
  return ["TN:", "SF:" + file, ...counts.map((n, i) => "DA:" + (i + 1) + "," + n),
    "LH:" + counts.filter(Boolean).length, "LF:" + counts.length, "end_of_record", ""].join("\n");
}

test("report only the global summary, never the duplicate native percentages", async () => {
  const events = [
    {type: "test:summary", data: {file: "first.mjs", counts: {passed: 1}}},
    {type: "test:coverage", data: {totals: {percent: 123}}},
    {type: "test:summary", data: {counts: {tests: 3, passed: 2, skipped: 1}}},
  ];
  assert.deepEqual(await Array.fromAsync(report(events)), ['Node tests {"tests":3,"passed":2,"skipped":1}\n']);
});

test("one source imported under several URLs gets one union of its lines", () => {
  const a = "frontend/ui/one.js", b = "frontend/ui/unloaded.mjs";
  const input = record(a.replaceAll("/", "\\"), [0, 2, 0, 3]) + record(b, [0]) + record(a, [1, 0, 0, 1]);
  const result = mergeLineCoverage(input, new Map([[a, 4], [b, 1]]));
  assert.equal(result.lcov, record(a, [1, 1, 0, 1]) + record(b, [0]));
  assert.equal(result.lines, 5);
  assert.equal(result.covered, 3);
});

test("reject partial, unrecognized or malformed measurements", () => {
  const a = "frontend/ui/one.js";
  const raw = record(a, [1, 0]);
  const files = new Map([[a, 2]]);
  assert.throws(() => mergeLineCoverage("", files), {message: "Missing coverage for " + a});
  for (const broken of [record("frontend/test_one.mjs", [1]), record(a, [1]),
    raw.replace("DA:2,0", "DA:1,0"), raw.replace("DA:1,1", "DA:1,-1"),
    raw.replace("LH:1", "LH:0"), raw.replace("end_of_record", "")]) {
    assert.throws(() => mergeLineCoverage(broken, files));
  }
});
