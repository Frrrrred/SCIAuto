import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from local_backend import Library
import local_remote_project as bridge
import local_ssh_transport as transport
import remote_project_runtime as peer


class ProjectTransport(TestCase):
    def test_routes_have_separate_bindings_and_preserve_direct_keys(self):
        endpoint = dict(user="lab", hostName="Workstation", port=22)
        direct = '["lab","workstation",22]'
        self.assertEqual(bridge.endpoint_key(endpoint), direct)
        self.assertEqual(bridge.endpoint_key(dict(endpoint,proxyJump="")), direct)
        keys = {bridge.endpoint_key(dict(endpoint, proxyJump=via)) for via in ("","gateway-a","gateway-b")}
        self.assertEqual(len(keys), 3)

    def test_runner_transport_waits_for_the_bounded_command(self):
        req=dict(op="run-command",intent="a"*32,command=["python3","./analysis.py"],timeoutSec=120)
        with patch.object(transport,"exchange",return_value=b'{"ok":{"intent":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","exitCode":0}}') as send:
            transport.project_request({},"",req)
            self.assertEqual(send.call_args.args[4],150)
            transport.project_request({},"",dict(req,timeoutSec=100000))
            self.assertEqual(send.call_args.args[4],3630)


class RemoteBridge(TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.lib=Library(self.root/"local",[])
        self.src=self.lib.create("工程")
        self.fields=dict(alias="sample",hostName="example.invalid",user="fixture",port=2222,note="")
        self.profile=self.lib.put_ssh(None,self.fields)
        self.remote=self.root/"remote"
        self.remote.mkdir()
        self.data=b"sample,count\na,7\nb,3\n"
        (Path(self.src["workdir"])/"counts.csv").write_bytes(self.data)
        self.seen=[]
        def request(row,pwd,args):
            self.seen.append(dict(args))
            return dict(peer.dispatch(self.remote,args),intent=args["intent"])
        self.enterContext(patch.object(transport,"project_request",request))

    def action(self,op):
        return self.lib.ssh_project("sample",self.profile["version"],self.src["id"],op,"")

    def test_malformed_requests_are_rejected_before_transfer(self):
        self.action("migrate")
        self.seen.clear()
        for op,target in (
            ("run-command", {"command":["fixture"], "resumeJob":"100"}),
            ("run-command", {"command":["fixture"], "batchAttempt":"a"*32}),
            ("download-artifact", {"artifact":"result.json","path":"other.json"}),
            ("read", {"snapshot":"a"*32}), ("storage-info", {}), ([], None),
        ):
            with self.subTest(op=op,target=target), self.assertRaises(ValueError):
                self.lib.ssh_project("sample",self.profile["version"],self.src["id"],op,"",target)
        self.assertEqual(self.seen,[])

    def test_removed_routes_stop_locally_before_transport(self):
        self.action("migrate")
        self.seen.clear()
        with patch.object(transport, "project_request", side_effect=AssertionError("transport")):
            for op in ("gpu-submit", "gpu-read", "reader-gpu-read", "gpu-status", "gpu-cancel", "gpu-preflight"):
                with self.subTest(op=op), self.assertRaisesRegex(ValueError,"未知"):
                    self.action(op)
            with self.assertRaisesRegex(ValueError, "未知"):
                self.lib.lab_resources(self.src["id"],"r15-slurm-action",{})
        self.assertFalse(hasattr(self.lib, "submit_gpu"))
        self.assertFalse(hasattr(self.lib, "slurm_action"))

    def test_blind_lock_blocks_both_migrations_before_publication(self):
        from workbench.provenance import ProvenanceLedger
        from workbench.project import Busy
        ledger = ProvenanceLedger(self.src["workdir"])
        ledger.set_blind_lock("counts.csv", reason="study")
        with self.assertRaises(Busy):
            self.lib.clone_project(self.src["id"], "copy")
        with self.assertRaises(Busy):
            self.action("migrate")
        self.assertFalse(self.seen)
        self.assertFalse(list(self.remote.iterdir()))
        ledger.unblind("counts.csv", approved_by="reviewer", rationale="finished")
        clone = self.lib.clone_project(self.src["id"], "copy")
        self.assertEqual(self.data, (Path(clone["workdir"])/"counts.csv").read_bytes())
        self.action("migrate")
        self.assertEqual(1, len(self.seen))

    def test_same_reader_becomes_invalid_and_new_grant_changes_credential(self):
        self.action("migrate")
        self.action("run")
        self.action("grant")
        read=self.action("reader-read")
        old=self.seen[-1]["credential"]
        self.profile=self.lib.put_ssh(self.profile["version"],dict(self.fields,note="new note"))
        self.action("revoke")
        with self.assertRaises(peer.GrantDenied) as denial:self.action("reader-read")
        self.assertEqual(2,denial.exception.generation)
        self.assertEqual(old,self.seen[-1]["credential"])
        self.assertEqual(read["data"],self.action("read")["data"])
        self.action("grant")
        self.action("reader-read")
        self.assertNotEqual(old,self.seen[-1]["credential"])

    def test_archive_download_uses_artifact_permissions_and_preserves_existing_output(self):
        import base64
        root = Path(self.action("migrate")["directory"])
        (root/".sciauto-gpu").mkdir()
        output = root/"gpu-result.json"
        output.write_bytes(b'{"legacy": "result"}')
        def fetch(op):
            return self.lib.ssh_project("sample",self.profile["version"],self.src["id"],op,"",{"path":output.name})
        self.assertEqual(base64.b64decode(fetch("download-artifact")["data"]),output.read_bytes())
        self.action("grant")
        self.assertEqual(fetch("reader-download-artifact")["sha256"],hashlib.sha256(output.read_bytes()).hexdigest())
        self.action("revoke")
        with self.assertRaises(peer.GrantDenied):
            fetch("reader-download-artifact")

    def test_repeated_sync_keeps_older_results_and_scopes_history(self):
        def call(op,snapshot=None,**target):
            if snapshot:
                target["snapshot"]=snapshot
            return self.lib.ssh_project("sample",self.profile["version"],self.src["id"],op,"",target)
        old,new="a"*32,"b"*32
        first=call("migrate",old)
        (Path(first["directory"])/"files/summary.csv").write_bytes(b"first")
        (Path(self.src["workdir"])/"counts.csv").write_bytes(b"new")
        second=call("migrate",new)
        self.assertNotEqual(first["remoteId"],second["remoteId"])
        self.assertEqual([r["snapshot"] for r in call("copy-history")["items"]],[new,old])
        self.assertNotIn("owner_key",str(call("copy-history")))
        self.assertEqual(call("download-artifact",old,artifact="files/summary.csv")["sha256"],hashlib.sha256(b"first").hexdigest())
        self.assertEqual([r["path"] for r in call("list-artifacts",new)["artifacts"]],["files/counts.csv"])
        with self.assertRaises(ValueError):
            call("list-artifacts","../invalid")
        with self.assertRaises(ValueError):
            call("grant",old)

    def test_integrity_alone_cannot_substitute_a_different_result(self):
        key="a"*64
        args=dict(credential=key,expected=0,artifact="files/expected.csv")
        reply=dict(role="owner",credentialTag=hashlib.sha256(key.encode()).hexdigest()[:16],generation=0,
                   path="files/other.csv",name="other.csv",bytes=0,data="",sha256=hashlib.sha256(b"").hexdigest())
        with self.assertRaisesRegex(ValueError,"路径"):
            bridge.check_download("download-artifact",args,reply)

    def test_replay_detects_missing_remote_files(self):
        first=self.action("migrate")
        self.assertEqual(first,self.action("migrate"))
        (Path(first["directory"])/"files/counts.csv").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError,"files changed"):self.action("migrate")

    def test_remote_denials_distinguish_credentials_from_file_errors(self):
        credential="f"*64
        request={"intent":"a"*32,"credential":credential}
        tag=hashlib.sha256(credential.encode()).hexdigest()[:16]
        import json
        def check(value):
            return transport.project_reply(request,json.dumps(value).encode())
        denial=dict(error="access-denied",intent=request["intent"],generation=2,credentialTag=tag)
        with self.assertRaises(transport.RemoteProjectDenied):check(denial)
        for k,v in (("generation","2"),("intent","wrong"),("credentialTag","other")):
            with self.subTest(k=k),self.assertRaises(transport.InvalidProfile):check(dict(denial,**{k:v}))
        with self.assertRaises(transport.InvalidProfile):check({"error":"invalid-project-or-task","kind":"PermissionError"})
        with self.assertRaises(transport.InvalidProfile):check({"ok":{"intent":"wrong"}})
        self.assertEqual(check({"ok":{"intent":request["intent"]}}),{"intent":request["intent"]})
        with self.assertRaises(transport.InvalidProfile):transport.project_reply(request,b"bad json")

    def test_revoke_finishes_while_workstation_command_is_running(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        import sqlite3
        from contextlib import closing
        root=Path(self.action("migrate")["directory"])
        self.action("grant")
        entered, finish = Event(), Event()
        def bounded_task(path, req):
            entered.set()
            if not finish.wait(10):
                raise TimeoutError("revoke did not finish independently")
            return {"exitCode":7, "stdout":"private fixture"}
        def run():
            return bridge.remote_action(self.lib,"sample",self.profile["version"],self.src["id"],
                                        "run-command","",{"command":["fixture"]})
        with patch.object(peer,"run_command_task",bounded_task), ThreadPoolExecutor(max_workers=2) as pool:
            pending=pool.submit(run)
            try:
                self.assertTrue(entered.wait(5))
                with self.assertRaisesRegex(ValueError,"already running"):
                    run()
                self.assertFalse(pool.submit(self.action,"revoke").result(4)["reader"])
                with self.assertRaises(peer.GrantDenied):
                    self.action("reader-read")
            finally:
                finish.set()
            with self.assertRaises(peer.GrantDenied):
                pending.result(5)
        self.assertFalse((root/"last-command-result.json").exists())
        with closing(sqlite3.connect(root/"access.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT state FROM task_claims").fetchall(),[("withheld",)])

    def test_exit_code_aliases_require_unambiguous_integer(self):
        import json
        req={"intent":"a","op":"run-command"}
        for fields, expected in [({"exitCode":0},0),({"exitCode":7},7),({"returncode":-2},-2),
                                 ({"exitCode":7,"returncode":7},7),({},None),({"exitCode":True},None),
                                 ({"exitCode":0,"returncode":7},None),({"exitCode":"0"},None)]:
            with self.subTest(fields=fields):
                wire=json.dumps({"ok":dict(fields,intent="a")}).encode()
                self.assertEqual(transport.project_reply(req,wire)["exitCode"],expected)

    def test_invalid_read_receipt_rejected(self):
        args={"credential":"f"*64,"expected":1}
        tag=hashlib.sha256(args["credential"].encode()).hexdigest()[:16]
        reply=dict(role="reader",generation=1,credentialTag=tag,data="",bytes=0,sha256=hashlib.sha256(b"").hexdigest())
        bridge.check_reply("reader-read",args,reply)
        for key,value in (("role","owner"),("generation",0),("credentialTag","x"),("bytes",1),("sha256","0"*64)):
            with self.subTest(key=key),self.assertRaises(ValueError):
                bridge.check_reply("reader-read",args,dict(reply,**{key:value}))
