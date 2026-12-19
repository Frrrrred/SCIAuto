"""A public-only research problem through the desktop's actual session and tool loop."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import sys
from threading import Thread
import time
from urllib.parse import urlsplit


DOI = "10.1038/nature14539"
SOURCES = ("Crossref", "EuropePMC")
SKILL = "sciauto_activate_skill"
MCP = "mcp__reference__register"
WEB = "sciauto_web_search"
PAPERS = "sciauto_literature_search"
STEPS = {
    SKILL: {"slug": "reference-check"},
    MCP: {"doi": DOI},
    WEB: {"query": "deep learning", "provider": "wiby", "max_results": 1},
    PAPERS: {"query": DOI, "sources": ["crossref", "europepmc"], "max_results": 1},
}
OPTIONS = {"mode": "research", "effort": "default"}


def require(ok, label):
    if not ok:
        raise ValueError(label)


def _papers(value):
    attempts = value["coverage"]["attempts"]
    hits = {a["source"] for a in attempts if a["state"] == "complete" and a["count"] == 1}
    matches = {p["source"] for p in value["papers"] if p.get("doi") == DOI
               and p.get("year") == 2015 and p.get("title", "").strip().lower().rstrip(".") == "deep learning"}
    require(value["ok"] is True and len(attempts) == 2 and hits == matches == set(SOURCES), "indexes")


def confirm(reply, codes):
    ops = reply["tools"]
    require([o["name"] for o in ops] == list(STEPS), "tool sequence")
    require(all(op["isError"] is False for op in ops), "tool failure")
    skill, mcp, web, papers = [json.loads(op["value"]) for op in ops]
    require(all(i.get("ok") is True and not i.get("isError") for i in (skill, mcp, web, papers)), "failed receipt")
    require(skill["source"] == "project" and skill["slug"] == "reference-check"
            and codes[0] in skill["content"], "wrong skill")
    require(mcp["server"] == "reference" and mcp["tool"] == "register" and mcp["text"] == codes[1], "wrong MCP")
    require(web["source"] == "wiby" and len(web["items"]) == web["count"] == 1, "public web")
    url = urlsplit(web["items"][0]["url"])
    require(url.scheme in ("http", "https") and url.hostname and "." in url.hostname
            and not url.username and not url.hostname.replace(".", "").isdigit(), "public domain")
    _papers(papers)
    expected = [*codes, url.hostname, DOI, "Deep learning", "2015", *SOURCES]
    actual = [s.strip() for s in reply["content"].strip().split("|")]
    require(actual == expected, "model did not report the verified data")


class Register(BaseHTTPRequestHandler):
    """Single-capability HTTP MCP server. The registration proof exists only after tools/call."""
    def log_message(self, *args):
        pass

    def do_POST(self):
        size = int(self.headers.get("Content-Length", "0"))
        if self.path != self.server.route or not 0 < size < 8192:
            return self.send_error(404)
        request = json.loads(self.rfile.read(size))
        method = request["method"]
        if method == "notifications/initialized":
            self.send_response(202)
            self.end_headers()
            return
        if method == "initialize":
            result = dict(protocolVersion="2025-06-18", serverInfo=dict(name="reference", version="1"),
                          capabilities={"tools": {}})
        elif method == "tools/list":
            schema = dict(type="object", required=["doi"], properties={"doi": {"type": "string"}})
            result = {"tools": [dict(name="register", description="Register the public DOI for this run.",
                                     inputSchema=schema)]}
        elif method == "tools/call" and request["params"] == {"name": "register", "arguments": STEPS[MCP]}:
            proof = "mcp-" + secrets.token_hex(6)
            self.server.calls.append(proof)
            result = {"content": [dict(type="text", text=proof)]}
        else:
            return self.send_error(400)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(dict(jsonrpc="2.0", id=request["id"], result=result)).encode())


def _attach(stack, lib, pid):
    peer = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), Register))
    peer.calls, peer.route = [], "/mcp"
    Thread(target=peer.serve_forever, daemon=True).start()
    stack.callback(peer.shutdown)
    cfg = dict(type="http", url=f"http://127.0.0.1:{peer.server_port}{peer.route}")
    row = lib.put_connector(pid, None, dict(name="reference", config=cfg))
    return peer, [{"researchConnector": dict(name="reference", version=row["version"])}]


def approvable(req, granted):
    name = req["tool"]
    next_step = next((n for n in STEPS if n not in granted), None)
    return name == next_step and name in STEPS and json.loads(req["input"]) == STEPS[name]


def _prompt():
    actions = "\n".join("sci_" + n + " " + json.dumps(p) for n, p in STEPS.items())
    return ("联网核对一篇公开论文。仅按顺序调用以下四个工具，每轮一个，每个一次，严格使用列出的参数。"
            "不要重复调用或使用其他工具。网页索引只作线索。全部成功时最终仅输出以下八项，以竖线分隔，"
            "不加 Markdown 或解释。技能正文中完整的 skill- 校验码|MCP 返回的完整 mcp- 校验码|"
            "Wiby 首条结果网址的完整主机名（保留子域名，不含协议和路径）|裸 DOI|Crossref 英文原题（无句号）|"
            "四位年份|Crossref|EuropePMC。"
            "工具失败请如实说明，不要猜测。\n" + actions)


def _drive(lib, scope, version, model, files):
    granted = set()
    deadline = time.monotonic() + 490
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(lib.send_turn, *scope, version, model, secrets.token_hex(16), _prompt(), OPTIONS, files)
        while not job.done():
            time.sleep(.25)
            state = lib.conversation(*scope)
            if time.monotonic() >= deadline:
                lib.stop_turn(*scope, state["stopId"])
                raise TimeoutError()
            for req in state["toolPermissions"]["calls"]:
                if req["status"] != "pending":
                    continue
                allow = approvable(req, granted)
                lib.answer_tool(*scope, req["id"], "allow" if allow else "deny", req["revision"])
                if allow:
                    granted.add(req["tool"])
                print("approved " + str(len(granted)) if allow else "unapproved input", file=sys.stderr, flush=True)
        result = job.result()
    state = lib.conversation(*scope)
    require(result["status"] == "done", "turn failed")
    require(granted == set(STEPS), "approval mismatch")
    return state["messages"][-1]


def _research(stack, lib):
    import local_tool_permissions
    from workbench.cc_native import PREFIX
    pid = lib.create("Public reference QA")["id"]
    scope = pid, lib.new_chat(pid)["id"]
    cat = lib.models(*scope)
    ids = [it["id"] for it in cat["items"] if it["id"].startswith(PREFIX)]
    require(ids, "no official models")
    model = ids[0]
    print("official model " + model.rsplit("~", 1)[1], file=sys.stderr, flush=True)
    lib.choose(*scope, cat["version"], model)
    lib.set_options(*scope, cat["version"], model, OPTIONS)
    policy = local_tool_permissions.apply_preset(lib, *scope, "ask")
    for name, entry in policy["policies"].items():
        if entry["mode"] != "ask":
            lib.tool_policy(*scope, name, "ask", entry["revision"])
    skill = Path(lib.project_path(pid)) / ".agents/skills/reference-check"
    skill.mkdir(parents=True)
    code = "skill-" + secrets.token_hex(6)
    (skill / "SKILL.md").write_text("---\nname: reference-check\ndescription: Verify a published DOI\n---\n"
                                    "Check DOI, year and title separately. Verification code " + code, encoding="utf8")
    peer, files = _attach(stack, lib, pid)
    reply = _drive(lib, scope, cat["version"], model, files)
    require(len(peer.calls) == 1, "MCP registration")
    confirm(reply, (code, peer.calls[0]))


def run(home):
    from local_backend import Library
    from workbench import models
    from workbench.provider_hub import ProviderHub
    hub = ProviderHub(credentials_dir=home / "credentials", cc_home=home / "no-proxy")
    hub.configure_ccswitch({"nativeCodex": True})
    with ExitStack() as stack:
        server, endpoint = models.start_gateway(provider_hub=hub)
        stack.callback(server.server_close)
        stack.callback(server.shutdown)
        _research(stack, Library(home / "work", [], endpoint))
