"""Unprivileged offline installer and package inventory worker."""
import importlib.metadata as metadata
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import venv
import zipfile


def run(*cmd, env=None):
    process = subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if process.returncode:
        raise ValueError(process.stdout.decode("utf-8", "replace")[-700:])
    return process.stdout.decode("utf-8")


def python_packages(dest, files):
    if not dest:
        return [{"name":item.name, "version":item.version} for item in metadata.distributions() if item.name]
    venv.EnvBuilder(system_site_packages=True, symlinks=True).create(dest)
    python = dest / "bin/python"
    # Wheel files only. Do not resolve URLs embedded in package metadata.
    run(python, "-I", "-m", "pip", "--isolated", "--disable-pip-version-check",
        "install", "--no-index", "--no-deps", "--only-binary=:all:", "--no-cache-dir",
        "--no-compile", "--no-input", "--ignore-installed", *files)
    run(python, "-I", "-m", "pip", "--isolated", "--disable-pip-version-check", "check")
    packages = json.loads(run(python, "-I", "-c",
        "import importlib.metadata as m,json,sysconfig;print(json.dumps([dict(name=d.name,version=d.version) "
        "for d in m.distributions(path=[sysconfig.get_path('purelib')])]))"))
    for file in files:
        with zipfile.ZipFile(file) as bundle:
            names = bundle.namelist()
            tops = sorted({p.split("/")[0].split(".")[0] for p in names
                           if ("/" not in p and p.endswith((".py",".so"))) or
                           (p.count("/") == 1 and p.endswith("/__init__.py"))})
        modules = [name for name in tops if name.isidentifier() and name not in ("tests","test","__main__")]
        if modules:
            run(python, "-I", "-B", "-c", "import importlib,sys;importlib.import_module(sys.argv[1])", modules[0])
    return packages


def r_packages(dest, files):
    rscript = shutil.which("Rscript")
    if not rscript:
        raise ValueError("计算沙箱未安装 R")
    env = dict(os.environ)
    if dest:
        env["R_LIBS_USER"] = str(dest)
        for archive in files:
            run("R", "CMD", "INSTALL", "--no-multiarch", "--no-docs", "-l", dest, archive, env=env)
    query = """lib <- commandArgs(TRUE)
if (!length(lib)) lib <- .libPaths()
x <- installed.packages(lib.loc=lib,noCache=TRUE)
if (length(commandArgs(TRUE))) for (n in rownames(x)) loadNamespace(n,lib.loc=lib)
write.table(x[,c("Package","Version"),drop=FALSE],sep="\\t",quote=FALSE,col.names=FALSE,row.names=FALSE)"""
    raw = run(rscript,"--vanilla","-e",query,*([dest] if dest else []),env=env)
    return [dict(name=k, version=v) for k,v in (line.split("\t") for line in raw.splitlines())]


if __name__ == "__main__":
    if os.geteuid() == 0:
        sys.exit("禁止使用管理员身份安装项目包")
    dest = Path(sys.argv[2]) if len(sys.argv)>2 else None
    try:
        with tempfile.TemporaryDirectory() as work:
            os.chdir(work)
            os.environ.update(HOME=work, TMPDIR=work, XDG_CACHE_HOME=work)
            probe = {"python":python_packages,"r":r_packages}[sys.argv[1]]
            print(json.dumps(sorted(probe(dest,sys.argv[3:]), key=lambda row:row["name"].lower())))
    except (OSError,ValueError,zipfile.BadZipFile) as exc:
        sys.exit(str(exc))
