// Node with --test-coverage-include-all. Run from the repository root, then use
// crapper --use-existing-coverage frontend/ui frontend/open_shell frontend/terminal-helper.cjs frontend/research-browser.mjs
import { spawnSync } from "node:child_process";
import { globSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";
import { parseArgs } from "node:util";

const include = "frontend/**/*.{js,mjs,cjs}";
const exclude = ["**/test_*", "**/tests/**", "frontend/modules.mjs", "frontend/readable.mjs"];
const slash = path => path.replaceAll("\\", "/");

function sourceLines(path) {
  const text = readFileSync(path, "utf8");
  return text.split("\n").length - Number(text.endsWith("\n"));
}

function measurements(record, expected) {
  const entries = Array.from(record.matchAll(/^DA:(\d+),(\d+)$/gm));
  const hits = entries.map(m => Number(Number(m[2]) > 0));
  if (entries.length !== expected || entries.some((m, i) => Number(m[1]) !== i + 1) ||
      Number(record.match(/^LF:(\d+)$/m)?.[1]) !== expected ||
      Number(record.match(/^LH:(\d+)$/m)?.[1]) !== hits.filter(Boolean).length) {
    throw new Error("LCOV line data does not match the source or summary");
  }
  return hits;
}

// V8 includes physical lines (even comments). ESM query strings can produce
// several SF records for one source. Union hits, never add execution counts.
function unionHits(raw, files) {
  const sections = raw.replaceAll("\r", "").split("end_of_record");
  if (sections.pop().trim()) throw new Error("Truncated LCOV record");
  const merged = new Map();
  for (const record of sections) {
    const path = slash(record.match(/^SF:(.+)$/m)?.[1] ?? "");
    if (!files.has(path)) throw new Error("Unexpected source " + path);
    const hits = measurements(record, files.get(path));
    const old = merged.get(path);
    merged.set(path, old ? hits.map((value, i) => value || old[i]) : hits);
  }
  return merged;
}

export function mergeLineCoverage(raw, files) {
  const merged = unionHits(raw, files);
  const output = [];
  let lines = 0, covered = 0;
  for (const path of [...files.keys()].sort()) {
    const hits = merged.get(path);
    if (!hits) throw new Error("Missing coverage for " + path);
    const count = hits.filter(Boolean).length;
    output.push("TN:", "SF:" + path);
    hits.forEach((value, i) => output.push("DA:" + (i + 1) + "," + value));
    output.push("LH:" + count, "LF:" + hits.length, "end_of_record");
    lines += hits.length;
    covered += count;
  }
  if (!lines) throw new Error("No production lines found");
  return {lcov: output.join("\n") + "\n", lines, covered};
}

// Report failures and the actual suite totals without printing raw V8
// percentages calculated before duplicate source records are merged.
export default async function* report(events) {
  for await (const {type, data} of events) {
    if (type === "test:summary" && !data.file) yield "Node tests " + JSON.stringify(data.counts) + "\n";
    if (type === "test:pass" && data.skip) yield "Skipped " + data.name + "\n";
    if (type === "test:fail") {
      const error = data.details.error;
      yield "Failed " + data.name + "\n" + (error?.cause?.stack ?? error?.stack ?? error) + "\n";
    }
  }
}

function runTests(tests) {
  const child = spawnSync(process.execPath, [
    "--test", "--test-concurrency=2", "--experimental-test-coverage", "--test-coverage-include-all",
    "--test-coverage-include=" + include, ...exclude.map(p => "--test-coverage-exclude=" + p),
    "--test-reporter=" + import.meta.url, "--test-reporter-destination=stderr",
    "--test-reporter=lcov", "--test-reporter-destination=stdout", ...tests,
  ], {encoding: "utf8", maxBuffer: 32 * 1024 * 1024});
  if (child.stderr) process.stderr.write(child.stderr);
  if (child.error) throw child.error;
  if (child.status !== 0) throw new Error("Tests failed. No new coverage report was published.");
  return child.stdout;
}

function main() {
  const {values, positionals} = parseArgs({allowPositionals: true, options: {
    output: {type: "string", default: "coverage/lcov.info"},
  }});
  const tests = positionals.length ? positionals : globSync("frontend/test_*.mjs").sort();
  if (!tests.length) throw new Error("No frontend tests found");
  const files = new Map(globSync(include, {exclude}).map(path => [slash(path), sourceLines(path)]));
  const {lcov, lines, covered} = mergeLineCoverage(runTests(tests), files);
  mkdirSync(dirname(values.output), {recursive: true});
  const pending = values.output + "." + process.pid + ".tmp";
  writeFileSync(pending, lcov, {flag: "wx"});
  renameSync(pending, values.output);
  console.log("V8 line coverage %d/%d (%s%%), %d source files, %d test files",
    covered, lines, (100 * covered / lines).toFixed(2), files.size, tests.length);
}

if (import.meta.main) main();
