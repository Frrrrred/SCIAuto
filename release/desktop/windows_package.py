"""Produce a lightweight per-user MSI and Windows setup executable without bundled OCI archives."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess as sp
import sys
import tempfile
import uuid
import zipfile

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from release.desktop import build_slim_runtime, local_setup, runtime_payload

HERE = Path(__file__).resolve().parent
FAMILY = uuid.UUID("07e68a26-09eb-4f98-9a5c-f52a23c622ec")
# Client-only payload from v1.0.0-r3. The upstream file list and hashes still apply.
CLIENT_BUNDLE_SHA256 = "9f76cf29a3736b5b4b7d5dc428193221270e8d710422c104fa47b3c17e74985b"


def guid(s: str) -> str:
    return "{" + str(uuid.uuid5(FAMILY, s)).upper() + "}"


def loopback_dependencies() -> list[str]:
    """Both native entry points carry the same policy. No script is loaded from disk at runtime."""
    return [
        "/resource:" + str(HERE / "python-windows-x64.json") + ",SCIAuto.Python",
        "/resource:" + str(HERE / "LoopbackPolicy.ps1") + ",SCIAuto.Loopback.ps1",
        "/resource:" + str(HERE / "Dockerfile.hindsight") + ",SCIAuto.MemoryRecipe",
        *(str(HERE / f"Loopback{part}.cs") for part in ("Probe", "Docker", "Memory", "Repair", "Runtime", "Dialog")),
    ]


def docker_update_dependencies() -> list[str]:
    return [
        "/resource:" + str(HERE / "DockerActivity.py") + ",SCIAuto.DockerActivity.py",
        *(str(HERE / f"{name}.cs") for name in (
            "DockerEngine", "DockerUpdate", "DockerInventory", "DockerUpdateSnapshot")),
    ]


def desktop_dependencies() -> list[str]:
    return [
        *loopback_dependencies(),
        *docker_update_dependencies(),
        "/reference:System.IO.Compression.dll",
        "/reference:System.IO.Compression.FileSystem.dll",
        str(HERE / "ManagedPython.cs"),
        str(HERE / "ScienceComponents.cs"),
        str(HERE / "DesktopRevision.cs"),
        str(HERE / "UpdateIdentity.cs"),
        str(HERE / "OfficialUpdate.cs"),
        str(HERE / "SignedProgram.cs"),
        str(HERE / "GitHubReleaseCli.cs"),
        str(HERE / "UpdateHandoff.cs"),
        str(HERE / "DesktopUpdate.cs"),
        str(HERE / "ProvisionPins.cs"),
        str(HERE / "Provision.cs"),
        str(HERE / "Trial.cs"),
    ]


def bootstrap_dependencies() -> list[str]:
    return loopback_dependencies() + docker_update_dependencies() + [
        "/reference:System.IO.Compression.dll",
        "/reference:System.IO.Compression.FileSystem.dll",
    ] + [
        str(HERE / name) for name in ("PortablePayload.cs", "UserInstall.cs", "UserRegistration.cs", "LegacyMigration.cs",
                                      "UninstallPlan.cs", "UninstallTransaction.cs", "UninstallInventory.cs",
                                      "UninstallDialog.cs", "MaintenanceGroup.cs", "MaintenanceScan.cs",
                                      "MaintenanceReport.cs", "RetiredEnvironment.cs", "RetiredPackages.cs",
                                      "InstallRepair.cs", "RepairDialog.cs", "LegacyInventory.cs",
                                      "DesktopRevision.cs", "UpdateIdentity.cs", "UpdateHandoff.cs", "InstallerUpdate.cs",
                                      "InstallerDockerUpdate.cs",
                                      "ProvisionPins.cs", "ManagedPython.cs", "MigrationBridge.cs", "MaintenanceCenter.cs")
    ]


def portable_index(msi: Path, cabinet, payload: dict[str, Path]) -> Path:
    """Pin the package and the exact mapping of cabinet file IDs to portable paths."""
    logical = {Path(source).resolve(): name for source, name in cabinet.files}
    if len(logical) != len(payload) or len(set(logical.values())) != len(payload):
        raise ValueError("Portable files and installer cabinet differ")
    with msi.open("rb") as stream:
        rows = [hashlib.file_digest(stream, "sha256").hexdigest()]
    rows.extend(logical[path.resolve()] + "\t" + relative for relative, path in payload.items())
    index = msi.with_name("portable.index")
    index.write_text("\n".join(rows) + "\n", encoding="utf8")
    return index


def python_payload(archive: Path | None) -> list[Path]:
    """Opt in with a locally supplied, unmodified PythonCore archive. Builds never download."""
    if archive is None:
        return []
    spec = json.loads((HERE / "python-windows-x64.json").read_bytes())
    expected = f"python-{spec['version']}-amd64.zip"
    if archive.name != expected:
        raise ValueError(f"Expected {expected}")
    with archive.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != spec["sha256"]:
            raise ValueError("Python archive SHA256 mismatch")
    return [archive]


def openssh_payload(archive: Path | None, work: Path) -> list[Path]:
    """Keep the client, fingerprint reader, crypto DLL and notices. Never include the SSH service."""
    if archive is None:
        return []
    if not __package__:
        sys.path.insert(0, str(HERE.parents[1]))
    from frontend import windows_ssh_client as client

    target = work / client.BUNDLE
    if archive.name == client.BUNDLE:
        data = archive.read_bytes()
        if hashlib.sha256(data).hexdigest() != CLIENT_BUNDLE_SHA256:
            raise ValueError("OpenSSH client bundle SHA256 mismatch")
        with zipfile.ZipFile(io.BytesIO(data)) as source:
            if sorted(source.namelist()) != sorted(client.HASHES):
                raise ValueError("Unexpected OpenSSH client bundle members")
            for name, expected in client.HASHES.items():
                if hashlib.sha256(source.read(name)).hexdigest() != expected:
                    raise ValueError(f"OpenSSH SHA256 mismatch: {name}")
        with target.open("xb") as dest:
            dest.write(data)
        return [target]
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != client.SOURCE_HASH:
            raise ValueError("OpenSSH archive SHA256 mismatch")
        with zipfile.ZipFile(stream) as source, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as slim:
            for name, expected in client.HASHES.items():
                data = source.read("OpenSSH-Win64/" + name)
                if hashlib.sha256(data).hexdigest() != expected:
                    raise ValueError(f"OpenSSH SHA256 mismatch: {name}")
                slim.writestr(zipfile.ZipInfo(name), data, zipfile.ZIP_DEFLATED)
    return [target]


def compile_exe(
    csc: Path,
    source: Path,
    out: Path,
    version: str,
    icon: Path | None = None,
    product_code: str = "",
    extra_refs: list[Path] | None = None,
    desktop_digest: str = "",
    installed_index: Path | None = None,
    maintenance: Path | None = None,
) -> None:
    attrs = out.with_suffix(".version.cs")
    desc_line = f'[assembly: AssemblyDescription("{product_code}")]\n' if product_code else ""
    attrs.write_text(
        'using System.Reflection;\n'
        f'[assembly: AssemblyVersion("{version}.0")]\n'
        f'[assembly: AssemblyConfiguration("{desktop_digest}")]\n'
        '[assembly: AssemblyProduct("SCIAuto")]\n'
        '[assembly: AssemblyTitle("SCIAuto")]\n'
        f'{desc_line}'
        f'[assembly: AssemblyInformationalVersion("{version}")]\n',
        "utf8",
    )
    cmd = [
        str(csc),
        "/nologo",
        "/target:winexe",
        "/platform:x64",
        "/optimize+",
        "/codepage:65001",
        "/reference:System.Core.dll",
        "/reference:System.Drawing.dll",
        "/reference:System.Windows.Forms.dll",
        "/reference:System.Web.Extensions.dll",
    ]
    if installed_index:
        cmd.append(f"/resource:{installed_index.resolve()},SCIAuto.installed.sha256")
        cmd.append(f"/resource:{installed_index.with_name('portable.index').resolve()},SCIAuto.portable.index")
    if maintenance:
        digest = maintenance.with_suffix(".sha256")
        digest.write_text(hashlib.sha256(maintenance.read_bytes()).hexdigest(), encoding="ascii")
        cmd.extend([f"/resource:{maintenance.resolve()},SCIAuto.maintenance",
                    f"/resource:{digest.resolve()},SCIAuto.maintenance.sha256"])
    for ref_dll in extra_refs or ():
        cmd.append("/reference:" + str(ref_dll.resolve()))
    if icon is not None and icon.is_file():
        cmd.append("/win32icon:" + str(icon.resolve()))
    cmd.append("/out:" + str(out))
    if installed_index:
        cmd.extend(bootstrap_dependencies())
    if source.name == "Desktop.cs":
        cmd.extend(desktop_dependencies())
    cmd.extend([str(source), str(attrs)])
    sp.run(cmd, check=True)


def verify_windows_tools(manifest: dict, wheel: bytes, science: bytes | None) -> None:
    """Require pinned desktop tools and one consistent native/workbench science helper."""
    pins = build_slim_runtime.DESKTOP_TOOLS
    if not pins or manifest.get("desktopTools") != pins:
        raise ValueError("Missing or unpinned Windows desktop tools. Build the runtime with --desktop-tools.")
    try:
        contents = local_setup._wheel_files(io.BytesIO(wheel), desktop_tools=pins)
    except (ValueError, zipfile.BadZipFile) as exc:
        raise ValueError("Invalid Windows desktop tools or application wheel") from exc
    if (not science or hashlib.sha256(science).hexdigest() != manifest.get("scienceBundleSHA256")
            or contents.get(Path("release/desktop/science_bundle.py")) != science):
        raise ValueError("Missing or inconsistent science_bundle.py in Windows runtime and application wheel")


def build(args) -> None:
    raw = json.loads((args.runtime / "components.json").read_bytes())
    if raw["platform"] != "linux/amd64":
        raise ValueError("Required Linux x64 runtime")
    files = runtime_payload.slim_payload(args.runtime, raw, windows=True)
    verify_windows_tools(raw, files[raw["wheel"]], files.get("science_bundle.py"))
    with tempfile.TemporaryDirectory(prefix="sciauto-payload-") as folder:
        runtime = Path(folder)
        runtime_payload.materialize(runtime, files)
        _build_snapshot(args, runtime, raw)


def _build_snapshot(args, runtime: Path, raw: dict) -> None:
    try:
        import msilib
        from msilib import schema, sequence
    except ModuleNotFoundError as exc:
        raise RuntimeError("Building the MSI requires Windows Python 3.11 or 3.12 with msilib.") from exc

    python_files = python_payload(getattr(args, "python_archive", None))
    version = raw["version"]
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    args.out.mkdir(parents=True, exist_ok=True)

    csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    tray_ico = runtime / "SCIAutoTray.ico"

    wv2_src = args.runtime / "third_party/webview2"
    if not (wv2_src / "Microsoft.Web.WebView2.Core.dll").is_file():
        wv2_src = HERE.parents[1] / "third_party/webview2"
    wv2_dll_names = (
        "Microsoft.Web.WebView2.Core.dll",
        "Microsoft.Web.WebView2.WinForms.dll",
        "WebView2Loader.dll",
    )
    wv2_staged: list[Path] = []
    for dll_name in wv2_dll_names:
        src_dll = wv2_src / dll_name
        if not src_dll.is_file():
            raise FileNotFoundError(f"Missing required WebView2 runtime assembly: {src_dll}")
        dst_dll = work / dll_name
        shutil.copyfile(src_dll, dst_dll)
        wv2_staged.append(dst_dll)

    code = guid("desktop-x64-" + version)
    app = work / "SCIAuto.exe"
    compile_exe(
        csc,
        HERE / "Desktop.cs",
        app,
        version,
        icon=tray_ico,
        product_code=code,
        extra_refs=[work / "Microsoft.Web.WebView2.Core.dll", work / "Microsoft.Web.WebView2.WinForms.dll"],
    )
    askpass = work / "SCIAutoAskPass.exe"
    compile_exe(csc, HERE.parents[1] / "frontend/ssh-password.cs", askpass, version)
    msi = work / "SCIAuto.msi"
    msilib.Win64 = 1
    db = msilib.init_database(str(msi), schema, "SCIAuto", code, version, "SCIAuto")
    msilib.add_tables(db, sequence)
    msilib.add_data(
        db,
        "Property",
        [
            ("UpgradeCode", "{" + str(FAMILY).upper() + "}"),
            ("INSTALLLEVEL", "1"),
            ("ARPNOMODIFY", "1"),
        ],
    )
    cab = msilib.CAB("SCIAutoPayload")
    feat = msilib.Feature(db, "Desktop", "SCIAuto", "SCIAuto local-configurable desktop workbench", 1)
    feat.set_current()

    target = msilib.Directory(db, cab, None, str(work), "TARGETDIR", "SourceDir")
    local = msilib.Directory(db, cab, target, ".", "LocalAppDataFolder", ".")
    programs = msilib.Directory(db, cab, local, ".", "LocalPrograms", "Programs")
    appdir = msilib.Directory(db, cab, programs, ".", "INSTALLDIR", "SCIAuto")
    recipedir = msilib.Directory(db, cab, appdir, ".", "RECIPEDIR", "DOCKER~1|docker-recipe")
    tpdir = msilib.Directory(db, cab, appdir, ".", "THIRDPARTYDIR", "THIRD_~1|third_party")
    hacldir = msilib.Directory(db, cab, tpdir, ".", "HACLDIR", "hacl")
    wv2dir = msilib.Directory(db, cab, tpdir, ".", "WEBVIEW2DIR", "webview2")
    msilib.add_data(
        db,
        "Directory",
        [
            ("ProgramMenuFolder", "TARGETDIR", "."),
            ("MenuDir", "ProgramMenuFolder", "SCIAuto"),
            ("DesktopFolder", "TARGETDIR", "."),
        ],
    )

    (work / "desktop.env").write_bytes(b"# Desktop defaults\n")

    root_files = [
        app,
        askpass,
        *wv2_staged,
        tray_ico,
        work / "desktop.env",
        runtime / "components.json",
        runtime / "LICENSE",
        runtime / "THIRD_PARTY_NOTICES.md",
        runtime / raw["wheel"],
        runtime / "local_setup.py",
        *(runtime / name for key, name in runtime_payload.ROOT_HELPERS if key in raw),
        runtime / "install_runtime.py",
        runtime / ".dockerignore",
        *python_files,
        *openssh_payload(getattr(args, "openssh_archive", None), work),
    ]
    for index, path in enumerate(root_files):
        comp = "Payload" + str(index)
        appdir.start_component(comp, feat, 0, keyfile=path.name, uuid=guid("component-" + path.name))
        appdir.add_file(path.name, src=str(path.resolve()))

    # msilib otherwise describes a versioned PE as an unversioned user file.
    file_version = db.OpenView("UPDATE `File` SET `Version`=? WHERE `File`='SCIAuto.exe'")
    record = msilib.CreateRecord(1)
    record.SetString(1, f"{version}.0")
    file_version.Execute(record)
    file_version.Close()
    # The view owns a database handle. Release it before db.Close() finalizes
    # the compound file, otherwise the wrapper includes an untrimmed MSI.
    del file_version, record

    recipes = sorted(runtime / row["dockerfile"] for row in raw["roles"].values())
    if "hindsightRecipeSHA256" in raw:
        recipes.append(runtime / "docker-recipe/Dockerfile.hindsight")
    for r_idx, df_path in enumerate(recipes):
        comp = "PayloadRecipe" + str(r_idx)
        recipedir.start_component(comp, feat, 0, keyfile=df_path.name, uuid=guid("component-docker-recipe-" + df_path.name))
        recipedir.add_file(df_path.name, src=str(df_path.resolve()))

    hacl_lic = runtime / "third_party/hacl/CPython-LICENSE"
    hacldir.start_component(
        "PayloadHaclLicense", feat, 0, keyfile=hacl_lic.name, uuid=guid("component-third_party-hacl-" + hacl_lic.name)
    )
    hacldir.add_file(hacl_lic.name, src=str(hacl_lic.resolve()))

    wv2_lic = wv2_src / "LICENSE.txt"
    if wv2_lic.is_file():
        wv2dir.start_component(
            "PayloadWebView2License", feat, 0, keyfile=wv2_lic.name, uuid=guid("component-third_party-webview2-" + wv2_lic.name)
        )
        wv2dir.add_file(wv2_lic.name, src=str(wv2_lic.resolve()))

    msilib.add_data(
        db,
        "Shortcut",
        [
            ("OpenApp", "MenuDir", "SCIAuto", "Payload0", "[INSTALLDIR]SCIAuto.exe", None, "打开 SCIAuto 桌面应用", None, None, None, None, "INSTALLDIR"),
            ("DesktopApp", "DesktopFolder", "SCIAuto", "Payload0", "[INSTALLDIR]SCIAuto.exe", None, "打开 SCIAuto 桌面应用", None, None, None, None, "INSTALLDIR"),
            ("ConfigApp", "MenuDir", "Config|配置 SCIAuto 环境", "Payload0", "[INSTALLDIR]SCIAuto.exe", "--configure", "选择本机 Python 或本地 Docker 运行环境", None, None, None, None, "INSTALLDIR"),
            ("StopApp", "MenuDir", "Stop|停止 SCIAuto", "Payload0", "[INSTALLDIR]SCIAuto.exe", "--stop", "停止后台服务并保留项目数据", None, None, None, None, "INSTALLDIR"),
        ],
    )
    msilib.add_data(db, "RemoveFile", [("RemoveMenu", "Payload0", None, "MenuDir", 2)])
    cab.commit(db)
    db.Commit()
    db.Close()
    # The same payload can also be launched from an extracted folder without
    # creating an MSI registration or shortcuts. Never include build inputs.
    variant = "-offline" if python_files else ""
    quick = args.out / f"SCIAuto-{version}-windows-x64{variant}-quick.zip"
    payload = {path.name: path for path in root_files}
    payload.update({"docker-recipe/" + path.name: path for path in recipes})
    payload["third_party/hacl/CPython-LICENSE"] = hacl_lic
    if wv2_lic.is_file():
        payload["third_party/webview2/LICENSE.txt"] = wv2_lic
    index = work / "installed.sha256"
    portable_index(msi, cab, payload)
    with zipfile.ZipFile(quick, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as archive, index.open("w", encoding="utf8") as hashes:
        for name, path in payload.items():
            archive.write(path, "SCIAuto/" + name)
            with path.open("rb") as stream:
                hashes.write(hashlib.file_digest(stream, "sha256").hexdigest() + "  " + name + "\n")
    maintenance = work / "SCIAutoMaintenance.exe"
    compile_exe(csc, HERE / "Bootstrap.cs", maintenance, version, icon=tray_ico, product_code=code,
                installed_index=index)
    stub = work / "Bootstrap.exe"
    compile_exe(csc, HERE / "Bootstrap.cs", stub, version, icon=tray_ico, product_code=code,
                desktop_digest=hashlib.sha256(app.read_bytes()).hexdigest(), installed_index=index,
                maintenance=maintenance)
    wrap(msi, stub, args.out, version, offline=bool(python_files))
    print("Per-user MSI", "offline" if python_files else "lightweight", code)


def wrap(msi: Path, stub: Path, output: Path, version: str, *, offline: bool = False) -> None:
    suffix = "-offline" if offline else ""
    dest = output / ("SCIAuto-" + version + "-windows-x64" + suffix + ".exe")
    with msi.open("rb") as f:
        fingerprint = hashlib.file_digest(f, "sha256").digest()
    with dest.open("wb") as out:
        with stub.open("rb") as f:
            shutil.copyfileobj(f, out, 1024 * 1024)
        out.write(b"SCIAUTO1" + struct.pack("<q", msi.stat().st_size) + fingerprint)
        with msi.open("rb") as f:
            shutil.copyfileobj(f, out, 1024 * 1024)
    print(dest)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("runtime", "work", "out"):
        p.add_argument("--" + key, type=Path, required=True)
    p.add_argument("--python-archive", type=Path, help="Bundle the pinned official PythonCore x64 ZIP for offline setup")
    p.add_argument("--openssh-archive", type=Path, help="Pinned OpenSSH-Win64.zip or verified SCIAutoOpenSSH.zip from the previous offline package")
    build(p.parse_args(argv))


if __name__ == "__main__":
    main()
