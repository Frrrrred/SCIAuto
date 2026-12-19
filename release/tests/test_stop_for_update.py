"""The Windows updater may request, never force, a local workbench shutdown."""
from contextlib import contextmanager, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import Mock, patch

from release.desktop import local_setup as setup


class StopForUpdate(TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ,SCIAUTO_WEB_PORT=""))
        self.pid, self.port = 1234, 56781
        self.record = self.base/"local-server.json"
        self.url = self.base/"browser-url"
        self.profile = dict(mode="local-python",port=self.port,venvPython=str(self.base/"python.exe"),
                            projectsDir=str(self.base/"projects"),wheelSHA256="a"*64)
        (self.base/"setup-profile.json").write_text(json.dumps(self.profile))
        self.info = dict(pid=self.pid,started="3516",**setup._local_settings(self.profile,self.port))
        self.record.write_text(json.dumps(self.info))
        self.token = "f"*43
        self.url.write_text(f"http://127.0.0.1:{self.port}/#{self.token}")
        self.live = True
        @contextmanager
        def process(pid):
            self.assertEqual(pid,self.pid)
            yield "3516" if self.live else None
        self.enterContext(patch.object(setup,"_process_instance",side_effect=process))
        self.enterContext(patch.object(setup,"_is_port_reachable",side_effect=lambda p:self.live))
        self.enterContext(patch.object(setup.subprocess,"run",side_effect=AssertionError("must not kill")))
        self.enterContext(patch.object(setup.os,"kill",side_effect=AssertionError("must not kill")))
        self.enterContext(patch.object(setup.time,"sleep"))
        self.client = Mock()
        self.http = self.enterContext(patch.object(setup,"HTTPConnection",return_value=self.client,create=True))
        self.client.getresponse.side_effect = self.response
        self.answer = {"idle":True,"pid":self.pid,"closing":True}
        self.instance = hashlib.sha256(self.token.encode()).hexdigest()
        self.stop = False

    def response(self):
        method,path = self.client.request.call_args.args[:2]
        if method=="GET":
            self.assertEqual(path,"/local/instance")
            reply = {"instance":self.instance}
        else:
            self.assertEqual((method,path),("POST","/local/stop-for-update"))
            reply = self.answer
            if self.stop:
                self.live = False
                self.url.unlink()
        data = json.dumps(reply).encode()
        return Mock(status=200,length=len(data),read=Mock(return_value=data))

    def invoke(self, command="stop-for-update"):
        with patch.object(setup.sys,"argv",["setup",command,"--state",str(self.base)]), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(setup._cli(),0)
        return out.getvalue()

    def test_busy_service_lock_never_queues_a_late_shutdown(self):
        with setup._local_service_lock(self.base), patch.object(setup.time, "sleep",
                side_effect=AssertionError("Do not wait for a busy service lock")):
            with self.assertRaises(RuntimeError):
                self.invoke()
        self.http.assert_not_called()
        self.assertTrue(self.record.exists())

    def test_expired_desktop_request_cannot_stop_even_after_instance_check(self):
        with patch.dict(os.environ, SCIAUTO_UPDATE_EXPIRY="10"), patch.object(setup.time, "time", return_value=11):
            with self.assertRaises(RuntimeError):
                self.invoke()
        self.assertEqual([call.args[0] for call in self.client.request.call_args_list], ["GET"])
        self.assertTrue(self.record.exists())

    def test_only_remove_stale_state_after_same_process_has_exited(self):
        marker = self.base/"program-stop"
        marker.write_bytes(b"retained")
        self.stop = True
        self.invoke()
        self.assertFalse(self.record.exists())
        self.assertEqual(marker.read_bytes(),b"retained")
        self.http.assert_called_once()
        self.assertEqual(self.http.call_args.args[:2],("127.0.0.1",self.port))
        self.assertEqual(self.client.request.call_count,2)
        self.client.close.assert_called_once()

    def test_preflight_is_read_only_and_not_permission_to_shutdown(self):
        self.answer["closing"] = False
        self.assertEqual(json.loads(self.invoke("check-stop-for-update")),{"idle":True,"running":True})
        self.assertTrue(self.record.exists())
        self.assertTrue(self.url.exists())
        self.answer = {"idle":False,"reason":"terminal","pid":self.pid,"closing":False}
        with self.assertRaisesRegex(RuntimeError,"终端"):
            self.invoke()
        self.assertTrue(self.record.exists())

    def test_refuse_unverified_server_even_before_sending_any_authorization(self):
        self.instance = "0"*64
        with self.assertRaises(RuntimeError):
            self.invoke()
        self.assertEqual(self.client.request.call_count,1)
        self.assertNotIn(self.token,str(self.client.request.call_args))
        self.assertTrue(self.url.exists())

    def test_refuse_connection_switch_between_instance_and_stop(self):
        def swapped():
            self.client.sock = object()
            return self.response()
        self.client.getresponse.side_effect = swapped
        with self.assertRaises(RuntimeError):
            self.invoke()
        self.assertEqual(self.client.request.call_count,1)

    def test_retries_only_explicit_transient_connection_refusal(self):
        pending = {"idle":False,"reason":"connections","pid":self.pid,"closing":False}
        accepted = {"idle":True,"pid":self.pid,"closing":False}
        with patch.object(setup,"_update_exchange",side_effect=[pending,accepted]) as exchange:
            self.invoke("check-stop-for-update")
            self.assertEqual(exchange.call_count,2)
        with patch.object(setup,"_update_exchange",side_effect=RuntimeError("unknown")) as exchange:
            with self.assertRaises(RuntimeError):
                self.invoke()
            exchange.assert_called_once()

    def test_bad_response_length_or_query_in_url_refused_before_authorization(self):
        self.client.getresponse.side_effect = lambda:Mock(status=200,length=500,read=Mock(return_value=json.dumps(
            {"instance":self.instance}).encode()))
        with self.assertRaises(RuntimeError):
            self.invoke()
        self.assertEqual(self.client.request.call_count,1)
        self.url.write_text(f"http://127.0.0.1:{self.port}/?extra=#{self.token}")
        with self.assertRaises(RuntimeError):
            self.invoke()
        self.assertEqual(self.client.request.call_count,1)

    def test_neither_a_quit_response_nor_a_missing_pid_file_proves_exit(self):
        with self.assertRaises(RuntimeError):
            self.invoke()
        self.assertTrue(self.record.exists())
        self.record.unlink()
        with self.assertRaises(RuntimeError):
            self.invoke()
        self.assertTrue(self.url.exists())

    def test_only_known_idle_response_for_same_pid_is_accepted(self):
        for reply in ({"closing":True}, {"idle":True,"closing":True,"pid":987},
                      {"idle":1,"closing":True,"pid":self.pid}, {"idle":True,"closing":False,"pid":self.pid}):
            self.answer = reply
            with self.subTest(reply=reply), self.assertRaises(RuntimeError):
                self.invoke()
            self.assertTrue(self.url.exists())

    def test_already_stopped_is_idempotent_without_stopping_recovery(self):
        self.live = False
        self.url.unlink()
        self.record.unlink()
        self.assertEqual(json.loads(self.invoke("check-stop-for-update")),{"idle":True,"running":False})
        self.invoke()
        self.http.assert_not_called()
        self.assertFalse((self.base/"program-stop").exists())

    def test_dont_accept_changed_settings_or_an_external_url(self):
        self.url.write_text("https://example.invalid/#fake")
        with self.assertRaises(RuntimeError):
            self.invoke()
        self.record.write_text(json.dumps(dict(self.info,wheelSHA256="b"*64)))
        with self.assertRaises(RuntimeError):
            self.invoke()
        self.assertTrue(self.url.exists())
        self.http.assert_not_called()
