"""Run the real tool dispatch against controlled host and sandbox boundaries."""
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest import TestCase
from unittest.mock import patch

from workbench import agent_tools as tools, container_rpc, runtime_paths


class StartupFrame(TestCase):
    def test_spill_keeps_environment_evidence_for_the_actual_executor(self):
        from time import monotonic
        from workbench.services.spill_store import maybe_spill_tool_output
        from workbench.tools_pkg.execution_receipt import PythonStartup, record
        project = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("workbench.event_log.record_host_file_digest"))
        def spill(result):
            content = maybe_spill_tool_output(project, job_id="job", call_id=result["transport"],
                tool_name="sciauto_run_"+result["runtime"]["language"], content=json.dumps(result))
            envelope = json.loads(content)
            self.assertTrue(envelope["spilled"])
            return envelope["runtime"]
        startup = PythonStartup(("numpy", "pandas"), detailed=True)
        labels = "v"+"1"*16+"m"+"2"*16
        signal = (startup.token+"003012001"+"a"*64+labels).encode()
        self.assertEqual(b"".join(startup.filter_stderr([signal])), b"")
        process = (0, "x"*40000, "")
        host = record(None,"python",monotonic(),b"fixture",process=process,executable="python",python_startup=startup)
        rpc = record(None,"r",monotonic(),b"fixture",rpc={"exitCode":0,"stdout":process[1],
            "runtime":{"language":"r","packageRevision":"0"*64,"projectPackages":False}})
        staged = record(None,"r",monotonic(),b"fixture",process=process,image="fixture:r")
        for result in (host,rpc,staged):
            with self.subTest(transport=result["transport"]):
                self.assertEqual(spill(result),result["runtime"])
        self.assertNotIn("version",rpc["runtime"])
        self.assertEqual(rpc["runtime"]["packageRevision"], "0"*64)
        self.assertIs(rpc["runtime"]["projectPackages"], False)
        self.assertNotIn("packageRevision",staged["runtime"])

    def test_spill_does_not_promote_unverified_or_foreign_environment_fields(self):
        from workbench.services.spill_store import _compute_metadata
        for transport,language,revision,proofs in (
            ("host","python","f"*64,"not-a-label"),("host","python","0"*64,"v"+"a"*16),
            ("host","python","bad","v"+"a"*16),("project_rpc","r","f"*64,"v"+"a"*16),
            ("staged_docker","python","f"*64,"v"+"a"*16)):
            with self.subTest(transport=transport,language=language):
                runtime = dict(language=language, packageProofs=proofs, packageRevision=revision,
                               version="not-a-version", projectPackages="untrusted")
                result = _compute_metadata(dict(transport=transport, runtime=runtime))["runtime"]
                self.assertFalse({"version","packageProofs","projectPackages"} & result.keys())
                if revision != "f"*64 or transport == "staged_docker":
                    self.assertNotIn("packageRevision",result)

    def test_mixed_dependencies_distinguish_absent_and_present_without_importing_them(self):
        from workbench.tools_pkg.execution_receipt import PythonStartup
        from workbench.tools_pkg.process_guard import _SITECUSTOMIZE_BYTES
        import hashlib, importlib.metadata as meta
        # Exercise just the metadata routine without installing process-wide hooks.
        source = _SITECUSTOMIZE_BYTES.decode().split("_sys.addaudithook(_sciauto_audit)\n")[1].split("_request = ")[0]
        ns={}
        exec(source,ns)
        line=b"numpy=2.4.6\n"
        tail=b"pandas=<missing>\n"
        with patch.object(meta,"version",side_effect=["2.4.6",meta.PackageNotFoundError("pandas")]):
            signal=ns["_package_digest"]("numpy,pandas", detailed=True)
        self.assertEqual(signal[:64],hashlib.sha256(line+tail).hexdigest())
        self.assertEqual(signal[64:],"v"+hashlib.sha256(line).hexdigest()[:16]+"m"+hashlib.sha256(tail).hexdigest()[:16])
        self.assertNotIn("2.4.6",signal)
        for split in range(140):
            startup=PythonStartup(("numpy","pandas"),detailed=True)
            frame=startup.token.encode()+b"003011016"+signal.encode()
            self.assertEqual(b"".join(startup.filter_stderr([frame[:split],frame[split:]+b"log"])),b"log")
            self.assertEqual(startup.package_proofs,signal[64:])
        with patch.object(meta,"version",side_effect=ValueError("private")):
            self.assertEqual(ns["_package_digest"]("numpy,pandas",detailed=True),"0"*98)

    def test_only_direct_scientific_imports_contribute_to_package_selection(self):
        from workbench.tools_pkg.execution_receipt import python_packages
        script = ("import numpy.linalg as n, os\nfrom sklearn.metrics import r2_score\n"
                  "import numpy\nfrom .pandas import local\n# import scipy\nprint('import torch')")
        self.assertEqual(python_packages(script),("numpy","scikit-learn"))
        self.assertEqual(python_packages("import os, sys\nfrom statistics import mean"),())
        self.assertEqual(python_packages("import ("),())

    def test_extended_startup_signal_is_removed_at_every_byte_boundary(self):
        from workbench.tools_pkg.execution_receipt import PythonStartup
        for pos in range(106):
            startup = PythonStartup(("numpy",))
            frame = startup.token.encode() + b"003011016" + b"c"*64
            data = startup.filter_stderr([b"begin"+frame[:pos], frame[pos:]+b"end"])
            self.assertEqual(b"".join(data),b"beginend")
            self.assertEqual(startup.version,"3.11.16")
            self.assertEqual(startup.package_revision,"c"*64)

    def test_signal_without_user_messages_does_not_create_stderr(self):
        from workbench.tools_pkg.execution_receipt import PythonStartup
        startup = PythonStartup()
        signal = startup.token.encode("ascii") + b"003014007"
        self.assertEqual(b"".join(startup.filter_stderr([signal])),b"")
        self.assertEqual(startup.version,"3.14.7")

    def test_split_signal_does_not_remove_other_messages(self):
        from workbench.tools_pkg.execution_receipt import PythonStartup
        prefix = b"\x80start:" + b"a"*81
        suffix = b"000000000\r\n"
        for split in range(42):
            startup = PythonStartup()
            signal = startup.token.encode("ascii") + b"003011016"
            actual = b"".join(startup.filter_stderr([prefix+signal[:split],signal[split:]+suffix]))
            self.assertEqual(actual,prefix+suffix)
            self.assertEqual(startup.version,"3.11.16")

    def test_missing_malformed_and_unrelated_signal_preserve_all_bytes(self):
        from workbench.tools_pkg.execution_receipt import PythonStartup
        startup = PythonStartup()
        key = startup.token.encode("ascii")
        for value in [b"",b"hello",key+b"3.7.00000",key+b"00301101",b"X"*32+b"001013001"]:
            self.assertEqual(b"".join(startup.filter_stderr([value])),value)
            self.assertIsNone(startup.version)


