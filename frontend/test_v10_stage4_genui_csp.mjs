import assert from "node:assert/strict";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import { registerHooks } from "node:module";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OPEN_SHELL = path.join(HERE, "open_shell");

const OPEN_MAP = {
  "./sciauto-jsx-runtime.js": path.join(OPEN_SHELL, "jsx-runtime.js"),
  "./sciauto-button-primitive.js": path.join(OPEN_SHELL, "button-primitive.js"),
  "./sciauto-subagents.js": path.join(OPEN_SHELL, "subagents-open.js"),
  "./sciauto-terminal.js": path.join(OPEN_SHELL, "terminal-open.js"),
  "./sciauto-icons.js": path.join(HERE, "ui/icons.js"),
};

test("V10 Stage 4.1: buildSandboxedWidgetSrcdoc injects strict airgapped CSP blocking connect-src/form-action/default-src and validates postMessage source window + [120, 1600] height bounds", async () => {
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in OPEN_MAP) return { url: pathToFileURL(OPEN_MAP[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });

  let artMod;
  try {
    artMod = await import("./ui/generative-artifacts.js");
  } finally {
    hooks.deregister();
  }

  assert.equal(artMod.STRICT_SANDBOX_POLICY, "allow-scripts", "Iframe sandbox must strictly be allow-scripts only");
  assert.equal(typeof artMod.AIRGAPPED_GENUI_CSP, "string", "Must export AIRGAPPED_GENUI_CSP policy constant");

  const srcdoc = artMod.buildSandboxedWidgetSrcdoc("<div id='widget'>Simulation</div>", "dark");
  assert.match(srcdoc, /<meta\s+http-equiv="Content-Security-Policy"/i, "Must inject inline CSP meta tag");
  assert.match(srcdoc, /default-src 'none'/);
  assert.match(srcdoc, /connect-src 'none'/, "Must block fetch/XHR/WebSocket/EventSource exfiltration");
  assert.match(srcdoc, /form-action 'none'/, "Must block form submission exfiltration");
  assert.match(srcdoc, /object-src 'none'/);
  assert.match(srcdoc, /base-uri 'none'/);
  assert.match(srcdoc, /script-src 'unsafe-inline'/);
  assert.match(srcdoc, /style-src 'unsafe-inline'/);
  assert.match(srcdoc, /img-src data: blob:/);
  assert.match(srcdoc, /font-src data:/);
  assert.match(srcdoc, /sciauto-genui-height/);

  assert.equal(typeof artMod.parseBoundedGenUiHeightMessage, "function", "Must export parseBoundedGenUiHeightMessage");
  const expectedWin = { id: "iframe_win_1" };
  const attackerWin = { id: "other_frame" };

  assert.equal(
    artMod.parseBoundedGenUiHeightMessage({ source: attackerWin, data: { type: "sciauto-genui-height", height: 300 } }, expectedWin),
    null,
    "Messages from non-matching window source must be rejected",
  );
  assert.equal(
    artMod.parseBoundedGenUiHeightMessage({ source: expectedWin, data: { type: "sciauto-genui-height", height: 300 } }, null),
    null,
    "Null expectedWindow must never match null source",
  );
  assert.equal(
    artMod.parseBoundedGenUiHeightMessage({ source: expectedWin, data: { type: "sciauto-other-msg", height: 300 } }, expectedWin),
    null,
    "Non-height message types must be ignored",
  );
  for (const badHeight of [NaN, Infinity, -Infinity, 0, -80, "not-a-number"]) {
    assert.equal(
      artMod.parseBoundedGenUiHeightMessage({ source: expectedWin, data: { type: "sciauto-genui-height", height: badHeight } }, expectedWin),
      null,
      `Non-finite or non-positive height (${String(badHeight)}) must be rejected`,
    );
  }
  assert.equal(
    artMod.parseBoundedGenUiHeightMessage({ source: expectedWin, data: { type: "sciauto-genui-height", height: 42 } }, expectedWin),
    120,
    "Small positive heights must clamp to >= 120px",
  );
  assert.equal(
    artMod.parseBoundedGenUiHeightMessage({ source: expectedWin, data: { type: "sciauto-genui-height", height: 99999 } }, expectedWin),
    1600,
    "Huge heights must clamp to <= 1600px",
  );
  assert.equal(
    artMod.parseBoundedGenUiHeightMessage({ source: expectedWin, data: { type: "sciauto-genui-height", height: 420 } }, expectedWin),
    420,
  );
});
