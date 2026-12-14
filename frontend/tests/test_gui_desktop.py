from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import sqlite3
import unittest
from unittest.mock import Mock,patch
import base64
import queue
import threading
import io
import os
import sys
import json
import socket
import contextlib
import types
import local_gui as gui
import gui_askpass
import desktop_peer as peer

class DesktopOwner(unittest.TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(TemporaryDirectory()))
        self.key="a"*32
        self.owner="b"*64
        self.project=self.home/("sciauto-r3-"+self.key)
        self.project.mkdir()
        db=sqlite3.connect(self.project/"access.sqlite3")
        with db:
            db.execute("CREATE TABLE access(owner TEXT, reader TEXT, generation INTEGER)")
            db.execute("INSERT INTO access VALUES(?,?,1)",(hashlib.sha256(self.owner.encode()).hexdigest(),hashlib.sha256(b"reader").hexdigest()))
        db.close()
        (self.project/"result.json").write_text('{"count":3}')
    def test_only_migrated_project_owner_can_open_desktop(self):
        self.assertEqual(self.project,peer.project_root(self.home,self.key,self.owner))
        for key,credential in [(self.key,"reader"),("../outside",self.owner)]:
            with self.assertRaises((ValueError,PermissionError)):peer.project_root(self.home,key,credential)
    def test_general_desktop_preserves_literal_file_text(self):
        from html.parser import HTMLParser
        class TextNodes(HTMLParser):
            def __init__(self):
                super().__init__()
                self.codes=[]; self.inside=False; self.list_items=0
            def handle_starttag(self,tag,attrs):
                if tag=="li": self.list_items+=1
                if tag=="code": self.inside=True
            def handle_endtag(self,tag):
                if tag=="code": self.inside=False
            def handle_data(self,value):
                if self.inside: self.codes.append(value)
        root=self.home/"研究 & 样品"
        folder=root/"files"; folder.mkdir(parents=True)
        name="H&B's 测量.csv"
        if os.name!="nt": name="校准 <A> "+name
        (folder/name).write_text("sample")
        report=peer.workspace_target(root,allow_general=True)
        parsed=TextNodes()
        parsed.feed(report.read_text(encoding="utf8"))
        self.assertEqual(parsed.codes,[str(folder),name])
        self.assertEqual(parsed.list_items,1)

    def test_browser_must_open_the_bound_result(self):
        target=peer.artifact(self.project)
        self.assertEqual(target,self.project/"result.json")
        target.unlink()
        with self.assertRaises(FileNotFoundError):peer.artifact(self.project)
    def test_pid_reuse_cannot_match_original_session(self):
        with patch.object(peer,"birth",return_value=999):
            self.assertFalse(peer.same_process({"pid":555,"born":998}))
            self.assertTrue(peer.same_process({"pid":555,"born":999}))

    def test_remote_password_is_specific_to_session_and_owner(self):
        password=peer.vnc_password(self.owner,self.key)
        self.assertEqual(len(password),8)
        self.assertNotEqual(password,peer.vnc_password("reader",self.key))
        self.assertNotEqual(password,peer.vnc_password(self.owner,"c"*32))

    def test_xvnc_listener_must_belong_to_display_and_be_private(self):
        state={"display":{"pid":123},"port":5999}
        for addrs in ([],["00000000"],["0100007F","00000000"]):
            with patch.object(peer,"listen_addresses",return_value=addrs),self.assertRaises(PermissionError):
                peer.private_listener(state)
        with patch.object(peer,"listen_addresses",return_value=["0100007F"]):
            self.assertEqual(peer.private_listener(state),["0100007F"])

    def test_start_failure_cleans_private_directory_and_preserves_result(self):
        area=self.project/".sciauto-gui"
        with patch.object(peer,"show_number",side_effect=RuntimeError),self.assertRaises(RuntimeError):
            peer.start(area,self.owner,peer.artifact(self.project))
        self.assertFalse(area.exists())
        self.assertTrue(peer.artifact(self.project).exists())

    def test_remote_window_is_mapped_and_belongs_to_firefox(self):
        rows=b'  0x19 "Firefox": ("Navigator" "Firefox") 1x1+0+0\n  0x41 "result.json": ("Navigator" "firefox") 1060x695+0+0'
        with patch.object(peer.subprocess,"check_output",return_value=rows):
            self.assertEqual(peer.window({}),{"xid":"0x41","title":"result.json"})

