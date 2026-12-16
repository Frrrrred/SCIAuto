"""Standalone installer acceptance check. Requires only Python's standard library on the host."""
from __future__ import annotations

import argparse
import http.client
import inspect
import json
import os
import re
import subprocess
import time

_STAGES = {
    "workbench": ("pair", "bridge", "workspace", "integrity", "cleanup"),
    "science": ("python", "r", "plot"),
    "paper": ("paper",),
    "typesetter": ("typst", "latex"),
}


class _Probe:
    """Sent on stdin to the installed workbench interpreter, with no imports from the host."""

    def __init__(self):
        from workbench import container_rpc
        self.rpc = container_rpc
        self.results = {}

    def check(self, stage, test):
        try:
            valid = bool(test())
        except Exception:
            # Neither IPC errors nor credentials belong on the installer's output stream.
            valid = False
        self.results[stage] = "ok" if valid else "failed"
        return valid

    def pairing(self):
        import os
        from pathlib import Path
        folder = os.environ.get("SCIAUTO_HOST_PAIR")
        if not folder:
            self.results.update(pair="unconfigured", bridge="unconfigured")
            return
        self.results["bridge"] = "blocked"
        try:
            from workbench.host_pair import HostPair
            if folder != "/run/sciauto-host-pair":
                raise ValueError
            pair = HostPair(Path(folder))
        except (PermissionError, FileNotFoundError):
            self.results["pair"] = "unreadable"
            return
        except Exception:
            self.results["pair"] = "invalid"
            return
        self.results["pair"] = "ok"
        if not self.check("bridge", lambda: pair.check_bridge() is True):
            self.results["bridge"] = "unreachable"

    def tools(self):
        import os
        info = self.rpc.check_paper_tools(os.environ["SCIAUTO_PAPER_MCP_URL"], timeout=8)
        return info["ok"] is True and info["toolCount"] > 0

    def dispatch(self, kind, **options):
        response = self.rpc.try_project_sandbox_exec(self.project, kind=kind, timeout_sec=45, **options)
        expected = "typesetter" if kind == "typeset" else "science"
        if response["ok"] is not True or response["role"] != expected:
            raise ValueError
        return response

    def regression(self, kind, code):
        import math
        values = self.dispatch(kind, code=code)["stdout"].split()
        return len(values) == 3 and all(
            math.isclose(float(v), target, rel_tol=1e-9) for v, target in zip(values, (2, 3, 6))
        )

    def science(self):
        python = """
import csv
import numpy as np
from scipy.stats import linregress
from matplotlib.figure import Figure
with open('sample.csv') as f:
    x, y = np.array(list(csv.reader(f))[1:], dtype=float).T
fit = linregress(x, y)
pred = fit.intercept + x * fit.slope
figure = Figure(figsize=(5, 3), dpi=110)
ax = figure.subplots()
ax.scatter(x, y)
ax.plot(x, pred)
figure.savefig('fit.png', dpi=110)
print(fit.slope, fit.intercept, np.square(y - pred).sum())
"""
        r = """
model <- lm(y ~ x, data = read.csv('sample.csv'))
cat(coef(model)[2], coef(model)[1], deviance(model))
"""
        self.check("python", lambda: self.regression("python", python))
        self.check("r", lambda: self.regression("r", r))
        self.check("plot", lambda: (self.project / "fit.png").read_bytes().startswith(
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x02&\x00\x00\x01J"
        ))

    def document(self, filename, source):
        import base64
        import io
        from pypdf import PdfReader
        (self.project / filename).write_text(source, encoding="ascii")
        encoded = self.dispatch("typeset", path=filename)["pdfBase64"]
        pdf = base64.b64decode(encoded, validate=True)
        pages = PdfReader(io.BytesIO(pdf)).pages
        if len(pages) != 1 or "SCIAuto2468" not in "".join(pages[0].extract_text().split()):
            return False
        return "science" not in self.roles or bool(pages[0].images.keys())

    def typeset(self):
        typ = "SCIAuto 2468\n"
        tex = r"\documentclass{article}\usepackage{graphicx}\begin{document}SCIAuto 2468"
        if "science" in self.roles:
            typ += '#image("fit.png",width:85%)'
            tex += r"\par\includegraphics[width=0.95\linewidth]{fit.png}"
        self.check("typst", lambda: self.document("paper.typ", typ))
        self.check("latex", lambda: self.document("paper.tex", tex + r"\end{document}"))

    def workspace(self, projects):
        import tempfile
        from pathlib import Path
        raw = b"x,y\n1,6\n2,5\n3,10\n4,11\n5,13\n6,15\n"
        self.results.update(workspace="failed", integrity="blocked", cleanup="blocked")
        try:
            scratch = tempfile.TemporaryDirectory(dir=projects, prefix=".sciauto-install-")
            self.results["cleanup"] = "failed"
            with scratch as path:
                self.project = Path(path)
                sample = self.project / "sample.csv"
                if self.check("workspace", lambda: sample.write_bytes(raw) == len(raw)):
                    if "science" in self.roles:
                        self.science()
                    if "typesetter" in self.roles:
                        self.typeset()
                    self.check("integrity", lambda: sample.read_bytes() == raw)
            self.results["cleanup"] = "ok"
        except OSError:
            pass

    def run(self, roles, projects="/data/projects"):
        self.roles = roles
        self.pairing()
        if "paper" in roles:
            self.check("paper", self.tools)
        self.workspace(projects)
        return self.results


