"""Exercise the packaged installer under its own interpreter on a disposable Actions Mac."""
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import platform
import subprocess
import sys


def run_hosted(home):
    if (os.environ.get("SCIAUTO_RUNNER") != "github-hosted" or os.environ.get("GITHUB_ACTIONS") != "true"
            or sys.platform != "darwin" or platform.machine() != "arm64"):
        raise RuntimeError("Requires a GitHub-hosted Apple Silicon runner")
    resources = home / "Applications/SCIAuto.app/Contents/Resources"
    if not home.is_relative_to(Path(os.environ["RUNNER_TEMP"]).resolve()) or not Path(sys.executable).samefile(
            resources / "python/bin/python3"):
        raise RuntimeError("Expected the isolated installed application")
    spec = spec_from_file_location("mac_deps", resources / "mac_dependencies.py")
    deps = module_from_spec(spec)
    spec.loader.exec_module(deps)
    subprocess.run(["/usr/bin/osacompile", "-o", home / "admin-prompt.scpt", "-e", deps.ADMIN_PROMPT],
                   check=True, timeout=30)
    # macOS authorization sheets require a human. Substitute only the prompt
    # and run the identical checked installer transaction in the ephemeral VM.
    def approve(pkg, digest):
        subprocess.run(["/usr/bin/sudo", "-n", "/bin/sh", "-c", deps.admin_command(pkg, digest)],
                       check=True, timeout=480)
        return "installed"

    deps.admin_install = approve
    state = home / "Library/Application Support/SCIAuto"
    for tool in ("r", "xelatex", "typst"):
        status = deps.install(tool, state)
        print("Packaged installer", tool, status, flush=True)
        if status != "installed":
            raise RuntimeError(f"Failed to install {tool}")
    receipt = {name: lock[0] for name, lock in deps.PACKAGES.items()}
    (home / "dependency-report.json").write_text(json.dumps(receipt))


if __name__ == "__main__":
    run_hosted(Path.home().resolve())
