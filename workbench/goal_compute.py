"""Pure computations shared by the desktop and its bounded parallel workers."""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter_ns

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from workbench import goal_artifacts as artifacts


def calculate(job):
    tool = job["tool"]
    if tool == "table":
        return artifacts.table(job["source"],job["spec"])
    if tool == "chart":
        return artifacts.chart(job["table"])
    if tool == "inspect":
        return {"fields":job["spec"], "sample":job["source"].splitlines()[:4]}
    if tool == "verify":
        return artifacts.verify(job["source"],job["spec"],job["table"],job["chart"])
    raise ValueError("未知科研计算")


def measured(call, *args):
    start = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    tick = perf_counter_ns()
    result = call(*args)
    end = perf_counter_ns()
    return result, {"start":start, "end":datetime.now(timezone.utc).isoformat(timespec="microseconds"),
                    "startNs":str(tick), "endNs":str(end), "pid":os.getpid()}


def main():
    job = json.loads(sys.stdin.buffer.readline())
    print("ready",flush=True)
    if sys.stdin.buffer.readline() != b"run\n":
        return
    try:
        result, timing = measured(calculate, job)
        print(json.dumps({"result":result,"timing":timing},ensure_ascii=True),flush=True)
    except (KeyError, ValueError, ArithmeticError) as error:
        print(json.dumps({"error":str(error)[:240]},ensure_ascii=True),flush=True)


if __name__ == "__main__":
    main()