class HostInterpreter(TestCase):
    def test_child_reports_only_selected_package_revision_and_preserves_streams(self):
        from hashlib import sha256
        script = ("import sys, os, importlib.metadata as m\n"
                  "assert 'SCIAUTO_PYTHON_TOKEN' not in os.environ\n"
                  "if False: import numpy\n"
                  "assert 'numpy' not in sys.modules\n"
                  "try: print(m.version('numpy'))\n"
                  "except m.PackageNotFoundError: print('<missing>')\n"
                  "sys.stderr.write('unchanged')")
        def run(code):
            result = tools._HANDLERS['sciauto_run_python'](self.ctx,dict(code=code,use_docker=False))
            self.assertTrue(result['ok'],result['stderr'])
            self.assertEqual(result['stderr'],'unchanged')
            return result
        original = run(script)
        version = original['stdout'].strip()
        self.assertEqual(original["runtime"]["packageProofs"][0], "m" if version=="<missing>" else "v")
        self.assertEqual(original["runtime"]["packageRevision"],
                         sha256(("numpy="+version+"\n").encode()).hexdigest())
        self.assertNotIn("numpy",json.dumps(original["runtime"]))
        self.assertNotIn("packageRevision",run(script.replace("import numpy","pass"))["runtime"])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.ctx = tools.ToolContext(self.root, "chat", "job")
        self.enterContext(patch.object(container_rpc, "can_use_project_sandbox", return_value=False))
        self.enterContext(patch.object(tools, "_host_has_real_scancel", return_value=False))

    def test_real_child_version_for_each_dispatch_and_untouched_user_streams(self):
        code = ("from __future__ import annotations\nimport sys, os\n"
                "assert 'SCIAUTO_PYTHON_TOKEN' not in os.environ\n"
                "print(sys.version.split()[0])\nsys.stderr.write('user:9.9.9\\n')")
        for exe in dict.fromkeys([runtime_paths.execution_python(), sys.executable]):
            for name, args in [
                ("run_python", dict(code=code, use_docker=False)),
                ("notebook_cell", dict(code=code, notebook_path="observations.ipynb")),
                ("run_command", dict(argv=["python", "-c", code])),
            ]:
                with self.subTest(name=name), patch.dict(os.environ, SCIAUTO_PYTHON=exe):
                    result = tools._HANDLERS["sciauto_"+name](self.ctx,args)
                    self.assertTrue(result["ok"],result["stderr"])
                    self.assertEqual(result["stderr"],"user:9.9.9"+os.linesep)
                    self.assertEqual(result["runtime"].get("version"),result["stdout"].strip())
                    self.assertNotIn(exe,json.dumps(result["runtime"]))

    def test_failed_script_keeps_same_bounded_error_log_and_reports_child_version(self):
        source = ("import sys\nprint(sys.version.split()[0])\n"
                  "sys.stderr.write(chr(0x1f41b)*16000+'END')\nraise SystemExit(7)\n")
        command = [runtime_paths.execution_python(), "-B", "-s", "-P", "-"]
        rc, out, err = tools._run_guarded_process(command, self.root, self.ctx.guard, 20,
                                                  stdin_bytes=source.encode())
        self.assertEqual(rc,7)
        self.assertTrue(err.endswith("END"))
        result = tools._HANDLERS["sciauto_run_python"](self.ctx,dict(code=source,use_docker=False))
        self.assertFalse(result["ok"])
        self.assertEqual((result["exitCode"],result["stdout"]),(rc,out))
        self.assertEqual(len(result["stderr"]),len(err))
        self.assertEqual(result["stderr"],err)
        self.assertEqual(result["runtime"].get("version"),out.strip())

    def test_verbose_python_startup_preserves_logs_before_version_is_observed(self):
        result = tools._HANDLERS["sciauto_run_command"](
            self.ctx,dict(argv=["python","-vv","-c","import sys;print(sys.version.split()[0])"]))
        self.assertTrue(result["ok"])
        self.assertIn("...",result["stderr"])
        self.assertEqual(result["runtime"].get("version"),result["stdout"].strip())

    def test_no_version_from_path_or_user_output_without_startup_evidence(self):
        with patch.dict(os.environ, SCIAUTO_PYTHON=sys.executable), \
                patch.object(tools, "_run_guarded_process",return_value=(0,"Version:9.9.9\n","3.12.8\n")):
            result = tools._HANDLERS["sciauto_run_python"](self.ctx,dict(code="pass",use_docker=False))
        self.assertNotIn("version",result["runtime"])
        self.assertEqual(result["stderr"],"3.12.8\n")


