"""Package a lightweight platform runtime supporting local Python venv and local Docker self-build."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile

if __package__:
    from . import mac_signing, runtime_payload
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import mac_signing
    import runtime_payload

HERE = Path(__file__).resolve().parent


def _paired_launcher(runtime: Path, manifest: dict, setup: bytes) -> bytes:
    if "unixLauncherSHA256" in manifest:
        launcher = (runtime / "launch.sh").read_bytes()
        if hashlib.sha256(launcher).hexdigest() != manifest["unixLauncherSHA256"]:
            raise ValueError("launch.sh differs from the runtime manifest")
    else:
        # Older bundles supplied only local_setup.py. Never silently pair an old
        # CLI with a new launch script that depends on additional subcommands.
        if setup.replace(b"\r\n", b"\n") != (HERE / "local_setup.py").read_bytes().replace(b"\r\n", b"\n"):
            raise ValueError("Unpaired local_setup.py version. Rebuild the slim runtime before packaging.")
        launcher = (HERE / "launch.sh").read_bytes().replace(b"\r\n", b"\n")
    return launcher


def stage(runtime: Path, dest: Path, arch: str) -> str:
    manifest = json.loads((runtime / "components.json").read_bytes())
    if manifest["platform"] != "linux/" + arch:
        raise ValueError("Runtime architecture differs")
    if manifest.get("installerMode") == "local-self-configuring":
        files = runtime_payload.slim_payload(runtime, manifest, windows=False)
        files["launch.sh"] = _paired_launcher(runtime, manifest, files["local_setup.py"])
        runtime_payload.materialize(dest, files)
    else:
        core_files = [
            "runtime.tsv",
            "compose.json",
            "components.json",
            "LICENSE",
            "THIRD_PARTY_NOTICES.md",
            "third_party/hacl/CPython-LICENSE",
            *[x["archive"] for x in manifest["images"].values()],
        ]

        for file in core_files:
            dst = dest / file
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(runtime / file, dst)
        (dest / "launch.sh").write_bytes((HERE / "launch.sh").read_bytes().replace(b"\r\n", b"\n"))

    (dest / "architecture").write_text(arch + "\n", "ascii")
    (dest / "launch.sh").chmod(0o755)
    return manifest["version"]


def debian_copyright(runtime: Path) -> str:
    mit = (runtime / "LICENSE").read_text("utf8").strip().splitlines()
    indented = "\n".join(" " + line if line else " ." for line in mit)
    manifest_path = runtime / "components.json"
    is_slim = False
    if manifest_path.is_file():
        is_slim = json.loads(manifest_path.read_bytes()).get("installerMode") == "local-self-configuring"

    payload_stanza = (
        "Files: opt/sciauto/*.whl opt/sciauto/docker-recipe/*\n"
        "Copyright: 2026 SCIAuto contributors\n"
        "License: MIT\n"
        " Comment: Bundled SCIAuto pure-Python runtime wheel and local container build recipes;\n"
        "  upstream dependency notices for optional local builds are documented in\n"
        "  /opt/sciauto/THIRD_PARTY_NOTICES.md and THIRD_PARTY_SOURCES.json on the release page.\n\n"
        if is_slim
        else "Files: opt/sciauto/*.oci.tar\n"
        "Copyright: SCIAuto contributors, Debian Project, and respective upstream authors\n"
        "License: Mixed-Container-Aggregate\n"
        " Comment: Pre-built isolated OCI container images; see /opt/sciauto/THIRD_PARTY_NOTICES.md,\n"
        "  THIRD_PARTY_SOURCES.json on the release page, and /usr/share/doc/*/copyright inside each image.\n\n"
    )

    return (
        "Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/\n"
        "Upstream-Name: sciauto\n"
        "Source: https://github.com/Frrrrred/SCIAuto\n\n"
        "Files: *\n"
        "Copyright: 2026 SCIAuto contributors\n"
        "License: MIT\n\n"
        "Files: opt/sciauto/third_party/hacl/*\n"
        "Copyright: Python Software Foundation and HACL* contributors\n"
        "License: PSF-2.0-and-Apache-2.0-or-MIT\n"
        " Comment: Full text installed at /opt/sciauto/third_party/hacl/CPython-LICENSE.\n\n"
        f"{payload_stanza}"
        "License: MIT\n"
        f"{indented}\n"
    )


def linux(runtime: Path, out: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "pkg"
        version = stage(runtime, root / "opt/sciauto", "amd64")
        installed_kib = max(1, sum(p.stat().st_size for p in root.rglob("*") if p.is_file()) // 1024)
        files = {
            "usr/bin/sciauto": '#!/bin/sh\nexec /opt/sciauto/launch.sh "$@"\n',
            "usr/share/doc/sciauto/copyright": debian_copyright(runtime),
            "usr/share/applications/sciauto.desktop": (
                "[Desktop Entry]\n"
                "Type=Application\n"
                "Version=1.0\n"
                "Name=SCIAuto\n"
                "Comment=Local scientific research workbench\n"
                "Exec=/usr/bin/sciauto\n"
                "Terminal=false\n"
                "Categories=Science;Education;\n"
                "Actions=Configure;Stop;\n\n"
                "[Desktop Action Configure]\n"
                "Name=Configure SCIAuto Environment\n"
                "Name[zh_CN]=配置 SCIAuto 本地环境\n"
                "Exec=/usr/bin/sciauto --configure\n\n"
                "[Desktop Action Stop]\n"
                "Name=Stop SCIAuto\n"
                "Name[zh_CN]=停止 SCIAuto\n"
                "Exec=/usr/bin/sciauto --stop\n"
            ),
            "DEBIAN/control": (
                f"Package: sciauto\n"
                f"Version: {version}\n"
                "Section: science\n"
                "Priority: optional\n"
                "Architecture: amd64\n"
                "Maintainer: SCIAuto contributors <Frrrrred@users.noreply.github.com>\n"
                f"Installed-Size: {installed_kib}\n"
                "Depends: xdg-utils\n"
                "Recommends: python3 (>= 3.11) | docker.io\n"
                "Description: Local scientific research workbench\n"
                " Includes a lightweight launcher, bundled runtime wheel, and cloud-independent\n"
                " local Python / local Docker setup wizard.\n"
            ),
        }
        for name, body in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, "utf8")
        for path in root.rglob("*"):
            if path.is_dir():
                path.chmod(0o755)
            else:
                path.chmod(0o755 if path.name in ("launch.sh", "sciauto") else 0o644)
        subprocess.run(
            ["dpkg-deb", "--root-owner-group", "-Zxz", "--build", str(root), str(out / ("sciauto_" + version + "_amd64.deb"))],
            check=True,
        )


def _mac_icon(resources: Path, temp: Path) -> None:
    """Use the same embedded PNG artwork as the desktop and the web app."""
    import struct

    ico = (HERE.parent / "SCIAutoTray.ico").read_bytes()
    count = struct.unpack_from("<H", ico, 4)[0]
    size, offset = struct.unpack_from("<II", ico, 6 + 16 * (count - 1) + 8)
    artwork = temp / "SCIAuto.png"
    artwork.write_bytes(ico[offset:offset + size])
    icons = temp / "SCIAuto.iconset"
    icons.mkdir()
    for points in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            suffix = "@2x" if scale == 2 else ""
            target = icons / f"icon_{points}x{points}{suffix}.png"
            subprocess.run(["sips", "-Z", str(points * scale), artwork, "--out", target],
                           stdout=subprocess.DEVNULL, check=True)
    subprocess.run(["iconutil", "-c", "icns", icons, "-o", resources / "SCIAuto.icns"], check=True)


def _stage_mac_python(python_dir: Path, dest: Path, sign=None) -> int:
    if not (python_dir / "bin/python3").is_file():
        raise ValueError("Missing macOS Python executable")
    shutil.copytree(python_dir, dest, symlinks=True)
    count = mac_signing.sign_python(dest, sign)
    # A child started by ensurepip can lose the launcher's -B flag. Prevent
    # bytecode caches in signed resources even when the user owns the app.
    # The per-user virtual environment remains writable. Never follow symlinks.
    for directory, _, _ in os.walk(dest, followlinks=False):
        path = Path(directory)
        path.chmod(path.stat().st_mode & 0o555)
    return count


def mac(runtime: Path, out: Path, sign: mac_signing.Distribution | None, *, python_dir: Path | None = None) -> None:
    if sys.platform != "darwin" or os.uname().machine != "arm64":
        raise SystemExit("Build the macOS disk image on an Apple Silicon Mac.")
    with tempfile.TemporaryDirectory() as tmp:
        staging = Path(tmp) / "image"
        app = staging / "SCIAuto.app"
        contents = app / "Contents"
        version = stage(runtime, contents / "Resources", "arm64")
        exe = contents / "MacOS/SCIAuto"
        exe.parent.mkdir(parents=True, exist_ok=True)
        resources = contents / "Resources"
        shutil.copyfile(HERE / "mac_dependencies.py", resources / "mac_dependencies.py")
        count = _stage_mac_python(python_dir, resources / "python", sign) if python_dir else 0
        print(f"Signed and verified {count} Mach-O files in the embedded runtime", flush=True)
        _mac_icon(resources, Path(tmp))
        subprocess.run(["xcrun", "swiftc", "-swift-version", "5", "-O", "-target", "arm64-apple-macos13.0",
                        "-framework", "Cocoa", "-framework", "WebKit", HERE / "macos/SCIAuto.swift",
                        "-o", exe], check=True)
        with (contents / "Info.plist").open("wb") as f:
            plistlib.dump(
                dict(
                    CFBundleIdentifier="io.github.frrrrred.sciauto.desktop",
                    CFBundleName="SCIAuto",
                    CFBundleDisplayName="SCIAuto",
                    CFBundleExecutable="SCIAuto",
                    CFBundleIconFile="SCIAuto.icns",
                    CFBundleDevelopmentRegion="zh-Hans",
                    NSHighResolutionCapable=True,
                    NSAppTransportSecurity={"NSAllowsLocalNetworking": True},
                    CFBundlePackageType="APPL",
                    CFBundleShortVersionString=version,
                    CFBundleVersion=version,
                    LSMinimumSystemVersion="13.0",
                ),
                f,
            )
        mac_signing.sign_app(app, sign)
        (staging / "Applications").symlink_to("/Applications")
        dmg = Path(tmp) / ("SCIAuto-" + version + "-macos-arm64.dmg")
        subprocess.run(
            ["hdiutil", "create", "-fs", "HFS+", "-format", "UDZO", "-volname", "SCIAuto", "-srcfolder", str(staging), str(dmg)],
            check=True,
        )
        receipt = mac_signing.finish_image(dmg, app, sign)
        subprocess.run(["hdiutil", "verify", str(dmg)], check=True)
        if receipt:
            receipt["nestedMachO"] = count
            (out / "notarization.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        shutil.copyfile(dmg, out / dmg.name)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("target", choices=["linux", "mac"])
    p.add_argument("--runtime", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--sign")
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    if a.target == "linux":
        linux(a.runtime, a.out)
    else:
        mac(a.runtime, a.out, mac_signing.configuration(a.sign))
