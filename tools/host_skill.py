"""Export an authorized single-file project skill for a local consumer."""
import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

product=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(product/"frontend"))
from local_backend import Library
from local_lab_skills import checked_skill,skill_markdown
from local_home_skills import metadata,skill
import local_members


def export(library,project_id,slug,client,destination):
    if client not in {"codex","claude","deepseek"}:raise ValueError("未知的宿主")
    destination=destination.resolve()
    if destination.exists():raise FileExistsError("请选择尚不存在的导出目录")
    with library.selected(project_id) as (project,lease,_):
        info,original=skill(project,lease,library.member_key,slug)
        files=local_members.listing(project,lease,library.member_key,".agents/skills/"+slug)["items"]
        if [r["name"] for r in files]!=["SKILL.md"]:raise ValueError("此导出入口仅支持独立的 SKILL.md")
        text=skill_markdown(original)
        description=info["description"] or next((s.strip()[:160] for s in text.splitlines() if s.strip()),info["label"])
        header=metadata(original)
        if set(header)&{"allowed-tools","disallowed-tools","hooks","context","agent"}:
            raise ValueError("此技能声明额外运行权限，需要宿主专用适配")
        restriction=header.get("disable-model-invocation","false").lower()
        if restriction not in ("false","true","yes","no","1","0"):raise ValueError("无法确认技能的调用限制")
        flags="\ndisable-model-invocation: true" if restriction in ("true","yes","1") else ""
        markdown="---\nname: "+slug+"\ndescription: "+json.dumps(description,ensure_ascii=False)+flags+"\n---\n"+text
        with TemporaryDirectory(dir=destination.parent) as scratch:
            output=Path(scratch)/"export"
            base=output/("skills" if client=="claude" else ".agents/skills")/slug
            base.mkdir(parents=True)
            data=markdown.encode("utf8")
            (base/"SKILL.md").write_bytes(data)
            if client=="claude":
                config=output/".claude-plugin"
                config.mkdir()
                (output/"README.md").write_text("# "+slug+"\n\n"+description+"\n",encoding="utf8")
                (config/"plugin.json").write_text(json.dumps({"name":"sciauto-"+slug,"version":"1.0.0","description":description},
                                                            ensure_ascii=False),encoding="utf8")
            with project.transaction(write=True) as db:
                project.authorize(db,lease)
                checked_skill(project,lease,library.member_key,slug,info["stamp"])
                output.rename(destination)
        return {"client":client,"project":project_id,"skill":slug,"sourceSha256":hashlib.sha256(original.encode()).hexdigest(),
                "exportSha256":hashlib.sha256(data).hexdigest(),"path":str(destination)}


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("client",choices=["codex","claude","deepseek"])
    cli.add_argument("library",type=Path)
    cli.add_argument("project")
    cli.add_argument("skill")
    cli.add_argument("output",type=Path)
    args=cli.parse_args()
    print(json.dumps(export(Library(args.library,[]),args.project,args.skill,args.client,args.output),ensure_ascii=False))
