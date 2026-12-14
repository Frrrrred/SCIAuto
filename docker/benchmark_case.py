"""Execute one frozen Python case in the existing offline science role."""
import ctypes
import errno
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import resource
import runpy
import subprocess
import sys
import tempfile


def restrict_python():
    # Landlock has already limited filesystem access. Allow only the local,
    # single-process Python runtime calls needed by a verifier.
    lib = ctypes.CDLL("libseccomp.so.2")
    lib.seccomp_init.argtypes = [ctypes.c_uint32]
    lib.seccomp_init.restype = ctypes.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    lib.seccomp_rule_add.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint]
    lib.seccomp_load.argtypes = [ctypes.c_void_p]
    lib.seccomp_release.argtypes = [ctypes.c_void_p]
    ctx = lib.seccomp_init(0x00050000 | errno.EPERM)
    if not ctx:
        raise RuntimeError("seccomp initialization failed")
    allowed = """read write readv writev pread64 pwrite64 close close_range fcntl dup dup2 dup3 lseek
    fstat stat lstat newfstatat statx statfs fstatfs getdents64 access faccessat faccessat2
    open openat readlink readlinkat getcwd chdir fchdir mkdir mkdirat rename renameat renameat2
    unlink unlinkat rmdir ftruncate truncate fsync fdatasync chmod fchmod fchmodat utimensat
    mmap mmap2 mprotect munmap mremap madvise brk getrandom clock_gettime gettimeofday time
    nanosleep clock_nanosleep rt_sigaction rt_sigprocmask rt_sigreturn sigaltstack futex
    getpid getppid gettid getuid geteuid getgid getegid getgroups uname getrusage
    sched_getaffinity sched_yield sysinfo times poll ppoll select pselect6 getrlimit exit exit_group"""
    try:
        for name in allowed.split():
            nr = lib.seccomp_syscall_resolve_name(name.encode())
            if nr >= 0 and lib.seccomp_rule_add(ctx, 0x7fff0000, nr, 0):
                raise RuntimeError("seccomp rule failed: " + name)
        if lib.seccomp_load(ctx):
            raise RuntimeError("seccomp activation failed")
    finally:
        lib.seccomp_release(ctx)


def execute(document, identity, child_env, timeout):
    if not identity:
        raise RuntimeError("科研角色缺少受限执行用户")
    image = os.environ.get("SCIAUTO_ROLE_IMAGE", "")
    if not image:
        raise RuntimeError("科研角色缺少镜像身份")
    files, verifier = document["files"], document["verifier"]
    if not files or not isinstance(verifier,str) or not verifier.strip():
        raise ValueError("无效的冻结评测输入")
    if sum(len(content.encode()) for content in files.values()) > 4*1024*1024:
        raise ValueError("冻结文件超过评测上限")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, content in files.items():
            rel = PurePosixPath(name)
            if (not rel.parts or rel.is_absolute() or rel.as_posix()!=name or ".." in rel.parts
                    or rel.parts[0] in (".git",".sciauto","_sciauto_verify_entry.py") or ":" in name or "\\" in name):
                raise ValueError("无效的冻结文件路径")
            dest = root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf8")
        (root/"_sciauto_verify_entry.py").write_text(verifier,encoding="utf8")
        for path in [*root.rglob("*"), root]:
            os.chown(path,*identity)
        script = Path(__file__).resolve()
        args = ["setpriv","--nnp","--landlock-access","fs",
                "--landlock-rule","path-beneath:read-file,read-dir,execute:/usr",
                "--landlock-rule","path-beneath:read-file:"+str(script),
                "--landlock-rule","path-beneath:read-file,read-dir,write-file,truncate,make-reg,make-dir,remove-file,remove-dir,refer:"+tmp,
                sys.executable,"-IB",str(script)]
        with tempfile.TemporaryFile() as log:
            cp = subprocess.run(args,cwd=root,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,
                                env=child_env,user=identity[0],group=identity[1],extra_groups=[],timeout=min(timeout,15))
            log.seek(0)
            marker = log.readline(64)
            log.seek(max(0,log.seek(0,2)-1600))
            tail = log.read().decode("utf8","replace")
            if marker != b"SCIAUTO_CASE_READY\n":
                raise RuntimeError("科研角色未能建立回放隔离：" + tail[:300])
        return {"ok":True,"exitCode":cp.returncode,"log":tail,
                "environment":{"image":image,"imageId":image.split("@")[-1],"network":"none",
                   "isolation":"landlock+seccomp","transport":"science-rpc","container":os.uname().nodename,
                   "driverSha256":hashlib.sha256(script.read_bytes()).hexdigest()}}


if __name__ == "__main__":
    for limit, bound in ((resource.RLIMIT_CPU,12),(resource.RLIMIT_AS,256*1024*1024),
                         (resource.RLIMIT_FSIZE,8*1024*1024),(resource.RLIMIT_NOFILE,64),(resource.RLIMIT_CORE,0)):
        resource.setrlimit(limit,(bound,bound))
    restrict_python()
    sys.path.insert(0, str(Path.cwd()))
    print("SCIAUTO_CASE_READY", flush=True)
    runpy.run_path("_sciauto_verify_entry.py", run_name="__main__")
