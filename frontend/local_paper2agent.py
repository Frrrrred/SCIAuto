"""Bind the explicit project registration to the artifacts shown after conversion."""
import hashlib
import hmac
import json

import local_connectors
import local_skill_package
from workbench import agent_tools, tool_capabilities
from workbench.event_log import get_workspace_guard_lock


def stamp(library, lease, data):
    raw = json.dumps([lease.project,lease.sid,lease.generation,data],sort_keys=True,ensure_ascii=False).encode()
    return hmac.digest(library.member_key,raw,"sha256").hex()


def offer(library, project, lease, result):
    files = {}
    for kind in ("skillPath","mcpServerPath"):
        if result.get(kind):
            target, rel = agent_tools.resolve_workspace_path(project.path,result[kind])
            files[kind] = [rel,hashlib.sha256(target.read_bytes()).hexdigest()]
    data = {"name":result["name"],"files":files,"python":result["pythonRuntime"]}
    if result.get("skillReferences"):
        manifest,_ = agent_tools.resolve_workspace_path(project.path,result["skillPath"])
        data["references"] = {name:hashlib.sha256((manifest.parent/name).read_bytes()).hexdigest()
                              for name in result["skillReferences"]}
    if result.get("paperSource"): data["paperSource"] = result["paperSource"]
    return {"data":data,"ticket":stamp(library,lease,data)}


def mount(library, project, lease, request):
    project.check(lease,"write")
    data = request.get("data")
    if not isinstance(data, dict) or not hmac.compare_digest(stamp(library,lease,data),str(request.get("ticket",""))):
        raise PermissionError("转换产物或工程授权已改变，请重新转换")
    with get_workspace_guard_lock(project.path):
        tool_capabilities.check("sciauto_paper2agent",project.path)
        if "paperSource" in data:
            source = data["paperSource"]
            path,_ = agent_tools.resolve_workspace_path(project.path,source["path"])
            if hashlib.sha256(path.read_bytes()).hexdigest() != source["sha256"]:
                raise ValueError("论文已更新，请重新生成并审阅")
        outputs = {}
        for kind,(rel,digest) in data["files"].items():
            path,_ = agent_tools.resolve_workspace_path(project.path,rel)
            blob = path.read_bytes()
            if hashlib.sha256(blob).hexdigest() != digest:
                raise ValueError("已预览的转换产物内容发生变化")
            outputs[kind] = (path,blob,digest)
        connector = None
        if "mcpServerPath" in outputs:
            name = data["name"]+"-mcp"
            config = {"type":"stdio","command":data["python"],"args":[str(outputs["mcpServerPath"][0])]}
            existing = next((r for r in local_connectors.listing(project,lease)["items"] if r["name"]==name),None)
            if existing and existing["config"] != config:
                raise ValueError("工程已有不同配置的同名连接器")
            connector = {"name":name,"config":config}
        package = None
        need_skill = False
        if "skillPath" in outputs:
            manifest,blob,digest = outputs["skillPath"]
            members = {"SKILL.md":blob}
            for name,expected in data.get("references",{}).items():
                relative = (manifest.parent / name).relative_to(project.path).as_posix()
                path,_ = agent_tools.resolve_workspace_path(project.path,relative)
                content = path.read_bytes()
                if hashlib.sha256(content).hexdigest() != expected:
                    raise ValueError("论文分页依据内容发生变化，请重新转换")
                members[name] = content
            package = local_skill_package.from_files(members,stamp(library,lease,data))
            target, _ = agent_tools.resolve_workspace_path(project.path,".agents/skills/"+package.slug+"/SKILL.md")
            if target.exists() and any(not (target.parent/name).is_file() or
                                       (target.parent/name).read_bytes()!=content for name,content in members.items()):
                raise ValueError("工程已有不同内容的同名技能")
            need_skill = not target.exists()
        if connector:
            name,encoded = local_connectors.entry(connector,True)
            proof = data["files"]["mcpServerPath"]
            if existing:
                with project.transaction(write=True) as db:
                    project.authorize(db,lease,"write")
                    if not db.execute("SELECT 1 FROM mcp_connectors WHERE name=? AND version=?",(name,existing["version"])).fetchone():
                        raise ValueError("工程连接器已改变，请刷新")
                    local_connectors.bind_generated(db,name,existing["version"],proof)
            else:
                existing = local_connectors.store(project,lease,None,name,encoded,artifact=proof)
        if need_skill:
            try:
                library.publish_skill(project,lease,package,package.preview(library.member_key,lease)["ticket"])
            except Exception as exc:
                if connector:
                    raise ValueError("工程 MCP 已登记，Skill 待安装。可重新点击挂载以完成安装。"+str(exc)) from exc
                raise
        return {"ok":True,"skill":package.slug if package else None,"connector":({"name":existing["name"],"version":existing["version"]} if connector else None)}
