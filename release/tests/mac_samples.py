"""Run in the installed app's private interpreter, outside the source tree."""
from importlib.metadata import version
import json
import os
from pathlib import Path
import subprocess

from pypdf import PdfReader
import typst
from workbench.process_monitor import doctor_check
from workbench.runtime_paths import extend_typesetter_path, find_tool


def sample():
    doctor = doctor_check(refresh=True)
    tools = {row["id"]: row for row in doctor["checks"]}
    for name in ("python", "r", "tex_typst"):
        if tools[name]["status"] != "ok":
            raise RuntimeError(f"SCIAuto could not re-detect {name}: {tools[name]['detail']}")
    code = ('x <- 1:4; y <- 2 * x + 3; fit <- lm(y ~ x); '
            'stopifnot(max(abs(coef(fit) - c(3, 2))) < 1e-10); '
            'cat(R.version.string, "\\n", R.version$arch, "\\n", round(coef(fit)), sep=" ")')
    model = subprocess.check_output([find_tool("Rscript"), "--vanilla", "-e", code],
                                    timeout=30, text=True).strip().splitlines()
    if model[-1].strip() != "3 2" or model[1].strip() not in {"arm64", "aarch64"}:
        raise RuntimeError("Unexpected R architecture or regression coefficients")
    intercept, slope = map(int, model[-1].split())
    result = f"SCIAuto regression with intercept {intercept} and slope {slope}"
    tex_env = os.environ.copy()
    extend_typesetter_path(tex_env)
    tex = Path("xelatex.tex")
    tex.write_text(r"\documentclass{article}\begin{document}" + result + r"\end{document}", encoding="ascii")
    subprocess.run([find_tool("xelatex"), "-halt-on-error", "-no-shell-escape", "-interaction=nonstopmode",
                    tex.name], check=True, timeout=45, env=tex_env)
    Path("typst.pdf").write_bytes(typst.compile(result.encode("ascii")))
    for name in ("typst.pdf", "xelatex.pdf"):
        pages = PdfReader(name).pages
        if len(pages) != 1 or result not in " ".join(pages[0].extract_text().split()):
            raise RuntimeError("Missing regression result in " + name)
    receipt = {"r": model[0].strip(), "architecture": model[1].strip(), "coefficients": [intercept, slope],
               "typst": version("typst"), "xeLaTeX": tools["tex_typst"]["components"][0]["detail"],
               "detectedByWorkbench": True, "pdfReadback": True}
    Path("result.json").write_text(json.dumps(receipt), encoding="utf8")


if __name__ == "__main__":
    sample()
