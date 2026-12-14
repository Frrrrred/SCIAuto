"""Paper2Agent factory: converts research papers (PDF/MD/TeX) into SKILL.md packages, code repositories into live-verified stdio MCP servers, or combined Paper+Code agent bundles, reusing research-sci Conda when available."""
import ast
import hashlib
import tempfile
import time
import json
import os
from pathlib import Path
import re
import subprocess
import stat
import sys

from . import agent_tools, runtime_paths

TOOLPACK = "paper2agent"

LABELS = {
    "sciauto_paper2agent": "运行 Paper2Agent 转换工坊（论文转 Skill / 代码转已测 MCP / 联合转换）",
}


def select_python_runtime():
    return runtime_paths.locate_science_python()


def _slugify(name):
    slug = re.sub(r"[^a-z0-9_-]+", "-", str(name or "").strip().lower()).strip("-")
    return slug[:48] or "research-agent"


def _pdf_pages(raw):
    script = """import io, json, sys
data=sys.stdin.buffer.read()
try:
    import pypdf
except ImportError:
    import fitz
    with fitz.open(stream=data, filetype="pdf") as doc:
        pages=[p.get_text("text") for p in doc]
else:
    pdf=pypdf.PdfReader(io.BytesIO(data))
    pages=[p.extract_text() or "" for p in pdf.pages]
sys.stdout.buffer.write(json.dumps(pages).encode("utf8"))
"""
    cp = subprocess.run([select_python_runtime(), "-I", "-B", "-c", script],input=raw,
                        capture_output=True,timeout=60,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    if cp.returncode:
        raise ValueError("科研解释器未能抽取论文文字")
    return json.loads(cp.stdout)


def _extract_paper_sections(paper_file: Path, selected=None):
    raw = paper_file.read_bytes()
    paged = paper_file.suffix.lower()==".pdf"
    pages = _pdf_pages(raw) if paged else [raw.decode("utf-8-sig")]
    if selected is not None and (not paged or not isinstance(selected,list) or not selected or
            any(type(i) is not int or not 1<=i<=len(pages) for i in selected)):
        raise ValueError("所选 PDF 页码超出范围")
    numbers = sorted(set(selected)) if selected is not None else list(range(1,len(pages)+1))
    title, headings, parameters, passages, empty = paper_file.stem, [], [], [], []
    for n in numbers:
        text = pages[n-1]
        if not text.strip(): empty.append(n)
        for index,ln in enumerate(text.splitlines(),1):
            ln=ln.strip()
            if not ln: continue
            loc=f"p.{n}" if paged else f"L{index}"
            passages.append(f"{loc} · {ln}")
            if ln.startswith("# ") and title==paper_file.stem: title=ln.lstrip("# ").strip()
            elif ln.startswith(("## ",chr(92)+"section")): headings.append(ln.lstrip("# ").strip())
            for m in re.finditer(r"\b([A-Za-z_][A-Za-z0-9_]{1,30})\s*=\s*([0-9.eE+-]+)\b",ln):
                parameters.append({"name":m[1],"value":m[2]})
    if not passages: raise ValueError("所选论文页缺少可提取正文")
    coverage="selected" if selected is not None else "partial" if empty else "full"
    source={"sha256":hashlib.sha256(raw).hexdigest(),"coverage":coverage,"totalPages":len(pages) if paged else None,
            "selectedPages":numbers if paged else [],"emptyPages":empty,"format":paper_file.suffix.lower()}
    return {"title":title,"headings":headings,"parameters":parameters,"source":source,"excerpt":chr(10).join(passages)}


def _annotation_schema(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        try:
            node = ast.parse(node.value, mode="eval").body
        except SyntaxError:
            return {}
    if node is None:
        return {}
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return {"anyOf": [_annotation_schema(node.left), _annotation_schema(node.right)]}
    outer = node.value if isinstance(node, ast.Subscript) else node
    name = ast.unparse(outer).rsplit(".", 1)[-1]
    args = node.slice if isinstance(node, ast.Subscript) else None
    parts = args.elts if isinstance(args, ast.Tuple) else [args] if args else []
    if name in ("Union", "Optional") and parts:
        choices = [_annotation_schema(n) for n in parts]
        return {"anyOf": choices + ([{"type":"null"}] if name == "Optional" else [])}
    if name in ("list", "List", "Sequence", "tuple", "Tuple"):
        result = {"type":"array"}
        if len(parts) == 1 or (len(parts)==2 and isinstance(parts[-1],ast.Constant) and parts[-1].value is Ellipsis):
            result["items"] = _annotation_schema(parts[0])
        return result
    if name in ("dict", "Dict", "Mapping"):
        return {"type":"object", **({"additionalProperties":_annotation_schema(parts[1])} if len(parts)==2 else {})}
    kind = {"float":"number","int":"integer","bool":"boolean","str":"string","None":"null"}.get(name)
    return {"type":kind} if kind else {}


def _local_dependencies(tools, project):
    """Pin package initializers and statically imported local Python sources without importing them."""
    from importlib.util import resolve_name
    project = project.resolve()
    pending = [Path(t["absModulePath"]) for t in tools]
    digests = {}
    while pending:
        path = pending.pop()
        if str(path) in digests:
            continue
        blob = path.read_bytes()
        digests[str(path)] = hashlib.sha256(blob).hexdigest()
        base = path.parent
        package = []
        while base.is_relative_to(project) and (base/"__init__.py").is_file():
            pending.append(base/"__init__.py")
            package.insert(0,base.name)
            base = base.parent
        names = set()
        for node in ast.walk(ast.parse(blob, filename=str(path))):
            if isinstance(node, ast.Import):
                names.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                prefix = "." * node.level + (node.module or "")
                if node.level:
                    try:
                        prefix = resolve_name(prefix,".".join(package))
                    except ImportError:
                        continue
                names.add(prefix)
                names.update(prefix+"."+a.name for a in node.names if a.name != "*")
        for name in names:
            member = base.joinpath(*name.split("."))
            for dep in (member.with_suffix(".py"), member/"__init__.py"):
                if dep.is_relative_to(project) and dep.resolve()==dep and dep.is_file():
                    pending.append(dep)
    return dict(sorted(digests.items()))


def _discover_repo_functions(code_root: Path):
    def linked(path):
        return path.is_symlink() or bool(getattr(path.lstat(),"st_file_attributes",0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    py_files = []
    if code_root.is_file():
        py_files = [code_root]
    else:
        for directory, dirs, files in os.walk(code_root):
            parent = Path(directory)
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in {"__pycache__","node_modules","venv"}
                       and not linked(parent/d) and not (parent/d/".sciauto/project.sqlite3").exists()]
            py_files.extend(parent/f for f in files if f.endswith(".py") and not linked(parent/f))
        py_files.sort()
    base_dir = code_root.parent if code_root.is_file() else code_root
    discovered = []
    seen_tool_names = set()

    for py in py_files:
        rel_parts = py.relative_to(base_dir).parts
        if any((part.startswith(".") and part != ".") or part == "__pycache__" for part in rel_parts):
            continue
        if py.name.startswith("test_") or py.name.endswith("_mcp_server.py"):
            continue
        try:
            original = py.read_bytes()
            tree = ast.parse(original.decode("utf-8-sig"), filename=str(py))
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        rel_mod = py.relative_to(base_dir).as_posix()
        for node in tree.body:
            if not isinstance(node, ast.FunctionDef) or node.name.startswith("_"):
                continue
            doc = (ast.get_docstring(node) or f"Execute {node.name} from {rel_mod}.").strip()
            if node.args.posonlyargs or node.args.vararg:
                continue
            args_list = list(node.args.args)
            if args_list and args_list[0].arg in ("self", "cls"):
                continue
            defaults = list(node.args.defaults)
            req_cutoff = len(args_list) - len(defaults)
            props = {}
            required = []
            for idx, arg in enumerate(args_list):
                prop = _annotation_schema(arg.annotation)
                if idx >= req_cutoff:
                    d_node = defaults[idx - req_cutoff]
                    if isinstance(d_node, ast.Constant) and isinstance(d_node.value, (int, float, str, bool)):
                        prop["default"] = d_node.value
                else:
                    required.append(arg.arg)
                props[arg.arg] = prop

            # Also include keyword-only parameters (kwonlyargs + kw_defaults)
            for kw_arg, kw_def in zip(node.args.kwonlyargs, node.args.kw_defaults):
                prop = _annotation_schema(kw_arg.annotation)
                if kw_def is None:
                    required.append(kw_arg.arg)
                elif isinstance(kw_def, ast.Constant) and isinstance(kw_def.value, (int, float, str, bool)):
                    prop["default"] = kw_def.value
                props[kw_arg.arg] = prop

            exposed_name = node.name
            if exposed_name in seen_tool_names:
                exposed_name = f"{re.sub(r'[^A-Za-z0-9_]', '_', py.stem)}_{node.name}"
                suffix_n = 2
                while exposed_name in seen_tool_names:
                    exposed_name = f"{re.sub(r'[^A-Za-z0-9_]', '_', py.stem)}_{node.name}_{suffix_n}"
                    suffix_n += 1
            seen_tool_names.add(exposed_name)

            discovered.append(
                {
                    "name": exposed_name,
                    "funcName": node.name,
                    "description": doc.splitlines()[0][:240],
                    "moduleRelPath": rel_mod,
                    "absModulePath": str(py.resolve()),
                    "sourceSha256":hashlib.sha256(original).hexdigest(),
                    "inputSchema": {
                        "type": "object",
                        "properties": props,
                        "required": required,
                        "additionalProperties": bool(node.args.kwarg is not None),
                    },
                }
            )
            if len(discovered) >= 32:
                return discovered
    return discovered


def _render_skill_markdown(slug, paper_info, discovered_tools):
    param_lines = "\n".join(f"- `{p['name']} = {p['value']}`" for p in paper_info["parameters"]) or "- 参见原文方法章节配置。"
    tool_lines = (
        "\n".join(f"- `{t['name']}`（绑定 `{t['moduleRelPath']}::{t['funcName']}`）：{t['description']}" for t in discovered_tools)
        if discovered_tools
        else "- 纯论文模式：按本技能步骤复现核心公式与实验流程。"
    )
    desc_yaml = json.dumps(f"由 SCIAuto Paper2Agent 从论文《{paper_info['title']}》提炼的可复现科研技能包。", ensure_ascii=False)
    return (
        f"---\n"
        f"name: {slug}\n"
        f"description: {desc_yaml}\n"
        f"---\n\n"
        f"# {paper_info['title']}\n\n"
        f"## 1. 方法结构与核心参数\n\n"
        f"{param_lines}\n\n"
        f"## 2. 绑定的仓库可执行工具\n\n"
        f"{tool_lines}\n\n"
        f"## 3. 原文摘录依据\n\n"
        f"{json.dumps(paper_info['source'],ensure_ascii=False)}\n\n"
        f"```text\n{paper_info['excerpt']}\n```\n"
    )


def _skill_files(slug, info, tools):
    body = _render_skill_markdown(slug, info, tools).encode("utf8")
    if len(body) <= 65536:
        return {"SKILL.md": body}
    # The installed skill reader accepts 64 KiB per text file. Keep the located
    # transcript lossless, including a line longer than a single member.
    text = info["excerpt"]
    files = {}
    while text:
        # Split on a Unicode boundary, then prefer a complete located line.
        head = text[:49152].encode("utf8")[:49152].decode("utf8", errors="ignore")
        end = head.rfind(chr(10)) + 1
        if 0 < end < len(text) and end >= len(head) // 2:
            head = head[:end]
        name = f"references/source-{len(files)+1:04d}.md"
        files[name] = head.encode("utf8")
        text = text[len(head):]
    if len(files) + 1 > 512 or sum(map(len, files.values())) > (32 << 20) - 65536:
        raise ValueError("全文超出工程技能包的容量，请明确选页后重新生成")
    source = info["source"]
    lines = info["excerpt"].splitlines()
    focus = [line[:300] for line in lines if re.search(r"method|result|conclusion|improv|方法|结果|结论|阴性|阳性",line,re.I)]
    excerpt = chr(10).join(dict.fromkeys([lines[0][:300], *focus[:6], *focus[-6:], lines[-1][-300:]]))
    compact = dict(info, title=info["title"][:240], parameters=info["parameters"][:24], excerpt=excerpt,
                   source={key:source[key] for key in ("path","sha256","coverage","totalPages","format")})
    index = _render_skill_markdown(slug,compact,tools)
    index += chr(10) + "索引仅列部分参数和摘录。带来源位置的完整选取正文按顺序收录在以下文件。" + chr(10)
    index += chr(10).join(f"- [{name}]({name})" for name in files)
    files["SKILL.md"] = index.encode("utf8")
    if len(files["SKILL.md"]) > 65536:
        raise ValueError("技能入口超过读取限制，请明确选节")
    return files


def _render_stdio_mcp_server(server_name, discovered_tools, dependencies):
    registry = [
        {
            "name": t["name"],
            "funcName": t["funcName"],
            "description": t["description"],
            "modulePath": t["absModulePath"],
            "sourceSha256": t["sourceSha256"],
            "inputSchema": t["inputSchema"],
        }
        for t in discovered_tools
    ]
    registry_json = json.dumps(registry, ensure_ascii=False, indent=2)
    return (
        '"""Auto-generated Paper2Agent stdio MCP server bound directly to verified repository functions."""\n'
        "import contextlib\n"
        "import hashlib\n"
        "import importlib\n"
        "import importlib.util\n"
        "import importlib.machinery\n"
        "import json\n"
        "from pathlib import Path\n"
        "import sys\n\n"
        f"SERVER_NAME = {json.dumps(server_name)}\n"
        f"TOOLS = json.loads({json.dumps(registry_json)})\n"
        f"DEPENDENCIES = {dependencies!r}\n"
        '''class BoundSource(importlib.machinery.SourceFileLoader):
    def get_code(self, fullname):
        data = self.get_data(self.path)
        if hashlib.sha256(data).hexdigest() != SOURCE_PATHS[Path(self.path)]:
            raise ValueError("Repository source changed; regenerate this package")
        return self.source_to_code(data, self.path)

class RepositoryFinder(importlib.machinery.PathFinder):
    @classmethod
    def find_spec(cls, fullname, path=None, target=None):
        spec = super().find_spec(fullname, path, target)
        if spec and spec.origin and Path(spec.origin) in SOURCE_PATHS:
            spec.loader = BoundSource(fullname, spec.origin)
        return spec

SOURCE_PATHS = {Path(path): digest for path, digest in DEPENDENCIES.items()}
sys.meta_path[sys.meta_path.index(importlib.machinery.PathFinder)] = RepositoryFinder
'''
        "_MODULE_CACHE = {}\n\n"
        "def _load_func(mod_path: str, fn_name: str):\n"
        "    if mod_path not in _MODULE_CACHE:\n"
        "        p = Path(mod_path)\n"
        "        parent = p.parent\n"
        "        parts = [] if p.stem == '__init__' else [p.stem]\n"
        "        while (parent / '__init__.py').is_file():\n"
        "            parts.insert(0, parent.name)\n"
        "            parent = parent.parent\n"
        "        sys.path.insert(0, str(parent))\n"
        "        if parent != p.parent and all(part.isidentifier() for part in parts):\n"
        "            mod = importlib.import_module('.'.join(parts))\n"
        "            if Path(mod.__file__).resolve() != p.resolve(): raise ValueError('Conflicting package import')\n"
        "        else:\n"
        "            name = p.stem + '_' + str(abs(hash(mod_path)))\n"
        "            spec = importlib.util.spec_from_file_location(name, p, loader=BoundSource(name, str(p)))\n"
        "            mod = importlib.util.module_from_spec(spec)\n"
        "            sys.modules[spec.name] = mod\n"
        "            spec.loader.exec_module(mod)\n"
        "        _MODULE_CACHE[mod_path] = mod\n"
        "    return getattr(_MODULE_CACHE[mod_path], fn_name)\n\n"
        "def _json_default(obj):\n"
        "    if hasattr(obj, 'tolist'):\n"
        "        return obj.tolist()\n"
        "    if hasattr(obj, 'item'):\n"
        "        return obj.item()\n"
        "    return str(obj)\n\n"
        "def _reply(req_id, result=None, error=None, code=-32000):\n"
        "    pkt = {'jsonrpc': '2.0', 'id': req_id}\n"
        "    if error is not None:\n"
        "        pkt['error'] = {'code': code, 'message': str(error)}\n"
        "    else:\n"
        "        pkt['result'] = result\n"
        "    sys.stdout.write(json.dumps(pkt, ensure_ascii=False, default=_json_default) + '\\n')\n"
        "    sys.stdout.flush()\n\n"
        "def main():\n"
        "    tool_map = {t['name']: t for t in TOOLS}\n"
        "    for raw in sys.stdin:\n"
        "        line = raw.strip()\n"
        "        if not line:\n"
        "            continue\n"
        "        try:\n"
        "            msg = json.loads(line)\n"
        "        except json.JSONDecodeError as exc:\n"
        "            _reply(None, error=f'Parse error: {exc}', code=-32700)\n"
        "            continue\n"
        "        method = msg.get('method')\n"
        "        req_id = msg.get('id')\n"
        "        params = msg.get('params') or {}\n"
        "        if method == 'notifications/initialized' or req_id is None:\n"
        "            continue\n"
        "        if method == 'initialize':\n"
        "            _reply(req_id, {\n"
        "                'protocolVersion': params.get('protocolVersion') or '2025-06-18',\n"
        "                'capabilities': {'tools': {}},\n"
        "                'serverInfo': {'name': SERVER_NAME, 'version': '1.0.0'},\n"
        "            })\n"
        "        elif method == 'tools/list':\n"
        "            _reply(req_id, {'tools': [{'name': t['name'], 'description': t['description'], 'inputSchema': t['inputSchema']} for t in TOOLS]})\n"
        "        elif method == 'tools/call':\n"
        "            tname = params.get('name')\n"
        "            targs = params.get('arguments') or {}\n"
        "            if tname not in tool_map:\n"
        "                _reply(req_id, {'isError': True, 'content': [{'type': 'text', 'text': f'Unknown tool: {tname}'}]} )\n"
        "                continue\n"
        "            try:\n"
        "                entry = tool_map[tname]\n"
        "                if any(hashlib.sha256(Path(path).read_bytes()).hexdigest() != digest for path,digest in DEPENDENCIES.items()):\n"
        "                    raise ValueError('Repository source changed; regenerate this package')\n"
        "                with contextlib.redirect_stdout(sys.stderr):\n"
        "                    fn = _load_func(entry['modulePath'], entry['funcName'])\n"
        "                    val = fn(**targs)\n"
        "                _reply(req_id, {'isError': False, 'content': [{'type': 'text', 'text': json.dumps({'result': val}, ensure_ascii=False, default=_json_default)}]} )\n"
        "            except Exception as exc:\n"
        "                _reply(req_id, {'isError': True, 'content': [{'type': 'text', 'text': str(exc)}]} )\n"
        "        else:\n"
        "            _reply(req_id, error=f'Unsupported method: {method}', code=-32601)\n\n"
        "if __name__ == '__main__':\n"
        "    main()\n"
    )


def _verify_mcp_server_handshake(python_exe: str, server_script: Path):
    payload = (
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "self-test", "version": "1.0"}}})
        + "\n"
        + json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})
        + "\n"
        + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        + "\n"
    )
    env = {k: v for k, v in os.environ.items() if not agent_tools._SCRUB_ENV_RE.search(k)}
    env["PYTHONIOENCODING"] = "utf-8"
    cp = subprocess.run(
        [python_exe, "-I", "-B", str(server_script)],
        input=payload,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if cp.returncode != 0:
        return False, [], cp.stderr.strip()[:400]
    lines = [json.loads(ln) for ln in cp.stdout.splitlines() if ln.strip()]
    init_ok = any(m.get("id") == 1 and "serverInfo" in (m.get("result") or {}) for m in lines)
    tools_msg = next((m for m in lines if m.get("id") == 2), None)
    listed = [t["name"] for t in ((tools_msg or {}).get("result") or {}).get("tools", []) if isinstance(t, dict) and "name" in t]
    return bool(init_ok and "result" in (tools_msg or {}) and listed), listed, ""


def run_paper2agent(ctx, args):
    workflow = str(args.get("workflow") or "paper-code-joint").strip()
    if workflow not in ("paper-to-skill", "repo-to-mcp", "paper-code-joint"):
        raise ValueError("workflow 必须为 paper-to-skill、repo-to-mcp 或 paper-code-joint")

    slug = _slugify(args.get("name") or "research-agent")
    artifacts = {}
    python_exe = select_python_runtime()

    paper_info = {"title": slug, "headings": [], "parameters": [], "excerpt": ""}
    discovered_tools = []
    skill_rel = None
    mcp_rel = None
    self_test_ok = None
    handshake_tools = []

    if workflow in ("paper-to-skill", "paper-code-joint"):
        paper_rel = str(args.get("paper_path") or "").strip()
        if not paper_rel:
            raise ValueError(f"{workflow} 需要提供 paper_path")
        paper_target, _ = agent_tools.resolve_workspace_path(ctx.project_path, paper_rel)
        if not paper_target.is_file():
            raise ValueError(f"未找到论文文件: {paper_rel}")
        paper_info = _extract_paper_sections(paper_target,args.get("paper_pages"))
        paper_info["source"]["path"] = paper_target.relative_to(ctx.project_path).as_posix()

    if workflow in ("repo-to-mcp", "paper-code-joint"):
        code_rel = str(args.get("code_path") or "").strip()
        if not code_rel:
            raise ValueError(f"{workflow} 需要提供 code_path")
        code_target, _ = agent_tools.resolve_workspace_path(ctx.project_path, code_rel)
        if not code_target.exists():
            raise ValueError(f"未找到代码路径: {code_rel}")
        discovered_tools = _discover_repo_functions(code_target)
        if not discovered_tools:
            raise ValueError(f"在代码路径 {code_rel} 中未发现可绑定的公开 Python 函数")

        mcp_rel = f"mcp/{slug}-mcp/{slug}_mcp_server.py"
        dependencies = _local_dependencies(discovered_tools, Path(ctx.project_path))
        if any(dependencies[t["absModulePath"]] != t["sourceSha256"] for t in discovered_tools):
            raise ValueError("代码已变更，请重新生成")
        artifacts[mcp_rel] = _render_stdio_mcp_server(f"{slug}-mcp", discovered_tools, dependencies).encode("utf8")

    if workflow in ("paper-to-skill", "paper-code-joint"):
        skill_rel = f"skill/{slug}/SKILL.md"
        for name, blob in _skill_files(slug, paper_info, discovered_tools).items():
            artifacts[f"skill/{slug}/{name}"] = blob

    destination, _ = agent_tools.resolve_workspace_path(ctx.project_path, f"dist/{slug}-agent")
    destination.parent.mkdir(parents=True, exist_ok=True)
    def same_package(folder):
        if not folder.is_dir():
            return False
        files = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
        return files == set(artifacts) and all((folder/n).read_bytes() == blob for n,blob in artifacts.items())
    if destination.exists() and not same_package(destination):
        stamps = [(n, hashlib.sha256(blob).hexdigest()) for n,blob in sorted(artifacts.items())]
        tag = hashlib.sha256(json.dumps(stamps).encode()).hexdigest()[:16]
        destination, _ = agent_tools.resolve_workspace_path(ctx.project_path, f"dist/{slug}-agent-{tag}")
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        stage = Path(tmp)/"package"
        for name, blob in artifacts.items():
            p = stage/name
            p.parent.mkdir(parents=True,exist_ok=True)
            p.write_bytes(blob)
        if mcp_rel:
            self_test_ok, handshake_tools, detail = _verify_mcp_server_handshake(python_exe, stage/mcp_rel)
            if not self_test_ok or handshake_tools != [t["name"] for t in discovered_tools]:
                raise RuntimeError(f"MCP 握手或工具目录与生成清单不符 {detail}")
        if not destination.exists():
            try:
                for attempt in range(5):
                    try:
                        stage.rename(destination)
                        break
                    except PermissionError as exc:
                        if getattr(exc, "winerror", None) not in (5, 32, 33) or attempt == 4:
                            raise
                        if destination.exists():
                            raise FileExistsError(destination) from exc
                        time.sleep(0.05 * (attempt + 1))
            except FileExistsError:
                if not same_package(destination):
                    raise
            else:
                for name, blob in artifacts.items():
                    p = destination/name
                    agent_tools._record_file_change(ctx,p.relative_to(ctx.project_path).as_posix(),p,b"",blob)
        if not same_package(destination):
            raise ValueError("转换目标已被其他操作修改")
    base_rel = destination.relative_to(ctx.project_path).as_posix()
    mcp_rel = f"{base_rel}/{mcp_rel}" if mcp_rel else None
    skill_rel = f"{base_rel}/{skill_rel}" if skill_rel else None
    return {
        "ok": True,
        "workflow": workflow,
        "verification": "handshake_and_tool_list" if mcp_rel else "skill_generated",
        "name": slug,
        "pythonRuntime": python_exe,
        "skillPath": skill_rel,
        "skillReferences": [name.split(f"skill/{slug}/",1)[1] for name in artifacts if name.startswith(f"skill/{slug}/references/")],
        "paperSource": paper_info.get("source"),
        "mcpServerPath": mcp_rel,
        "discoveredTools": handshake_tools or [t["name"] for t in discovered_tools],
        "mcpSelfTestPassed": bool(self_test_ok) if mcp_rel else None,
        "connectorConfig": (
            {"name": f"{slug}-mcp", "type": "stdio", "command": python_exe, "args": [str((Path(ctx.project_path) / mcp_rel).resolve())]}
            if mcp_rel
            else None
        ),
    }


SCHEMAS = [
    agent_tools._obj_schema(
        "sciauto_paper2agent",
        "Convert research papers into SKILL.md packages ('paper-to-skill'), code repositories into live-tested stdio MCP servers ('repo-to-mcp'), or combined Paper+Code agent packages ('paper-code-joint').",
        {"workflow": agent_tools._s(enum=["paper-to-skill", "repo-to-mcp", "paper-code-joint"]),
         "name": agent_tools._s("Target agent/skill/MCP slug."),
         "paper_pages": agent_tools._arr(agent_tools._i(minimum=1), "Optional PDF page selection, 1-based."),
         "paper_path": agent_tools._s("Workspace-relative paper MD/TeX/PDF path."),
         "code_path": agent_tools._s("Workspace-relative Python module or repository folder.")},
        required=("workflow",),
    )
]

HANDLERS = {
    "sciauto_paper2agent": run_paper2agent,
}
