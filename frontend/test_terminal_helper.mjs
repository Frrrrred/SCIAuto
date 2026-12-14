import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

function helper() {
  const pipe = new EventEmitter();
  pipe.close = () => pipe.emit("close");
  let exits, data, kills = 0;
  const child = {onData(fn) { data = fn; }, onExit(fn) { exits = fn; }, kill() { ++kills; }};
  const output = [];
  let flush;
  const process = {
    stdout: {write(text, callback) { output.push(text); if (callback) flush = callback; }},
    exit(code) { process.finished = code; },
    argv: ["node", "helper", "pty", "shell", "80", "24"], env: {}, stdin: {destroy() {}}, cwd: () => "."};
  const require = name => name === "node:readline" ? {createInterface: () => pipe} : {spawn: () => child};
  const script = new URL("./terminal-helper.cjs", import.meta.url);
  vm.runInNewContext(readFileSync(script, "utf8"), {process, require}, {filename: script.href});
  pipe.emit("line", JSON.stringify({kind: "start", program: ["shell"]}));
  return {pipe, process, data, output, exit: exits, kills: () => kills, flush: () => flush()};
}

test("A normal PTY exit closes the channel without killing an exited child", () => {
  const h = helper();
  h.data("最后一行");
  h.exit({exitCode: 7});
  assert.equal(h.output.join(""), JSON.stringify("最后一行") + "\n");
  assert.equal(h.kills(), 0);
  assert.equal(h.process.finished, undefined);
  h.flush();
  assert.equal(h.process.finished, 7);
});

test("A disconnected caller terminates the remaining child only once", () => {
  const h = helper();
  h.pipe.close();
  h.exit({exitCode: 1});
  assert.equal(h.kills(), 1);
});
