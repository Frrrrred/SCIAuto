"""Read laboratory listings and their files from project-installed skills."""
from itertools import islice
import re

import local_home_skills as skills
import local_host_files
import local_skill_origin
import local_members

FILE_LIMIT = 512


def fields_list(value):
    return [part.strip(" '\"") for part in value.strip("[]").split(",") if part.strip(" '\"")]


def card(info, body):
    fields = skills.metadata(body)
    from workbench.skill_sources import skill_projection
    return {**info, "cost":skill_projection(info["slug"],info.get("description",""),body), "domain": fields.get("domain", ""), "stages": fields_list(fields.get("stages", "")),
            "author": fields.get("author", ""), "icon": fields.get("icon", ""), "installed": True}


def checked_skill(project, lease, secret, slug, stamp):
    if slug in ("compact", "goal"):
        raise PermissionError("内置指令不属于工程技能")
    info, body = skills.skill(project, lease, secret, slug)
    if info["stamp"] != stamp:
        raise PermissionError("工程技能已改变，请重新打开")
    project.check(lease)
    return body


def skill_markdown(body):
    normalized = body.replace("\r\n", "\n")
    return re.sub(r"\A---\n.*?^---(?:\n|\Z)", "", normalized, flags=re.S | re.M)


def overview(body):
    prose = skill_markdown(body).strip()
    paragraphs = [p.strip() for p in prose.split("\n\n")]
    return next((p for p in paragraphs if p and not p.startswith("#")), prose)


def detail(project, lease, secret, slug, stamp):
    body = checked_skill(project, lease, secret, slug, stamp)
    path = f"{skills.ROOT}/{slug}"
    with local_members.scoped(project, path) as (_, key, directory, stat):
        root = local_members.reference(secret, lease, path, key, directory, stat)
    walk = local_host_files.walk(project, lease, secret, root, lambda: project.check(lease), strict=True)
    try:
        files = list(islice(walk, FILE_LIMIT + 1))
    finally:
        walk.close()
    project.check(lease)
    fields = skills.metadata(body)
    truncated = len(files) > FILE_LIMIT
    sizes = [row["size"] for row in files if not row["directory"]]
    return {"slug": slug, "body": skill_markdown(body), "overview": overview(body), "license": fields.get("license", ""),
            "fileCount": None if truncated else len(sizes), "sizeBytes": None if truncated else sum(sizes),
            "version": fields.get("version", ""), "root": path, "files": files[:FILE_LIMIT],
            "truncated": truncated, "example": fields.get("example", ""),"origin":local_skill_origin.read(project,lease,slug,key)}


def file_preview(project, lease, secret, slug, stamp, item):
    checked_skill(project, lease, secret, slug, stamp)
    prefix = f"{skills.ROOT}/{slug}/"
    if not isinstance(item, dict) or not str(item.get("path", "")).startswith(prefix):
        raise PermissionError("请选择当前技能中的文件")
    return local_host_files.preview(project, lease, secret, item)
