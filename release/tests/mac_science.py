"""Opt-in R, XeLaTeX and Typst checks on a disposable GitHub-hosted Mac."""
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
from tempfile import TemporaryDirectory

from release.tests.mac_install import require, rpc, run

# Official source packages. The macOS installer hashes are also published in
# Homebrew's r-app and basictex cask metadata. No installation runs during app startup.
PACKAGES = {
    "R": ("a678b4db1fcd71b1b1cc58edcfa4a8d36ee012a02659dde9eab9366e93571157", [
        "https://cloud.r-project.org/bin/macosx/sonoma-arm64/base/R-4.6.2-arm64.pkg",
        "https://cran.r-project.org/bin/macosx/sonoma-arm64/base/R-4.6.2-arm64.pkg",
    ]),
    "BasicTeX": ("19164fbfef08c30fd433f59203c8804abbbd685d3a344ef7f0ba8c1fd4157cb3", [
        "https://mirror.ctan.org/systems/mac/mactex/mactex-basictex-20260301.pkg",
        "https://mirrors.ctan.org/systems/mac/mactex/mactex-basictex-20260301.pkg",
        "https://ctan.math.illinois.edu/systems/mac/mactex/mactex-basictex-20260301.pkg",
    ]),
    "typst": ("19d77c2eb4c423f2517f585ce7876bd4fc96d9c2355985c7b1e0943c1b3c4541", [
        "https://files.pythonhosted.org/packages/34/22/36e0a357dd4cd984edd5c5dfa99cf01753a59839012b3e20edddae8e95b4/typst-0.15.2-cp39-abi3-macosx_11_0_arm64.whl",
    ]),
}


def download(directory, name):
    expected, urls = PACKAGES[name]
    for url in urls:
        target = directory / url.split("/")[-1]
        try:
            run("curl", "--fail", "--silent", "--show-error", "--location", "--proto", "=https",
                "--proto-redir", "=https", "--connect-timeout", "15", "--max-time", "140", "-o", target, url)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            continue
        with target.open("rb") as stream:
            require(file_digest(stream, "sha256").hexdigest() == expected, f"{name} checksum failed")
        print(f"Checked {target.name} SHA-256 {expected}", flush=True)
        return target
    raise RuntimeError(f"No verified package available for {name}")


def recheck(url, project):
    doctor = rpc(url, "lab-resources", {"project": project, "op": "r16-doctor", "args": {"refresh": True}})
    require(doctor["platform"] == "darwin" and not doctor["containerMode"], "Expected the local Mac")
    return {row["id"]: row for row in doctor["checks"]}


def install_typst(home, env, name):
    js = ("import {macTypstCommand} from './frontend/ui/mac-typst.js';"
          "process.stdout.write(macTypstCommand(process.argv[1]))")
    command = run("node", "--input-type=module", "-e", js, name, capture_output=True, text=True).stdout
    # Exercise the card's command in the default Mac shell. Ask pip for the
    # download receipt so we can check the published ARM64 wheel before use.
    require(command.count(" install ") == 1, "Unexpected Typst setup command")
    audited = command.replace(" install ", " install --report typst-receipt.json ")
    run("/bin/zsh", "-f", "-c", audited, cwd=home, env=env)
    package, = json.loads((home / "typst-receipt.json").read_bytes())["install"]
    info = package["download_info"]
    digest, sources = PACKAGES["typst"]
    require(info["url"] in sources and info["archive_info"]["hashes"]["sha256"] == digest,
            "Unexpected Typst package source or checksum")
    print(f"Checked settings command and Typst SHA-256 {digest}", flush=True)


def test_tools(home, state, env, dist, url, project):
    require(os.environ.get("GITHUB_ACTIONS") == "true" and
            os.environ.get("SCIAUTO_RUNNER") == "github-hosted" and
            sys.platform == "darwin" and platform.machine() == "arm64", "Disposable Mac runner required")
    runner = Path(os.environ["RUNNER_TEMP"]).resolve()
    require(home.is_relative_to(runner) and state.is_relative_to(home), "Invalid science test location")
    python = Path(json.loads((state / "setup-profile.json").read_bytes())["venvPython"])
    require(python.parent.parent.resolve().is_relative_to(state), "Expected private app venv")
    before = recheck(url, project)
    typst = next(row for row in before["tex_typst"]["components"] if row["id"] == "typst")
    require(typst.get("macVenv") == python.parent.parent.name, "Incorrect or missing Mac Typst target")
    for name in ("R", "BasicTeX"):
        pkg = download(home, name)
        run("pkgutil", "--check-signature", pkg)
        run("sudo", "-n", "/usr/sbin/installer", "-pkg", pkg, "-target", "/")
    install_typst(home, env, typst["macVenv"])
    after = recheck(url, project)
    require(all(after[key]["status"] == "ok" for key in ("python", "r", "tex_typst")),
            "The running workbench did not detect the installed tools")
    # R rejects spaces in R_TempDir. Keep the app, venv and output paths
    # non-ASCII and space-containing, just like a real Application Support path.
    with TemporaryDirectory(prefix="sciauto-r-", dir=runner) as tmp:
        run(python, "-IB", Path(__file__).with_name("mac_samples.py"), cwd=home, env=dict(env, TMPDIR=tmp))
    receipt = json.loads((home / "result.json").read_bytes())
    receipt["typstSettingsCommand"] = True
    receipt["liveRefresh"] = {key: [before[key]["status"], after[key]["status"]] for key in ("r", "tex_typst")}
    receipt["dependencies"] = {name: data[0] for name, data in PACKAGES.items()}
    for name in ("typst.pdf", "xelatex.pdf"):
        pdf = (home / name).read_bytes()
        receipt[name] = sha256(pdf).hexdigest()
        (dist / name).write_bytes(pdf)
    (dist / "science-test.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt), flush=True)
