"""Small, serializable evidence about a dispatched computation. Never store code or paths."""
import ast
import hashlib
import os
import re
import secrets
import time


def _version_facts(details, language):
    if not isinstance(details, dict) or details.get("language") != language:
        return {}
    result = {}
    version = details.get("version")
    if isinstance(version, str) and re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,3}){2}", version):
        result["version"] = version
    revision = details.get("packageRevision")
    if isinstance(revision, str) and re.fullmatch("[a-f0-9]{64}", revision):
        result["packageRevision"] = revision
        if type(details.get("projectPackages")) is bool:
            result["projectPackages"] = details["projectPackages"]
    return result


def _unconfirmed(reply, missing_exit):
    status = reply.get("httpStatus")
    return (reply.get("effectUnknown") or reply.get("effectState") == "effect_unknown"
            or (missing_exit and reply.get("ok") is not False)
            or (type(status) is int and status in {502,503,504}))


def _rpc_result(reply):
    if not isinstance(reply, dict):
        reply = {"effectUnknown": True}
    rc = reply.get("exitCode")
    missing_exit = type(rc) is not int
    if missing_exit:
        rc = 1
    result = dict(ok=rc == 0, exitCode=rc, stdout=str(reply.get("stdout", "")), stderr=str(reply.get("stderr", "")),
                  executor="docker", transport="project_rpc")
    if _unconfirmed(reply, missing_exit):
        result.update(ok=False, effectUnknown=True, effectState="effect_unknown",
                      error="未收到有效的项目沙箱执行回执。可能已经写入文件，请核对工程和运行状态后再决定是否重试。")
    elif reply.get("ok", True) is not True or reply.get("error"):
        result.update(ok=False, error=reply.get("error") or result["stderr"] or "项目沙箱执行失败")
    return result


_SCIENTIFIC_DISTRIBUTIONS = {
    name:name for name in ("numpy", "pandas", "scipy", "matplotlib", "statsmodels",
                          "seaborn", "torch", "openpyxl", "sympy", "pyarrow", "polars",
                          "xarray", "plotly", "networkx")
} | {"sklearn":"scikit-learn", "PIL":"pillow"}


def python_packages(code):
    """Direct imports in the original program, before checkpoint helpers are injected."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, RecursionError, ValueError, OverflowError):
        return ()
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            roots.add(node.module.split(".")[0])
    return tuple(sorted(_SCIENTIFIC_DISTRIBUTIONS[name] for name in roots & _SCIENTIFIC_DISTRIBUTIONS.keys()))


def package_proofs(signal, count):
    """Short labels explain a mismatch. The full revision always gates execution."""
    if not isinstance(signal, str) or len(signal) != count * 17 or not re.fullmatch(r"(?:[vm][a-f0-9]{16})+", signal):
        return ()
    return tuple(signal[i:i+17] for i in range(0, len(signal), 17))


def environment_summary(runtime, transport):
    """Project only environment fields supported by the original execution transport."""
    language = runtime.get("language")
    if transport == "project_rpc" and language in ("python", "r"):
        # A zero revision is a valid empty *project* package snapshot.
        return _version_facts(runtime, language)
    if transport != "host" or language != "python":
        return {}
    facts = _version_facts(runtime, language)
    facts.pop("projectPackages", None)
    # Host Python uses zeros to signal that metadata could not be read.
    if facts.get("packageRevision") == "0"*64:
        facts.pop("packageRevision")
    proofs = runtime.get("packageProofs")
    if "packageRevision" in facts and isinstance(proofs, str) and len(proofs) <= 17*32:
        if package_proofs(proofs, len(proofs)//17):
            facts["packageProofs"] = proofs
    return facts


class PythonStartup:
    """Per-launch signal from the verified site hook, before running the user's script."""
    def __init__(self, packages=(), *, detailed=False):
        self.token = secrets.token_hex(16)
        self.count = len(packages) if detailed else 0
        self.request = self.token + (":" if self.count else "") + ",".join(packages)
        self.size = len(self.token) + 9 + (64 if packages else 0) + self.count * 17
        self.version = None
        self.package_revision = None
        self.package_proofs = None

    def _receive(self, payload):
        digits, revision = payload[:9], payload[9:73]
        if not digits.isdigit() or (revision and not re.fullmatch(b"[0-9a-f]{64}", revision)):
            return False
        self.version = ".".join(str(int(digits[i:i+3])) for i in (0,3,6))
        if revision and revision != b"0"*64:
            self.package_revision = revision.decode("ascii")
            details = payload[73:].decode("ascii", "replace")
            if package_proofs(details, self.count):
                self.package_proofs = details
        return True

    def filter_stderr(self, chunks):
        # Strip the one startup signal before any log truncation or UTF-8 decoding.
        marker = self.token.encode("ascii")
        pending = b""
        stream = iter(chunks)
        for chunk in stream:
            data = pending + chunk
            start = data.find(marker)
            end = start + self.size
            if start >= 0 and end <= len(data):
                payload = data[start+len(marker):end]
                if self._receive(payload):
                    yield data[:start]+data[end:]
                    yield from stream
                    return
            # A short pipe read may split the marker or its three version fields.
            if len(data) > self.size:
                yield data[:-self.size]
            pending = data[-self.size:]
        if pending:
            yield pending


def launcher_path_digest(executable):
    locator = os.path.normcase(os.path.abspath(executable))
    return hashlib.sha256(os.fsencode(locator)).hexdigest()


def _process_result(process, executable, image, facts, python_startup):
    rc, out, err = process
    if executable:
        facts["launcherPathSha256"] = launcher_path_digest(executable)
        if facts["language"] == "python" and python_startup and python_startup.version:
            facts["version"] = python_startup.version
            if python_startup.package_revision:
                facts["packageRevision"] = python_startup.package_revision
                if python_startup.package_proofs:
                    facts["packageProofs"] = python_startup.package_proofs
    if image:
        facts["image"] = image
    return dict(ok=rc == 0, exitCode=rc, stdout=out, stderr=err,
                executor="local" if executable else "docker",
                transport="host" if executable else "staged_docker")


def record(ctx, language, started, source, *, process=None, rpc=None, executable=None, image=None, python_startup=None):
    facts = dict(language=language, inputSha256=hashlib.sha256(source).hexdigest(),
                 elapsedMs=round((time.monotonic()-started)*1000))
    if call_id := getattr(ctx, "call_id", None):
        facts["callId"] = call_id
    if process is None:
        result = _rpc_result(rpc)
        if isinstance(rpc, dict):
            facts.update(_version_facts(rpc.get("runtime"), language))
    else:
        result = _process_result(process, executable, image, facts, python_startup)
    if language == "python" and not result["ok"] and not result.get("error") and "ModuleNotFoundError" in result["stderr"]:
        result["error"] = "Python 缺少所需模块。请核对已产生的文件和执行环境，确认后再重新运行。"
    result["runtime"] = facts
    return result
