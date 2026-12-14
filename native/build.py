"""Build the self-contained P1 test role in a new, machine-local directory."""
import argparse
import ast
import ctypes as ct
from ctypes import wintypes as wt
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import zipfile


ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / "native"
HACL = ROOT / "third_party/hacl/source"
PY_DLL = "python312.dll"
RUNTIME = ["vcruntime140.dll", "vcruntime140_1.dll", PY_DLL, "DLLs/libffi-8.dll"]
EXTENSIONS = ["_ctypes", "_socket", "select", "_overlapped", "_asyncio", "_queue", "unicodedata"]


def sha(p):
    with p.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class Info(ct.Structure):
    _fields_ = [("attributes", wt.DWORD), ("birth", wt.FILETIME), ("accessed", wt.FILETIME),
                ("written", wt.FILETIME), ("volume", wt.DWORD), ("size_hi", wt.DWORD), ("size_lo", wt.DWORD),
                ("links", wt.DWORD), ("id_hi", wt.DWORD), ("id_lo", wt.DWORD)]


def identity(path):
    k = ct.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
    k.CreateFileW.restype = wt.HANDLE
    k.GetFileInformationByHandle.argtypes = [wt.HANDLE, ct.POINTER(Info)]
    k.CloseHandle.argtypes = [wt.HANDLE]
    h = k.CreateFileW(str(path), 0x80, 7, None, 3, 0x02200000, None)
    if h == wt.HANDLE(-1).value:
        raise ct.WinError(ct.get_last_error())
    try:
        info = Info()
        if not k.GetFileInformationByHandle(h, ct.byref(info)):
            raise ct.WinError(ct.get_last_error())
    finally:
        k.CloseHandle(h)
    directory = bool(info.attributes & 0x10)
    if info.attributes & 0x400 or not directory and info.links != 1:
        raise ValueError("linked qualification asset")
    return {"volume": info.volume, "id": info.id_hi << 32 | info.id_lo,
            "size": info.size_hi << 32 | info.size_lo,
            "created": info.birth.dwHighDateTime << 32 | info.birth.dwLowDateTime,
            "written": info.written.dwHighDateTime << 32 | info.written.dwLowDateTime,
            "sha256": None if directory else sha(path), "directory": directory}


def make_archive(python, target):
    sources = {}
    library = python / "Lib"
    exclude = {"site-packages", "test", "tests", "idlelib", "tkinter", "ensurepip", "__pycache__"}
    for folder, dirs, names in os.walk(library):
        dirs[:] = [d for d in dirs if d not in exclude]
        for name in names:
            if name.endswith(".py"):
                file = Path(folder) / name
                sources[file.relative_to(library).as_posix()] = file
    for file in (ROOT / "sciauto").glob("*.py"):
        sources["sciauto/" + file.name] = file
    for file in (ROOT / "tests").glob("test_*.py"):
        sources[file.name] = file
    sources["sciauto_p1_session.py"] = NATIVE / "session.py"
    entries = {}
    with zipfile.ZipFile(target, "x", compression=zipfile.ZIP_STORED) as archive:
        for name, file in sorted(sources.items()):
            data = file.read_bytes()
            archive.writestr(zipfile.ZipInfo(name), data)
            entries[name] = hashlib.sha256(data).hexdigest()
    return entries


def offline_test_ids():
    cases = []
    for name in ("test_messages", "test_transport", "test_qualification"):
        tree = ast.parse((ROOT / "tests" / (name + ".py")).read_bytes())
        for cls in (node for node in tree.body if isinstance(node, ast.ClassDef)):
            cases.extend(f"{name}.{cls.name}.{method.name}" for method in cls.body
                         if isinstance(method, ast.FunctionDef) and method.name.startswith("test_"))
    return sorted(cases)


