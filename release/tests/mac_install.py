"""Validate a downloaded DMG on a real Apple Silicon runner without touching the user's library."""
from contextlib import contextmanager
from hashlib import file_digest
import json
import os
from pathlib import Path
import platform
import plistlib
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import Request

from release.smoke_installed import HTTP, project_roundtrip


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def run(*args, **options):
    return subprocess.run(args, check=True, timeout=180, **options)


def install(dmg, mount, applications):
    run("hdiutil", "verify", dmg, stdout=subprocess.DEVNULL)
    run("hdiutil", "attach", dmg, "-readonly", "-nobrowse", "-mountpoint", mount)
    try:
        require((mount / "Applications").readlink() == Path("/Applications"), "Missing Applications shortcut")
        app = applications / "SCIAuto.app"
        run("ditto", mount / "SCIAuto.app", app)
    finally:
        run("hdiutil", "detach", mount)
    run("codesign", "--verify", "--strict", app)
    return app / "Contents"


def fixture_env(home, state):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = str(sock.getsockname()[1])
    # The hosted runner has development tools installed; exclude their Python from the launcher.
    return dict(HOME=str(home), TMPDIR=str(home) + "/", PATH="/usr/bin:/bin:/usr/sbin:/sbin",
                LANG="en_US.UTF-8", SCIAUTO_DESKTOP_STATE=str(state), SCIAUTO_WEB_PORT=port,
                SCIAUTO_BUILD_CACHE=str(home / "cache"), SCIAUTO_RENDERER_DIR=str(home / "obsolete"),
                PIP_NO_INDEX="1")


@contextmanager
def workbench(launcher, env, state):
    try:
        run(launcher, "--check", env=env, cwd=state.parent, stdout=subprocess.DEVNULL)
        url = (state / "browser-url").read_text().strip()
        parsed = urlsplit(url)
        require(parsed.hostname == "127.0.0.1" and parsed.fragment and
                parsed.port == int(env["SCIAUTO_WEB_PORT"]), "Invalid private workbench address")
        yield url
    finally:
        run(launcher, "--quiet", "--stop", env=env, cwd=state.parent)
        require(not (state / "browser-url").exists() and not (state / "local-server.json").exists(),
                "Shutdown left an active service record")


def rpc(url, action, payload):
    parsed = urlsplit(url)
    origin = f"http://127.0.0.1:{parsed.port}"
    request = Request(origin + "/local/" + action, json.dumps(payload).encode(), {"Origin": origin,
                      "Authorization": "Bearer " + parsed.fragment, "Content-Type": "application/json"})
    with HTTP.open(request, timeout=30) as response:
        return json.load(response)


def check_project(url, project):
    projects = rpc(url, "projects", {})
    require(any(row["id"] == project for row in projects), "Project not found after reinstall")


def check_profile(state, resources, env, commit):
    profile = json.loads((state / "setup-profile.json").read_bytes())
    base = Path(profile["basePython"]).resolve()
    require(base.is_relative_to(resources.resolve() / "python"), "Used an external Python")
    require(profile["applicationCommit"] == commit, "Unexpected build identity")
    for field in ("venvDir", "projectsDir"):
        require(Path(profile[field]).resolve().is_relative_to(state.resolve()), "Data outside app state")
    probe = "import platform,pypdf,sqlite3,tzdata;print(platform.machine(),pypdf.__version__,tzdata.__version__)"
    result = run(profile["venvPython"], "-IBc", probe, cwd=state, env=env, capture_output=True, text=True)
    require(result.stdout.strip() == "arm64 5.9.0 2026.6", "Bundled desktop tools unavailable")


def verify_relocation(home, contents, env, project, state, commit):
    # Leave the original application present. Its Python must not be selected
    # when a different copy opens the same local project.
    other = home / "另一份 SCIAuto.app"
    run("ditto", contents.parent, other)
    resources = other / "Contents/Resources"
    with workbench(resources / "launch.sh", env, state) as url:
        check_profile(state, resources, env, commit)
        check_project(url, project)
    run("codesign", "--verify", "--strict", other)


def diagnostic_tail(state):
    for name in ("startup.log", "workbench.log"):
        path = state / name
        if path.is_file():
            for line in path.read_text(errors="replace").splitlines()[-22:]:
                if not any(mark in line for mark in ("http", "Traceback", "{", "#")):
                    print(line[:240], file=sys.stderr)


def check_cc_switch(home, state, env, dist):
    python = Path(json.loads((state / "setup-profile.json").read_bytes())["venvPython"])
    run(python, "-IB", Path(__file__).with_name("mac_cc.py"), cwd=home, env=env)
    report = home / "cc-switch-test.json"
    result = json.loads(report.read_bytes())
    require(result["mock"] and result["externalRequests"] == 0 and result["streamed"]
            and result["restored"] and result["noReplay"], "Incomplete offline CC Switch exercise")
    require(result["aggregateApps"] == ["agy", "claude", "claude-desktop", "codex"] and result["syncedModels"] == 4,
            "Unexpected CC Switch aggregate catalogue")
    shutil.copyfile(report, dist / report.name)


