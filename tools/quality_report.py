"""Collect fresh Python and Node coverage, then score only the measured production sources."""
import argparse
import configparser
import csv
import hashlib
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "tools" / "quality.coveragerc"
SUITE = ROOT / "tools" / "quality_tests.txt"


def summarize(lcov):
    def total(tag):
        counts = re.findall(rf"^{tag}:(\d+)$", lcov, re.M)
        return sum(map(int, counts)) if counts else None

    return dict(files=len(re.findall("^SF:", lcov, re.M)), lines=total("LF"), covered=total("LH"),
                branches=total("BRF"), taken=total("BRH"))


def input_hashes(root, language):
    tools = root / "tools"
    paths = [tools / "quality_report.py"]
    if language == "python":
        config = configparser.ConfigParser(interpolation=None)
        paths.extend([tools / CONFIG.name, tools / SUITE.name])
        config.read(tools / CONFIG.name, encoding="utf8")
        for source in config["run"]["source"].split():
            paths.extend((root / source).rglob("*.py"))
    else:
        paths.append(tools / "frontend_coverage.mjs")
        paths.extend(p for p in (root / "frontend").rglob("*") if p.suffix in {".js", ".mjs", ".cjs"})
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(paths) if p.is_file()}


def check_inputs(root, language, expected):
    actual = input_hashes(root, language)
    changed = sorted(name for name in expected.keys() | actual.keys() if expected.get(name) != actual.get(name))
    if changed:
        raise ValueError(f"{language} inputs changed during measurement. Rerun after saving: {', '.join(changed[:10])}")


def verify_python(lcov, data):
    fields = ("num_statements", "covered_lines", "num_branches", "covered_branches")

    def matches(record, counts):
        values = summarize(record)
        return [values[k] or 0 for k in ("lines", "covered", "branches", "taken")] == [counts[k] for k in fields]

    names = set()
    for record in lcov.split("end_of_record"):
        if not record.strip():
            continue
        name, = re.findall(r"^SF:(.+)$", record, re.M)
        if name in names or name not in data["files"] or not matches(record, data["files"][name]["summary"]):
            raise ValueError(f"Python LCOV record disagrees with coverage.json: {name}")
        names.add(name)
    if names != set(data["files"]) or not matches(lcov, data["totals"]):
        raise ValueError("Python LCOV sources or counts disagree with coverage.json")


def _stage(root, scratch, lcov):
    names = re.findall(r"^SF:(.+)$", lcov, re.M)
    if not names or len(names) != lcov.count("end_of_record"):
        raise ValueError("Missing or incomplete LCOV records")
    seen = set()
    for name in names:
        src = (root / name).resolve()
        if src in seen or not src.is_relative_to(root) or not src.is_file():
            raise ValueError(f"Unexpected or duplicate coverage source {name}")
        seen.add(src)
        target = scratch / src.relative_to(root)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, target)
    (scratch / "coverage").mkdir()
    (scratch / "coverage/lcov.info").write_text(lcov, encoding="utf8")


# This tool emits one flat EDN map per function. Reject incompatible output formats.
_ENTRY = re.compile(r'^\s*\{:name (".*?"), :namespace (".*?"), :complexity (\d+), '
                    r':coverage ([\d.eE+-]+), :crap ([\d.eE+-]+)\}', re.M)