def header(out, libs, ext, grant=None):
    files = [out / "sources.zip", *libs]
    directories = sorted({d for f in files for d in f.parents}, key=lambda d: (len(d.parts), str(d)))
    rows = {str(p): identity(p) for p in [*directories, *files]}
    wide = lambda s: "L" + json.dumps(str(s), ensure_ascii=True)
    def asset_line(path, row):
        numbers = ", ".join(str(row[k]) + "ull" for k in ("id", "size", "created", "written"))
        digest = bytes.fromhex(row["sha256"]) if row["sha256"] else b""
        return ("{" + wide(path) + ", " + str(row["volume"]) + "u, " + numbers + ", {" +
                ", ".join(map(str, digest)) + "}, " + str(row["directory"]).lower() + "}")
    bootstrap = ("import sys, _frozen_importlib_external as frozen\n"
                 "class BoundExtensions:\n"
                 " @classmethod\n"
                 " def find_spec(cls, fullname, path=None, target=None):\n"
                 "  p = " + repr(ext) + ".get(fullname)\n"
                 "  return frozen.spec_from_file_location(fullname, p) if p else None\n"
                 "sys.meta_path.insert(0, BoundExtensions)\n"
                 "import sciauto_p1_session\n")
    live_entry = "sciauto_p1_session.run(" + repr(grant["scope"] if grant else None) + ")"
    lines = ["static const Asset assets[] = {", ",\n".join(asset_line(k, v) for k, v in rows.items()), "};",
             "static const wchar_t *library_paths[] = {" + ", ".join(wide(p) for p in libs) + "};",
             "static const char bootstrap[] = " + json.dumps(bootstrap) + ";",
             "static const char live_entry[] = " + json.dumps(live_entry) + ";",
             f"static const DWORD grant_pid = {grant['pid'] if grant else 0}u;",
             f"static const uint64_t grant_birth = {grant['birth'] if grant else 0}ull;"]
    for name, path in {"host_path": out / "sciauto-p1.exe", "runtime_root": out / "runtime",
                       "archive_path": out / "sources.zip", "python_path": out / "runtime" / PY_DLL}.items():
        lines.append("static const wchar_t *" + name + " = " + wide(path) + ";")
    (out / "p1_assets.h").write_text("\n".join(lines), encoding="ascii")
    return rows


def build(args, grant=None):
    py = args.python.resolve(strict=True)
    vc = args.msvc.resolve(strict=True)
    kit = args.windows_sdk.resolve(strict=True)
    if not (py / PY_DLL).is_file():
        raise ValueError("P1 requires the Windows x64 CPython 3.12 distribution")
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    rt = out / "runtime"
    rt.mkdir()
    libs = []
    for relative in RUNTIME + ["DLLs/" + name + ".pyd" for name in EXTENSIONS]:
        file = py / relative
        destination = rt / file.name
        shutil.copyfile(file, destination)
        libs.append(destination)
    shutil.copyfile(py / "LICENSE.txt", rt / "CPython-LICENSE.txt")
    entries = make_archive(py, out / "sources.zip")
    rows = header(out, libs, {name: str(rt / (name + ".pyd")) for name in EXTENSIONS}, grant)
    compiler = vc / "bin/Hostx64/x64/cl.exe"
    sdk_inc = kit / "Include" / args.sdk_version
    sdk_lib = kit / "Lib" / args.sdk_version
    env = {"SystemRoot": os.environ["SystemRoot"], "PATH": str(compiler.parent) + os.pathsep +
           str(Path(os.environ["SystemRoot"]) / "System32"),
           "INCLUDE": os.pathsep.join(map(str, [vc / "include", sdk_inc / "ucrt", sdk_inc / "shared", sdk_inc / "um"])),
           "LIB": os.pathsep.join(map(str, [vc / "lib/x64", sdk_lib / "ucrt/x64", sdk_lib / "um/x64"])),
           "TEMP": str(out), "TMP": str(out)}
    common = [str(compiler), "/nologo", "/O1", "/MT", "/D_WIN32_WINNT=0x0A00", "/I" + str(HACL),
              "/I" + str(HACL / "include")]
    subprocess.run(common + ["/c", "/FIstdlib.h", str(HACL / "Hacl_Hash_SHA2.c")],
                   check=True, cwd=out, env=env)
    subprocess.run(common + ["/EHsc", "/std:c++17", "/I" + str(out), "/I" + str(py / "include"),
                   str(NATIVE / "p1_parent.cpp"), "Hacl_Hash_SHA2.obj", "/Fesciauto-p1.exe", "/link",
                   "/NODEFAULTLIB:python312.lib", "/INCREMENTAL:NO", "/DEPENDENTLOADFLAG:0x800", "bcrypt.lib"],
                   check=True, cwd=out, env=env)
    entry = out / "sciauto-p1.exe"
    record = {"entry": str(entry), "exe": identity(entry), "archive_members": entries, "assets": rows,
              "compiler_sha256": sha(compiler), "native_source_sha256": sha(NATIVE / "p1_parent.cpp"),
              "header_sha256": sha(out / "p1_assets.h"), "builder_sha256": sha(Path(__file__)),
              "python_source_version": "3.12", "windows_sdk": args.sdk_version, "test_grant": grant,
              "offline_tests": offline_test_ids()}
    (out / "build.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    print(f"Built {entry.name}; {len(entries)} archived modules; {len(rows)} bound objects.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--python", type=Path, required=True, help="trusted CPython 3.12 x64 installation")
    parser.add_argument("--msvc", type=Path, required=True, help="MSVC Tools version directory")
    parser.add_argument("--windows-sdk", type=Path, required=True, help="Windows Kits/10")
    parser.add_argument("--sdk-version", required=True)
    parser.add_argument("--out", type=Path, required=True, help="new local qualification root")
    build(parser.parse_args())
