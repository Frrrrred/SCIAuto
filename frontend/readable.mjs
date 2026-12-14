import { createHash } from "node:crypto";
import { constants, promises as fs } from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const [formatter, project] = process.argv.slice(2);
if (!formatter) throw new Error("Pass the path to an installed Prettier index.mjs");
const prettier = await import(pathToFileURL(path.resolve(formatter)).href);
const home = project ? path.resolve(project) : fileURLToPath(new URL("../../../work/sciauto-renderer-1.1.5/", import.meta.url));
const reference = JSON.parse(await fs.readFile(path.join(home, "baseline.json"), "utf8"));
const target = path.join(home, "views");
if (await fs.stat(target).catch(() => undefined)) throw new Error("Editable tree already exists");
const stage = await fs.mkdtemp(path.join(home, ".format-"));
const result = { formatter: prettier.version, files: {}, failures: {} };
const parsers = { ".js": "babel", ".mjs": "babel", ".css": "css", ".html": "html" };
const digest = bytes => createHash("sha256").update(bytes).digest("hex");

async function formatMember(name, parser) {
  const bytes = await fs.readFile(path.join(home, "src", name));
  if (digest(bytes) !== reference.files[name]) throw new Error("Baseline changed: " + name);
  let formatted;
  try {
    formatted = await prettier.format(bytes.toString("utf8"), { parser, endOfLine: "lf" });
  } catch (error) {
    result.failures[name] = error.name;
    return;
  }
  const output = path.join(stage, "src", name);
  await fs.mkdir(path.dirname(output), { recursive: true });
  await fs.writeFile(output, formatted, { flag: constants.O_WRONLY | constants.O_CREAT | constants.O_EXCL });
  result.files[name] = digest(formatted);
}

try {
  for (const name of Object.keys(reference.files).sort()) {
    const parser = parsers[path.extname(name)];
    if (parser) await formatMember(name, parser);
  }
  await fs.writeFile(path.join(stage, "baseline.json"), JSON.stringify(result, null, 2));
  await fs.rename(stage, target);
} finally {
  if (path.dirname(stage) === path.resolve(home) && path.basename(stage).startsWith(".format-"))
    await fs.rm(stage, { recursive: true, force: true });
}
console.log(JSON.stringify({ formatted: Object.keys(result.files).length, failures: result.failures }));
