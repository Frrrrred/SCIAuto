"""Exercise environment-card diagnostics with no local tools, service or model calls."""
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from frontend import local_lab_r16 as rpc
from workbench import container_rpc, process_monitor, telemetry


class EnvironmentCards(TestCase):
    def setUp(self):
        self.lib = SimpleNamespace(endpoint=object(), safe_mode=False, _r12_quota_payload=Mock(
            return_value={"catalogStatus": "online", "catalog": [{"status": "admitted"}]}))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.enterContext(patch.dict(rpc._DOCTOR_CACHE, clear=True))
        self.enterContext(patch.dict(process_monitor._PROBE_BINARY_CACHE, clear=True))
        self.enterContext(patch.object(telemetry, "quota_ledger_snapshot", return_value={}))
        self.health = self.enterContext(patch.object(container_rpc, "check_service_health"))
        self.paper = self.enterContext(patch.object(container_rpc, "check_paper_tools",
                                                   return_value={"ok": True, "toolCount": 12}))
        self.which = self.enterContext(patch("shutil.which", return_value=None))
        self.run = self.enterContext(patch("subprocess.run"))
        self.enterContext(patch("workbench.runtime_paths.locate_science_python", side_effect=lambda: sys.executable))
        self.typst = self.enterContext(patch("importlib.util.find_spec", return_value=object()))

    def report(self, **args):
        return rpc.handle_r16_resource(self.lib, "", "r16-doctor", args)

    def card(self, key, **args):
        return next(item for item in self.report(**args)["checks"] if item["id"] == key)

    def binary(self, name):
        path = Path(self.enterContext(TemporaryDirectory())) / name
        path.touch()
        self.which.side_effect = lambda query: str(path) if query == name else None

    def windows_home(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(sys, "platform", "win32"))
        os.environ.update(LOCALAPPDATA=str(root), ProgramFiles=str(root / "Program Files"),
                          HOME=str(root), USERPROFILE=str(root))
        self.run.return_value = CompletedProcess([], 0, b"ok")
        return root

    @staticmethod
    def install(path):
        path.parent.mkdir(exist_ok=True, parents=True)
        path.touch()
        return str(path)

    def test_refresh_discovers_installations_without_restarting_or_changing_path(self):
        from workbench import runtime_paths
        import local_laboratory

        root = self.windows_home()
        self.assertEqual(self.card("docker")["status"], "optional")
        r = self.install(root / "SCIAuto/tools/R/bin/x64/Rscript.exe")
        tex = self.install(root / "SCIAuto/tools/TinyTeX/bin/windows/xelatex.exe")
        docker = self.install(root / "Programs/DockerDesktop/resources/bin/docker.exe")
        old_cache = {("before",): (0.0, {})}
        self.enterContext(patch.object(local_laboratory, "_STATUS_CACHE", old_cache))
        self.enterContext(patch.object(runtime_paths, "_LOCAL_IMAGE_ID_CACHE", {((docker,), "image"): None}))
        cards = {c["id"]: c for c in self.report(refresh=True)["checks"]}
        self.assertEqual(local_laboratory._STATUS_CACHE, {})
        self.assertIsNot(local_laboratory._STATUS_CACHE, old_cache)
        self.assertEqual(runtime_paths._LOCAL_IMAGE_ID_CACHE, {})
        self.assertEqual([cards[i]["status"] for i in ("r", "docker", "tex_typst")], ["ok"] * 3)
        self.assertEqual(cards["docker"]["label"], "Docker 命令")
        self.assertEqual([c.args[0] for c in self.run.call_args_list],
                         [[exe, "--version"] for exe in (r, docker, tex)])
        self.assertEqual(runtime_paths.resolve_container_cli(os_name="nt")["binary"], docker)
        self.assertEqual(self.card("r")["status"], "ok")
        self.assertNotIn("PATH", os.environ)

    def test_system_tools_and_path_override_without_desktop_lookup_in_containers(self):
        root = self.windows_home()
        pf = root / "Program Files"
        self.install(pf / "R/R-4.4.9/bin/Rscript.exe")
        latest = self.install(pf / "R/R-4.4.10/bin/Rscript.exe")
        self.install(pf / "R/R-malformed/bin/Rscript.exe")
        self.install(pf / "Docker/Docker/resources/bin/docker.exe")
        tex = self.install(root / "Programs/MiKTeX/miktex/bin/x64/xelatex.exe")
        docker = self.install(root / "chosen/docker.exe")
        self.which.side_effect = lambda name: docker if name == "docker" else None
        self.report(refresh=True)
        self.assertEqual([c.args[0][0] for c in self.run.call_args_list], [latest, docker, tex])
        os.environ["SCIAUTO_CONTAINER_MODE"] = "1"
        self.run.reset_mock()
        self.assertEqual(self.card("docker", refresh=True)["label"], "Docker 工作台")
        self.run.assert_not_called()

    def test_host_typesetter_alone_gets_private_tex_search_directory(self):
        from workbench import research_engine

        root = self.windows_home()
        tex = root / "SCIAuto/tools/TinyTeX/bin/windows/xelatex.exe"
        self.install(tex)
        os.environ["PATH"] = str(root / "existing")
        self.run.return_value = CompletedProcess([], 0, b"{}")
        with patch.object(research_engine.runtime_paths, "locate_science_python", return_value=sys.executable):
            research_engine._host_driver_fallback("compile", {}, "", role="manuscript_compiler")
            self.assertEqual(self.run.call_args.kwargs["env"]["PATH"].split(os.pathsep),
                             [os.environ["PATH"], str(tex.parent)])
            research_engine._host_driver_fallback("ocr", {}, "", role="ocr")
            self.assertEqual(self.run.call_args.kwargs["env"]["PATH"], os.environ["PATH"])
        self.assertEqual(os.environ["PATH"], str(root / "existing"))

    def test_guarded_host_command_and_staged_docker_resolve_after_validation(self):
        from workbench import agent_tools

        root = self.windows_home()
        r = self.install(root / "SCIAuto/tools/R/bin/Rscript.exe")
        docker = self.install(root / "Program Files/Docker/Docker/resources/bin/docker.exe")
        ctx = SimpleNamespace(project_path=root, guard=Mock(), sandbox_only=False)
        with patch.object(container_rpc, "can_use_project_sandbox", return_value=False), \
             patch.object(agent_tools, "_blind_locks_require_docker", return_value=False), \
             patch.object(agent_tools, "_ensure_capability_shim_dir", return_value=str(root)), \
             patch.object(agent_tools, "_run_guarded_process", return_value=(0, "", "")) as run:
            agent_tools._tool_run_command(ctx, {"argv": ["Rscript.exe", "--version"]})
            self.assertEqual(run.call_args.args[0], [r, "--version"])
            with self.assertRaises(PermissionError):
                agent_tools._tool_run_command(ctx, {"argv": [r, "--version"]})
        with patch("subprocess.Popen", side_effect=FileNotFoundError) as start:
            with self.assertRaises(PermissionError):
                agent_tools._run_guarded_process([docker, "run"], root, ctx.guard, 5,
                                                 custom_env={}, staged_container=True)
            start.assert_not_called()
            with self.assertRaises(FileNotFoundError):
                agent_tools._run_guarded_process(["docker", "run"], root, ctx.guard, 5,
                                                 custom_env={}, staged_container=True)
            self.assertEqual(start.call_args.args[0], [docker, "run"])
        agent_tools._kill_docker_container("sciauto-test")
        self.assertEqual(self.run.call_args.args[0], [docker, "rm", "-f", "sciauto-test"])

    def test_optional_compilers_are_independent(self):
        report = self.report()
        self.assertFalse(report["containerMode"])
        self.assertTrue(report["ok"])
        self.assertEqual([c["id"] for c in report["checks"]], ["gateway", "python", "r", "docker", "tex_typst"])
        card = self.card("tex_typst")
        self.assertEqual(card["status"], "optional")
        self.assertEqual(card["detail"], "未检测到可执行文件 · Python Typst 就绪")
        self.assertEqual(card["components"], [
            {"id": "xelatex", "label": "XeLaTeX", "ok": False, "detail": "未检测到可执行文件"},
            {"id": "typst", "label": "Python Typst", "ok": True, "detail": "就绪"},
        ])
        self.typst.return_value = None
        self.binary("xelatex")
        self.run.return_value = CompletedProcess([], 0, b"TeX 2026")
        parts = self.card("tex_typst", refresh=True)["components"]
        self.assertEqual([p["ok"] for p in parts], [True, False])
        self.assertIn("TeX 2026", parts[0]["detail"])
        self.assertEqual(parts[1]["detail"], "缺失")
        self.health.assert_not_called()

    def test_typst_offer_is_limited_to_a_windows_desktop_venv_with_ensurepip(self):
        os.environ["LOCALAPPDATA"] = r"C:\Users\O'Brien\AppData\Local"
        self.typst.side_effect = lambda name: object() if name == "ensurepip" else None
        self.enterContext(patch.object(sys, "platform", "win32"))
        self.enterContext(patch.object(sys, "base_prefix", "C:\\Python"))

        def target(folder="venv", executable="python.exe"):
            root = os.environ["LOCALAPPDATA"] + "\\SCIAuto\\" + folder
            with patch.object(sys, "prefix", root), patch.object(sys, "executable", root + "\\Scripts\\" + executable):
                return self.card("tex_typst", refresh=True)["components"][1].get("windowsVenv")

        for name in ("venv", "venv-a589beef1c42cc40"):
            self.assertEqual(target(name), name)
        for name in ("project", "venv-123", "venv\\..\\venv", "venv-x", "venv-abcdef0123456789\\venv"):
            self.assertIsNone(target(name))
        self.assertIsNone(target(executable="alternate.exe"))
        with patch.object(sys, "base_prefix", os.environ["LOCALAPPDATA"] + r"\SCIAuto\VENV"):
            self.assertIsNone(target())
        with patch.dict(os.environ, LOCALAPPDATA="relative"):
            self.assertIsNone(target())
        with patch.dict(os.environ, LOCALAPPDATA=""):
            self.assertIsNone(target())
        with patch.object(sys, "platform", "linux"):
            self.assertIsNone(target())
        os.environ["SCIAUTO_CONTAINER_MODE"] = "1"
        self.assertIsNone(target())
        del os.environ["SCIAUTO_CONTAINER_MODE"]
        self.typst.side_effect = None
        for found in (None, object()):
            self.typst.return_value = found
            self.assertIsNone(target())
        self.run.assert_not_called()

    def test_container_services_follow_config_without_revealing_urls_or_health_bodies(self):
        self.assertFalse(self.report()["containerMode"])
        os.environ["SCIAUTO_CONTAINER_MODE"] = "1"
        self.assertTrue(self.report()["containerMode"])
        os.environ["SCIAUTO_SCIENCE_RPC_URL"] = "http://secret-a.invalid"
        os.environ["SCIAUTO_PAPER_MCP_URL"] = "http://secret-b.invalid"
        science = {"ok": True, "role": "science"}
        self.enterContext(patch.object(container_rpc, "check_sandbox_capabilities",
                                       return_value={**science, "tools": {"python": True}}))
        self.health.side_effect = [science, {"ok": False, "error": "secret detail"}]
        card = self.card("container_sidecars")
        self.assertEqual(card["status"], "warn")
        self.assertEqual(card["detail"], "science-runner:就绪 · paper-mcp:离线")
        self.assertEqual([(p["id"], p["ok"]) for p in card["components"]],
                         [("science-runner", True), ("paper-mcp", False)])
        self.assertNotIn("secret", json.dumps(self.report()))
        os.environ["SCIAUTO_PAPER_MCP_URL"] = "http://secret-c.invalid"
        self.health.side_effect = [science, {"ok": True, "service": "sciauto-research-mcp"}]
        self.assertEqual(self.card("container_sidecars")["status"], "ok")
        self.assertEqual(self.health.call_args.args[0], "http://secret-c.invalid")
        self.paper.assert_called_once_with("http://secret-c.invalid")

    def test_silent_runner_and_web_python_do_not_certify_a_science_task(self):
        import local_laboratory
        from workbench import capability_matrix
        os.environ.update(SCIAUTO_CONTAINER_MODE="1", SCIAUTO_SCIENCE_RPC_URL="sandbox")
        self.health.return_value = {"ok":False}
        self.which.return_value = sys.executable
        report = self.report(refresh=True)
        card = next(c for c in report["checks"] if c["id"] == "python")
        self.assertNotEqual(card["status"],"ok")
        self.assertFalse(report["ok"])
        self.assertNotIn(sys.executable,card["detail"])
        lab = local_laboratory._probe_runtime()
        self.assertFalse(lab["pythonReady"])
        self.assertFalse(lab["condaResearchSciReady"])
        matrix = capability_matrix.inspect_capability_matrix()
        self.assertFalse(matrix["binaries"]["python"]["available"])
        self.assertFalse(matrix["binaries"]["Rscript"]["available"])
        self.assertFalse(matrix["pythonModules"]["numpy"])
        self.assertFalse(matrix["pythonVersion"])

    def test_doctor_checks_active_project_mapping_before_reusing_a_service_probe(self):
        from contextlib import nullcontext

        root = Path(self.enterContext(TemporaryDirectory()))
        inside, outside = root/"mapped"/"study", root/"outside"
        inside.mkdir(parents=True)
        outside.mkdir()
        paths = {"one":inside, "two":outside}
        self.lib.lane_reader = Mock(side_effect=lambda key:nullcontext((SimpleNamespace(path=paths[key]),None,None)))
        os.environ.update(SCIAUTO_SCIENCE_RPC_URL="sandbox",SCIAUTO_INTERNAL_RPC_SECRET="fixture",
                          SCIAUTO_PROJECTS_ROOT=str(inside.parent),SCIAUTO_INTERNAL_RPC_SECRET_FILE=str(root/"absent"))
        self.health.return_value={"ok":False}
        def observation(project):
            report = rpc.handle_r16_resource(self.lib,project,"r16-doctor",{})
            return report.get("scienceScope"),next(c["status"] for c in report["checks"] if c["id"]=="python")
        self.assertEqual(observation(""),("service","error"))
        self.assertEqual(observation("default"),("service","error"))
        self.lib.lane_reader.assert_not_called()
        self.assertEqual(observation("one"),("project","error"))
        self.assertEqual(observation("two"),("unmapped","ok"))
        self.assertEqual(observation("one"),("project","error"))
        os.environ.pop("SCIAUTO_INTERNAL_RPC_SECRET")
        self.assertEqual(observation("one"),("unmapped","ok"))
        self.health.assert_called_once()

    def test_lab_status_uses_the_same_project_route_as_the_doctor(self):
        from contextlib import nullcontext
        import local_laboratory as lab
        root = Path(self.enterContext(TemporaryDirectory()))
        paths = {"mapped": root/"projects"/"study", "other":root/"outside"}
        for path in paths.values():
            path.mkdir(parents=True)
        self.lib.lane_reader = Mock(side_effect=lambda key:nullcontext((SimpleNamespace(path=paths[key]),None,None)))
        os.environ.update(SCIAUTO_SCIENCE_RPC_URL="science", SCIAUTO_INTERNAL_RPC_SECRET="fixture",
                          SCIAUTO_PROJECTS_ROOT=str(root/"projects"),SCIAUTO_INTERNAL_RPC_SECRET_FILE=str(root/"missing"))
        self.health.return_value = {"ok":True, "role":"science"}
        capabilities = {"ok":True,"role":"science","tools":{"Rscript":True,"python":True},
                        "rVersion":"4.5.0","pythonVersion":"3.12.9","pythonModules":{"pyreadstat":True}}
        def status(project):
            return lab.operate(self.lib,project,"status",{})
        with patch.object(container_rpc,"check_sandbox_capabilities",return_value=capabilities):
            self.assertTrue(status("mapped")["agentRReady"])
            self.assertFalse(status("other")["agentRReady"])
            self.assertFalse(status("other")["rReady"])
            for key in ("mapped","other","mapped","default"):
                self.assertEqual(status(key)["scienceScope"],rpc.handle_r16_resource(
                    self.lib,key,"r16-doctor",{})["scienceScope"])
            os.environ.pop("SCIAUTO_INTERNAL_RPC_SECRET")
            self.assertFalse(status("mapped")["agentRReady"])
            self.lib.lane_reader.side_effect=PermissionError("denied")
            with self.assertRaises(PermissionError):
                status("mapped")

    def test_shared_project_capabilities_require_evidence_for_each_reported_module(self):
        import local_laboratory as lab
        from contextlib import nullcontext
        os.environ.update(SCIAUTO_CONTAINER_MODE="1",SCIAUTO_SCIENCE_RPC_URL="science")
        self.lib.lane_reader = Mock(side_effect=lambda _:nullcontext((SimpleNamespace(path=Path("test")),None,None)))
        self.health.return_value = {"ok":True,"role":"science"}
        response = {"ok":True,"role":"science","tools":{"python":True,"Rscript":True},
                    "sample":{"mean":4,"stdev":2},
                    "pythonModules":{"numpy":True,"scipy":False,"pandas":"false","private":True,"pyreadstat":True}}
        self.enterContext(patch.object(container_rpc,"can_use_project_sandbox",return_value=True))
        probe = self.enterContext(patch.object(container_rpc,"check_sandbox_capabilities",return_value=response))
        self.assertIsNone(self.report()["scienceCapabilities"]["projectR"])
        doctor = rpc.handle_r16_resource(self.lib,"study","r16-doctor",{})
        probe.assert_called_once()
        report = lab.operate(self.lib,"study","status",{})
        expected = dict(sample="verified",projectR=True,modules={"numpy":True,"scipy":False,"pyreadstat":True})
        self.assertEqual(doctor["scienceCapabilities"], expected)
        self.assertEqual(report["scienceCapabilities"], expected)
        self.assertEqual(probe.call_count, 2)
        self.assertFalse(report["condaResearchSciReady"])
        self.assertTrue(report["spssReady"])
        self.assertFalse(lab.operate(self.lib,"default","status",{})["agentRReady"])
        self.assertNotIn("private", json.dumps(doctor))
        response["sample"] = {"mean":5,"stdev":2}
        failed = lab.operate(self.lib,"study","status",{})
        self.assertFalse(failed["spssReady"])
        self.assertFalse(failed["pythonReady"])
        self.assertEqual(failed["scienceCapabilities"],dict(sample="failed",projectR=True,modules={}))
        snapshot = rpc.handle_r16_resource(self.lib,"study","r16-doctor",{"refresh":True})
        self.assertEqual(snapshot["scienceCapabilities"],failed["scienceCapabilities"])
        response.pop("sample")
        response["pythonModules"]["scipy"] = True
        missing = lab.operate(self.lib,"study","status",{})
        self.assertEqual(missing["scienceCapabilities"]["sample"],"unverified")
        self.assertFalse(missing["condaResearchSciReady"])

    def test_desktop_tools_do_not_inherit_the_science_interpreter_or_opaque_errors(self):
        from workbench import capability_matrix
        from zoneinfo import ZoneInfoNotFoundError

        observed = dict(version="3.12.1", mean=4, stdev=2, pypdf=True, numpy=True)
        with patch("workbench.runtime_paths.locate_science_python", return_value="external/python"), \
                patch.object(capability_matrix, "_host_report", return_value=observed), \
                patch.dict(sys.modules, {"pypdf": None}), \
                patch("zoneinfo.ZoneInfo") as zone:
            zone.no_cache.side_effect = ZoneInfoNotFoundError("private")
            result = self.report()
            self.assertEqual(result["workbenchTools"], dict(pdfText="missing", timeZones="missing"))
            self.assertTrue(result["scienceCapabilities"]["modules"]["numpy"])
            self.assertEqual(self.card("python")["executionTarget"], "external")
            self.assertNotIn("private", json.dumps(result))
            self.assertNotIn(sys.executable, json.dumps(result["workbenchTools"]))

    def test_desktop_probes_require_real_text_and_time_offsets_and_refresh(self):
        from datetime import timezone
        broken = SimpleNamespace(PdfReader=Mock(side_effect=ValueError("private")))
        with patch.dict(sys.modules, {"pypdf": broken}), patch("zoneinfo.ZoneInfo") as zone:
            zone.no_cache.return_value = timezone.utc
            self.assertEqual(self.report()["workbenchTools"], dict(pdfText="failed", timeZones="failed"))
            self.assertEqual(self.card("python")["executionTarget"], "workbench")
            broken.PdfReader.assert_called_once()
            broken.PdfReader.side_effect = None
            broken.PdfReader.return_value.pages = [SimpleNamespace(extract_text=lambda: "")]
            self.assertEqual(self.report(refresh=True)["workbenchTools"]["pdfText"], "failed")

    def test_desktop_probes_extract_one_page_and_resolve_both_time_zones(self):
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        try:
            import pypdf  # noqa: F401
            ZoneInfo("Asia/Shanghai")
            ZoneInfo("America/New_York")
        except (ImportError, ZoneInfoNotFoundError):
            self.skipTest("Needs the optional document and regional time zone data")
        self.assertEqual(self.report()["workbenchTools"], dict(pdfText="verified", timeZones="verified"))

    def test_host_module_report_uses_same_sample_without_duplicate_or_stale_checks(self):
        from workbench import capability_matrix
        import local_laboratory as lab
        observed=dict(version="3.12.1",mean=4,stdev=2,numpy=True,scipy=False,matplotlib=True,pandas=None)
        with patch.object(capability_matrix,"_host_report",return_value=observed) as probe:
            evidence=self.report()["scienceCapabilities"]
            self.assertEqual(evidence,dict(sample="verified",projectR=None,
                                           modules=dict(numpy=True,scipy=False,matplotlib=True)))
            self.assertEqual(lab.operate(self.lib,None,"status",{})["scienceCapabilities"],evidence)
            evidence["modules"].clear()
            self.assertTrue(self.report()["scienceCapabilities"]["modules"]["numpy"])
            self.assertEqual(probe.call_count,2)

    def test_project_rejected_by_reader_cannot_receive_another_projects_ready_observation(self):
        self.lib.lane_reader=Mock(side_effect=PermissionError("denied"))
        os.environ.update(SCIAUTO_SCIENCE_RPC_URL="sandbox")
        with self.assertRaises(PermissionError):
            rpc.handle_r16_resource(self.lib,"expired","r16-doctor",{})
        self.health.assert_not_called()

    def test_desktop_with_an_explicit_project_runner_checks_that_service(self):
        import local_laboratory
        from workbench import capability_matrix
        os.environ.update(SCIAUTO_SCIENCE_RPC_URL="sandbox")
        self.health.return_value = {"ok":False}
        self.assertEqual(self.card("python")["status"],"error")
        self.assertFalse(local_laboratory._probe_runtime()["pythonReady"])
        self.assertFalse(capability_matrix.inspect_capability_matrix()["binaries"]["python"]["available"])

    def test_local_rscript_does_not_imply_a_selected_agent_runtime(self):
        import local_laboratory
        self.which.side_effect=lambda n: n if n in ("docker","Rscript") else None
        os.environ.update(SCIAUTO_IMAGE_R_KERNEL="chosen/image:latest@sha256:"+"f"*64)
        self.run.return_value=CompletedProcess([],0,"chosen/image:latest sha256:"+"a"*64)
        lab=local_laboratory._probe_runtime()
        self.assertTrue(lab["rReady"])
        self.assertFalse(lab["agentRReady"])

    def test_unrelated_r_kernel_cannot_certify_selected_agent_image(self):
        import local_laboratory
        self.which.side_effect=lambda n: "docker" if n=="docker" else None
        os.environ.update(SCIAUTO_IMAGE_R_KERNEL="chosen/image:v3")
        self.run.return_value=CompletedProcess([],0,"unrelated/r-irkernel:v1")
        self.assertFalse(local_laboratory._probe_runtime()["rReady"])
        self.run.return_value=CompletedProcess([],0,"chosen/image:v3")
        self.assertTrue(local_laboratory._probe_runtime()["rReady"])

    def test_selected_python_changes_invalidate_the_report_and_run_a_small_sample(self):
        from workbench import runtime_paths, capability_matrix
        root=Path(self.enterContext(TemporaryDirectory()))
        py = self.install(root / "other.exe")
        self.assertIn(sys.version.split()[0],self.card("python")["detail"])
        self.run.return_value = CompletedProcess([],0,json.dumps({
            "version":"3.12.4","numpy":True,"scipy":False,"mean":4,"stdev":2,
        }))
        with patch.object(runtime_paths,"locate_science_python",return_value=py):
            card=self.card("python")
            self.assertIn("3.12.4",card["detail"])
            self.assertEqual(self.run.call_args.args[0][0],py)
            self.assertEqual(card["sample"],{"mean":4,"stdev":2})
            matrix=capability_matrix.inspect_capability_matrix()
            self.assertTrue(matrix["pythonModules"]["numpy"])
            self.assertFalse(matrix["pythonModules"]["scipy"])
            self.assertEqual(matrix["pythonVersion"],"3.12.4")
            self.run.return_value=CompletedProcess([],0,'{"version":"3.12.4","mean":7,"stdev":2}')
            self.assertNotEqual(self.card("python",refresh=True)["status"],"ok")
            self.run.return_value=CompletedProcess([],1,"","private")
            self.assertNotEqual(self.card("python",refresh=True)["status"],"ok")
            self.assertNotIn("private",json.dumps(self.report()))

    def test_invalid_refresh_is_rejected_before_probing(self):
        for flag in ("true", 1, None, [], {}):
            with self.subTest(flag=flag), self.assertRaisesRegex(ValueError, "refresh"):
                self.report(refresh=flag)
        self.which.assert_not_called()

    def test_container_checks_follow_executor_not_web_path_in_all_three_views(self):
        import local_laboratory
        from workbench import capability_matrix

        os.environ.update(SCIAUTO_CONTAINER_MODE="1", SCIAUTO_SCIENCE_RPC_URL="science",
                          SCIAUTO_TYPESETTER_RPC_URL="typesetter", USERPROFILE=str(Path(sys.executable).parent))
        self.health.side_effect = lambda url, **kw: {"ok": True, "role": url}
        self.typst.return_value = None
        def reply(url, **kw):
            tools = {"Rscript": True} if url == "science" else {"xelatex": True, "typst": True}
            tools["python"] = True
            return {"ok": True, "role": url, "tools": tools, "rVersion": "4.5.0", "pythonVersion": "3.12.9",
                    "pythonModules": {"pandas": True, "pyreadstat": True, "private": True}}
        with patch.object(container_rpc, "check_sandbox_capabilities", side_effect=reply):
            cards = {c["id"]: c for c in self.report(refresh=True)["checks"]}
            for key in ("r", "tex_typst", "docker", "container_sidecars"):
                self.assertEqual(cards[key]["status"], "ok", key)
            self.assertIn("4.5.0", cards["r"]["detail"])
            self.assertNotIn("private", json.dumps(cards))
            lab = local_laboratory._probe_runtime()
            self.assertTrue(all(lab[k] for k in ("rReady","texTypstReady","dockerReady","spssReady")))
            matrix = capability_matrix.inspect_capability_matrix()
            for key in ("Rscript", "xelatex", "typst"):
                self.assertTrue(matrix["binaries"][key]["available"], key)
                self.assertFalse(matrix["binaries"][key]["located"])
            self.assertTrue(matrix["pythonModules"]["pandas"])
            self.assertFalse(matrix["binaries"]["docker"]["available"])

    def test_healthy_service_does_not_imply_usable_tools_or_matching_identity(self):
        os.environ.update(SCIAUTO_CONTAINER_MODE="1", SCIAUTO_SCIENCE_RPC_URL="science",
                          SCIAUTO_TYPESETTER_RPC_URL="typesetter")
        self.health.side_effect = lambda url, **kw: {"ok": True, "role": url}
        with patch.object(container_rpc, "check_sandbox_capabilities") as probe:
            for state, data in [
                    ("legacy", {"ok": False, "state": "legacy"}),
                    ("unauthorized", {"ok": False, "state": "unauthorized"}),
                    ("wrong_role", {"ok": True, "role": "paper", "tools": {"Rscript": True}}),
                    ("ready", {"ok": True, "role": "science", "tools": {"Rscript": "false", "python": True},
                               "rVersion": "private", "pythonModules": {"numpy": "true"}})]:
                probe.return_value = data
                cards = {c["id"]: c for c in self.report(refresh=True)["checks"]}
                self.assertNotEqual(cards["r"]["status"], "ok")
                self.assertEqual(cards["container_sidecars"]["components"][0]["state"], state)
                self.assertNotIn("private", json.dumps(cards))
                self.assertEqual([p["ok"] for p in cards["tex_typst"]["components"]], [False, True])

    def test_offline_sidecars_never_run_credentialed_probe(self):
        os.environ.update(SCIAUTO_CONTAINER_MODE="1", SCIAUTO_SCIENCE_RPC_URL="bad")
        self.health.return_value = {"ok": True, "role": "typesetter"}
        with patch.object(container_rpc, "check_sandbox_capabilities") as probe:
            self.assertEqual(self.card("container_sidecars")["components"][0]["state"], "wrong_role")
            self.health.return_value = {"ok": False}
            self.assertEqual(self.card("container_sidecars", refresh=True)["components"][0]["state"], "offline")
            probe.assert_not_called()

    def test_bad_sandbox_data_does_not_hide_other_services_or_disclose_errors(self):
        os.environ.update(SCIAUTO_SCIENCE_RPC_URL="bad", SCIAUTO_TYPESETTER_RPC_URL="a",
                          SCIAUTO_PAPER_MCP_URL="b")
        self.health.side_effect = [ValueError("private URL"), {"ok": "false"},
                                   {"ok": True, "service": "sciauto-research-mcp"}]
        parts = self.card("container_sidecars")["components"]
        self.assertEqual([(p["label"], p["ok"]) for p in parts],
                         [("science-runner", False), ("typesetter", False), ("paper-mcp", True)])
        self.assertNotIn("private", json.dumps(parts))
        parts.clear()
        self.assertEqual(len(self.card("container_sidecars")["components"]), 3)

    def test_gateway_status_is_independent_of_compilers_and_optional_tools(self):
        self.assertEqual(self.card("gateway")["status"], "ok")
        self.lib._r12_quota_payload.return_value = {"catalogStatus": "online", "catalog": []}
        self.assertEqual(self.card("gateway", refresh=True)["status"], "unavailable")
        self.assertFalse(self.report()["ok"])
        self.lib._r12_quota_payload.side_effect = ValueError("not available")
        self.assertEqual(self.card("gateway", refresh=True)["status"], "offline")
        self.assertEqual(self.card("gateway")["detail"], "可用模型 0 项")
        with patch.object(telemetry, "quota_ledger_snapshot", return_value={"a6apiCount": 1}):
            self.assertEqual(self.card("gateway")["status"], "error")
            self.assertFalse(self.report()["ok"])
        report = process_monitor.doctor_check()
        self.assertFalse(report["ok"])
        self.assertEqual(report["checks"][0]["detail"], "可用模型 0 项")
        self.assertIn("Python " + sys.version.split()[0], report["checks"][1]["detail"])

    def test_automation_calls_reuse_successful_tool_checks_and_capture_version_output(self):
        self.binary("Rscript")
        self.run.return_value = CompletedProcess([], 0, b"R")
        with patch.object(process_monitor, "subprocess", SimpleNamespace(run=self.run)):
            for _ in range(2):
                self.assertTrue(process_monitor.doctor_check(self.lib)["ok"])
        self.assertEqual(self.run.call_count, 1)
        self.assertTrue(self.run.call_args.kwargs["capture_output"])
        self.assertEqual(self.run.call_args.kwargs["creationflags"], 0)

    def test_default_expiry_rechecks_report_at_twenty_and_tool_at_sixty_seconds(self):
        self.binary("xelatex")
        self.run.side_effect = [CompletedProcess([], 0, b"v1"), CompletedProcess([], 0, b"v2")]
        with patch.object(process_monitor, "time") as clock:
            for sec, expected, requests in [(0, "v1", 1), (19, "v1", 1), (20, "v1", 2), (60, "v2", 3)]:
                clock.monotonic.return_value = sec
                card = self.card("tex_typst")
                self.assertIn(expected, card["detail"])
                self.assertEqual(card["status"], "ok")
                self.assertEqual(self.lib._r12_quota_payload.call_count, requests)

    def test_unavailable_executable_can_be_retried_without_a_cached_failure(self):
        self.binary("R")
        self.run.side_effect = [OSError("private path"), CompletedProcess([], 0, b"", b"available")]
        self.assertEqual(self.card("r")["status"], "optional")
        self.assertEqual(self.card("r")["detail"], "R: OSError")
        self.assertIn("available", self.card("r", refresh=True)["detail"])

    def test_changing_catalog_keys_keeps_report_cache_bounded(self):
        for n in range(18):
            os.environ["PATH"] = f"temporary-path-{n}"
            self.report()
        self.assertEqual(len(rpc._DOCTOR_CACHE), 16)
        self.report(refresh=True)
        self.assertEqual(len(rpc._DOCTOR_CACHE), 16)

    def test_refresh_reprobes_unchanged_binary_and_caches_the_new_status(self):
        self.binary("Rscript")
        self.run.side_effect = [CompletedProcess([], 1, b"old"), CompletedProcess([], 0, b"new")]
        self.assertEqual(self.card("r")["status"], "optional")
        self.assertEqual(self.card("r", refresh=False)["status"], "optional")
        self.assertIn("new", self.card("r", refresh=True)["detail"])
        self.assertEqual(self.card("r")["status"], "ok")
        self.assertEqual(self.run.call_count, 2)
        self.assertEqual(self.lib._r12_quota_payload.call_count, 2)

    def test_slow_old_probe_cannot_overwrite_explicit_refresh_in_either_cache(self):
        self.binary("docker")
        started, release = Event(), Event()

        def run(*args, **kwargs):
            if started.is_set():
                return CompletedProcess([], 0, b"new")
            started.set()
            self.assertTrue(release.wait(5))
            return CompletedProcess([], 1, b"old")

        self.run.side_effect = run
        with ThreadPoolExecutor(max_workers=1) as pool:
            old = pool.submit(self.card, "docker")
            try:
                self.assertTrue(started.wait(5))
                self.assertIn("new", self.card("docker", refresh=True)["detail"])
            finally:
                release.set()
            self.assertIn("old", old.result()["detail"])
        self.assertIn("new", self.card("docker")["detail"])
        self.lib.safe_mode = True  # Different report key, same executable cache.
        self.assertIn("new", self.card("docker")["detail"])
        self.assertEqual(self.run.call_count, 2)
