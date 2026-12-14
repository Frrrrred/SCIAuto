import sqlite3
import socket
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4
from tempfile import TemporaryDirectory
import os
from local_backend import Library
import local_ssh_terminal as remote


class RemoteTerminals(TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory=sqlite3.Row
        self.project=uuid4().hex
        self.a,self.b=uuid4().hex,uuid4().hex
    def tabs(self,scope=None):
        return remote.tabs(self.db,scope or self.project)
    def test_order_and_idempotent_creation_are_project_scoped(self):
        for key in (self.a,self.a,self.b):
            remote.remember(self.db,self.project,key)
        self.assertEqual([1,2],[r["number"] for r in self.tabs()])
        remote.reorder(self.db,self.project,self.b,None)
        self.assertEqual([self.b,self.a],[r["id"] for r in self.tabs()])
        with self.assertRaises(KeyError):remote.reorder(self.db,uuid4().hex,self.a,None)
        with self.assertRaises(ValueError):remote.reorder(self.db,self.project,self.a,self.a)
        self.assertEqual([],self.tabs(uuid4().hex))
        remote.reorder(self.db,self.project,self.b,self.a)
        self.assertEqual([self.a,self.b],[r["id"] for r in self.tabs()])
        with self.assertRaises(KeyError):remote.reorder(self.db,self.project,self.a,uuid4().hex)
    def test_reconnect_only_attaches_to_original_remote_session(self):
        create=remote.peer_command(self.project,self.a,"new")
        attach=remote.peer_command(self.project,self.a,"resume")
        self.assertIn("new-session",create)
        self.assertIn('sciauto-r3-'+self.project+'/files',create)
        self.assertIn("attach-session",attach)
        self.assertIn(".terminal-"+self.a,attach)
        self.assertIn("new-session",attach)
        self.assertLess(attach.index("attach-session"),attach.index("new-session"))
        self.assertIn(self.a,attach)
        for bad in ("../../other","a;exit",""):
            with self.assertRaises(ValueError):remote.peer_command(bad,self.a,"new")

    def test_direct_shell_without_remote_copy_uses_pinned_client_once(self):
        lib=Library(Path(self.enterContext(TemporaryDirectory())),[])
        self.addCleanup(lib.remote_terminals.close_all)
        entry=lib.create("fixture")
        row=dict(alias="sample",hostName="example.invalid",user="user",port=22,note="")
        profile=lib.put_ssh(None,row)
        def invoke(op,**args):
            return lib.ssh_terminal("sample",profile["version"],entry["id"],op,dict(direct=True,**args))
        with patch.object(remote.ssh,"arguments",return_value=(["ssh","-T","--","example.invalid"],{"SCIAUTO_SSH_ONCE":"fixture"})) as auth, \
                patch.object(remote,"Session") as create:
            self.assertEqual(invoke("workspace")["sessions"],[])
            payload=dict(intent=self.a,cols=80,rows=24,password="fixture")
            item=invoke("create",**payload)
            self.assertEqual(item,invoke("create",**payload))
            create.assert_called_once()
            self.assertEqual(auth.call_args.args[1],"fixture")
            self.assertEqual(create.call_args.args[2],
                             ["ssh","-tt","-o","EscapeChar=none","--","example.invalid"])
            self.assertNotIn("fixture",str(create.call_args.args[2]))
            env=create.call_args.kwargs["environment"]
            self.assertNotIn("SCIAUTO_SSH_ONCE",env)
            self.assertIn("SCIAUTO_PROMPT_NONCE",env)
            with socket.create_connection(("127.0.0.1",int(env["SCIAUTO_PROMPT_PORT"])),timeout=3) as handoff:
                handoff.sendall(env["SCIAUTO_PROMPT_NONCE"].encode()+b"\n")
                self.assertEqual(handoff.recv(1024),b"fixture")
            key=item["session"]
            self.assertEqual(invoke("workspace")["sessions"][0]["id"],key)
            self.assertEqual(invoke("reorder",session=key,after=None),invoke("workspace"))
            channel=invoke("attach",session=key)["connection"]
            create.return_value.output.return_value={"cursor":1,"text":"connected","closed":False}
            self.assertEqual(invoke("read",session=channel,cursor=0)["text"],"connected")
            self.assertTrue(invoke("detach",connection=channel)["detached"])
            with self.assertRaises(KeyError):
                invoke("read",session=channel,cursor=0)
            self.assertTrue(invoke("close",session=item["session"])["closed"])
            self.assertEqual(invoke("workspace")["sessions"],[])
            with self.assertRaises((KeyError,FileNotFoundError)):
                lib.ssh_terminal("sample",profile["version"],self.b,"workspace",{"direct":True})

    def test_workspace_lifecycle_using_owned_pty(self):
        row=dict(alias="sample",hostName="example.invalid",user="user",port=22)
        lib=Library(Path(self.enterContext(TemporaryDirectory())),[])
        entry=lib.create("fixture")
        profile=lib.put_ssh(None,dict(row,note=""))
        with lib.profile_scope(None) as (project,lease),project.transaction(write=True) as db:
            remote.copies.binding(db,entry["id"],profile,"migrate")
        def invoke(op,**args):
            return lib.ssh_terminal("sample",profile["version"],entry["id"],op,args)
        shell=[os.path.join(os.environ["SystemRoot"],"System32","cmd.exe"),"/d","/q"]
        self.addCleanup(lib.remote_terminals.close_all)
        with patch.object(remote,"interactive_argv",return_value=shell):
            self.assertEqual(invoke("workspace")["sessions"],[])
            item=invoke("create",intent=self.a,cols=80,rows=24)
            self.assertEqual(item,invoke("create",intent=self.a,cols=80,rows=24))
            channel=invoke("attach",session=self.a)["connection"]
            self.assertEqual(invoke("write",session=channel,sequence=1,input="echo fixture\r")["sequence"],1)
            self.assertEqual(invoke("resize",session=channel,cols=84,rows=25)["cols"],84)
            self.assertFalse(invoke("read",session=channel,cursor=0)["closed"])
            self.assertTrue(invoke("detach",connection=channel)["detached"])
            with self.assertRaises(KeyError):invoke("write",session=channel,sequence=2,input="stale")
            invoke("disconnect",session=self.a)
            self.assertTrue(invoke("attach",session=self.a)["disconnected"])
            self.assertEqual(item,invoke("resume",session=self.a,cols=80,rows=24))
            old_channel=invoke("attach",session=self.a)["connection"]
            profile=lib.put_ssh(profile["version"],dict(row,note="updated"))
            with self.assertRaises(KeyError):invoke("read",session=old_channel,cursor=0)
            self.assertTrue(invoke("attach",session=self.a)["disconnected"])
            with patch.object(remote.ssh,"exchange",side_effect=OSError("offline")),self.assertRaises(OSError):
                invoke("close",session=self.a,password="")
            self.assertEqual(self.a,invoke("workspace")["sessions"][0]["id"])
            with patch.object(remote.ssh,"exchange") as connection:
                self.assertTrue(invoke("close",session=self.a,password="")["closed"])
                self.assertIn("kill-session",connection.call_args.args[2])
            self.assertEqual(invoke("workspace")["sessions"],[])

    def test_new_client_keeps_strict_host_checking(self):
        argv=remote.interactive_argv(dict(hostName="example.invalid",user="user",port=2222),self.project,self.a,"resume")
        self.assertIn("-tt",argv)
        self.assertIn("StrictHostKeyChecking=yes",argv)
        self.assertIn("BatchMode=no",argv)
        self.assertNotIn("BatchMode=yes",argv)
        self.assertIn("attach-session",argv[-1])
