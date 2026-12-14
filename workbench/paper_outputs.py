"""Ground editable deliverables in a single workspace member and its exact byte version."""
import base64
import hashlib
import os
from pathlib import Path
import re
import tempfile

from . import agent_tools


def replace_bytes(target, data):
    target.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent,delete=False) as handle:
        tmp=Path(handle.name)
        try:
            handle.write(data)
        except BaseException:
            handle.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp,target)
    finally:
        tmp.unlink(missing_ok=True)


def publish(ctx, outputs):
    prior = [(target,rel,target.read_bytes() if target.exists() else None,data) for target,rel,data in outputs]
    written = []
    change_count=len(ctx.file_changes)
    try:
        for target,rel,before,data in prior:
            ctx.guard()
            replace_bytes(target,data)
            written.append((target,before))
        for target,rel,before,data in prior:
            agent_tools._record_file_change(ctx,rel,target,before or b"",data,existed_before=before is not None)
    except BaseException:
        for target,before in reversed(written):
            if before is None: target.unlink(missing_ok=True)
            else: replace_bytes(target,before)
        del ctx.file_changes[change_count:]
        raise


def section_heading(line):
    return re.fullmatch(r"(?:[0-9.]+\s+)?(?:abstract|introduction|materials and methods|methods?|methodology|results?(?: and discussion)?|discussion|conclusions?|references|摘要|引言|材料与方法|研究方法|方法|实验结果|结果与讨论|结果|讨论|结论|参考文献)[:：]?",line,re.I)


def read_paper(ctx, path):
    target,rel = agent_tools.resolve_workspace_path(ctx.project_path,path)
    ctx.guard()
    if target.stat().st_size > 32*1024*1024:
        raise ValueError("论文超过 32 MiB，请选择节选文件")
    data=target.read_bytes()
    blocks=[]
    title=target.stem
    if target.suffix.lower()==".pdf":
        from pypdf import PdfReader
        from io import BytesIO
        pdf=PdfReader(BytesIO(data))
        if pdf.is_encrypted or not 1<=len(pdf.pages)<=120:
            raise ValueError("需要未加密、1 至 120 页的 PDF")
        title=pdf.metadata.title if pdf.metadata and pdf.metadata.title else title
        heading=""
        total=0
        for i,page in enumerate(pdf.pages,1):
            text=page.extract_text() or ""
            total+=len(text)
            if total>500000: raise ValueError("论文超过 500000 字符，请选择节选文件")
            for line in text.splitlines():
                line=line.strip()
                if section_heading(line): heading=line
                elif line: blocks.append((f"p.{i}",heading,line))
    elif target.suffix.lower() in (".md",".txt",".tex",".typ"):
        text=data.decode("utf-8-sig")
        if len(text)>500000: raise ValueError("论文超过 500000 字符，请选择节选文件")
        heading=""
        for n,line in enumerate(text.splitlines(),1):
            line=line.strip()
            if not line: continue
            head=re.fullmatch(r"(#{1,6}|={1,6})\s+(.+)",line)
            tex=re.fullmatch(r"\\(title|(?:sub)*section)\*?\{(.+)\}",line)
            if head or tex:
                level,heading=(head or tex).groups()
                if level in ("#","=","title") and not blocks and title==target.stem: title=heading
            elif section_heading(line): heading=line
            else:
                blocks.append((f"L{n}",heading,line))
    else:
        raise ValueError("请选择 PDF、Markdown、TXT、TeX 或 Typst 论文")
    if not blocks: raise ValueError("论文缺少可提取文字，请选择含文字层的原件")
    return dict(path=rel,sha256=hashlib.sha256(data).hexdigest(),title=title,blocks=blocks)


_UNCONFIRMED_METHOD = re.compile(
    r"\b(?:not|no|never|cannot|unclear|uncertain|whether|previously|without|excluded?|omitted?|may|might|could|would|planned|proposed|future)\b"
    r"|未|没有|并非|不采用|不使用|排除|拟(?!合)|计划|可能|待确认",re.I)
_IMPLEMENTED_METHOD = re.compile(
    r"^\s*(?:we|this study)\s+(?:used|applied|measured|calibrated|performed|implemented|computed|recorded|collected|assayed|sequenced|tested|estimated|fitted|calculated|trained)\b"
    r"|^\s*(?:本研究|本实验|我们)(?:采用|使用|测量|校准|实施|采集|记录|计算|拟合)",re.I)


