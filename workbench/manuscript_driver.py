"""Offline compiler and document readers. Executed only in a dedicated container."""
import base64
import io
import gzip
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys

WORK=Path(os.environ.get("SCIAUTO_MANUSCRIPT_WORK", "/tmp/sciauto")).resolve()
MAX_PDF=128*1024*1024
# This file also runs as a standalone script inside the compiler.
TEXT_SUFFIXES = (".tex", ".bib", ".typ", ".csv", ".cls", ".sty", ".bst")
ASSET_SUFFIXES = (".png", ".jpg", ".jpeg", ".pdf", ".svg", ".eps")


def encoded(path):
    if not path.is_file() or path.stat().st_size>MAX_PDF:raise ValueError("输出缺失或超过 128 MiB")
    return base64.b64encode(path.read_bytes()).decode("ascii")


def metadata_text(metadata,field,limit):
    return str(getattr(metadata,field,None) or "")[:limit]


def pages(args):
    from pypdf import PdfReader
    pdf=PdfReader(io.BytesIO(base64.b64decode(args["data"],validate=True)))
    if pdf.is_encrypted or not 1<=len(pdf.pages)<=2000:raise ValueError("需要未加密、1 至 2000 页的 PDF")
    first = pdf.pages[0].extract_text() or ""
    text = [" ".join(first.split())]
    text.extend(" ".join((pdf.pages[i].extract_text() or "").split()) for i in range(1, len(pdf.pages)))
    if not any(text) and not args.get("allowScan"):raise ValueError("PDF 没有可检索文字层")
    if sum(map(len,text))>8000000:raise ValueError("文献文字超过索引容量")
    meta=pdf.metadata
    meta_items=meta.items() if hasattr(meta,"items") else (vars(meta).items() if meta is not None and hasattr(meta,"__dict__") else ())
    return {"pages":text,"title":metadata_text(meta,"title",300),"author":metadata_text(meta,"author",240),
            "firstPageHeader":first[:12000],
            "metadataDoi":" ".join(str(v) for k,v in meta_items if str(k).lower() in ("/doi","doi"))}


def call(argv):
    try:
        return subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              encoding="utf8", errors="replace", timeout=90, cwd=WORK)
    except FileNotFoundError as exc:
        raise ValueError(f"缺少排版工具 {argv[0]}") from exc


def diagnostic(log, names=("main.tex",)):
    locations=re.findall(r"(?m)^(.+?):(\d+):\s*([^\n]+)",log)
    locations.extend((path,line,msg) for msg,line,path in
                     re.findall(r"(?m)^(.+?)---line (\d+) of file (.+)$",log))
    for path,line,message in locations:
        name=PurePosixPath(path.strip().replace("\\","/")).as_posix().removeprefix("./")
        if name in names:return {"file":name,"line":int(line),"message":message[:500]}
    detail=next((line for line in log.splitlines() if line.startswith(("!","I couldn't","I found no","Warning--"))),None)
    return {"line":None,"message":detail or "LaTeX 编译失败，未报告可定位行"}


def write_manuscript(args):
    package=args.get("package") or {"entry":"main."+args.get("kind","tex"),"files":{}}
    entry=package["entry"]
    for name,value in {**package["files"],entry:args["source"]}.items():
        path=WORK/name
        if WORK not in path.resolve().parents:raise ValueError("无效文稿路径")
        path.parent.mkdir(parents=True,exist_ok=True)
        if path.suffix.lower() in TEXT_SUFFIXES:
            path.write_text(value,encoding="utf8")
        else:
            path.write_bytes(base64.b64decode(value,validate=True))
    return entry, {entry,*package["files"]}


def latex_steps(cmd):
    yield cmd
    if any(WORK.rglob("*.bcf")):
        yield ["biber","main"]
        yield cmd
    elif any(r"\bibdata{" in f.read_text("utf8",errors="replace") for f in WORK.rglob("*.aux")):
        yield ["bibtex","main"]
        yield cmd
    yield cmd


def _detect_tex_engine(entry: str) -> str:
    src_p = WORK / entry
    if src_p.is_file():
        head = src_p.read_text("utf8", errors="replace")[:512]
        m = re.search(r"(?im)^%\s*!TEX\s+(?:TS-)?program\s*=\s*(xelatex|pdflatex|lualatex)\b", head)
        if m:
            return m.group(1).lower()
    return "xelatex"


