"""Self-contained helpers injected into an opted-in interpreter. No packages required."""
import ast
import inspect

from .program_records import _sci_counts, _sci_header, _sci_unpack


def _sci_protect_copy(origin):
    """Catch ordinary accidental I/O in trusted local scripts. Not a security sandbox."""
    import os
    import sys
    from pathlib import Path

    work = Path.cwd().resolve()
    original = Path(origin).resolve()
    writes = os.O_CREAT | os.O_RDWR | os.O_WRONLY | os.O_TRUNC | os.O_APPEND

    def check(path, writing):
        if isinstance(path, int):
            return
        resolved = Path(os.fsdecode(path)).resolve()
        if resolved.is_relative_to(original) or (writing and not resolved.is_relative_to(work)):
            raise PermissionError("重算只允许在本次临时目录内写入，不能访问原工程。")

    def audit(event, args):
        if event == "open":
            check(args[0], args[2] & writes)
        elif event in ("os.remove", "os.rmdir", "os.mkdir", "os.truncate", "os.chmod",
                       "os.utime", "os.chown", "os.chdir"):
            check(args[0], True)
        elif event == "os.rename":
            check(args[0], True)
            check(args[1], True)
        elif event in ("os.link", "os.symlink", "os.exec", "os.spawn", "os.posix_spawn", "os.system",
                       "subprocess.Popen", "socket.connect", "socket.bind", "socket.getaddrinfo"):
            raise PermissionError("本机副本重算不可创建链接、启动外部程序或请求网络。")

    sys.addaudithook(audit)


def guarded_copy(code, origin):
    # Execute separately to preserve __future__ imports in instrumented user scripts.
    return (inspect.getsource(_sci_protect_copy) + "\n_sci_protect_copy(" + repr(str(origin)) +
            ")\nexec(compile(" + repr(code) + ", '<recompute>', 'exec'))\n")


def _sci_io(filename, limit):
    import os
    from pathlib import Path
    import tempfile

    target = Path(filename).absolute()

    def read():
        if not os.path.lexists(target):
            return None
        if target.is_symlink() or not target.is_file() or target.stat().st_nlink != 1:
            raise ValueError("Invalid checkpoint destination")
        with target.open("rb") as stream:
            return stream.read(limit + 257)

    def publish(previous, data):
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".sci-saving-", delete=False) as tmp:
            try:
                tmp.write(data)
                tmp.flush()
                os.fsync(tmp.fileno())
                tmp.close()
                if read() != previous:
                    raise ValueError("Checkpoint changed while running")
                os.replace(tmp.name, target)
            finally:
                tmp.close()
                Path(tmp.name).unlink(missing_ok=True)

    return read, publish


def _sci_rng():
    import random
    import sys

    version = [sys.implementation.name, *sys.version_info[:3]]

    def numpy_state():
        np = sys.modules.get("numpy")
        if np is not None:
            kind, keys, pos, gauss, cached = np.random.get_state()
            return [np.__version__, kind, keys.tolist(), pos, gauss, cached]

    def restore(data):
        if data["runtime"] != version:
            raise ValueError("Python runtime changed. Use a new checkpoint ID.")
        if data["numpy"] is not None:
            import numpy as np
            release, kind, keys, pos, gauss, cached = data["numpy"]
            if release != np.__version__:
                raise ValueError("NumPy runtime changed. Use a new checkpoint ID.")
            np.random.set_state((kind, np.asarray(keys, dtype="uint32"), pos, gauss, cached))
        fmt, keys, gauss = data["random"]
        random.setstate((fmt, tuple(keys), gauss))
        return data["state"]

    def capture(state):
        return dict(runtime=version, random=random.getstate(), numpy=numpy_state(), state=state)

    return capture, restore


def _sci_encode(capture, state, limit, identity, index, prefix):
    import hashlib
    import json

    body = json.dumps(capture(state), allow_nan=False, separators=(",", ":")).encode()
    if len(body) > limit or json.loads(body)["state"] != state:
        raise ValueError("Use JSON data with string keys, up to 32 MiB")
    digest = hashlib.sha256(prefix)
    digest.update(body)
    version = 2 if prefix else 1
    return f"SCI{version} {identity} {digest.hexdigest()} ".encode() + (prefix or f"{index}\n".encode()) + body