def _home(port):
    """Wait for the actual desktop shell without using system proxy or following redirects."""
    deadline = time.monotonic() + 40
    while True:
        client = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            client.request("GET", "/")
            with client.getresponse() as reply:
                if reply.status == 200:
                    return b"SCIAuto" in reply.read(1024 * 1024)
        except (OSError, http.client.HTTPException):
            pass
        finally:
            client.close()
        if time.monotonic() > deadline:
            return False
        time.sleep(0.5)


def _engine(host):
    if not host:
        host = "npipe:////./pipe/docker_engine" if os.name == "nt" else "unix:///var/run/docker.sock"
    if not re.fullmatch(r"npipe:////\./pipe/[\w.-]+|unix:///(?!/)[^\r\n\x00]+", host):
        raise ValueError
    return host


def _client(binary, host):
    command = [binary, "--host", _engine(host)]
    env = os.environ.copy()
    for name in ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH"):
        env.pop(name, None)

    def run(*args, source=None):
        result = subprocess.run(
            [*command, *args], env=env, timeout=270 if source else 12,
            input=source, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True,
        )
        return result.stdout.decode("utf-8").strip()

    return run


def _target(docker, project, port):
    cid = docker("ps", "--no-trunc", "-q", "--filter", f"label=com.docker.compose.project={project}",
                 "--filter", "label=com.docker.compose.service=sciauto-web")
    if not re.fullmatch("[a-f0-9]{64}", cid):
        raise ValueError
    if docker("port", cid, f"{port}/tcp") != f"127.0.0.1:{port}":
        raise ValueError
    return cid


def _probe(docker, cid, roles):
    script = inspect.getsource(_Probe)
    script += f"\nimport json\nprint(json.dumps(_Probe().run({roles!r})))\n"
    raw = docker("exec", "-i", "--user", "sciauto", cid, "python3", "-IB", "-", source=script.encode())
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError
    valid = ("ok", "failed", "unconfigured", "unreadable", "invalid", "blocked", "unreachable")
    return {key: payload[key] if payload.get(key) in valid else "failed"
            for role in roles for key in _STAGES[role]}


def _selected(roles):
    parts = roles.split(",") if isinstance(roles, str) else roles
    chosen = {part.strip() for part in parts}
    if not chosen or not chosen <= _STAGES.keys():
        raise ValueError
    return sorted(chosen | {"workbench"})


def _passed(checks, require_pair):
    optional = not require_pair and checks.get("pair") == checks.get("bridge") == "unconfigured"
    return all(value == "ok" or (optional and key in {"pair", "bridge"}) for key, value in checks.items())


def run_checks(*, project, port, roles, docker_bin="docker", docker_host=None, require_pair=False):
    """Verify the selected roles using the same routes as a real project. Emit only stable status codes."""
    checks = {}
    stage = "docker"
    try:
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", project) or not 1024 <= port <= 65535:
            raise ValueError
        selected = _selected(roles)
        docker = _client(docker_bin, docker_host)
        cid = _target(docker, project, port)
        checks[stage] = "ok"
        stage = "workbench"
        if not _home(port):
            raise ValueError
        checks[stage] = "ok"
        stage = "probe"
        checks.update(_probe(docker, cid, selected))
    except subprocess.TimeoutExpired:
        checks[stage] = "timeout"
    except (TypeError, ValueError, OSError, subprocess.SubprocessError):
        checks[stage] = "failed"
    return {"ok": _passed(checks, require_pair), "checks": checks}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True)
    parser.add_argument("--roles", required=True)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--docker-host")
    parser.add_argument("--docker-bin", default="docker")
    parser.add_argument("--require-pair", action="store_true")
    report = run_checks(**vars(parser.parse_args(argv)))
    print(json.dumps(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