def method_passages(blocks):
    joined=[]
    for loc,heading,line in blocks:
        if joined:
            prior,section,text=joined[-1]
            consecutive=loc.startswith("p.") or (loc.startswith("L") and prior.split("–")[-1].startswith("L") and
                int(loc[1:])==int(prior.split("–")[-1][1:])+1)
            abbreviated=bool(re.search(r"\b(?:i\.e|e\.g|vs|approx|fig|eq|dr)\.$",text,re.I))
            if heading==section and consecutive and re.search(r"method|procedure|方法|实施",heading,re.I) and (abbreviated or not re.search(r'[.!?。！？]["”)]?$',text)):
                joined[-1]=(prior.split("–")[0]+"–"+loc if prior!=loc else loc,section,text+" "+line)
                continue
        joined.append((loc,heading,line))
    return joined


def grounded_args(ctx,args,kind):
    src=read_paper(ctx,args["source_path"])
    sha=src["sha256"]
    if args.get("expected_sha") and args["expected_sha"]!=sha:
        raise ValueError("所选论文已改变，请重新选择")
    blocks=method_passages(src["blocks"]) if kind=="patent" else src["blocks"]
    origin=f'{src["path"]} · SHA-256 {sha}'
    # Paginate complete source passages; a middle result or negative qualifier must survive.
    import textwrap
    excerpts=[]
    for loc,heading,line in blocks:
        lines=textwrap.wrap(line,width=320,break_long_words=True,break_on_hyphens=False,
                            replace_whitespace=False,drop_whitespace=True)
        excerpts.extend((loc,heading,segment) for segment in lines)
    default=f'releases/{Path(src["path"]).stem}-{sha[:16]}.'+("pptx" if kind=="pptx" else "docx")
    if not args.get("output_path"): args={**args,"output_path":default}
    extension=".pptx" if kind=="pptx" else ".docx"
    final_name=str(args["output_path"]).strip()
    if not final_name.lower().endswith(extension): final_name+=extension
    out,_=agent_tools.resolve_workspace_path(ctx.project_path,final_name)
    original,_=agent_tools.resolve_workspace_path(ctx.project_path,src["path"])
    if out==original or (kind=="patent" and out.with_suffix(".md")==original):
        raise ValueError("交付物与论文原件重名，请选择其他输出路径")
    args={**args,"output_path":final_name}
    if kind=="pptx":
        slides=[]
        for loc,heading,line in excerpts:
            title=heading or f"论文摘录 · {loc}"
            if (slides and slides[-1]["title"]==title
                    and sum(map(len,slides[-1]["bullets"]))+len(line)<320):
                slides[-1]["bullets"].append(f"{loc} · {line}")
            else:
                slides.append({"title":title,"bullets":[f"{loc} · {line}"],"notes":origin+" · "+loc})
        prepared=dict(args,title=src["title"],subtitle=origin,slides=slides)
    else:
        source_map=[dict(id=f"S{i}",support="explicit",summary=f"{loc} · {heading} · {line}") for i,(loc,heading,line) in enumerate(blocks,1)]
        methods = []
        for row, (_, heading, original) in zip(source_map, blocks):
            if not re.search(r"method|procedure|方法|实施",heading,re.I):
                continue
            # Consider the complete source passage; wrapping must not detach a qualifier.
            if _UNCONFIRMED_METHOD.search(original) or not _IMPLEMENTED_METHOD.search(original):
                continue
            methods.append(row)
        # Only an explicitly identified technical method can seed a candidate claim.
        claims=[f'1. 供发明人核实的候选方法表述，原文摘自 {m["id"]}：{m["summary"]}（保护范围待发明人确认）。' for m in methods[:1]]
        prepared=dict(args,invention_title=src["title"],summary=origin+"\n"+"\n".join(x["summary"] for x in source_map if re.search(r"result|conclus|结果|结论",x["summary"],re.I)),
                      source_map=source_map,claims=claims,embodiments=[m["summary"] for m in methods],
                      technical_field="见所选论文；拟申请的技术领域待确认。",background="原文证据及位置见映射表，现有技术待核对。")
    return prepared,dict(path=src["path"],sha256=sha,excerptCount=len(excerpts),inputBlocks=len(blocks))
