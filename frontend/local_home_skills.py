"""Expose explicitly installed, user-invocable Markdown skills within a registered project."""
import hashlib
import re
from workbench import skill_sources, turns
from workbench.project import SkillUnavailable

import local_members

ROOT = ".agents/skills"
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
MENTION = re.compile(r"@\[skill:([^\s\]|]+)\|[^\]\n|]+\]")


def metadata(body):
    first,_,rest=body.partition("\n")
    if first.rstrip("\r") != "---":
        return {}
    lines=rest.splitlines()
    if "---" not in lines:
        return {}
    return {key:value.strip().strip("'\"") for key,_,value in
            (line.partition(":") for line in lines[:lines.index("---")] if ":" in line)}


def skill(project,lease,secret,slug):
    if not SLUG.fullmatch(slug):
        raise ValueError("技能名称无效")
    path = f"{ROOT}/{slug}/SKILL.md"
    with local_members.scoped(project,path) as (fd,key,directory,stat):
        ref = local_members.reference(secret,lease,path,key,directory,stat)
        body, stamp = local_members.read_selection(project,lease,secret,ref,False)
    fields = metadata(body)
    if fields.get("user-invocable","true").lower()=="false":
        raise PermissionError("该技能未开放给用户")
    data={"slug":slug,"label":fields.get("name") or slug,"description":fields.get("description","")[:256],"stamp":stamp}
    data.update(scope="project",version=fields.get("version",""))
    source=hashlib.sha256(body.encode("utf8")).hexdigest()
    with project.transaction() as db:
        project.authorize(db,lease)
        managed = turns.exists(db,"team_skill_policy") and db.execute(
            "SELECT 1 FROM team_skill_policy WHERE slug=?",(slug,)).fetchone()
        if managed or fields.get("scope")=="team":
            raise SkillUnavailable("此旧技能不能作为个人工程技能使用")
    data["source"]=source
    return data,body


def catalog(project,lease,secret,describe=None,*,skip_final_check=False):
    try:
        rows=local_members.listing(project,lease,secret,ROOT)["items"]
    except local_members.MissingPath:
        rows=[]
    result=[]
    for row in rows:
        if row["directory"] and row["name"] not in ("compact","goal") and SLUG.fullmatch(row["name"]):
            try:
                info,body=skill(project,lease,secret,row["name"])
                result.append(describe(info,body) if describe else info)
            except (OSError,ValueError):
                continue
    if not skip_final_check:
        project.check(lease)
    return result


def check_selection(secret,slug,selected,info):
    if info["stamp"] == selected.get(slug):
        return
    if info.get("origin") == "local-installed":
        from local_installed_skills import _stamp_for
        draft_stamp = _stamp_for(secret,None,slug,info["localDir"]+"\n"+info["source"])
        if draft_stamp == selected.get(slug):
            return
    raise SkillUnavailable("技能版本已改变，请重新选择")


def instructions(project,lease,secret,prompt,selected,*,resolve=None,sources=None):
    result=[]
    sources = [] if sources is None else sources
    for slug in dict.fromkeys(MENTION.findall(prompt)):
        info,body=resolve(slug) if resolve else skill(project,lease,secret,slug)
        check_selection(secret,slug,selected,info)
        if not skill_sources.append_once(sources,info):
            continue
        label="主机技能" if info["scope"]=="host" else "工程技能"
        result.append(f"【{label} {slug}】\n{body}")
    return result