def portable_sync(path, names):
    """Retain source mappings across separate compile and lookup workspaces."""
    if not path.is_file():
        return ""
    compressed = io.BytesIO()
    if path.stat().st_size > MAX_PDF:
        raise ValueError("SyncTeX 文件超过大小上限")
    with gzip.open(path, "rb") as source, gzip.GzipFile(fileobj=compressed, mode="wb", mtime=0) as target:
        for line in source:
            match = re.fullmatch(rb"(Input:\d+:)([^\r\n]+)(\r?\n)?", line)
            if match:
                candidate = (WORK / os.fsdecode(match[2])).resolve()
                if candidate.is_relative_to(WORK):
                    relative = candidate.relative_to(WORK).as_posix()
                    if relative in names:
                        line = match[1] + b"./" + os.fsencode(relative) + (match[3] or b"")
            target.write(line)
    return base64.b64encode(compressed.getvalue()).decode("ascii")


def latex(entry,names,*,allow_draft_warnings=False):
    eng_bin = _detect_tex_engine(entry)
    cmd=[eng_bin,"-no-shell-escape","-interaction=nonstopmode","-halt-on-error","-file-line-error","-synctex=1","-jobname=main","./"+entry]
    steps=[]
    for argv in latex_steps(cmd):
        steps.append(argv[0])
        result=call(argv)
        if result.returncode:return {"ok":False,"error":diagnostic(result.stdout,names),"steps":steps}
    warnings = [m.group(0)[:500] for m in re.finditer(r"(?im)^LaTeX Warning: (?:(?:Citation|Reference) [^\n]+?undefined|Label [^\n]+?multiply defined)[^\n]*", result.stdout)]
    if warnings and not allow_draft_warnings:
        return {"ok":False,"error":{"line":None,"message":warnings[0]},"steps":steps}
    sync_p = WORK / "main.synctex.gz"
    ver_out = call([eng_bin, "--version"]).stdout.splitlines()
    out = {"ok":True,"pdf":encoded(WORK/"main.pdf"),"sync":portable_sync(sync_p, names),
           "engine":ver_out[0] if ver_out else eng_bin,"steps":steps}
    if warnings:
        out["warnings"] = warnings
    return out


def typst_diagnostic(error,names):
    issue={"line":None,"message":str(error)[:500]}
    detail=getattr(error,"diagnostic","") or ""
    match=re.search(r"(?m)^\s*[┌╭]─\s*(.+?):(\d+):\d+\s*$",detail)
    if not match:return issue
    path=(WORK / match[1]).resolve()
    if not path.is_relative_to(WORK.resolve()):return issue
    name=path.relative_to(WORK.resolve()).as_posix()
    return issue|{"file":name,"line":int(match[2])} if name in names else issue


def typst_cli_diagnostic(log, names):
    msg_lines = [ln.strip() for ln in log.splitlines() if ln.strip()]
    headline = next((ln for ln in msg_lines if ln.lower().startswith("error:")), msg_lines[0] if msg_lines else "Typst 编译失败")
    issue = {"line": None, "message": headline[:500]}
    match = re.search(r"(?m)^\s*[┌╭]─\s*(.+?):(\d+):\d+\s*$", log)
    if not match:
        return issue
    raw_rel = match.group(1).strip().replace("\\", "/")
    path = (WORK / raw_rel).resolve()
    if not path.is_relative_to(WORK.resolve()):
        return issue
    name = path.relative_to(WORK.resolve()).as_posix()
    return issue | {"file": name, "line": int(match.group(2))} if name in names else issue


def typst_build(entry,names):
    try:
        import typst
    except ImportError:
        res = call(["typst", "compile", "--root", str(WORK), str(WORK / entry), str(WORK / "main.pdf")])
        if res.returncode:
            return {"ok": False, "error": typst_cli_diagnostic(res.stdout or "", names)}
        ver_out = call(["typst", "--version"]).stdout.splitlines()
        return {"ok": True, "pdf": encoded(WORK / "main.pdf"), "sync": "", "engine": ver_out[0] if ver_out else "typst-cli"}
    from importlib.metadata import version
    try:
        typst.compile(str(WORK/entry),root=str(WORK),output=str(WORK/"main.pdf"))
    except typst.TypstError as error:
        return {"ok":False,"error":typst_diagnostic(error,names)}
    return {"ok":True,"pdf":encoded(WORK/"main.pdf"),"sync":"","engine":"typst-py "+version("typst")}


