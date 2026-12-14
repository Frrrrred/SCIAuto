import { promises as fs } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { SourceTextModule } from "node:vm";

const home = process.argv[2] || fileURLToPath(new URL("../../../work/sciauto-renderer-1.1.5/", import.meta.url));
const baseline = JSON.parse(await fs.readFile(path.join(home, "baseline.json"), "utf8"));
const files = Object.keys(baseline.files).filter(name => /\.m?js$/.test(name));
const modules = {};
let edges = 0;
for (const name of files) {
  const text = await fs.readFile(path.join(home, "views", "src", name), "utf8");
  const parsed = new SourceTextModule(text, { identifier: name });
  const imports = parsed.moduleRequests.map(request => request.specifier);
  for (const specifier of imports) {
    if (!specifier.startsWith(".")) continue;
    const target = path.posix.join(path.posix.dirname(name), specifier);
    if (!Object.hasOwn(baseline.files, target)) throw new Error(name + " imports missing " + target);
  }
  modules[name] = imports;
  edges += imports.length;
}
await fs.writeFile(path.join(home, "module-index.json"), JSON.stringify(modules, null, 2));
console.log(JSON.stringify({ modules: files.length, staticImports: edges }));
