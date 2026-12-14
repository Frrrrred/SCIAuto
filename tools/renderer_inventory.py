"""Rebuild the local renderer and account for each output and original renderer member."""
import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
from functools import wraps
import hashlib
import json
from pathlib import Path
import struct
import sys
from unittest.mock import patch

FRONT=Path(__file__).resolve().parents[1]/"frontend"
sys.path.insert(0,str(FRONT))
import local_assets as build
import renderer


def classify(name,digest,original,generated,download):
    if name in original:return "original" if original[name]==digest else "adapted"
    if name in download:
        if download[name]!=digest:raise ValueError("模板来源摘要不符："+name)
        return "cdn"
    if digest in generated:return "assembled"
    raise ValueError("未识别的构建产物："+name)


def archive_members(archive):
    result={}
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream,"sha256").hexdigest()!=renderer.ASAR_SHA256:
            raise ValueError("安装包版本不符")
        stream.seek(0)
        _,size,_,length=struct.unpack("<4I",stream.read(16))
        header=json.loads(stream.read(length))["files"]
        for group in ("dist-app","assets"):
            for path,node in renderer.walk_members(header[group]["files"],Path(group)):
                stream.seek(8+size+int(node["offset"]))
                data=stream.read(node["size"])
                digest=renderer.sha(data)
                if len(data)!=node["size"] or node["integrity"]["hash"]!=digest:
                    raise ValueError("ASAR 成员内容不符："+str(path))
                result[path.as_posix()]=digest
    return result


def record_text(trace,value,recipe):
    if isinstance(value,str):
        trace.setdefault(renderer.sha(value.encode()),recipe)
    elif isinstance(value,dict):
        for item in value.values():
            if isinstance(item,str):record_text(trace,item,recipe)
    elif isinstance(value,tuple):
        for item in value:record_text(trace,item,recipe)


def traced_build(home):
    recipes,frames={},[]
    def generator(function):
        @wraps(function)
        def call(*args,**kwargs):
            reads=set()
            frames.append(reads)
            try:value=function(*args,**kwargs)
            finally:frames.pop()
            record_text(recipes,value,{"generator":function.__module__+"."+function.__name__,"inputs":sorted(reads)})
            return value
        return call
    def reader(function):
        @wraps(function)
        def read(path,*args,**kwargs):
            data=function(path,*args,**kwargs)
            relative=path.relative_to(home).as_posix() if path.is_relative_to(home) else "frontend/"+path.relative_to(FRONT).as_posix()
            for reads in frames:reads.add(relative)
            if path.is_relative_to(FRONT/"ui"):
                raw=data.encode() if isinstance(data,str) else data
                recipes.setdefault(renderer.sha(raw),{"generator":"local file","inputs":[relative]})
            return data
        return read
    composers={build:"presentation conversation_module",build.local_ticket_view:"form",build.local_shell:"module search_module laboratory",
      build.local_editor:"modules editor context menus model_icon",build.local_laboratory:"taxonomy skills_view page icon_arrays install_view",
      build.local_panels:"image_library images vectors gallery agent instructions thumbnails",build.local_agent_skills:"build",
      build.local_git_renderer:"module",build.local_connector_view:"module",build.local_subagent_view:"module",build.local_conversation:"actions preview_tabs menu permission_card terminal_body diff_body",
      build.local_vnc_view:"module",build.local_hosts_view:"module file_icons pdf_view media_view",build.local_desktop_view:"modules"}
    with ExitStack() as stack:
        convert=build.local_desktop_view.localize
        def localized(code):
            output=convert(code)
            if output!=code:
                original=recipes[renderer.sha(code.encode())]
                recipes[renderer.sha(output.encode())]=dict(original,generator=original["generator"]+" + localize")
            return output
        stack.enter_context(patch.object(build.local_desktop_view,"localize",localized))
        for module,names in composers.items():
            for name in names.split():
                stack.enter_context(patch.object(module,name,generator(getattr(module,name))))
        for method in ("read_text","read_bytes"):
            stack.enter_context(patch.object(Path,method,reader(getattr(Path,method))))
        files=build.product_files(home)
    return {name:renderer.sha(data) for name,data in files.items()},recipes


