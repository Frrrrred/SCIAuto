"""Release outputs must contain no live desktop bootstrap credentials."""
import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402
import io
import json
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from release.report_privacy import check_stream, redact
from sciauto.launch_output import announce
from workbench.research_contracts import export_evidence_bundle, verify_evidence_bundle


class PrivateRelease(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.marker = "unit" * 11
        self.url = "http://127.0.0.1:45386/#" + self.marker

    def test_private_pipe_receives_url_and_console_only_origin(self):
        import os
        import struct
        reader, writer = os.pipe()
        if os.name == "nt":
            import msvcrt
            handle = os.dup(writer)
            import _winapi
            process = _winapi.GetCurrentProcess()
            passed = _winapi.DuplicateHandle(process, msvcrt.get_osfhandle(handle), process, 0, False, _winapi.DUPLICATE_SAME_ACCESS)
            os.close(handle)
        else:
            passed = os.dup(writer)
        os.close(writer)
        with os.fdopen(reader, "rb") as pipe, redirect_stdout(io.StringIO()) as stdout:
            announce(self.url, passed)
            size, = struct.unpack("!I", pipe.read(4))
            self.assertEqual(pipe.read(size).decode(), self.url)
        self.assertEqual(stdout.getvalue().strip(), self.url.split("#")[0])

    def test_release_receipt_error_and_json_are_redacted(self):
        from release import check_medium
        check_medium.record(self.root, 1, "failure", {"failure": self.url})
        receipt = (self.root/"1-failure.json").read_text("utf8")
        self.assertNotIn(self.marker, receipt)
        self.assertIn("[REDACTED]", json.loads(receipt)["failure"])
        self.assertNotIn(self.marker, redact("before " + self.url + " after"))

    def test_nested_report_stops_publication_and_previous_package_survives(self):
        (self.root/"paper.md").write_text("synthetic report",encoding="utf8")
        result = export_evidence_bundle(self.root)
        target = self.root/result["bundlePath"]
        self.assertTrue(verify_evidence_bundle(target)["ok"])
        original = target.read_bytes()
        with zipfile.ZipFile(self.root/"notices.zip","w",zipfile.ZIP_DEFLATED) as nested:
            nested.writestr("error.json",self.url.encode("utf-16-le"))
        with self.assertRaisesRegex(ValueError,"credential"):
            export_evidence_bundle(self.root)
        self.assertEqual(target.read_bytes(),original)
        self.assertFalse(list(target.parent.glob("*.partial")))

    def test_chunk_boundary_and_larger_required_file(self):
        stream = io.BytesIO(b"x"*(1024*1024-12) + self.url.encode())
        with self.assertRaises(ValueError):
            check_stream(stream)
        data = b"x"*(16*1024*1024)+b"!"
        (self.root/"data.bin").write_bytes(data)
        receipt = export_evidence_bundle(self.root)
        with zipfile.ZipFile(self.root/receipt["bundlePath"]) as zf:
            self.assertEqual(zf.read("workspace/data.bin"),data)

    def test_windows_smoke_consumer_uses_the_inherited_pipe_in_an_isolated_child(self):
        import os, runpy, sys
        smoke = _REPO_PATH/"tools/windows_test/http_smoke.py"
        private_desktop=runpy.run_path(str(smoke))["private_desktop"]
        module = _REPO_PATH/"sciauto/launch_output.py"
        program = ("import sys,runpy; "
                   "announce=runpy.run_path(sys.argv[1])['announce']; "
                   "announce('http://127.0.0.1:41386/#'+'z'*43,int(sys.argv[-1])); "
                   "sys.stdin.buffer.read()")
        with private_desktop([sys.executable,"-I","-B","-c",program,str(module)]) as (proc,url):
            self.assertEqual(url,"http://127.0.0.1:41386/#"+"z"*43)
            proc.stdin.close()
            self.assertEqual(proc.wait(timeout=5),0)

class PublicationBoundary(unittest.TestCase):
    def setUp(self):
        import secrets
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.marker = secrets.token_urlsafe(24)
        self.url = "http://127.0.0.1:41386/#" + self.marker

    def test_report_handoff_and_change_share_safe_bytes(self):
        from workbench import agent_tools
        ctx = agent_tools.ToolContext(self.root, "fixture", "publication")
        text = "result=1000.25 " + self.url
        with patch.object(agent_tools,"_record_file_change",wraps=agent_tools._record_file_change) as record:
            result = json.loads(agent_tools.execute_tool(ctx,"sciauto_handoff_pack",
                {"summary":text,"next_steps":["repeat "+self.url]}))
        self.assertTrue(result["ok"])
        report = (self.root/result["handoffPath"]).read_bytes()
        self.assertTrue(self.marker.encode() not in report)
        self.assertIn(b"1000.25",report)
        self.assertEqual(report,record.call_args.args[-1])

    def test_report_diagnostic_and_failure_keep_useful_fields(self):
        from release import check_medium
        result={"status":503,"dataSha256":"ac"*32,"authorization":"Bearer "+self.marker,
                "layers":[{"message":"fixture 1000.25 "+self.url}]}
        check_medium.record(self.root,27,"failure",result)
        data=(self.root/"27-failure.json").read_bytes()
        self.assertTrue(self.marker.encode() not in data)
        parsed=json.loads(data)
        self.assertEqual((parsed["status"],parsed["dataSha256"]),(503,"ac"*32))
        self.assertIn("1000.25",parsed["layers"][0]["message"])

    def test_scans_actual_launch_shape_independent_of_secret_length(self):
        from release import report_privacy
        self.enterContext(patch.object(report_privacy, "_issued", set()))
        for marker in ("test", "measured-results", "x"*48, "x"*160):
            with patch("secrets.token_urlsafe", return_value=marker):
                self.assertEqual(report_privacy.issue_bootstrap(), marker)
            link="https://[::1]:42412/#"+marker
            self.assertTrue(marker not in redact(link))
            with self.assertRaises(ValueError):
                check_stream(io.BytesIO(b"x"*1048559+link.encode("utf-16-be")))
        anchor="https://example.invalid/paper#results"
        self.assertEqual(redact(anchor),anchor)

    def test_bundle_inspects_unpublished_input_before_opening_public_partial(self):
        from release import report_privacy
        (self.root/"paper.md").write_text("clean dataset",encoding="utf8")
        previous=export_evidence_bundle(self.root)
        target=self.root/previous["bundlePath"]
        before=target.read_bytes()
        (self.root/"journal.misc").write_text("fixture "+self.url,encoding="utf8")
        inspected=[]
        def check(stream,*args):
            inspected.append(True)
            self.assertFalse(list(target.parent.glob("*.partial")))
            return check_stream(stream,*args)
        with patch.object(report_privacy,"check_stream",side_effect=check):
            with self.assertRaisesRegex(ValueError,"credential"):
                export_evidence_bundle(self.root)
        self.assertTrue(inspected)
        self.assertEqual(before,target.read_bytes())

    def test_live_http_error_and_stderr_are_sanitized_per_server(self):
        import http.client, sys, threading
        from functools import partial
        from local_server import DesktopServer, WorkbenchHandler, DataError
        def handled():
            raise DataError("fixture 1000.25 "+self.marker)
        def unexpected():
            raise RuntimeError("fixture runtime 1000.25 "+self.marker)
        srv=DesktopServer(("127.0.0.1",0),partial(WorkbenchHandler,root=self.root,files={}))
        self.addCleanup(srv.server_close)
        self.assertNotEqual(srv.server_port,56441)
        srv.authorization=("Bearer "+self.marker).encode("ascii")
        srv.routes={"/local/test":(handled,()),"/local/unexpected":(unexpected,())}
        server_thread=threading.Thread(target=srv.serve_forever)
        server_thread.start()
        self.addCleanup(server_thread.join)
        self.addCleanup(srv.shutdown)
        headers={"Origin":"http://127.0.0.1:"+str(srv.server_port),
                 "Authorization":"Bearer "+self.marker,"Content-Type":"application/json"}
        diag=self.root/"stderr.log"
        with diag.open("w",encoding="utf8") as stderr,patch.object(sys,"stderr",stderr):
            for path,status in (("/local/test",400),("/local/unexpected",500)):
                conn=http.client.HTTPConnection("127.0.0.1",srv.server_port,timeout=8)
                try:
                    conn.request("POST",path,b"{}",headers)
                    reply=conn.getresponse()
                    data=reply.read()
                    self.assertEqual(reply.status,status)
                    self.assertTrue(self.marker.encode() not in data)
                    if status==400:self.assertIn("1000.25",json.loads(data)["error"])
                finally:
                    conn.close()
        log=diag.read_bytes()
        self.assertIn(b"1000.25",log)
        self.assertTrue(self.marker.encode() not in log)

    def test_nested_authorization_log_rejected_and_clean_fields_preserved(self):
        original=export_evidence_bundle(self.root)
        out=self.root/original["bundlePath"]
        before=out.read_bytes()
        for codec in ("utf8","utf-16-le","utf-16-be"):
            with zipfile.ZipFile(self.root/"diagnostics.dump","w",zipfile.ZIP_DEFLATED) as z:
                z.writestr("observations.unknown", ("Authorization: Bearer "+self.marker).encode(codec))
            with self.assertRaisesRegex(ValueError,"credential") as refusal:
                export_evidence_bundle(self.root)
            self.assertIn("diagnostics.dump",str(refusal.exception))
            self.assertTrue(self.marker not in str(refusal.exception))
            self.assertEqual(out.read_bytes(),before)
        self.assertEqual(redact("Authorization: Bearer [REDACTED]"),"Authorization: Bearer [REDACTED]")
        self.assertEqual(redact("http://localhost:40856/#..."),"http://localhost:40856/#...")

    def test_build_log_and_audit_output_remain_useful(self):
        from types import SimpleNamespace
        from release import source_image, audit_legacy
        result={"definition":"criterion 1000.25 "+self.url,"caseCount":47}
        legacy=self.root/"audit.json"
        audit_legacy.write_report(legacy,result)
        rec=json.loads(legacy.read_bytes())
        self.assertEqual(rec["caseCount"],47)
        self.assertIn("1000.25",rec["definition"])
        self.assertTrue(self.marker not in rec["definition"])
        def engine(*args,**kwargs):
            if args[:2]==("image","inspect"):
                return SimpleNamespace(returncode=1,stderr="no such object")
            return SimpleNamespace(returncode=0,stderr="fixture 1000.25 "+self.url,stdout="")
        with patch.object(source_image,"members",return_value={"file.txt":b"fixture"}),patch.object(source_image,"docker",side_effect=engine),patch.object(source_image,"verify_saved"):
            source_image.build(self.root,self.root/"out")
        log=(self.root/"out"/"build.log").read_bytes()
        self.assertTrue(self.marker.encode() not in log)
        self.assertIn(b"1000.25",log)

    def test_packaged_guest_pipe_sanitizes_exception_chain(self):
        import os, shutil, subprocess, sys
        product=_REPO_PATH
        fixture=self.root/"guest"
        fixture.mkdir()
        for source in (product/"release/report_privacy.py",product/"tools/windows_test/http_smoke.py"):
            shutil.copyfile(source,fixture/source.name)
        # The test-only child receives a synthetic value from its environment.
        guest=fixture/"visit.py"
        guest.write_text("from pathlib import Path\nimport runpy,sys\n"
            "probe=runpy.run_path(str(Path(__file__).with_name('http_smoke.py')))['private_desktop']\n"
            "with probe([sys.executable,'-I','-B','-c',"
            +repr("import os,runpy,sys; u=os.environ['TEST_LAUNCH_URL']; runpy.run_path(sys.argv[1])['announce'](u,int(sys.argv[-1])); print('desktop-detail 37 '+u.split('#')[-1],file=sys.stderr)")
            +",sys.argv[1]]) as (p,url):\n"
            "    try: raise ValueError(url.split('#')[-1])\n"
            "    except ValueError as cause: raise RuntimeError('fixture diagnostic 1000.25') from cause\n",encoding="utf8")
        result=subprocess.run([sys.executable,"-I","-B",str(guest),str(product/"sciauto/launch_output.py")],
                        env={**os.environ,"TEST_LAUNCH_URL":self.url},capture_output=True,timeout=15)
        self.assertNotEqual(result.returncode,0)
        self.assertTrue(self.marker.encode() not in result.stdout+result.stderr)
        self.assertIn(b"fixture diagnostic 1000.25",result.stderr)
        self.assertIn(b"desktop-detail 37 [REDACTED]",result.stderr)
        self.assertTrue(b"from cause" not in result.stderr)

