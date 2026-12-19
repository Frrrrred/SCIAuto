"""Opt-in, interactive-user acceptance. Load the verified Windows wheel, never the checkout."""
import argparse
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import runpy
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile


HERE = Path(__file__).resolve().parent


def _unpack(packages, dist, commit, target):
    hashes = dist["verify"](packages)
    manifest = dist["verify_revision"](packages, commit)
    with ZipFile(packages / (dist["STEM"] + "-quick.zip")) as z:
        payload = z.read("SCIAuto/" + manifest["wheel"])
    if hashlib.sha256(payload).hexdigest() != manifest["wheelSHA256"]:
        raise ValueError("wheel")
    with ZipFile(io.BytesIO(payload)) as z:
        z.extractall(target)
    sys.path[:0] = [str(target), str(target / "frontend")]
    return hashes


def _isolate(home):
    # Keep the CLI's own login location. The application has a blank user profile.
    from workbench import codex_locator
    binary, _ = codex_locator.locate()
    if any(os.getenv(k) for k in ("OPENAI_BASE_URL", "CODEX_OPENAI_BASE_URL", "CHATGPT_BASE_URL")):
        raise ValueError("overridden route")
    codex = Path(os.getenv("CODEX_HOME") or Path.home() / ".codex").resolve()
    retain = ("PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PROGRAMDATA", "PATHEXT",
              "LANG", "LC_ALL", "HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY")
    for key in list(os.environ):
        if key.upper() not in retain:
            del os.environ[key]
    os.environ.update(CODEX_HOME=str(codex), SCIAUTO_CODEX_EXE=binary, SCIAUTO_BIND_HOST="127.0.0.1",
                      SCIAUTO_DISABLE_EXTERNAL_SKILLS="1", HOME=str(home), USERPROFILE=str(home))
    for key in ("LOCALAPPDATA", "APPDATA", "TEMP", "TMP", "SCIAUTO_HOME", "SCIAUTO_DESKTOP_STATE",
                "SCIAUTO_BLIND_VAULT_DIR", "SCIAUTO_SKILLS_DIR", "SCIAUTO_CC_SWITCH_HOME"):
        (home / key).mkdir()
        os.environ[key] = str(home / key)
    os.environ["SCIAUTO_CREDENTIALS_DIR"] = str(home / "credentials")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-live", action="store_true", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--packages", type=Path, required=True)
    parser.add_argument("--challenge", required=True)
    args = parser.parse_args()
    if not sys.flags.isolated or not re.fullmatch("[0-9a-f]{32}", args.challenge):
        parser.error("Use python -IB and a fresh 32-character hex challenge")
    dist = runpy.run_path(str(HERE / "clean/distribution.py"))
    cwd = Path.cwd()
    with TemporaryDirectory(prefix="sci-live-") as folder:
        root = Path(folder)
        hashes = _unpack(args.packages, dist, args.commit, root / "app")
        run = runpy.run_path(str(HERE / "live_turn.py"))["run"]
        try:
            os.chdir(root)
            _isolate(root)
            run(root)
        finally:
            os.chdir(cwd)
    print(json.dumps(dict(schemaVersion=1, sourceCommit=args.commit, packages=hashes,
                          testedAt=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                          challenge=args.challenge, provider="codex-official",
                          checks=dict(officialLogin=True, modelReply=True, webSearch=True, publicSource=True,
                                      skillLoaded=True, mcpCalled=True, multipleSources=True))))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Never print exception payloads from a model, credentials store or network peer.
        trace = exc.__traceback__
        while trace:
            print(Path(trace.tb_frame.f_code.co_filename).name, trace.tb_lineno, file=sys.stderr)
            trace = trace.tb_next
        sys.exit("Live check failed: " + type(exc).__name__)
