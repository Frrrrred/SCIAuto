"""Build the pinned Windows release reader with the local x64 CPython and MSVC toolchains."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import zipfile


def sha(data):
    return hashlib.sha256(data).hexdigest()


def build(args):
    root = Path(__file__).resolve().parents[1]
    worker, hacl = root / "worker", root / "third_party/hacl/source"
    out, py = args.out.resolve(), args.python.resolve(strict=True)
    out.mkdir(parents=True, exist_ok=False)
    install = out / "runtime"
    install.mkdir()
    source = (worker / "version.py").read_bytes()
    digest = sha(source)
    (out / "binding.hpp").write_text(
        'constexpr char source_hex[]="' + digest + '";\nconstexpr unsigned char source_hash[]={' +
        ",".join(map(str, bytes.fromhex(digest))) + '};\nconstexpr DWORD source_length=' + str(len(source)) + ';\n',
        encoding="ascii")
    for name in ("python312.dll", "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt"):
        shutil.copyfile(py / name, install / name)
    with zipfile.ZipFile(install / "encodings.zip", "x") as lib:
        for path in sorted((py / "Lib/encodings").glob("*.py")):
            lib.writestr(zipfile.ZipInfo("encodings/" + path.name), path.read_bytes())
    vc, kit, ver = args.msvc, args.windows_sdk, args.sdk_version
    cl = vc / "bin/Hostx64/x64/cl.exe"
    inc, libs = kit / "Include" / ver, kit / "Lib" / ver
    env = {"SystemRoot":os.environ["SystemRoot"], "PATH":os.pathsep.join((str(cl.parent),os.environ["SystemRoot"]+"/System32")),
           "TEMP":str(out),"TMP":str(out),"INCLUDE":os.pathsep.join(str(p) for p in
           (vc/"include",inc/"ucrt",inc/"shared",inc/"um",py/"include",hacl,hacl/"include",out)),
           "LIB":os.pathsep.join(str(p) for p in (vc/"lib/x64",libs/"ucrt/x64",libs/"um/x64"))}
    common = [str(cl),"/nologo","/O1","/MT","/D_WIN32_WINNT=0x0A00"]
    subprocess.run(common+["/c","/FIstdlib.h",str(hacl/"Hacl_Hash_SHA2.c")],cwd=out,env=env,check=True)
    subprocess.run(common+["/std:c++17","/EHsc",str(worker/"reader.cpp"),str(worker/"broker.cpp"),"Hacl_Hash_SHA2.obj",
                           "/Fe"+str(install/"sciauto-worker.exe"),"/link","/INCREMENTAL:NO","/NODEFAULTLIB:python312.lib",
                           "/DEPENDENTLOADFLAG:0x800","bcrypt.lib","advapi32.lib"],cwd=out,env=env,check=True)
    # Grant the restricted token read/execute on these newly created runtime assets only.
    for sid in ("*S-1-5-12", "*S-1-5-32-545"):
        subprocess.run(["icacls",str(install),"/grant",sid+":(OI)(CI)(RX)"],check=True,capture_output=True)
    manifest = {"protocol":1,"program":digest,"assets":{p.name:sha(p.read_bytes()) for p in sorted(install.iterdir())},
                "hacl":{p.relative_to(root).as_posix():sha(p.read_bytes()) for p in sorted(hacl.rglob("*")) if p.is_file()},
                "native":{p.name:sha(p.read_bytes()) for p in sorted(worker.iterdir()) if p.is_file()},
                "compiler":sha(cl.read_bytes()),"sdk":ver}
    encoded = json.dumps(manifest,sort_keys=True,separators=(",",":")).encode()
    (out/"install.json").write_bytes(encoded)
    print("Install SHA-256",sha(encoded))


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ("out","python","msvc","windows-sdk"):
        parser.add_argument("--"+key,type=Path,required=True)
    parser.add_argument("--sdk-version",required=True)
    build(parser.parse_args())