def check_install_click(exe, home, dist):
    # Exercise the actual app, NSAlert and CLI against an empty user profile.
    # R and XeLaTeX are now present on the VM. Typst must be installed per user.
    root = home / "tool-ui"
    state = root / "Library/Application Support/SCIAuto"
    state.parent.mkdir(parents=True)
    env = fixture_env(root, state)
    env.update({key: os.environ[key] for key in ("GITHUB_ACTIONS", "SCIAUTO_RUNNER", "RUNNER_TEMP")})
    env["SCIAUTO_VERIFY_TYPST"] = "1"
    result = run(exe, "--mac-smoke", cwd=root, env=env, text=True, stdout=subprocess.PIPE)
    require("native approval and 2/2 typesetters ready" in result.stdout, "Native installation was not verified")
    require(not (state / "local-server.json").exists(), "Second GUI did not stop")
    shutil.copyfile(state / "mac-tools-ready.png", dist / "mac-tools-ready.png")
    print("Confirmed native Typst installation and live WebKit refresh", flush=True)


def verify(dmg, home, commit):
    apps = home / "Applications"
    apps.mkdir()
    state = home / "Library/Application Support/SCIAuto"
    state.parent.mkdir(parents=True)
    env = fixture_env(home, state)
    contents = install(dmg, home / "mounted", apps)
    resources = contents / "Resources"
    exe = contents / "MacOS/SCIAuto"
    meta = plistlib.loads((contents / "Info.plist").read_bytes())
    require(meta["CFBundleShortVersionString"] == "1.0.0", "Incorrect version")
    require(run("lipo", "-archs", exe, capture_output=True, text=True).stdout.strip() == "arm64",
            "Incorrect native architecture")
    print("Mounted DMG, copied to Applications, detached and verified arm64 app", flush=True)
    try:
        native = run(exe, "--mac-smoke", cwd=home, env=env, text=True, stdout=subprocess.PIPE)
        require("SCIAUTO_MAC_UI_OK" in native.stdout.splitlines(), "WebKit did not render the workbench")
        require(not (state / "local-server.json").exists(), "App did not stop service on exit")
        check_profile(state, resources, env, commit)
        require("Verified Typst click" in native.stdout, "Missing WebKit installation button test")
        for name in ("mac-workbench.png", "mac-environment.png", "mac-tools.png"):
            capture = state / name
            require(capture.is_file() and capture.stat().st_size > 12000, f"Missing {name}")
            shutil.copyfile(capture, dmg.parent / name)
        print("Native WebKit, authenticated RPC, bundled Python and shutdown passed", flush=True)
        with workbench(resources / "launch.sh", env, state) as url:
            project = project_roundtrip(url)
        verify_relocation(home, contents, env, project, state, commit)
        # Replace only this temporary copy of the app. The user library must be retained.
        contents.parent.rename(home / "first copy.app")
        install(dmg, home / "mounted", apps)
        with workbench(resources / "launch.sh", env, state) as url:
            check_profile(state, resources, env, commit)
            check_project(url, project)
        run("codesign", "--verify", "--strict", contents.parent)
        print("Project and conversation created, project recovered after reinstall", flush=True)
        check_cc_switch(home, state, env, dmg.parent)
        if os.environ.get("SCIAUTO_TEST_MAC_TOOLS") == "true":
            from release.tests.mac_science import test_tools
            with workbench(resources / "launch.sh", env, state) as url:
                test_tools(home, state, env, dmg.parent, url, project)
                check_project(url, project)
            check_install_click(exe, home, dmg.parent)
            run("codesign", "--verify", "--strict", "--verbose=2", contents.parent)
    except Exception:
        diagnostic_tail(state)
        raise
    return dict(macOS=platform.mac_ver()[0], architecture=platform.machine(), commit=commit,
                nativeWindow=True, embeddedPython=True, packageIndexDisabled=True, projectAfterReinstall=True,
                environmentPage=True, relocation=True, nativeInstallClickCancelled=True, ccSwitch="offline-mock",
                scienceSamples=os.environ.get("SCIAUTO_TEST_MAC_TOOLS") == "true")


def check_distribution(image, sha, *, signed):
    record = image.parent / "notarization.json"
    if not signed:
        require(not record.exists(), "Unexpected signing receipt on a preview")
        return "preview"
    evidence = json.loads(record.read_bytes())
    require(evidence.get("status") == "Accepted" and evidence.get("sha256") == sha, "Invalid Apple receipt")
    require(evidence.get("nestedMachO", 0) > 0, "Missing runtime verification")
    for key in ("stapled", "dmgGatekeeper", "appGatekeeper"):
        require(evidence.get(key) is True, "Missing " + key)
    run("xcrun", "stapler", "validate", image)
    run("spctl", "--assess", "--type", "open", "--context", "context:primary-signature", image)
    return "notarized"


def main(dist, commit):
    require(sys.platform == "darwin" and platform.machine() == "arm64", "Apple Silicon required")
    image, = dist.glob("*.dmg")
    with image.open("rb") as stream:
        sha = file_digest(stream, "sha256").hexdigest()
    require((dist / "SHA256SUMS").read_text().strip() == f"{sha}  {image.name}", "DMG hash mismatch")
    distribution = check_distribution(image, sha, signed=os.environ.get("SCIAUTO_EXPECT_NOTARIZED") == "1")
    with TemporaryDirectory(prefix="SCIAuto 验收 ", dir=os.environ.get("RUNNER_TEMP")) as temp:
        receipt = verify(image, Path(temp).resolve(), commit)
    receipt["sha256"] = sha
    receipt["distribution"] = distribution
    receipt["nativeTypstInstalled"] = receipt["scienceSamples"]
    (dist / "macOS-test.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt))


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), sys.argv[2])
