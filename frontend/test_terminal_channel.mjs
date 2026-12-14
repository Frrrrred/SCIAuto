import assert from "node:assert/strict";
import test from "node:test";
import { openTerminalChannel } from "./open_shell/api/terminal-channel.js";

const tick = () => new Promise(resolve => setImmediate(resolve));

test("a workspace switch finishes an in-flight read before releasing the connection once", async () => {
  const calls = [];
  let finish;
  const channel = openTerminalChannel(async (op, payload) => {
    calls.push([op, payload]);
    if (op === "terminal-attach") return {connection:"lease", sequence:4};
    if (op === "terminal-read") return new Promise(resolve => { finish = resolve; });
  }, "session");
  const reading = channel.read(17);
  await tick();
  const closing = channel.close();
  await tick();
  assert.deepEqual(calls.map(([op]) => op), ["terminal-attach", "terminal-read"]);
  finish({text:"ok"});
  await Promise.all([reading, closing, channel.close()]);
  assert.deepEqual(calls.slice(1), [
    ["terminal-read", {session:"lease", cursor:17}],
    ["terminal-detach", {connection:"lease"}],
  ]);
});

test("switching during attach skips queued work and releases the late connection", async () => {
  let finish;
  const calls = [];
  const channel = openTerminalChannel(async op => {
    calls.push(op);
    if (op === "terminal-attach") return new Promise(resolve => { finish = resolve; });
  }, "session");
  const resize = channel.resize(90, 25);
  await tick();
  const closing = channel.close();
  finish({connection:"late", sequence:0});
  await Promise.all([resize, closing]);
  assert.deepEqual(calls, ["terminal-attach","terminal-detach"]);
});

test("rapid writes are ordered and a conflicting write never reconnects and replays", async () => {
  let finish;
  const calls = [];
  const channel = openTerminalChannel(async (op, data) => {
    calls.push([op,data.sequence]);
    if (op === "terminal-attach") return {connection:"lease",sequence:2};
    if (op === "terminal-write" && data.sequence === 3) return new Promise(resolve => { finish = resolve; });
    if (op === "terminal-write") throw Object.assign(Error("conflict"),{status:409});
  }, "session");
  const first = channel.write("a");
  const second = assert.rejects(channel.write("b"), /conflict/);
  const third = assert.rejects(channel.write("c"), /conflict/);
  await tick();
  assert.equal(calls.length,2);
  finish({sequence:3});
  await Promise.all([first, second, third]);
  await channel.close();
  assert.deepEqual(calls, [["terminal-attach",undefined],["terminal-write",3],
    ["terminal-write",4],["terminal-detach",undefined]]);
});