def score(root, out, lcov):
    # Previous runs, local build caches and test code cannot affect this invocation.
    with TemporaryDirectory(prefix="sciauto-score-") as tmp:
        scratch = Path(tmp)
        _stage(root.resolve(), scratch, lcov)
        with (out / "crap.txt").open("wb") as log:
            subprocess.run(["crapper", "--use-existing-coverage"], cwd=scratch, stdout=log, check=True)
        shutil.copyfile(scratch / ".metrics/crap.edn", out / "crap.edn")
    text = (out / "crap.edn").read_text(encoding="utf8")
    rows = [dict(namespace=json.loads(ns), name=json.loads(name), complexity=int(cc),
                 coverage=float(cov), crap=float(crap)) for name, ns, cc, cov, crap in _ENTRY.findall(text)]
    if not rows or len(rows) != text.count("{:name "):
        raise ValueError("Missing CRAP values or unsupported crapper format. Inspect crap.edn")
    if not any(r["coverage"] for r in rows) and re.search(r"^LH:[1-9]", lcov, re.M):
        raise ValueError("crapper found no covered functions despite LCOV hits. Verify source mapping.")
    return sorted(rows, key=lambda row: row["crap"], reverse=True)


def run(command, out, env):
    print("Running", *command[:6], flush=True)
    with (out / "test.log").open("ab") as log:
        subprocess.run(command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)


def python_coverage(out, env):
    lib = ROOT / "artifacts/quality" / f"py{sys.version_info.major}{sys.version_info.minor}"
    if (lib / "coverage").is_dir():
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(lib), env.get("PYTHONPATH")]))
    env.update(COVERAGE_FILE=str(out / ".coverage"), COVERAGE_RCFILE=str(CONFIG))
    command = [sys.executable, "-B", "-u", "-m", "coverage"]
    tests = SUITE.read_text(encoding="utf8").split()
    run(command + ["run", "-m", "unittest", "-v", *tests], out, env)
    for fmt, filename in (("json", "coverage.json"), ("lcov", "lcov.info")):
        run(command + [fmt, "-o", str(out / filename)], out, env)
    run(command + ["html", "--skip-empty", "-d", str(out / "html")], out, env)


def collect(language, folder):
    out = folder / language
    out.mkdir()
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    path = out / "lcov.info"
    inputs = input_hashes(ROOT, language)
    (out / 'inputs.json').write_text(json.dumps(inputs, indent=2), encoding='utf8')
    if language == "python":
        python_coverage(out, env)
    else:
        run(["node", "tools/frontend_coverage.mjs", "--output", str(path)], out, env)
    check_inputs(ROOT, language, inputs)
    lcov = path.read_text(encoding="utf8")
    if language == "python":
        verify_python(lcov, json.loads((out / "coverage.json").read_bytes()))
    rows = score(ROOT, out, lcov)
    with (out / "functions.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    counts = summarize(lcov)
    stats = dict(counts, line_percent=round(100 * counts["covered"] / counts["lines"], 2),
                branch_percent=round(100 * counts["taken"] / counts["branches"], 2) if counts["branches"] else None,
                functions=len(rows), at_least_10=sum(r["crap"] >= 10 for r in rows), worst=rows[0])
    return stats, rows


def write_index(folder, summary, rows):
    template = Path(__file__).with_suffix(".html").read_text(encoding="utf8")
    data = json.dumps(dict(summary=summary, rows=rows), separators=(",", ":")).replace("<", "\\u003c")
    (folder / "index.html").write_text(template.replace("@@RESULTS@@", data), encoding="utf8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", choices=("python", "javascript"))
    parser.add_argument("--output", type=Path, help="New report directory (must not exist)")
    args = parser.parse_args()
    if not shutil.which("crapper"):
        parser.error("crapper is not available on PATH")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    folder = (args.output or ROOT / "reports/quality" / stamp).resolve()
    folder.mkdir(parents=True)
    print("Report directory", folder, flush=True)
    languages = [args.only] if args.only else ["python", "javascript"]
    summary, rows = {}, {}
    for language in languages:
        summary[language], rows[language] = collect(language, folder)
    for language in languages:
        check_inputs(ROOT, language, json.loads((folder / language / "inputs.json").read_bytes()))
    write_index(folder, summary, rows)
    report = json.dumps(summary, ensure_ascii=False, indent=2)
    (folder / "summary.json").write_text(report, encoding="utf8")
    print(report)


if __name__ == "__main__":
    main()