class DesktopProtocol(unittest.TestCase):
    def test_wait_and_free_display(self):
        self.assertEqual(peer.wait_for(lambda:17,Mock(),"x"),17)
        with self.assertRaisesRegex(RuntimeError,"exited"):
            peer.wait_for(lambda:None,Mock(),"x")
        with patch.object(Path,"exists",side_effect=[True,False,False]):
            self.assertEqual(peer.show_number(),101)

    def test_procfs_accepts_only_matching_listening_socket(self):
        fd=Mock()
        fd.is_symlink.return_value=True
        rows="header\n0: 0100007F:1234 0 0A 0 0 0 0 0 17\n1: 00000000:1234 0 01 0 0 0 0 0 18"
        with patch.object(Path,"iterdir",return_value=[fd]),patch.object(os,"readlink",return_value="socket:[17]"),patch.object(Path,"read_text",side_effect=[rows,"header"]):
            self.assertEqual(peer.listen_addresses({"pid":4},0x1234),["0100007F"])

    def test_complete_relay_preserves_both_byte_directions(self):
        remote=Mock()
        remote.recv.side_effect=[b"pixels",b""]
        inp=Mock()
        out=io.BytesIO()
        with patch.object(peer.sys,"stdin",types.SimpleNamespace(buffer=inp)),patch.object(peer.sys,"stdout",types.SimpleNamespace(buffer=out)),patch.object(peer.select,"select",side_effect=[([remote,inp],[],[]),([remote],[],[])]),patch.object(peer.os,"read",return_value=b"keys"):
            peer.relay(remote)
        self.assertEqual(out.getvalue(),b"pixels")
        remote.sendall.assert_called_once_with(b"keys")

    def test_remote_main_returns_sanitized_invalid_request(self):
        inp=types.SimpleNamespace(buffer=io.BytesIO(b"x"*5000))
        out=types.SimpleNamespace(buffer=io.BytesIO())
        with patch.object(sys,"stdin",inp),patch.object(sys,"stdout",out),patch.object(os,"umask"):
            peer.main()
        self.assertEqual(json.loads(out.buffer.getvalue())["error"],"ValueError")

    def test_processes_are_limited_to_owned_live_session(self):
        path=Mock()
        path.name="21"
        path.stat.return_value.st_uid=101
        fields=["S","0","20","20"]+["0"]*15+["300"]
        path.__truediv__=Mock(return_value=Mock(read_text=Mock(return_value="21 (child) "+" ".join(fields))))
        with patch.object(os,"getuid",return_value=101,create=True):
            self.assertEqual(peer.session_member(path,20),{"pid":21,"born":300})
            self.assertIsNone(peer.session_member(path,22))

    def test_orphaned_children_require_identity_or_prior_observation(self):
        rec={"pid":4,"born":9};child={"pid":5,"born":10}
        path=Path("5")
        with patch.object(peer,"birth",return_value=None),patch.object(Path,"glob",return_value=[path]),patch.object(peer,"session_member",return_value=child),patch.object(peer,"private_member",return_value=False):
            with self.assertRaises(RuntimeError):peer.members(rec,path,set())
            self.assertEqual(peer.members(rec,path,{(5,10)}),[child])
        with patch.object(peer,"birth",return_value=12),self.assertRaises(RuntimeError):peer.members(rec,path,set())

    def test_stop_group_waits_for_child_after_leader_exits(self):
        child={"pid":5,"born":100}
        with patch.object(peer.signal,"SIGKILL",9,create=True),patch.object(peer,"members",side_effect=[[child]]*14+[[]]),patch.object(peer,"same_process",return_value=True),patch.object(os,"kill") as kill,patch.object(peer.time,"sleep"):
            peer.stop_group({"pid":4,"born":90},Path("private"))
        self.assertEqual([args.args[0] for args in kill.call_args_list],[5,5])
        self.assertEqual(kill.call_args_list[-1].args[1],9)

    def test_stale_finish_preserves_new_desktop(self):
        with TemporaryDirectory() as tmp:
            area=Path(tmp)
            (area/"state.json").write_text(json.dumps({"nonce":"a"*32}))
            with patch.object(peer,"stop") as stop, self.assertRaises(RuntimeError):
                peer.finish(area,"b"*32)
            stop.assert_not_called()
            with patch.object(peer,"stop") as stop,patch.object(peer,"respond") as respond:
                peer.finish(area,"a"*32)
            stop.assert_called_once()
            respond.assert_called_once_with({"closed":True,"session":"a"*32})

    def test_reconnect_uses_existing_session_and_cannot_create_one(self):
        with TemporaryDirectory() as tmp,contextlib.ExitStack() as mods:
            root=Path(tmp);(root/"access.sqlite3").touch();(root/"result.json").touch()
            mods.enter_context(patch.dict(sys.modules,{"fcntl":Mock()}))
            mods.enter_context(patch.object(peer,"project_root",return_value=root))
            start=mods.enter_context(patch.object(peer,"start"))
            req={"op":"reconnect","owner":"fixture","project":"fixture"}
            with self.assertRaises(FileNotFoundError):peer.dispatch(req)
            area=root/".sciauto-gui";area.mkdir();(area/"state.json").write_text('{"nonce":"value","port":29999}')
            mods.enter_context(patch.object(peer,"receipt",return_value={"session":"value"}))
            mods.enter_context(patch.object(socket,"create_connection",return_value=socket.socket()))
            respond=mods.enter_context(patch.object(peer,"respond"))
            relay=mods.enter_context(patch.object(peer,"relay"))
            peer.dispatch(req)
            start.assert_not_called()
            relay.assert_called_once()
            self.assertEqual(respond.call_args.args[0]["session"],"value")