def _sci_advance(progress, method, completed, total):
    index = progress["sequence"] + 1
    prefix = b""
    if completed is not None or total is not None:
        prefix = _sci_counts(method, index, completed, total)
    if progress["total"] is not None and (progress["total"] != total or progress["completed"] > completed):
        raise ValueError("Checkpoint progress cannot decrease or change total")
    return index, prefix


def _sci_resume(previous, identity, limit, method, total, restore):
    import json

    body, info = _sci_unpack(previous, identity, limit)
    if info["mode"] != method or total is not None and info["total"] != total:
        raise ValueError("Checkpoint mode or total changed. Use a new checkpoint ID.")
    return restore(json.loads(body)), info


def _sci_program(filename, identity, limit, include_batches=False):
    read, publish = _sci_io(filename, limit)
    capture, restore = _sci_rng()
    mode, previous = None, None
    progress = dict(sequence=0, completed=None, total=None)

    def load(default, method, total=None):
        nonlocal mode, previous
        if mode is not None:
            raise RuntimeError("Call sci_load only once at startup")
        previous = read()
        if previous is None:
            mode = method
            return default
        state, info = _sci_resume(previous, identity, limit, method, total, restore)
        progress.update(info)
        mode = method
        return state

    def save(state, method, completed, total):
        nonlocal previous
        if mode != method:
            raise RuntimeError("Call sci_load before sci_save")
        index, prefix = _sci_advance(progress, method, completed, total)
        data = _sci_encode(capture, state, limit, identity, index, prefix)
        publish(previous, data)
        previous = data
        progress.update(sequence=index, completed=completed, total=total)

    def sci_load(default=None):
        return load(default, "manual")

    def sci_save(state, completed=None, total=None):
        save(state, "manual", completed, total)

    def sci_run_batches(total, initial, step):
        _sci_counts("batches", 0, 0, total)
        state = load(initial, "batches", total)
        for index in range(progress["sequence"] + 1, total + 1):
            state = step(state, index)
            save(state, "batches", index, total)
        return state

    if include_batches:
        return sci_load, sci_save, sci_run_batches
    return sci_load, sci_save


def instrument(language, code, filename, identity, limit):
    args = f'("{filename}", "{identity}", {limit})'
    if language == "r":
        return R_HELPERS + "\n.sci_program" + args + "\n" + code
    if language != "python":
        raise ValueError("Unsupported checkpoint runtime")
    # Keep future imports in their original legal position. Retain the original
    # script text instead of nesting/escaping it inside a second Python program.
    offset = 0
    if "__future__" in code:
        for node in ast.parse(code).body:
            if isinstance(node, ast.ImportFrom) and node.module == "__future__":
                offset = node.end_lineno
    lines = code.splitlines(keepends=True)
    funcs = (_sci_io, _sci_rng, _sci_counts, _sci_header, _sci_unpack, _sci_encode,
             _sci_advance, _sci_resume, _sci_program)
    helpers = "\n".join(map(inspect.getsource, funcs))
    helper = helpers + "\nsci_load, sci_save, sci_run_batches = _sci_program" + args[:-1] + ",True)"
    return "".join(lines[:offset]) + "\n" + helper + "\n" + "".join(lines[offset:])


