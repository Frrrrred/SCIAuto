"""Review versions and local, labelled PR snapshots used to evaluate a candidate check."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

from sciauto import fs_atomic
from . import manuscript_io


def baseline(ctx, records, review_id):
    if not records:return {}
    scope=[getattr(ctx,"chat_id",""),getattr(getattr(ctx,"lease",None),"sid",""),review_id or getattr(ctx,"job_id","")]
    key=hashlib.sha256(json.dumps(scope).encode()).hexdigest()
    path=Path(ctx.project_path)/".sciauto"/"review_baselines"/(key+".json")
    path.parent.mkdir(parents=True,exist_ok=True)
    current={r["path"]:r["sha"] for r in records}
    with fs_atomic.cross_process_lock(path.with_suffix(".lock")):
        first=fs_atomic.read_json_state(path,lambda:None)
        if first is None:
            first=current
            fs_atomic.atomic_write_json(path,first)
        elif not isinstance(first,dict) or not all(isinstance(v,str) and re.fullmatch(r"[0-9a-fA-F]{64}",v) for v in first.values()):
            raise ValueError("评审基线摘要无效，原文件已保留")
    return dict(reviewId=review_id or getattr(ctx,"job_id",""),firstDispatch=first,current=current,
                cumulativeChanges=[p for p in sorted(set(first)|set(current)) if first.get(p)!=current.get(p)])


def evaluate_check(root, needle, cases):
    if not isinstance(needle,str) or not needle.strip() or not cases:
        raise ValueError("需要候选检查及已标记的对照")
    records=[]
    for case in cases:
        commit=case.get("commit","")
        if not re.fullmatch(r"[0-9a-f]{40,64}",commit) or type(case.get("expectedHit")) is not bool:
            raise ValueError("请提供完整本地提交及预期判断")
        _,rel=manuscript_io.check_path(root,case["path"],write=False)
        if rel.casefold().startswith((".sciauto/",".git/")):raise ValueError("检查范围须为项目文件")
        cmd=["git","-C",str(root),"show","--no-ext-diff",commit+":"+rel]
        # Windows putenv can drop empty values from Git's numbered configuration.
        raw=subprocess.run(cmd,capture_output=True,check=True,timeout=8,env=os.environ.copy()).stdout
        text=raw.decode("utf8")
        lines=[i for i,s in enumerate(text.splitlines(),1) if needle in s]
        records.append(dict(commit=commit,path=rel,sourceSha256=hashlib.sha256(raw).hexdigest(),lines=lines,
                            expectedHit=case["expectedHit"],actualHit=bool(lines)))
    positive=any(r["expectedHit"] for r in records)
    negative=any(not r["expectedHit"] for r in records)
    return dict(rule=needle,ruleSha256=hashlib.sha256(needle.encode()).hexdigest(),cases=records,
                rounds=len(records),qualified=positive and negative and all(r["expectedHit"]==r["actualHit"] for r in records))
