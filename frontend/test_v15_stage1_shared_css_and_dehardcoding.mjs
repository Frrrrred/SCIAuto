import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const UI_DIR = path.join(HERE, "ui");
const OPEN_DIR = path.join(HERE, "open_shell");

function isOurSourceJs(filePath) {
  const base = path.basename(filePath);
  if (!base.endsWith(".js")) return false;
  if (/-[A-Za-z0-9_]{8}\.js$/.test(base)) return false;
  if (["react.js", "jsx.js", "sciauto-react.js"].includes(base)) return false;
  return true;
}

function listJsRecursive(dir) {
  const out = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) out.push(...listJsRecursive(full));
    else if (entry.isFile() && isOurSourceJs(full)) out.push(full);
  }
  return out.sort();
}

function extractClassNameTokens(jsText) {
  const found = new Set();
  // Match className: "..." / '...' / `...` including ternary branches on the same expression before another prop key
  const propRegex = /className\s*:\s*((?:"[^"]*"|'[^']*'|`[^`]*`|\$\{[^}]*\}|\s|\?|:|[A-Za-z0-9_!=&|.()-])+)/g;
  for (const m of jsText.matchAll(propRegex)) {
    const expr = m[1];
    for (const strLit of expr.matchAll(/["'`]([^"'`]+)["'`]/g)) {
      for (const tok of strLit[1].matchAll(/\b(sciauto-[a-zA-Z0-9_-]+)\b/g)) {
        const cls = tok[1];
        if (cls.startsWith("sciauto-sselect-")) continue;
        found.add(cls);
      }
    }
  }
  return found;
}

test("V15.S1.01: Dual-track CSS completeness — zero undefined sciauto-* classes in Track A (ui + theme) and Track B (open_shell + theme), with flex search-box & uniform 28px pills", () => {
  const trackACss = [
    ...fs.readdirSync(UI_DIR).filter((f) => f.endsWith(".css")).map((f) => fs.readFileSync(path.join(UI_DIR, f), "utf8")),
    fs.readFileSync(path.join(HERE, "renderer.py"), "utf8"),
  ].join("\n");

  const trackBCss = [
    fs.readFileSync(path.join(UI_DIR, "sciauto-theme.css"), "utf8"),
    ...fs
      .readdirSync(path.join(OPEN_DIR, "styles"))
      .filter((f) => f.endsWith(".css"))
      .map((f) => fs.readFileSync(path.join(OPEN_DIR, "styles", f), "utf8")),
  ].join("\n");

  const definedA = new Set([...trackACss.matchAll(/\.(sciauto-[a-zA-Z0-9_-]+)/g)].map((m) => m[1]));
  const definedB = new Set([...trackBCss.matchAll(/\.(sciauto-[a-zA-Z0-9_-]+)/g)].map((m) => m[1]));

  const missingA = [];
  for (const p of listJsRecursive(UI_DIR)) {
    const rel = path.relative(HERE, p).replace(/\\/g, "/");
    for (const cls of extractClassNameTokens(fs.readFileSync(p, "utf8"))) {
      if (!definedA.has(cls)) missingA.push(`${cls} (${rel})`);
    }
  }

  const sharedUiInTrackB = [
    "model-picker.js",
    "ecosystem-manager.js",
    "release-center.js",
    "mission-and-automations.js",
    "studio-primitives.js",
    "prose-craft.js",
    "process-monitor.js",
    "side-chat.js",
    "context-rail-ext.js",
    "live-execution-hud.js",
    "generative-artifacts.js",
  ].map((f) => path.join(UI_DIR, f));

  const missingB = [];
  for (const p of [...listJsRecursive(OPEN_DIR), ...sharedUiInTrackB]) {
    const rel = path.relative(HERE, p).replace(/\\/g, "/");
    for (const cls of extractClassNameTokens(fs.readFileSync(p, "utf8"))) {
      if (!definedB.has(cls)) missingB.push(`${cls} (${rel})`);
    }
  }

  assert.deepEqual(missingA, [], `Track A has undefined sciauto-* CSS classes: ${missingA.join(", ")}`);
  assert.deepEqual(missingB, [], `Track B has undefined sciauto-* CSS classes: ${missingB.join(", ")}`);

  const themeCss = fs.readFileSync(path.join(UI_DIR, "sciauto-theme.css"), "utf8");
  assert.match(themeCss, /\.sciauto-search-box\s*\{[\s\S]*?display:\s*flex[\s\S]*?align-items:\s*center/, ".sciauto-search-box must flex-align search lens icon inside input wrapper in shared sciauto-theme.css");
  assert.match(themeCss, /\.sciauto-side-chat\s*\{[\s\S]*?top:\s*3\.35rem[\s\S]*?width:\s*min\(/, ".sciauto-side-chat must define top, width, and max-height in shared sciauto-theme.css");
  assert.match(themeCss, /\.sciauto-led\s*\{[\s\S]*?width:\s*0\.45rem[\s\S]*?height:\s*0\.45rem/, ".sciauto-led must have explicit non-zero dimensions in shared sciauto-theme.css");
  assert.match(themeCss, /\.sciauto-model-pill-trigger\s*\{[\s\S]*?height:\s*1\.75rem/, ".sciauto-model-pill-trigger must enforce 28px (1.75rem) pill height in shared sciauto-theme.css");
});

test("V15.S1.02: Workspace panel deduplication — Track A @settings does not duplicate @about ReleaseCenterPanel, and Track B /skills & /settings deduplicate redundant zip archive cards", () => {
  const hostsSrc = fs.readFileSync(path.join(UI_DIR, "hosts.in.js"), "utf8");
  const aboutMatches = hostsSrc.match(/ReleaseCenterPanel/g) || [];
  // 1 import + 1 mount in @about = 2 occurrences total (zero duplicate mount in @settings!)
  assert.equal(aboutMatches.length, 2, `hosts.in.js must mount ReleaseCenterPanel only in @about (found ${aboutMatches.length} references)`);
  assert.match(hostsSrc, /@about/, "hosts.in.js @settings should link cleanly to @about without duplicating ReleaseCenterPanel");

  const skillsWsSrc = fs.readFileSync(path.join(OPEN_DIR, "workspaces/skills-workspace.js"), "utf8");
  const settingsWsSrc = fs.readFileSync(path.join(OPEN_DIR, "workspaces/settings-workspace.js"), "utf8");
  assert.doesNotMatch(skillsWsSrc, /SkillArchiveInstallerCard/, "skills-workspace.js must not duplicate SkillArchiveInstallerCard below EcosystemHubPanel");
  assert.doesNotMatch(settingsWsSrc, /SkillArchiveInstallerCard/, "settings-workspace.js must not duplicate SkillArchiveInstallerCard below EcosystemHubPanel");

  const ecoSrc = fs.readFileSync(path.join(UI_DIR, "ecosystem-manager.js"), "utf8");
  assert.match(ecoSrc, /data-skill-archive-installer/, "EcosystemHubPanel must expose unified data-skill-archive-installer hook");
});

test("V15.S1.03: Zero user-facing internal jargon ('A6API' / '去 AI 腔') and zero raw interactive DOM title: props in core dual-track chrome", () => {
  const quotaSrc = fs.readFileSync(path.join(UI_DIR, "quota-observation.js"), "utf8");
  assert.doesNotMatch(quotaSrc, /A6API/, "quota-observation.js visible badge must not expose internal 'A6API' jargon");
  assert.match(quotaSrc, /data-a6api-count/, "quota-observation.js must preserve internal data-a6api-count test hook");
  assert.match(quotaSrc, /本地出口观测/, "quota-observation.js must render friendly Chinese '本地出口观测' badge");

  const homeSrc = fs.readFileSync(path.join(UI_DIR, "home.js"), "utf8");
  assert.doesNotMatch(homeSrc, /去 AI 腔/, "home.js must not contain banned '去 AI 腔' jargon");

  const targetFiles = [
    path.join(OPEN_DIR, "components/shell-chrome.js"),
    path.join(UI_DIR, "app.js"),
    path.join(UI_DIR, "studio-workspace.js"),
    path.join(UI_DIR, "process-monitor.js"),
    path.join(UI_DIR, "prose-craft.js"),
    path.join(UI_DIR, "tool-permissions.in.js"),
    path.join(UI_DIR, "session-menu.in.js"),
    path.join(UI_DIR, "shell.in.js"),
    path.join(UI_DIR, "gallery.js"),
  ];

  const rawTitleOffenders = [];
  const domOrBtnTitleRe = /(?:h|el)\(\s*(?:["'][a-z0-9]+["']|Button|O|b|TabsTrigger|Trigger|U)\s*,\s*\{[^\n]*\btitle\s*:/;
  for (const fp of targetFiles) {
    const rel = path.relative(HERE, fp).replace(/\\/g, "/");
    const lines = fs.readFileSync(fp, "utf8").split(/\r?\n/);
    lines.forEach((ln, idx) => {
      if (domOrBtnTitleRe.test(ln)) {
        rawTitleOffenders.push(`${rel}:${idx + 1}`);
      }
    });
  }
  assert.deepEqual(rawTitleOffenders, [], `Raw interactive title: attributes remain in: ${rawTitleOffenders.join(", ")}`);
});