R_HELPERS = r"""
.sci_program <- function(filename, identity, limit) {
    target <- file.path(getwd(), filename)
    mode <- NULL
    sequence <- 0L
    previous <- NULL
    previous_total <- NULL
    previous_done <- NULL
    read_slot <- function() {
        if (!file.exists(target)) return(NULL)
        readBin(target, "raw", n=min(file.size(target), limit + 257L))
    }
    checksum <- function(body) {
        tmp <- tempfile()
        on.exit(unlink(tmp))
        writeBin(body, tmp)
        unname(tools::md5sum(tmp))
    }
    whole <- function(value, minimum, maximum) {
        if (!is.numeric(value) || length(value)!=1L || !is.finite(value) ||
            value<minimum || value>maximum || value!=trunc(value)) stop("Invalid batch count")
        as.integer(value)
    }
    counts <- function(method, index, completed, total) {
        total <- whole(total, 1L, .Machine$integer.max)
        completed <- whole(completed, 0L, total)
        if (method=="batches" && completed!=index) stop("Batch count does not match sequence")
        charToRaw(paste0(paste(index,method,completed,total),"\n"))
    }
    load_state <- function(default, method, total=NULL) {
        if (!is.null(mode)) stop("Load a checkpoint only once at startup")
        previous <<- read_slot()
        if (is.null(previous)) {
            mode <<- method
            return(default)
        }
        cut <- match(as.raw(10L), previous)
        header <- strsplit(rawToChar(previous[seq_len(cut-1L)]), " ", fixed=TRUE)[[1L]]
        body <- previous[-seq_len(cut)]
        index <- whole(as.numeric(header[4L]),1L,.Machine$integer.max)
        prefix <- raw()
        if (length(header)==7L && header[1L]=="SCI2") {
            previous_done <<- as.numeric(header[6L])
            previous_total <<- as.numeric(header[7L])
            if (header[5L]!=method || (!is.null(total) && previous_total!=total))
                stop("Checkpoint mode or total changed. Use a new checkpoint ID.")
            prefix <- counts(method,index,previous_done,previous_total)
        } else if (length(header)!=4L || header[1L]!="SCI1" || method!="manual") {
            stop("Invalid checkpoint format or mode")
        }
        if (header[2L]!=identity || header[3L]!=checksum(c(prefix,body)))
            stop("Checkpoint input or checksum changed")
        sequence <<- index
        item <- unserialize(body)
        if (!identical(item$runtime, R.version.string)) stop("R runtime changed. Use a new checkpoint ID.")
        if (!is.null(item$seed)) assign(".Random.seed", item$seed, envir=.GlobalEnv)
        mode <<- method
        item$state
    }
    save_state <- function(state, method, completed, total) {
        if (!identical(method,mode)) stop("Call sci_load before sci_save")
        force(state)
        prefix <- raw()
        if (!is.null(completed) || !is.null(total)) prefix <- counts(method,sequence+1L,completed,total)
        if (!is.null(previous_total) && (is.null(total) || previous_total!=total || previous_done>completed))
            stop("Checkpoint progress cannot decrease or change total")
        if (RNGkind()[2L]=="Box-Muller") stop("Box-Muller has hidden state; use Inversion")
        seed <- get0(".Random.seed", envir=.GlobalEnv, inherits=FALSE)
        body <- serialize(list(runtime=R.version.string, seed=seed, state=state), NULL, version=3L)
        if (length(body)>limit) stop("Checkpoint exceeds 32 MiB")
        version <- if (length(prefix)) "SCI2" else "SCI1"
        header <- paste(version, identity, checksum(c(prefix,body)))
        if (!length(prefix)) prefix <- charToRaw(paste0(sequence+1L,"\n"))
        data <- c(charToRaw(paste0(header," ")), prefix, body)
        tmp <- tempfile(".sci-saving-", tmpdir=dirname(target))
        on.exit(unlink(tmp))
        writeBin(data, tmp)
        if (!identical(read_slot(), previous)) stop("Checkpoint changed while running")
        if (!file.rename(tmp, target)) stop("Cannot publish checkpoint")
        previous <<- data
        sequence <<- sequence + 1L
        previous_done <<- completed
        previous_total <<- total
        invisible(NULL)
    }
    sci_load <<- function(default=NULL) load_state(default,"manual")
    sci_save <<- function(state,completed=NULL,total=NULL) save_state(state,"manual",completed,total)
    sci_run_batches <<- function(total,initial,step) {
        total <- whole(total,1L,.Machine$integer.max)
        state <- load_state(initial,"batches",total)
        while (sequence<total) {
            index <- sequence+1L
            state <- step(state,index)
            save_state(state,"batches",index,total)
        }
        state
    }
}
"""