def original_path(source):
    if source.startswith("views/src/"):return "dist-app/"+source[len("views/src/"):]
    if source.startswith("src/"):return "dist-app/"+source[len("src/"):]
    return None


def checked_build(members,home,site):
    original={path[len("dist-app/"):]:h for path,h in members.items() if path.startswith("dist-app/")}
    if original!=renderer.inventory(home/"src") or renderer.tree_id(original)!=renderer.BASELINE_TREE:
        raise ValueError("恢复目录与 ASAR 不一致")
    rebuilt,recipes=traced_build(home)
    if rebuilt!=renderer.inventory(site) or renderer.tree_id(rebuilt)!=site.name:
        raise ValueError("冻结界面与本地重建不一致")
    return original,rebuilt,recipes


def output_record(name,h,kind,cdn,recipes):
    row={"sha256":h,"use":"local-edition","origin":kind}
    if kind=="cdn":
        row.update(url=cdn[name]["source"],inputs=["offline-media/"+name])
    elif kind=="assembled":
        row.update(recipes[h])
    else:
        readable=kind=="adapted" and (name=="index.html" or name.endswith(".css") or name=="assets/"+build.SIDEBAR)
        row["inputs"]=[("views/src/" if readable else "src/")+name]
    return row


def input_record(home,key,baseline):
    file=(FRONT.parent/key) if key.startswith("frontend/") else home/key
    raw=renderer.sha(file.read_bytes())
    item={"sha256":raw}
    source=original_path(key)
    if source:item["asarMember"]=source
    if key.startswith("views/src/"):
        first=baseline[key[len("views/src/"):]]
        item.update(formatterBaselineSha256=first,editedAfterFormatting=(raw!=first))
    return item


def audit(archive,home,site):
    members=archive_members(archive)
    original,rebuilt,recipes=checked_build(members,home,site)
    thumbnails=json.loads((FRONT/"image-thumbnails.json").read_bytes())
    cdn={"image-templates/"+t["id"]+".webp":t for t in thumbnails}
    downloads={p:t["sha256"] for p,t in cdn.items()}
    view=json.loads((home/"views/baseline.json").read_bytes())
    outputs,inputs,consumers={},{},defaultdict(list)
    for name,h in sorted(rebuilt.items()):
        kind=classify(name,h,original,recipes,downloads)
        row=output_record(name,h,kind,cdn,recipes)
        for key in row["inputs"]:
            if key not in inputs:
                inputs[key]=input_record(home,key,view["files"])
            source=inputs[key].get("asarMember")
            if source:consumers[source].append(name)
        outputs[name]=row
    return {"renderer":site.name,"asarSHA256":renderer.ASAR_SHA256,"formatter":view["formatter"],
            "scope":"dist-app and top-level desktop assets. Desktop process code and node_modules are outside this renderer inventory.",
            "rights":"Local use of this restored edition only. Origin labels describe build inputs, not permission to redistribute.",
            "groupInputs":"Inputs recorded for a generator can serve several of its outputs.",
            "counts":dict(Counter(r["origin"] for r in outputs.values())),
            "notices":[n for n in outputs if Path(n).name.startswith("LICENSE")],
            "sourceInputs":inputs,"outputs":outputs,
            "originals":{name:{"sha256":h,"usedBy":sorted(set(consumers[name]))} for name,h in sorted(members.items())}}


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    for name in ("archive","workspace","site","output"):cli.add_argument(name,type=Path)
    args=cli.parse_args()
    result=audit(args.archive,args.workspace.resolve(),args.site.resolve())
    args.output.write_text(json.dumps(result,ensure_ascii=False,separators=(",",":")),encoding="utf8")
    print(json.dumps(result["counts"]))
