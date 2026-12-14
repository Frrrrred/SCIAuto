import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { registerHooks } from "node:module";

const HERE = path.dirname(fileURLToPath(import.meta.url));

test("R9 icons.js provides stroke SVG icons, IconAction helper, and attachment format icon resolver", async () => {
  const iconsPath = path.join(HERE, "ui/icons.js");
  assert.equal(fs.existsSync(iconsPath), true, "frontend/ui/icons.js must exist");

  globalThis.r9React = {
    createElement: (type, props, ...children) => ({ type, props: props || {}, children }),
    Fragment: "Fragment",
  };
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (!context.parentURL?.includes("/ui/")) return next(specifier, context);
      if (specifier.includes("jsx-runtime")) {
        return { url: "data:text/javascript,export const n=()=>globalThis.r9React;", shortCircuit: true };
      }
      if (specifier.includes("button-")) {
        return { url: "data:text/javascript,export const t='ButtonStub';", shortCircuit: true };
      }
      return next(specifier, context);
    },
  });
  let icons;
  try {
    icons = await import("./ui/icons.js");
  } finally {
    hooks.deregister();
  }

  for (const name of [
    "PlaySvg",
    "PlayAllSvg",
    "StopSvg",
    "RestartSvg",
    "SaveSvg",
    "DownloadSvg",
    "GitBranchSvg",
    "GitForkSvg",
    "DiffSvg",
    "EyeSvg",
    "HistorySvg",
    "ShieldCheckSvg",
    "PackageZipSvg",
    "SlidesSvg",
    "PatentStampSvg",
    "SparklesSvg",
    "CropBoxSvg",
    "ColumnsSvg",
    "BookSvg",
    "CodeSvg",
    "TerminalSvg",
    "CubeSvg",
    "AtomSvg",
    "SendPromptSvg",
    "PlusSvg",
    "EditPenSvg",
    "FolderSvg",
    "CheckSvg",
    "UndoSvg",
    "TargetSvg",
    "ExternalSvg",
  ]) {
    assert.equal(typeof icons[name], "function", `Missing exported icon component: ${name}`);
    const el = icons[name]({});
    assert.equal(el.type, "svg");
    assert.equal(el.props["aria-hidden"], "true");
  }

  assert.equal(icons.attachmentKind("cryoem_stem_map.mrc"), "volume");
  assert.equal(icons.attachmentKind("ligand_complex.pdb"), "molecule");
  assert.equal(icons.attachmentKind("paper.pdf"), "file");
});

test("R9 StudioWorkspace, HarnessBoard, Notebook, ResearchDesk, DataFigures, FileChanges, App, and Laboratory adopt icon-first minimal labels while preserving aria-label contracts", () => {
  const studio = fs.readFileSync(path.join(HERE, "ui/studio-workspace.js"), "utf8");
  assert.match(studio, /sciauto-icons\.js/);
  assert.match(studio, /shortLabel:\s*"文稿"/);
  assert.match(studio, /shortLabel:\s*"驾驭"/);
  // Preserves full R8_STUDIO_TABS label data model
  assert.match(studio, /id:\s*"harness",\s*label:\s*"驾驭与契约"/);
  // Edit workspace file button is icon-driven with aria-label preserved
  assert.match(studio, /"aria-label":\s*"编辑工程文件"/);

  const harness = fs.readFileSync(path.join(HERE, "ui/harness-board.js"), "utf8");
  assert.match(harness, /sciauto-icons\.js/);
  assert.match(harness, /"aria-label":\s*"装填入草稿"/);
  assert.doesNotMatch(harness, /},\s*"装填入草稿"\s*\)/, "Contract quick-insert should be a pure icon button without visible 装填入草稿 text");
  assert.match(harness, /"aria-label":\s*"批准执行"/);
  assert.match(harness, /"复现包"/);
  assert.match(harness, /"课件"/);
  assert.match(harness, /"专利"/);

  const nb = fs.readFileSync(path.join(HERE, "ui/notebook.js"), "utf8");
  assert.match(nb, /sciauto-icons\.js/);
  assert.match(nb, /"aria-label":\s*ariaLabel\s*\|\|\s*label/);
  assert.match(nb, /button\("运行单元",\s*execute,\s*disabled,\s*PlaySvg,\s*true,\s*"运行单元"\)/);
  assert.match(nb, /button\("停止单元",[^\n]*StopSvg,\s*true,\s*"停止单元"\)/);
  assert.match(nb, /button\("重启内核",[^\n]*RestartSvg,\s*true,\s*"重启内核"\)/);
  assert.match(nb, /button\("保存 Notebook",[^\n]*SaveSvg,\s*true,\s*"保存 Notebook"\)/);

  const research = fs.readFileSync(path.join(HERE, "ui/research.js"), "utf8");
  assert.match(research, /sciauto-icons\.js/);
  assert.match(research, /"aria-label":\s*ariaLabel\s*\|\|\s*label/);
  assert.match(research, /button\("保存文稿",[^\n]*SaveSvg,\s*true,\s*"保存文稿"\)/);
  assert.match(research, /"aria-label":\s*"编译 PDF"/);

  const figs = fs.readFileSync(path.join(HERE, "ui/data-figures.js"), "utf8");
  assert.match(figs, /sciauto-icons\.js/);
  assert.match(figs, /"aria-label":\s*"打开与框选重绘"/);
  assert.match(figs, /"aria-label":\s*"按原数据复算"/);

  const redraw = fs.readFileSync(path.join(HERE, "ui/panel-redraw.js"), "utf8");
  assert.match(redraw, /sciauto-icons\.js/);

  const changes = fs.readFileSync(path.join(HERE, "ui/file-changes.js"), "utf8");
  assert.match(changes, /sciauto-icons\.js/);
  assert.match(changes, /button\("改前",[^\n]*EyeSvg,\s*"打开修改前"\)/);
  assert.match(changes, /button\("应用",[^\n]*CheckSvg,\s*"核对并继续保存"\)/);

  const app = fs.readFileSync(path.join(HERE, "ui/app.js"), "utf8");
  assert.match(app, /sciauto-icons\.js/);
  assert.match(app, /"aria-label":\s*"从此轮分叉"/);
  assert.match(app, /AttachmentFormatIcon/);

  const p2aPath = path.join(HERE, "ui/paper2agent-workshop.js");
  const labPy = fs.readFileSync(path.join(HERE, "local_laboratory.py"), "utf8") + (fs.existsSync(p2aPath) ? "\n" + fs.readFileSync(p2aPath, "utf8") : "");
  assert.match(labPy, /aria-label.*展开 Paper2Agent 工坊/);
  assert.match(labPy, /aria-label.*在所选工程生成转换产物/);

  const assetsPy = ["local_assets.py", "legacy_assets.py"].map(file => fs.readFileSync(path.join(HERE, file), "utf8")).join("\n");
  assert.match(assetsPy, /sciauto-icons\.js/);
  assert.match(assetsPy, /prune_local_builds/);
});