def compile_source(args):
    kind=args["kind"]
    if kind not in ("tex","typ"):raise ValueError("不支持的文稿类型")
    if args.get("clean"):
        return clean_latex(args)
    entry,names=write_manuscript(args)
    return latex(entry,names,allow_draft_warnings=bool(args.get("allowDraftWarnings"))) if kind=="tex" else typst_build(entry,names)


def clean_latex(args):
    if args["kind"]!="tex" or any(WORK.iterdir()):
        raise ValueError("从头编译需要专用的空 LaTeX 临时目录")
    entry,names=write_manuscript(args)
    result=latex(entry,names)
    artifacts=("main.aux","main.bbl","main.blg","main.log","main.pdf","main.synctex.gz")
    outputs=[name for name in artifacts if name not in names and (WORK/name).is_file()]
    return result|{"workspace":{"initialFiles":0,"outputs":outputs}}


def synctex(args):
    for name,key in (("main.pdf","pdf"),("main.synctex.gz","sync")):
        (WORK/name).write_bytes(base64.b64decode(args[key],validate=True))
    entry,names=write_manuscript(args)
    filename=args.get("file") or entry
    point=args["point"]
    if isinstance(point,int):
        out=call(["synctex","view","-i",f"{point}:1:./{filename}","-o","main.pdf"]).stdout
        keys=("Page","x","y","W","H")
    else:
        out=call(["synctex","edit","-o","{}:{}:{}:main.pdf".format(*point)]).stdout
        keys=("Line",)
    return position(out,keys,names if args.get("package") else None)


def position(output,keys,names=None):
    record_start = "Input" if keys==("Line",) else "Page"
    for record in re.split(r"(?m)(?=^"+record_start+r":)",output):
        fields=dict(re.findall(r"(?m)^([A-Za-z]+):([^\n]+)$",record))
        source={}
        if record_start=="Input":
            path=(WORK/fields.get("Input","")).resolve()
            if not path.is_relative_to(WORK.resolve()):continue
            file=path.relative_to(WORK.resolve()).as_posix()
            if file not in (names or {"main.tex"}):continue
            source={"file":file} if names else {}
        if all(key in fields for key in keys):
            return source|{key:float(fields[key]) for key in keys}
    raise ValueError("该位置没有 SyncTeX 映射")


def read_clip(entry):
    import wave
    contents=base64.b64decode(entry,validate=True)
    with wave.open(io.BytesIO(contents)) as wav:
        if (wav.getframerate(),wav.getsampwidth(),wav.getnchannels())!=(16000,2,1):
            raise ValueError("请选择 16 kHz 单声道、16 位 PCM WAV")
        if not 1<=wav.getnframes()<=16000*3600:raise ValueError("录音须在一小时内")
        samples=wav.readframes(wav.getnframes())
        if len(samples)!=wav.getnframes()*2:raise ValueError("WAV 文件截断")
    return samples


def transcript(args):
    import numpy as np
    from faster_whisper import WhisperModel
    from importlib.metadata import version
    model=WhisperModel("/opt/sciauto-small",device="cpu",compute_type="int8",cpu_threads=2,local_files_only=True)
    clips=[]
    chunk_samples = 16000 * 30
    for entry in args["clips"]:
        signal=np.frombuffer(read_clip(entry),dtype="<i2").astype(np.float32)/32768.0
        if len(signal) <= 16000 * 60:
            segments,info=model.transcribe(signal,beam_size=1,temperature=0,word_timestamps=True)
            segments=list(segments)
            words=[{"word":w.word,"start":w.start,"end":w.end} for segment in segments for w in segment.words]
            clips.append({"text":"".join(s.text for s in segments).strip(),"language":info.language,"seconds":info.duration,"words":words})
        else:
            all_text, all_words, lang = [], [], "en"
            for start_idx in range(0, len(signal), chunk_samples):
                win = signal[start_idx : start_idx + chunk_samples]
                offset_s = start_idx / 16000.0
                segs, info = model.transcribe(win, beam_size=1, temperature=0, word_timestamps=True)
                segs = list(segs)
                lang = getattr(info, "language", lang) or lang
                all_text.extend(s.text for s in segs)
                all_words.extend({"word": w.word, "start": round(offset_s + w.start, 3), "end": round(offset_s + w.end, 3)} for s in segs for w in s.words)
            clips.append({"text": "".join(all_text).strip(), "language": lang, "seconds": round(len(signal) / 16000.0, 3), "words": all_words})
    return {"clips":clips,"engine":"faster-whisper "+version("faster-whisper"),"model":"Systran/faster-whisper-small@536b0662742c02347bc0e980a01041f333bce120"}