class ExecutionAlignment(TestCase):
    def review(self, language="python", **args):
        from workbench import program_review
        step = dict(id="fit", tool="sciauto_run_"+language, outputs=["result.csv"],
                    args=dict(code="print(3)", checkpoint_id="fit", **args))
        node = program_review._describe(self.project, {}, step, [])
        program_review.DesktopReview.authorize(self.ctx, step, ({}, node))
        return node

    def test_reviewed_rpc_deadline_matches_receipt_including_short_timeouts(self):
        self.can_rpc.return_value = True
        for lang, seconds, actual in [("python", 7, 7), ("r", 1200, 600)]:
            node = self.review(lang, timeout_sec=seconds)
            with patch.object(container_rpc, "try_project_sandbox_exec",
                              return_value={"ok":True,"exitCode":0}) as send:
                result = self.call("run_"+lang, code="print(3)", timeout_sec=seconds)
            self.assertEqual(send.call_args.kwargs["timeout_sec"], actual)
            self.assertEqual(result["runtime"]["timeoutSec"], actual)
            self.assertEqual(node["execution"]["timeoutSec"], actual)
            self.assertEqual(node["execution"]["transport"], "project_rpc")
            self.assertEqual(node["execution"]["requestedSec"], seconds)

    def test_rpc_change_after_approval_cannot_switch_to_docker_or_host(self):
        self.can_rpc.return_value = True
        self.review()
        self.can_rpc.return_value = False
        with patch.object(tools, "_run_staged_docker_exec") as stage:
            with self.assertRaisesRegex(PermissionError, "环境"):
                self.call("run_python", code="print(3)")
            stage.assert_not_called()
        self.run.assert_not_called()

    def test_reviewed_docker_image_and_timeout_are_bound_before_staging(self):
        with patch("workbench.research_engine.role_image", return_value="lab:first") as image, \
                patch.object(tools, "_run_staged_docker_exec", return_value=(0,"","")) as stage:
            node = self.review(use_docker=True, timeout_sec=8)
            result = self.call("run_python", use_docker=True, code="print(3)", timeout_sec=8)
            self.assertEqual(stage.call_args.args[5], 8)
            self.assertEqual(result["runtime"]["timeoutSec"], 8)
            self.assertEqual(node["execution"]["transport"], "staged_docker")
            image.return_value="lab:other"
            with self.assertRaisesRegex(PermissionError, "环境"):
                self.call("run_python", use_docker=True, code="print(3)", timeout_sec=8)
            stage.assert_called_once()

    def test_invalid_or_changed_timeout_does_not_dispatch(self):
        with self.assertRaisesRegex(ValueError, "超时"):
            self.call("run_python",code="pass",timeout_sec=0)
        self.assertEqual(self.review()["execution"]["timeoutSec"],30)
        self.review(timeout_sec=11)
        for value in (0, -1, "11", 2.3, True, 12):
            with self.subTest(value=value), self.assertRaises((PermissionError, ValueError)):
                self.call("run_python", code="print(3)", timeout_sec=value)
        self.run.assert_not_called()

    def test_resumed_host_program_does_not_pick_up_higher_limit(self):
        with patch.dict(os.environ, SCIAUTO_MAX_SUBPROC_TIMEOUT_SEC="100"):
            node = self.review(timeout_sec=150)
        self.ctx.program_execution = None
        self.ctx.program_expected = dict(environment="local", execution=node["execution"])
        with patch.dict(os.environ, SCIAUTO_MAX_SUBPROC_TIMEOUT_SEC="200"):
            with self.assertRaisesRegex(PermissionError, "超时"):
                self.call("run_python",code="pass",timeout_sec=150)
        self.run.assert_not_called()

    def test_same_transport_reconfigured_endpoint_does_not_receive_script(self):
        self.can_rpc.return_value = True
        with patch.dict(os.environ, SCIAUTO_SCIENCE_RPC_URL="http://first.invalid"):
            node = self.review()
            self.assertNotIn("first.invalid", json.dumps(node))
        with patch.dict(os.environ, SCIAUTO_SCIENCE_RPC_URL="http://second.invalid"), \
                patch.object(container_rpc,"try_project_sandbox_exec") as send:
            with self.assertRaisesRegex(PermissionError, "环境"):
                self.call("run_python",code="pass")
            send.assert_not_called()

    def test_one_second_and_resume_are_bound_to_the_transport_not_only_the_script(self):
        with patch.dict(os.environ, SCIAUTO_MAX_SUBPROC_TIMEOUT_SEC="2400"):
            self.ctx.program_expected = {"environment":"local"}
            result = self.call("run_python", code="pass", timeout_sec=1)
            self.assertEqual(result["runtime"]["timeoutSec"], 1)
            self.assertEqual(self.run.call_args.args[3], 1)
            self.ctx.program_expected = {"environment":"sandbox"}
            with self.assertRaisesRegex(PermissionError, "环境"):
                self.call("run_python", code="pass", timeout_sec=1)
            self.run.assert_called_once()
            with self.assertRaises(ValueError):
                self.call("run_python", code="pass", timeout_sec=2**53)

    def test_reviewed_r_binds_configured_image_without_a_docker_probe(self):
        image = "sha256:" + "a"*64
        with patch.object(tools, "DOCKER_R_IMAGE", image), patch.object(tools, "_r_image",
                side_effect=AssertionError("implicit Docker probe")), patch.dict(os.environ,
                SCIAUTO_MAX_SUBPROC_TIMEOUT_SEC="2100"), patch.object(tools,
                "_run_staged_docker_exec", return_value=(0,"","")) as stage:
            node = self.review("r", timeout_sec=2000)
            self.assertEqual(node["execution"]["imageDigest"], image[7:])
            result = self.call("run_r",code="print(3)", timeout_sec=2000)
            self.assertEqual(result["runtime"]["timeoutSec"], 1800)
            self.assertEqual(stage.call_args.args[2],image)
            self.assertEqual(stage.call_args.args[5],1800)

    def setUp(self):
        parent = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.project = parent / "paper"
        self.project.mkdir()
        self.python = parent / "explicit-python.exe"
        self.python.touch()
        self.ctx = tools.ToolContext(self.project, "chat", "job", call_id="op42")
        self.enterContext(patch.dict(os.environ, SCIAUTO_PYTHON=str(self.python)))
        self.can_rpc = self.enterContext(patch.object(container_rpc, "can_use_project_sandbox", return_value=False))
        self.enterContext(patch.object(tools, "_host_has_real_scancel", return_value=False))
        self.enterContext(patch.object(tools, "_ensure_capability_shim_dir", return_value=str(parent)))
        self.run = self.enterContext(patch.object(tools, "_run_guarded_process", return_value=(0,"3\n","")))

    def call(self, name, **args):
        return tools._HANDLERS["sciauto_" + name](self.ctx, args)

    def test_host_python_notebook_and_command_use_the_same_selected_executable(self):
        for name, args in [
            ("run_python", {"code":"print(3)"}),
            ("notebook_cell", {"notebook_path":"results.ipynb", "code":"print(3)"}),
            ("run_command", {"argv":["python3", "-c", "print(3)"]}),
        ]:
            with self.subTest(name=name):
                result = self.call(name, **args)
                self.assertTrue(result["ok"])
                command = self.run.call_args.args[0]
                self.assertEqual(command[0], str(self.python))
                if name != "run_command":
                    self.assertEqual(command[1:], ["-B","-s","-P","-"])
                self.assertEqual(result["executor"], "local")
                self.assertEqual(result["runtime"]["language"], "python")
                self.assertEqual(len(result["runtime"]["launcherPathSha256"]), 64)
                self.assertNotIn(str(self.python), json.dumps(result))

    def test_bad_explicit_python_cannot_silently_switch_interpreters(self):
        with patch.dict(os.environ, SCIAUTO_PYTHON=str(self.project / "missing")):
            with self.assertRaisesRegex((ValueError,FileNotFoundError), "SCIAUTO_PYTHON"):
                self.call("run_python", code="print(3)")
        self.run.assert_not_called()

    def test_selected_venv_link_is_not_dereferenced_to_base_python(self):
        # The venv prefix is resolved from the launcher location, even for a symlink.
        with patch.object(Path, "resolve", return_value=Path(sys.executable)):
            self.assertEqual(runtime_paths.locate_science_python(), str(self.python))

    def test_project_rpc_failure_never_becomes_local_success(self):
        self.can_rpc.return_value = True
        for name,args in [
            ("run_python", {"code":"print(3)"}), ("run_r", {"code":"print(3)"}),
            ("notebook_cell", {"notebook_path":"unknown.ipynb","code":"print(3)"}),
            ("run_command", {"argv":["python","-c","print(3)"]}),
        ]:
            with self.subTest(name=name), patch.object(container_rpc, "try_project_sandbox_exec",
                    return_value={"ok":False,"exitCode":0,"effectUnknown":True,"stderr":"connection reset"}) as rpc:
                result = self.call(name, **args)
                self.assertFalse(result["ok"])
                self.assertEqual(result["effectState"], "effect_unknown")
                self.assertEqual(result["transport"], "project_rpc")
                rpc.assert_called_once()
                self.run.assert_not_called()
        self.assertFalse((self.project/"unknown.ipynb").exists())

    def test_no_unconfirmed_project_rpc_fallback_to_other_environment(self):
        self.can_rpc.return_value = True
        with patch.object(container_rpc, "try_project_sandbox_exec", return_value=None), \
                patch.object(tools,"_run_science_container", return_value=(0,"wrong","")) as other:
            result = self.call("run_python", code="print(3)")
        other.assert_not_called()
        self.assertFalse(result["ok"])
        self.assertIn("沙箱", result["error"])

    def test_notebook_export_hashes_exact_source_even_without_a_final_newline(self):
        import hashlib
        for text in ("print(3)", "x=1\r\nprint(x)\r\n"):
            res = self.call("notebook_cell",notebook_path="result.ipynb",code=text)
            cell = json.loads((self.project/"result.ipynb").read_bytes())["cells"][-1]
            saved = "".join(cell["source"])
            self.assertEqual(saved,text)
            self.assertEqual(hashlib.sha256(saved.encode()).hexdigest(),res["runtime"]["inputSha256"])
            self.assertEqual(cell["metadata"]["sciauto"],res["runtime"])

    def test_container_rscript_is_case_sensitive(self):
        self.ctx.sandbox_only=True
        with patch.object(runtime_paths,"find_tool",return_value="docker"), \
                patch("workbench.research_engine.role_image",return_value="test:v1"), \
                patch.object(tools,"_run_staged_docker_exec",return_value=(0,"","")) as run:
            self.call("run_command",argv=["Rscript.exe","--version"])
        self.assertEqual(run.call_args.args[3],["Rscript","--version"])

    def test_truncated_responses_do_not_publish_unconfirmed_figures(self):
        from http.client import IncompleteRead
        from urllib.error import HTTPError
        from unittest.mock import MagicMock
        self.can_rpc.return_value = True
        response=MagicMock()
        response.__enter__.return_value=response
        response.closed=False
        response.read.side_effect=IncompleteRead(b'{',20)
        for failure in (None,HTTPError("http://invalid.test",502,"bad gateway",{},response)):
            with self.subTest(failure=failure), patch.object(container_rpc._NO_PROXY_OPENER,"open",
                    side_effect=failure,return_value=response):
                reply = container_rpc.invoke_sandbox_exec("http://invalid.test", kind="r", project_rel="demo", secret="test")
                with patch.object(container_rpc,"try_project_sandbox_exec",return_value=reply), \
                        patch.object(tools,"_collect_new_svgs") as collect:
                    for name in ("run_r","run_python"):
                        self.assertTrue(self.call(name,code="print(3)")["effectUnknown"])
                    collect.assert_not_called()

    def test_large_compute_outputs_keep_receipt_and_unknown_state_in_history(self):
        from workbench.services.spill_store import maybe_spill_tool_output, read_spill_bytes
        for field in ("stdout","stderr"):
            with self.subTest(field=field), patch("workbench.event_log.record_host_file_digest"):
                data={"ok":False,"exitCode":1,"transport":"project_rpc","effectUnknown":True,
                      "runtime":{"language":"r","inputSha256":"a"*64,"extra":"x"*5000},field:"y"*40000}
                envelope=json.loads(maybe_spill_tool_output(self.project,job_id="job",call_id=field,
                    tool_name="sciauto_run_r",content=json.dumps(data)))
                self.assertEqual(envelope["transport"],"project_rpc")
                self.assertTrue(envelope["effectUnknown"])
                self.assertEqual(envelope["runtime"],{"language":"r","inputSha256":"a"*64})
                self.assertLess(len(json.dumps(envelope)),2400)
                self.assertIn(b"y"*40000,read_spill_bytes(self.project,envelope["locator"]))

    def test_missing_or_damaged_rpc_completion_is_unconfirmed(self):
        from io import BytesIO
        self.can_rpc.return_value = True
        for raw in (b"{}", b"[1]", b'{"ok":true}', b'{"exitCode":false}', b'{"ok":'):
            with self.subTest(raw=raw), patch.object(container_rpc._NO_PROXY_OPENER,"open",return_value=BytesIO(raw)):
                reply = container_rpc.invoke_sandbox_exec("http://invalid.test", kind="python", project_rel="demo", secret="test")
                with patch.object(container_rpc,"try_project_sandbox_exec",return_value=reply):
                    result = self.call("notebook_cell", notebook_path="damaged.ipynb",code="print(3)")
                self.assertTrue(result.get("effectUnknown"),result)
        self.assertFalse((self.project/"damaged.ipynb").exists())

    def test_first_main_tool_offer_survives_without_skills_or_child_overwrite(self):
        from contextlib import closing, nullcontext
        import sqlite3
        from types import SimpleNamespace
        from workbench import jobs, parallel_subagents
        db = self.enterContext(closing(sqlite3.connect(":memory:")))
        db.execute("CREATE TABLE jobs(id TEXT PRIMARY KEY)")
        db.execute("INSERT INTO jobs VALUES('job')")
        model = SimpleNamespace(id="m")
        task = jobs.Task("job",None,"chat",SimpleNamespace(items=[model]),model,"prompt",turn={"options":{}})
        service = jobs.Jobs.__new__(jobs.Jobs)
        service.project = SimpleNamespace(transaction=lambda **kw:nullcontext(db))
        with patch.object(service, "_check"), patch.object(jobs.wire,"streaming",return_value=("end_turn",[])), \
                patch.object(jobs.telemetry,"record_model_reply"), patch.object(parallel_subagents,"current_lane") as lane, \
                patch("workbench.request_scope.scope",return_value=nullcontext()):
            for child,name in [(("other",1),"child"),(None,"first"),(None,"later")]:
                lane.get.return_value = child
                service._stream(task,None,{"model":"m","tools":[{"name":name}]})
        row = db.execute("SELECT schemas FROM turn_tool_loads WHERE job='job'").fetchone()
        self.assertEqual(json.loads(row[0])["names"],["first"])

    def test_foreign_or_malformed_runtime_is_not_evidence(self):
        self.can_rpc.return_value=True
        for data in ({"language":"r","version":"4.5.0","packageRevision":"f"*64},
                     {"language":"python","version":"not-a-version","packageRevision":"internal","projectPackages":True},
                     {"language":"python","version":3,"packageRevision":7}):
            with self.subTest(data=data), patch.object(container_rpc,"try_project_sandbox_exec",
                    return_value={"exitCode":0,"runtime":data}):
                result=self.call("run_python",code="print(3)")
                self.assertTrue(result["ok"])
                self.assertFalse({"version","packageRevision","projectPackages"} & result["runtime"].keys())

    def test_tool_receipt_preserves_only_proven_runtime_fields(self):
        self.can_rpc.return_value = True
        reply = {"exitCode":0,"stdout":"3", "runtime":{"language":"python","packageRevision":"f"*64,
                 "projectPackages":True, "version":"3.12.9", "internalSecret":"do-not-report"}}
        with patch.object(container_rpc,"try_project_sandbox_exec",return_value=reply):
            record = json.loads(tools.execute_tool(self.ctx,"sciauto_run_python",{"code":"print(3)"}))
        self.assertTrue(record["ok"],record)
        runtime = record["runtime"]
        self.assertEqual(runtime["packageRevision"],"f"*64)
        self.assertTrue(runtime["projectPackages"])
        self.assertEqual(runtime["version"],"3.12.9")
        self.assertNotIn("do-not-report",json.dumps(record))
        self.assertEqual(runtime["callId"], "op42")
        self.assertEqual(len(runtime["inputSha256"]),64)
        self.assertGreaterEqual(runtime["elapsedMs"],0)