class DesktopTransport(unittest.TestCase):
    def setUp(self):
        self.views=gui.Views()
        self.scope=("a","v1","p")
        self.stream=Mock()
        with patch.object(gui.Thread,"start"):
            self.channel=self.views.publish(self.scope,self.stream)

    def test_stream_collect_and_expire(self):
        stream=gui.Stream.__new__(gui.Stream)
        stream.closed=threading.Event()
        stream.queue=queue.Queue(16)
        stream.proc=types.SimpleNamespace(stdout=io.BytesIO(b"receipt\npixels"))
        receipt=queue.Queue(1)
        stream.collect(receipt)
        self.assertEqual(receipt.get_nowait(),b"receipt\n")
        self.assertEqual(stream.queue.get_nowait(),b"pixels")
        self.assertTrue(stream.closed.is_set())
        self.stream.last=0
        with patch("time.sleep"),patch.object(gui,"monotonic",return_value=40):
            self.views.expire(self.channel,self.scope,self.stream)
        self.stream.close.assert_called_once()

    def test_finish_closes_only_returned_generation(self):
        self.stream.receipt={"session":"old"}
        new=Mock();new.receipt={"session":"new"}
        with patch.object(gui.Thread,"start"):
            key=self.views.publish(self.scope,new)
        with patch.object(gui,"Stream") as create:
            create.return_value.receipt={"session":"old","closed":True}
            gui.finish_view(self.views,self.scope,{},{},{"session":"old","password":"test"})
        self.assertIs(self.views.selected(key,self.scope),new)
        self.stream.close.assert_called_once()
        new.close.assert_not_called()

    def test_all_controls_reauthorize_selected_project(self):
        lib=Mock()
        with patch.object(gui,"authorized",return_value=({},{})) as auth,patch.object(gui,"open_view") as opening,patch.object(gui,"finish_view") as finish,patch.object(gui,"transfer") as transfer:
            for op in ("open","reconnect","finish","read"):
                gui.desktop(lib,*self.scope,op,{"password":""})
            self.assertEqual(auth.call_count,4)
            self.assertEqual(opening.call_count,2)
            finish.assert_called_once();transfer.assert_called_once()

    def test_scope_and_revoke_are_checked_per_connection(self):
        with self.assertRaises(PermissionError):self.views.selected(self.channel,("b","v1","p"))
        self.views.remove(self.channel,("a","v1","other"))
        self.views.invalidate("other")
        self.assertIs(self.stream,self.views.selected(self.channel,self.scope))
        self.stream.close.assert_not_called()
        self.views.invalidate("v1")
        self.stream.close.assert_called_once()
        with self.assertRaises(KeyError):self.views.selected(self.channel,self.scope)

    def test_closing_server_refuses_late_publish(self):
        self.views.close_all()
        self.assertFalse(self.views.items)
        self.stream.close.assert_called_once()
        with self.assertRaises(gui.Busy):self.views.publish(self.scope,Mock())

    def test_rfb_write_bounds_include_full_32k_frame(self):
        for size in (1,32768):
            raw=b"x"*size
            args={"channel":self.channel,"data":base64.b64encode(raw).decode()}
            self.assertEqual(gui.transfer(self.views,self.scope,"write",args),{"sent":size})
            self.stream.send.assert_called_with(raw)
        for size in (0,32769):
            with self.assertRaises(ValueError):
                gui.transfer(self.views,self.scope,"write",dict(channel=self.channel,data=base64.b64encode(b"x"*size)))
        with self.assertRaises(ValueError):gui.transfer(self.views,self.scope,"other",{"channel":self.channel})

    def test_read_and_detach_do_not_require_password(self):
        args={"channel":self.channel}
        self.assertIs(gui.transfer(self.views,self.scope,"read",args),self.stream.receive.return_value)
        self.assertEqual(gui.transfer(self.views,self.scope,"detach",args),{"detached":True})
        self.stream.close.assert_called_once()

    def test_partial_pipe_writes_preserve_rfb_bytes(self):
        stream=gui.Stream.__new__(gui.Stream)
        stream.closed=threading.Event()
        stream.writes=threading.Lock()
        pipe=Mock()
        sink=bytearray()
        def write(part):
            sink.extend(part[:2])
            return min(len(part),2)
        pipe.write.side_effect=write
        stream.proc=types.SimpleNamespace(stdin=pipe)
        stream.send(b"hello world")
        self.assertEqual(sink,b"hello world")
        pipe.write.side_effect=lambda part:0
        with self.assertRaises(ConnectionError):stream.send(b"x")

    def test_reply_and_explicit_end(self):
        self.assertEqual(gui.result(b'{"closed":true}'),{"closed":True})
        for line in (b"",b"x"*8193,b'{"error":"FileNotFoundError"}'):
            with self.assertRaises(gui.InvalidProfile):gui.result(line)
        stream=gui.Stream.__new__(gui.Stream)
        stream.queue=queue.Queue()
        stream.closed=threading.Event()
        stream.queue.put(b"rfb")
        self.assertEqual(stream.receive(),{"data":"cmZi","end":False})
        stream.closed.set()
        self.assertEqual(stream.receive(),{"data":"","end":True})

    def test_askpass_handoff_consumes_password_once(self):
        import socket
        self.assertEqual(gui_askpass.once({}),{})
        env=gui_askpass.once({"SCIAUTO_SSH_ONCE":"fixture-only"})
        self.assertNotIn("SCIAUTO_SSH_ONCE",env)
        with socket.create_connection(("127.0.0.1",int(env["SCIAUTO_PROMPT_PORT"])),timeout=4) as client:
            client.sendall(env["SCIAUTO_PROMPT_NONCE"].encode()+b"\n")
            self.assertEqual(client.recv(100),b"fixture-only")
