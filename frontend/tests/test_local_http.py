import http.client
import json
from pathlib import Path
import tempfile
import socket
import os
from threading import Thread
from unittest.mock import patch, MagicMock
from contextlib import redirect_stdout
from io import StringIO, BytesIO
import sys
import unittest

from local_backend import Library
import local_server
from local_host_worker import MediumOffline, WorkerFailure
from local_server import server_for, WorkbenchHandler


class DesktopHTTPTests(unittest.TestCase):
    def setUp(self):
        # macOS can alias /var to /private/var. Serve the real test directory
        # so inventory() can still reject links in and above the site.
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve(strict=True)
        site = root / "site"
        site.mkdir()
        (site / "index.html").write_text("fixture")
        library = Library(root / "projects", [])
        self.server, launch = server_for(site, library)
        self.assertGreater(self.server.server_port,1024)
        self.enterContext(self.server)
        Thread(target=self.server.serve_forever, kwargs={"poll_interval":0.01},daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.origin, key = launch.split("/#")
        self.headers = {"Origin":self.origin, "Authorization":"Bearer "+key, "Content-Type":"application/json"}

    def request(self, method, path, data=None, **headers):
        connection = http.client.HTTPConnection(*self.server.server_address)
        try:
            connection.request(method, path, None if data is None else json.dumps(data), self.headers | headers)
            reply = connection.getresponse()
            body = reply.read()
            return reply.status, json.loads(body) if reply.getheader("Content-Type","").startswith("application/json") else None
        finally:
            connection.close()

    def test_instance_probe_is_public_uncached_and_cannot_authorize_requests(self):
        import hashlib

        connection = http.client.HTTPConnection(*self.server.server_address)
        self.addCleanup(connection.close)
        connection.request("GET", "/local/instance")
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("Cache-Control"), "no-store")
        token = self.headers["Authorization"].removeprefix("Bearer ")
        digest = hashlib.sha256(token.encode("ascii")).hexdigest()
        self.assertEqual(json.loads(response.read()), {"instance": digest})
        status, payload = self.request("POST", "/local/projects", {}, Authorization="Bearer " + digest)
        self.assertEqual(status, 403)
        self.assertEqual(payload["code"], "window_session_expired")
        status, payload = self.request("POST", "/local/projects", {}, Origin="http://other.invalid")
        self.assertEqual(status, 403)
        self.assertNotIn("code", payload)
        self.assertEqual(self.request("GET", "/local/instance", Host="other.invalid")[0], 403)

    def test_progress_requires_authorization_and_never_returns_history(self):
        lib = self.server.library
        pid = lib.create("progress")["id"]
        target = dict(project=pid, chat=lib.new_chat(pid)["id"], revision=None)
        url = "/local/conversation-progress"
        self.assertEqual(self.request("POST",url,target,Authorization="")[0],403)
        code,state = self.request("POST",url,target)
        self.assertEqual(code,200)
        self.assertEqual(state["goals"],[])
        self.assertNotIn("messages",state)
        code,quiet=self.request("POST",url,dict(target,revision=state["revision"]))
        self.assertEqual(code,200)
        self.assertEqual(set(quiet),{"id","project","revision","stopId"})
        self.assertLess(len(json.dumps(quiet)),512)

    def test_home_prompt_and_first_delta_cross_the_live_http_gateway_before_completion(self):
        from concurrent.futures import ThreadPoolExecutor
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Event
        from workbench import models, provider_hub

        release = Event()
        class DelayedReply(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self.send_response(200)
                self.send_header("Content-Type","text/event-stream")
                self.end_headers()
                for text, reason in (("段落一",None),("段落二","stop")):
                    frame = {"model":data["model"],"choices":[{"delta":{"content":text},"finish_reason":reason}]}
                    self.wfile.write(("data: "+json.dumps(frame)+"\n\n").encode())
                    self.wfile.flush()
                    if not reason and not release.wait(10):
                        return
                self.wfile.write(b"data: [DONE]\n\n")

        lib = self.server.library
        provider = self.enterContext(ThreadingHTTPServer(("127.0.0.1",0), DelayedReply))
        Thread(target=provider.serve_forever,args=(.02,),daemon=True).start()
        self.addCleanup(provider.shutdown)
        hub = provider_hub.ProviderHub(credentials_dir=lib.root/"creds",cc_home=lib.root/"empty")
        hub.save_provider({"protocol":"openai_compatible","name":"fixture","id":"fixture","apiKey":"fixture-key",
                           "baseUrl":f"http://127.0.0.1:{provider.server_port}/v1","models":[{"slug":"demo"}]})
        gateway, lib.endpoint = models.start_gateway(cc_resolver=lambda:None,provider_hub=hub)
        self.addCleanup(gateway.server_close)
        self.addCleanup(gateway.shutdown)
        project = lib.create("首段验证")["id"]
        catalog = lib.draft_models(project)
        turn = dict(project=project,model="hub-fixture--demo",version=catalog["version"],intent="a"*32,
                    options={"mode":"solo","effort":"default"},prompt="合成任务",folder=None,files=[],trackReceipt=True)
        connection = http.client.HTTPConnection(*self.server.server_address,timeout=5)
        self.addCleanup(connection.close)
        connection.request("GET", f"/local/events?cursor={lib.event_bus.current_seq}",headers=self.headers)
        events = self.enterContext(connection.getresponse())
        self.assertEqual(events.status,200)
        with ThreadPoolExecutor(max_workers=1) as pool:
            send = pool.submit(self.request,"POST","/local/start-home-turn",turn)
            try:
                for _ in range(2):
                    while not (line:=events.readline()).startswith(b"data: "):
                        self.assertTrue(line)
                    update = json.loads(line[6:])
                    self.assertEqual((update["topic"],update["project"]),("turn-preview",project))
                    self.assertNotIn("payload",update)
                code, row = self.request("POST","/local/home-status",dict(project=project,intent=turn["intent"]))
                self.assertEqual((code,row["intent"],row["id"]),(200,turn["intent"],update["chat"]))
                target = dict(project=project,chat=row["id"])
                self.assertEqual(self.request("POST","/local/turn-preview",target,Authorization="")[0],403)
                code, state = self.request("POST","/local/turn-preview",target)
                self.assertEqual((code,state["active"]),(200,"sent"))
                self.assertEqual(state["preview"],{"prompt":"合成任务","text":"段落一"})
                self.assertFalse(send.done())
            finally:
                release.set()
            self.assertEqual(send.result(timeout=8)[1]["status"],"done")
        self.assertIsNone(self.request("POST","/local/turn-preview",target)[1]["preview"])
        self.assertEqual([m["content"] for m in lib.conversation(project,row["id"])["messages"]],
                         ["合成任务","段落一段落二"])

    def test_only_authorized_window_can_release_an_interrupted_home_request_once(self):
        from concurrent.futures import ThreadPoolExecutor
        from workbench.models import Catalogue, Endpoint, PublishedModel
        from workbench.identity import current_process

        lib = self.server.library
        pid = lib.create("合成流式中断")["id"]
        item = PublishedModel("fixture", "校准")
        lib.endpoint = Endpoint(str(lib.root / "fixture.exe"), "a"*64, 15721)
        lib.manager.catalogue = lambda ep: Catalogue(ep, current_process(), (item,))
        turn = dict(project=pid, model=item.id, version=lib.draft_models(pid)["version"], intent="a"*32,
                    options={"mode":"solo","effort":"default"},prompt="样本均值",folder=None,files=[],trackReceipt=True)
        def interrupt(task, stack):
            task.receipt.write_attempted = True
            raise OSError("lost response")
        with patch("workbench.jobs.Jobs._request", side_effect=interrupt) as model:
            status, initial = self.request("POST", "/local/start-home-turn", turn)
            self.assertEqual((status, initial["status"]), (200, "unknown"))
            target = dict(project=pid, chat=initial["id"])
            state = self.request("POST", "/local/conversation", target)[1]
            action = "/local/release-unconfirmed-turn"
            body = dict(target, job=state["unconfirmedJob"])
            self.assertEqual(self.request("POST", action, body, Authorization="")[0], 403)
            self.assertEqual(self.request("POST", action, body, Origin="http://other.invalid")[0], 403)
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(self.request, "POST", action, body) for _ in range(2)]
                replies = sorted((r.result(timeout=5) for r in futures), key=lambda r: r[0])
            self.assertEqual([r[0] for r in replies], [200, 409])
            self.assertEqual(replies[0][1], dict(body, released=True, homeIntent=turn["intent"]))
            self.assertIsNone(self.request("POST", "/local/conversation", target)[1]["active"])
            self.assertEqual(self.request("POST", "/local/start-home-turn", turn)[1]["status"], "stopped")
            model.assert_called_once()

    def test_startup_storage_result_is_authenticated_and_can_be_refreshed(self):
        url = "/local/storage-preflight"
        self.assertEqual(403, self.request("POST", url, {}, Authorization="")[0])
        status, sample = self.request("POST", url, {})
        self.assertEqual(status, 200)
        self.assertEqual(sample["id"], "personal_storage")
        self.assertEqual(sample["code"], "fresh")
        self.assertFalse(self.server.library.personal_path.exists())
        self.server.library.storage_preflight = dict(sample, code="compatible")
        self.assertEqual(self.request("POST", url, {})[1]["code"], "compatible")

    def test_reload_open_shell_sections_serves_only_known_pages(self):
        sections = ("models", "environment", "rules", "connectors", "imports", "discover",
                    "runtime", "tickets", "about", "providers", "instructions", "general", "skills", "agents")
        for path in ["/hosts/ssh", "/settings/environment?desktop=1", *("/settings/" + s for s in sections)]:
            with self.subTest(path=path):
                self.assertEqual(200, self.request("GET", path, Accept="text/html")[0])
        for path in ("/settings/unknown", "/settings/models/extra", "/hosts/other", "/settings/../models"):
            with self.subTest(path=path):
                self.assertEqual(404, self.request("GET", path, Accept="text/html")[0])

    def test_small_json_fits_one_write_and_large_json_stays_separate(self):
        from socketserver import _SocketWriter

        write = _SocketWriter.write
        for size, expected_writes in ((16383, 1), (16384, 1), (16385, 2)):
            with self.subTest(size=size):
                value = "x" * (size - 2)
                self.server.routes["/local/projects"] = (lambda: value, ())
                chunks = []

                def capture(stream, data):
                    chunks.append(bytes(data))
                    return write(stream, data)

                with patch.object(_SocketWriter, "write", capture):
                    self.assertEqual((200, value), self.request("POST", "/local/projects", {}))
                head, body = b"".join(chunks).split(b"\r\n\r\n", 1)
                self.assertIn(f"Content-Length: {size}".encode(), head.split(b"\r\n"))
                self.assertEqual(json.dumps(value).encode(), body)
                self.assertEqual(expected_writes, len(chunks))
                if expected_writes == 2:
                    self.assertEqual(body, chunks[-1])

    def test_large_chinese_transcript_roundtrips_without_ascii_expansion(self):
        value = [{"content":"科研记录与数值校验。" * 4000, "label":"🔬"}]
        self.server.routes["/local/projects"] = (lambda: value, ())
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=4)
        self.addCleanup(conn.close)
        conn.request("POST", "/local/projects", b"{}", self.headers)
        response = conn.getresponse()
        raw = response.read()
        self.assertEqual(json.loads(raw), value)
        self.assertEqual(int(response.getheader("Content-Length")), len(raw))
        self.assertLessEqual(len(raw), len(json.dumps(value, ensure_ascii=False).encode()))

    def test_reject_duplicate_single_value_headers(self):
        for key in ("Host", "Origin", "Authorization", "Content-Type"):
            with self.subTest(key=key):
                conn = http.client.HTTPConnection(*self.server.server_address, timeout=4)
                self.addCleanup(conn.close)
                conn.putrequest("POST", "/local/projects")
                for k, v in self.headers.items():
                    conn.putheader(k, v)
                conn.putheader(key, self.headers.get(key, self.origin[7:]))
                conn.putheader("Content-Length", "2")
                conn.endheaders(b"{}")
                self.assertEqual(conn.getresponse().status, 400)

    def test_only_authenticated_quit_ends_service(self):
        self.assertEqual(403,self.request("POST","/local/quit",{},Authorization="wrong")[0])
        self.assertEqual(200,self.request("POST","/local/projects",{})[0])
        self.assertEqual((200,{"closing":True}),self.request("POST","/local/quit",{}))
        self.assertTrue(self.server.closing.wait(1))

    def test_project_flow_checks_real_user_and_stored_session(self):
        status, p = self.request("POST","/local/create",{"name":"研究"})
        self.assertEqual(200,status)
        status, chat = self.request("POST","/local/new-chat",{"project":p["id"]})
        self.assertEqual(200,status)
        self.assertEqual((200,{"id":chat["id"],"project":p["id"],"messages":[]}),
                         self.request("POST","/local/history",{"project":p["id"],"chat":chat["id"]}))
        self.assertEqual(409,self.request("POST","/local/create",{"name":"研究"})[0])
        self.assertEqual(404,self.request("POST","/local/open",{"project":"missing"})[0])

    def test_server_rejects_cross_origin_wrong_window_and_caller_identity(self):
        for headers in ({"Origin":"http://elsewhere.invalid"},{"Authorization":"Bearer wrong"},{"Host":"elsewhere.invalid"}):
            self.assertEqual(403,self.request("POST","/local/projects",{},**headers)[0])
        self.assertEqual(400,self.request("POST","/local/projects",{"sid":"caller"})[0])
        self.assertEqual(400,self.request("POST","/local/projects",{},**{"Content-Type":"text/plain"})[0])

    def test_subagent_route_preserves_long_escaped_prompt_and_conflict(self):
        from test_subagents import fields
        data={"project":None,"filename":None,"version":None,"fields":fields()|{"prompt":"图"*50000}}
        status,entry=self.request("POST","/local/save-subagent",data)
        self.assertEqual(200,status)
        status,rows=self.request("POST","/local/subagents",{"project":None})
        self.assertEqual(200,status,rows.get("error"))
        self.assertEqual([],rows["skills"])
        self.assertEqual(data["fields"]["prompt"],rows["items"][0]["prompt"])
        original={"project":None,"filename":entry["filename"],"version":entry["version"]}
        edit=original|{"fields":fields("更新档案")}
        status,updated=self.request("POST","/local/save-subagent",edit)
        self.assertEqual(200,status)
        self.assertNotEqual(entry["version"],updated["version"])
        self.assertEqual(409,self.request("POST","/local/save-subagent",edit)[0])
        self.assertEqual(409,self.request("POST","/local/delete-subagent",original)[0])
        status,rows=self.request("POST","/local/subagents",{"project":None})
        self.assertEqual(200,status)
        self.assertEqual([updated],rows["items"])
        self.assertEqual(200,self.request("POST","/local/delete-subagent",original|{"version":updated["version"]})[0])

    def test_stalled_download_releases_the_file_and_server_thread(self):
        _,project=self.request("POST","/local/create",{"name":"下载退出"})
        path=Path(project["workdir"])/"large.bin"
        with path.open("wb") as stream:stream.truncate(32<<20)
        _,members=self.request("POST","/local/members",{"project":project["id"],"path":""})
        client=http.client.HTTPConnection(*self.server.server_address,timeout=5)
        self.addCleanup(client.close)
        client.connect()
        client.sock.setsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF,4096)
        with patch.object(local_server,"WRITE_TIMEOUT",0.5):
            client.request("POST","/local/host-download",json.dumps({"project":project["id"],"item":members["items"][0]}),self.headers)
            response=client.getresponse()
            self.addCleanup(response.close)
            self.assertEqual((response.status,int(response.headers["Content-Length"])),(200,32<<20))
            self.server.shutdown()
            closer=Thread(target=self.server.server_close)
            closer.start()
            closer.join(timeout=4)
            self.assertFalse(closer.is_alive())
            os.rename(path,path.with_name("已释放.bin"))

    def test_host_open_accepts_only_the_project_and_preserves_refusals(self):
        _, project = self.request("POST","/local/create",{"name":"主机工程"})
        route="/local/host-open"
        data={"project":project["id"]}
        self.assertEqual(403,self.request("POST",route,data,Authorization="Bearer wrong")[0])
        for extra in ({"sid":"caller"},{"path":"C:/other"},{"worker_release":"other"}):
            self.assertEqual(400,self.request("POST",route,data|extra)[0])
        self.assertEqual(404,self.request("POST",route,{"project":"unknown"})[0])
        library=self.server.routes[route][0].__self__
        for error,expected in [(MediumOffline(),200),(PermissionError(),403),(WorkerFailure(),503)]:
            with patch.object(library,"host_reader",side_effect=error):
                status,result=self.request("POST",route,data)
                self.assertEqual(expected,status)
                if status==200:self.assertEqual({"state":"offline"},result["worker"])
                else:self.assertNotIn("worker",result)

    def test_removed_routes_are_absent_and_local_deep_links_work(self):
        for name in ("login","register","update","recharge","subscribe","billing"):
            self.assertEqual(404,self.request("GET","/"+name)[0])
            self.assertEqual(404,self.request("POST","/local/"+name,{})[0])
        url="/project/"+32*"1"+"/chat/"+32*"2"
        self.assertEqual(200,self.request("GET",url,Accept="text/html")[0])
        self.assertEqual(200,self.request("GET","/",Accept="text/html")[0])

    def test_request_size_limit(self):
        for length in (-1,0,1,2,2049,2048):
            handler=object.__new__(WorkbenchHandler)
            handler.path="/local/projects"
            from email.message import Message
            handler.headers=Message()
            handler.headers["Content-Type"]="application/json"
            handler.headers["Content-Length"]=str(length)
            handler.rfile=BytesIO(b"{}".ljust(2049))
            if length in (2,2048):
                self.assertEqual([],handler.arguments(()))
            else:
                with self.assertRaises(ValueError):
                    handler.arguments(())

    def test_ambiguous_json_never_reaches_a_route(self):
        for payload in (b'{"op":"enable","op":"disable"}', b'{"op":"enable","extra":1}',
                        b'{"op":NaN}', b'{"op":' + b'['*995 + b']'*995 + b'}'):
            with self.subTest(payload=payload[:38]):
                conn = http.client.HTTPConnection(*self.server.server_address, timeout=4)
                self.addCleanup(conn.close)
                conn.request("POST","/safe-mode",payload,self.headers)
                resp = conn.getresponse()
                self.assertEqual(resp.status,400)
                self.assertTrue(json.loads(resp.read())["error"])
        for raw in (b'{"query":"first","query":"second"}', b'{"query": Infinity}'):
            handler = object.__new__(WorkbenchHandler)
            from email.message import Message
            handler.path = "/local/navigation"
            handler.headers = Message()
            handler.headers["Content-Type"] = "application/json"
            handler.headers["Content-Length"] = str(len(raw))
            handler.rfile = BytesIO(raw)
            with self.assertRaises(ValueError):
                handler.arguments(("query",))

    def test_noninteractive_launcher_reports_only_its_window_url(self):
        server=MagicMock()
        server.serve_forever.side_effect=KeyboardInterrupt
        with patch.object(sys,"argv",["local_server","--no-browser"]), patch.object(local_server,"Library"), \
             patch.object(local_server.local_assets,"build"), patch.object(local_server,"server_for",return_value=(server,"test-window")) as start, \
             redirect_stdout(StringIO()) as output:
            local_server.main()
        self.assertEqual("test-window",output.getvalue().strip())
        self.assertIsNone(start.call_args.args[-1])

    def test_browser_origin_reopens_on_the_same_port_and_live_windows_are_isolated(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            library=Library(root/"projects",[])
            # A busy preferred port intentionally yields an ephemeral origin. Only
            # assert persistence for a fixture that actually bound its own port.
            for index in range(16):
                library.personal_path = root / f"synthetic-{index}"
                with patch.object(local_server, "DesktopServer", wraps=local_server.DesktopServer) as bind:
                    with local_server.desktop_socket(root,library,None) as first:
                        preferred = bind.call_args_list[0].args[0][1]
                        self.assertGreater(preferred, 1024)
                        if first.server_port != preferred:
                            self.assertEqual(bind.call_args.args[0][1], 0)
                            continue
                        with local_server.desktop_socket(root,library,None) as second:
                            self.assertNotEqual(preferred,second.server_port)
                    with local_server.desktop_socket(root,library,None) as reopened:
                        self.assertEqual(preferred,reopened.server_port)
                    return
            self.fail("No fixture could bind its preferred port")

    def test_ego_launcher_keeps_the_window_secret_off_the_command_line(self):
        process = MagicMock()
        with patch.object(local_server.subprocess,"Popen",return_value=process) as start:
            self.assertIs(process,local_server.open_ego("http://127.0.0.1:1234/#window-secret"))
        self.assertEqual(["ego-browser","nodejs"],start.call_args.args[0])
        script = process.stdin.write.call_args.args[0]
        self.assertIn(b"SCIAuto 1234",script)
        self.assertIn(b"/#window-secret",script)
        self.assertIn(b"finish({keep:['p1']})",script)
