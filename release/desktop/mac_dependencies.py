"""Install one pinned Apple Silicon dependency. Invoked only by the native app."""
from hashlib import file_digest
import json
import os
from pathlib import Path
import platform
import re
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

# Official source packages. The macOS installer hashes are also published in
# Homebrew's r-app and basictex cask metadata. No installation runs during app startup.
PACKAGES = {
    "r": ("a678b4db1fcd71b1b1cc58edcfa4a8d36ee012a02659dde9eab9366e93571157", [
        "https://cloud.r-project.org/bin/macosx/sonoma-arm64/base/R-4.6.2-arm64.pkg",
        "https://cran.r-project.org/bin/macosx/sonoma-arm64/base/R-4.6.2-arm64.pkg",
    ]),
    "xelatex": ("19164fbfef08c30fd433f59203c8804abbbd685d3a344ef7f0ba8c1fd4157cb3", [
        "https://mirror.ctan.org/systems/mac/mactex/mactex-basictex-20260301.pkg",
        "https://mirrors.ctan.org/systems/mac/mactex/mactex-basictex-20260301.pkg",
        "https://ctan.math.illinois.edu/systems/mac/mactex/mactex-basictex-20260301.pkg",
    ]),
    "typst": ("19d77c2eb4c423f2517f585ce7876bd4fc96d9c2355985c7b1e0943c1b3c4541", [
        "https://files.pythonhosted.org/packages/34/22/36e0a357dd4cd984edd5c5dfa99cf01753a59839012b3e20edddae8e95b4/typst-0.15.2-cp39-abi3-macosx_11_0_arm64.whl",
    ]),
}


def run(*args, timeout=180, **kwargs):
    return subprocess.run(args, check=True, timeout=timeout, capture_output=True, **kwargs)


def download(directory, name):
    expected, urls = PACKAGES[name]
    deadline = monotonic() + 300
    for url in urls:
        remaining = int(deadline - monotonic())
        if remaining <= 0:
            break
        target = directory / url.split("/")[-1]
        try:
            run("/usr/bin/curl", "-q", "--fail", "--silent", "--show-error", "--location", "--proto", "=https",
                "--proto-redir", "=https", "--connect-timeout", "15", "--max-time", str(remaining),
                "--speed-limit", "1024", "--speed-time", "30", "--max-filesize", "400000000",
                "-o", target, url, timeout=remaining + 5)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            continue
        with target.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError("Package checksum mismatch")
        return target
    raise OSError("No verified distribution available")


def admin_command(pkg, digest):
    """Check the private copy again inside the administrator's transaction."""
    if not re.fullmatch("[a-f0-9]{64}", digest):
        raise ValueError("Invalid package digest")
    return "\n".join((
        "set -eu", "umask 077", "export PATH=/usr/bin:/bin:/usr/sbin:/sbin",
        'dir=$(/usr/bin/mktemp -d /private/tmp/sciauto.XXXXXXXX)',
        'file="$dir/installer.pkg"',
        "trap '/bin/rm -f \"$file\"; /bin/rmdir \"$dir\"' EXIT",
        '/bin/cp ' + shlex.quote(str(pkg)) + ' "$file"',
        'sum=$(/usr/bin/shasum -a 256 "$file")',
        '[ "${sum%% *}" = "' + digest + '" ]',
        '/usr/sbin/pkgutil --check-signature "$file" >/dev/null',
        '/usr/sbin/installer -pkg "$file" -target /',
    ))


ADMIN_PROMPT = """on run argv
    try
        do shell script (item 1 of argv) with administrator privileges
        return "installed"
    on error number -128
        return "cancelled"
    end try
end run"""


def admin_install(pkg, digest):
    status = run("/usr/bin/osascript", "-e", ADMIN_PROMPT, admin_command(pkg, digest), timeout=600,
                 text=True).stdout.strip()
    return status if status in ("installed", "cancelled") else "error"


def _target(state):
    if state != Path.home() / "Library/Application Support/SCIAuto":
        return None
    profile = json.loads((state / "setup-profile.json").read_bytes())
    if profile.get("mode") != "local-python" or profile.get("managedVenv") is not True:
        return None
    return _verified_python(state, profile)


def _verified_python(state, profile):
    root = Path(profile["venvDir"])
    if root.parent != state or root.is_symlink() or not re.fullmatch(r"venv(?:-[a-f0-9]{16})?", root.name):
        return None
    python = root / "bin/python"
    if python.parent.is_symlink() or not python.is_file() or str(python) != profile["venvPython"]:
        return None
    if not python.samefile(sys.executable) or Path(profile["basePython"]).resolve() != python.resolve():
        return None
    return python


def supported(name):
    if sys.platform != "darwin" or platform.machine() != "arm64" or name not in PACKAGES:
        return False
    return name != "r" or int(platform.mac_ver()[0].split(".")[0]) >= 14


def _perform(name, python, package):
    if name == "typst":
        run(python, "-IB", "-m", "ensurepip")
        run(python, "-IB", "-m", "pip", "--isolated", "--require-virtualenv", "--disable-pip-version-check",
            "install", "--no-index", "--no-deps", "--no-cache-dir", "--only-binary=:all:", package)
        run(python, "-IBc", "import typst; from importlib.metadata import version; "
            "raise SystemExit(version('typst') != '0.15.2')")
        return "installed"
    run("/usr/sbin/pkgutil", "--check-signature", package)
    return admin_install(package, PACKAGES[name][0])


def install(name, state):
    try:
        if not supported(name):
            return "unavailable"
        python = _target(state)
        if not python:
            return "unavailable"
        with TemporaryDirectory(prefix="sciauto-dependency-") as tmp:
            package = download(Path(tmp), name)
            if _target(state) != python:
                return "unavailable"
            return _perform(name, python, package)
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError):
        return "error"


if __name__ == "__main__":
    os.umask(0o077)
    print(install(sys.argv[1], Path(sys.argv[2])))