def speaker_segments(engine,signal):
    seconds=len(signal)/engine.sample_rate
    labels={};turns=[]
    for item in engine.process(signal).sort_by_start_time():
        start=max(0.,item.start);end=min(seconds,item.end)
        if start>=end:continue
        label=labels.setdefault(item.speaker,len(labels)+1)
        turns.append({"speaker":label,"start":round(start,3),"end":round(end,3)})
    return turns


def annotate_words(words,turns):
    for word in words:
        overlap=[(min(word["end"],t["end"])-max(word["start"],t["start"]),t["speaker"]) for t in turns]
        best,speaker=max(overlap,default=(0,None));word["speaker"]=speaker if best>0 else None


def diarize(args):
    import sherpa_onnx as so
    import numpy as np
    from importlib.metadata import version
    folder="/opt/sciauto-speakers/"
    segmentation=so.OfflineSpeakerSegmentationPyannoteModelConfig(model=folder+"segmentation.onnx")
    config=so.OfflineSpeakerDiarizationConfig(segmentation=so.OfflineSpeakerSegmentationModelConfig(pyannote=segmentation),
        embedding=so.SpeakerEmbeddingExtractorConfig(model=folder+"embedding.onnx"),clustering=so.FastClusteringConfig(threshold=.5))
    engine=so.OfflineSpeakerDiarization(config)
    result=transcript(args)
    for entry,clip in zip(args["clips"],result["clips"]):
        signal=np.frombuffer(read_clip(entry),dtype="<i2").astype(np.float32)/32768.
        clip["turns"]=speaker_segments(engine,signal)
        annotate_words(clip["words"],clip["turns"])
    result["diarization"]={"engine":"sherpa-onnx "+version("sherpa-onnx"),"segmentation":"Reverb v1","embedding":"3D-Speaker CAM++","threshold":.5,"speakerCount":"automatic"}
    return result


def dataset(args):
    import csv, hashlib, sqlite3
    raw=Path("/opt/sciauto/iris.csv").read_bytes()
    digest=hashlib.sha256(raw).hexdigest()
    if digest!="9cc1c345c71bcc9b486b74cbf6063fa66f4bb5e0f603a4b3c3471ec2e5e8e355":raise ValueError("Iris 数据摘要不匹配")
    records=csv.DictReader(io.StringIO(raw.decode("utf-8")))
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE iris(species TEXT,petal_length REAL)")
        db.executemany("INSERT INTO iris VALUES(?,?)",((r["species"],float(r["petal_length"])) for r in records))
        rows=db.execute("SELECT species,COUNT(*),ROUND(AVG(petal_length),3) FROM iris GROUP BY species ORDER BY species").fetchall()
    return {"dataset":"seaborn-data/iris","source":"https://github.com/mwaskom/seaborn-data/blob/master/iris.csv","sha":digest,"columns":["species","count","mean_petal_length"],"rows":rows}


if __name__=="__main__":
    WORK.mkdir();os.chdir(WORK)
    try:
        method,args=json.load(sys.stdin)
        value={"pages":pages,"compile":compile_source,"sync":synctex,"audio":transcript,"diarize":diarize,"dataset":dataset}[method](args)
        print(json.dumps(value,ensure_ascii=True))
    except Exception as error:
        msg=str(error)[:500] if isinstance(error,ValueError) else "文件无法读取或处理"
        print(json.dumps({"failure":msg},ensure_ascii=True))
