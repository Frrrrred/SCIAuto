"""Scoped public catalogue and visible publisher navigation, without project credentials."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from time import monotonic

import local_bibliography
from workbench import joint_plan


def search(query,guard):
    receipts, rows = local_bibliography.search(query,"plos",before=guard)
    services = [{k:v for k,v in r.items() if k in ("service","status","date","sha256","url","retryAfter")} for r in receipts]
    papers = [{k:r[k] for k in ("doi","title","year")} for r in rows if joint_plan.DOI.fullmatch(r["doi"])]
    return {"ok":bool(papers),"query":query,"services":services,"papers":papers[:12]}


_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def observed_process(program,code,folder,guard):
    limit=monotonic()+80
    with subprocess.Popen([program,"nodejs","-e",code],stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,
                          creationflags=_NO_WINDOW) as proc:
        try:
            while monotonic()<limit:
                guard()
                try:
                    _,error=proc.communicate(timeout=.25)
                    return proc.returncode,error
                except subprocess.TimeoutExpired:
                    continue
            raise TimeoutError("ego 出版页操作超时")
        except BaseException:
            (folder/"cancel").touch()
            try:proc.communicate(timeout=25)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
            raise


def browse(doi, section, guard):
    program = shutil.which("ego-browser.exe") or shutil.which("ego-browser")
    if not program:
        raise ValueError("本机 ego 未安装")
    module = Path(__file__).with_name("research-browser.mjs").as_uri()
    with tempfile.TemporaryDirectory(prefix="sciauto-publisher-") as tmp:
        entry = Path(tmp)/"observe.mjs"
        args = json.dumps([doi,section,(Path(tmp)/"cancel").as_posix()],ensure_ascii=True)
        receipt=Path(tmp)/"observation.json"
        entry.write_text(f"import {{observe}} from {json.dumps(module)};\n"
                         "import {writeFile} from 'node:fs/promises';\n"
                         f"await writeFile({json.dumps(receipt.as_posix())},JSON.stringify(await observe(...{args})));",encoding="utf8")
        code = "await import("+json.dumps(entry.as_uri())+")"
        status,error = observed_process(program,code,Path(tmp),guard)
        if status:
            raise ValueError("ego 出版页操作失败："+error.decode("utf8","replace")[:360])
        page=json.loads(receipt.read_bytes())
    return dict(page,doi=doi,ok=bool(page["paragraphs"]))
