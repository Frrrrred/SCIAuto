"""Record and close each task-owned read-only mount around a caller's verification."""
import json
import os
from pathlib import Path
import subprocess

if __package__:
    from .projected_entry import digest, held
    from .report_privacy import public_value, redact, reraise_public
else:
    from projected_entry import digest, held
    from report_privacy import public_value, redact, reraise_public


def storage(action, medium, *extra):
    shell = Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run([str(shell),"-NoProfile","-NonInteractive","-File",
                             str(Path(__file__).with_name("medium.ps1")),action,str(medium),*extra],capture_output=True)
    if result.returncode:
        raise RuntimeError(redact(result.stderr.decode(errors="replace"))[-1800:])
    if action == "detach":
        return None
    return json.loads(result.stdout.decode("utf-8-sig")) if result.stdout.strip() else None


def record(out, ordinal, event, values):
    with (out / f"{ordinal}-{event}.json").open("x", encoding="utf8") as stream:
        stream.write(json.dumps(public_value(values), indent=2))
        stream.flush()
        os.fsync(stream.fileno())


def check(args, observe):
    args.out.mkdir(exist_ok=True,parents=True)
    raw = args.capsule.read_bytes()
    if digest(raw) != args.expected:
        raise ValueError("capsule differs before mount")
    capsule = json.loads(raw)
    runs = []
    with held(args.medium) as backing:
        if digest(backing.read()) != capsule["medium_sha256"]:
            raise ValueError("medium differs before mount")
        for n in args.rounds:
            runs.append(visit(args,n,capsule,observe))
    if 2 in args.rounds:
        first, second = [json.loads((args.out/f"{n}-attached.json").read_bytes())["Root"] for n in (1, 2)]
        distinct = bool(first and second and os.path.normcase(os.path.normpath(first)) != os.path.normcase(os.path.normpath(second)))
        record(args.out, "combined", "verdict", {"capsule":args.expected, "medium":capsule["medium_sha256"],
            "visits":[digest((args.out/f"{n}-completed.json").read_bytes()) for n in (1,2)],
            "accepted":distinct, "reason":"distinct-volume-paths" if distinct else "same-volume-path"})
        if not distinct:
            raise ValueError("both mounts resolved to the same volume path")
    return runs


def visit(args,n,capsule,observe):
    before = storage("status",args.medium)
    if before["Attached"]:
        raise ValueError("the medium was already mounted")
    if n == 2:
        require_first_closure(args,capsule)
    record(args.out,n,"attempt",{"before":before,"capsule":args.expected,"medium":capsule["medium_sha256"]})
    info = storage("attach",args.medium)
    try:
        record(args.out,n,"attached",info)
        result = public_value(observe(args,n,capsule["image"]))
        record(args.out,n,"observation",result)
    except Exception as exc:
        message = redact(str(exc))
        record(args.out,n,"failure",{"type":type(exc).__name__,"message":message})
        reraise_public(exc)
    finally:
        storage("detach",args.medium,info["Device"])
        after = storage("status",args.medium)
        if after["Attached"]:
            raise RuntimeError("medium remains mounted")
        record(args.out,n,"detached",after)
    result["detached"] = True
    record(args.out,n,"completed",result)
    return result


def require_first_closure(args,capsule):
    try:
        attempt = json.loads((args.out/"1-attempt.json").read_bytes())
        end = json.loads((args.out/"1-detached.json").read_bytes())
        observed = (attempt["capsule"],attempt["medium"],Path(end["Backing"]),end["Attached"])
    except (OSError,ValueError,KeyError,TypeError) as exc:
        raise ValueError("first mount has no confirmed closure") from exc
    if observed != (args.expected,capsule["medium_sha256"],args.medium,False):
        raise ValueError("first mount belongs to a different release or remains attached")
    try:
        observation = json.loads((args.out/"1-observation.json").read_bytes())
        completed = json.loads((args.out/"1-completed.json").read_bytes())
        attached = json.loads((args.out/"1-attached.json").read_bytes())
        valid = (completed == dict(observation, detached=True) and bool(attached["Root"])
                 and not (args.out/"1-failure.json").exists())
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise ValueError("first mount has no completed observation") from exc
    if not valid:
        raise ValueError("first mount has no completed observation")
