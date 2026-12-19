"""R7 Phase 3 (lab-and-media) behavioral regression tests."""
import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = _REPO_PATH
FRONTEND = _FE_PATH
for _entry in (str(ROOT), str(FRONTEND)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from sciauto.catalog import PublishedModel
from workbench.models import Catalogue, Endpoint
from local_backend import Library
import local_host_skills
import local_images
import local_installed_skills
import local_laboratory
import local_vectors
import renderer


class R7LabMediaTests(unittest.TestCase):
    def test_real_host_skills_read_only_discovery_and_override_priority(self):
        import os
        real_agents = Path(os.environ.get("SCIAUTO_TEST_HOST_SKILLS") or Path.home()/".agents"/"skills")
        real_plugins = Path.home() / ".gemini" / "config" / "plugins"
        roots = [p for p in (real_agents, *(real_plugins.glob("*/skills") if real_plugins.is_dir() else ())) if p.is_dir()]
        if not roots:
            self.skipTest("No external skill directories on this machine")

        sample_skill_md = next(real_agents.glob("*/SKILL.md"), None) if real_agents.is_dir() else None
        before_stat = (sample_skill_md.stat().st_mtime_ns, sample_skill_md.stat().st_size) if sample_skill_md else None

        discovered = local_installed_skills.discover(roots=roots)
        self.assertGreaterEqual(len(discovered), 30)

        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        lib = Library(tmp / "projects", [])
        lib.external_skill_roots = roots
        proj = lib.create("技能优先级验证")
        key = proj["id"]

        cat = lib.lab_catalog(key)
        self.assertGreaterEqual(len(cat["items"]), 30)
        target_slug = cat["items"][0]["slug"]
        target_stamp = cat["items"][0]["stamp"]

        detail = lib.lab_detail(key, target_slug, target_stamp)
        self.assertTrue(detail["body"] or detail["overview"])
        skill_file = next((f for f in detail["files"] if f["name"] == "SKILL.md"), None)
        self.assertIsNotNone(skill_file)
        preview = lib.lab_file(key, target_slug, target_stamp, skill_file)
        self.assertEqual("text", preview["kind"])

        # Project skill overrides external discovered skill with same slug
        override_dir = Path(proj["workdir"]) / ".agents" / "skills" / target_slug
        override_dir.mkdir(parents=True)
        (override_dir / "SKILL.md").write_text(
            f"---\nname: 工程覆盖版-{target_slug}\nversion: 9.9.9\n---\n# Override\n\nProject override body.\n",
            encoding="utf-8",
        )
        cat_after = lib.lab_catalog(key)
        overridden = next(item for item in cat_after["items"] if item["slug"] == target_slug)
        self.assertEqual("project", overridden["scope"])
        self.assertEqual("9.9.9", overridden["version"])

        if sample_skill_md and before_stat:
            after_stat = (sample_skill_md.stat().st_mtime_ns, sample_skill_md.stat().st_size)
            self.assertEqual(before_stat, after_stat)

    def test_all_laboratory_resources_unlocked_and_handoff_to_session(self):
        home = Path(renderer.DEFAULT_HOME)
        if (home / "views/src/assets").is_dir():
            built_page = local_laboratory.page(home / "views/src/assets")
            self.assertNotIn('["data:seaborn-data","data:whisper","software:faster-whisper"].includes', built_page)
            self.assertIn("在工程会话中运行", built_page)

        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        ep = Endpoint(str(tmp / "cc.exe"), "d" * 64, 15721)
        lib = Library(tmp / "projects", [], ep)
        model = PublishedModel("agy-claude--claude-opus-5-5", "Claude Opus 5.5")
        lib.manager = Mock()
        lib.manager.catalogue.return_value = Catalogue(ep, (1, 1), (model,))

        status = lib.lab_resources("", "status", {})
        self.assertTrue(status["pythonReady"])
        launched = lib.lab_resources(
            "",
            "launch",
            {
                "resource": "software:rdkit",
                "title": "RDKit 分子描述符计算",
                "category": "software",
                "prompt": "使用 RDKit 计算阿司匹林分子的分子量与 LogP 并绘制结构示意图",
            },
        )
        self.assertTrue(launched["project"])
        self.assertTrue(launched["chat"])
        conv = lib.conversation(launched["project"], launched["chat"])
        self.assertEqual("research", conv["options"]["mode"])

    def test_vector_generation_never_auto_selects_native_codex(self):
        manager = Mock()
        native = PublishedModel("ccs-via-official--~native~gpt-test", "Test · 本机 Codex")
        ep = Endpoint(str(Path(__file__).resolve().with_name("mock.exe")), "f" * 64, 15721)
        manager.catalogue.return_value = Catalogue(ep, (1, 1), (native,))
        with self.assertRaisesRegex(ValueError, "自动调用"):
            local_vectors.request_llm_svg("A -> B", manager)
        manager.connect.assert_not_called()

    def test_llm_vector_generation_sanitizes_unsafe_markup_and_falls_back_cleanly(self):
        raw_llm_output = """```xml
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 360" width="640" height="360">
  <script>alert(1)</script>
  <style>.bad { fill: red; }</style>
  <rect x="24" y="24" width="220" height="80" rx="14" fill="#e8f1fa" stroke="#3b82f6" onclick="evil()"/>
  <text x="134" y="70" text-anchor="middle" font-size="16" fill="#0f172a">样品前处理</text>
  <path d="M244 64 L360 64" stroke="#475569" stroke-width="2"/>
  <rect x="360" y="24" width="220" height="80" rx="14" fill="#dcfce7" stroke="#16a34a"/>
  <text x="470" y="70" text-anchor="middle" font-size="16" fill="#14532d">质谱定量分析</text>
</svg>
```"""
        sanitized = local_vectors.sanitize_llm_svg(raw_llm_output)
        self.assertEqual(sanitized, local_vectors.valid_svg(sanitized))
        self.assertNotIn("<script", sanitized)
        self.assertNotIn("onclick", sanitized)
        self.assertIn("质谱定量分析", sanitized)

        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        lib = Library(tmp / "projects", [])
        proj = lib.create("矢量图生成测试")["id"]
        with patch.object(local_vectors, "request_llm_svg", return_value=raw_llm_output), patch.dict(
            "os.environ", {"SCIAUTO_LLM_VECTORS_IN_TEMP": "1"}
        ):
            vec = lib.new_vector(proj, "b" * 32, "绘制样品前处理到质谱定量分析的实验流程图")
        self.assertIn("质谱定量分析", vec["svg"])
        self.assertNotIn("onclick", vec["svg"])

    def test_stored_matplotlib_svg_reads_cleanly_while_blocking_active_markup(self):
        from workbench import figure_store

        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        lib = Library(tmp / "projects", [])
        proj = lib.create("Matplotlib图表读取测试")["id"]
        mpl_svg = """<?xml version="1.0" encoding="utf-8" standalone="no"?>
<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">
<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="460pt" height="345pt" viewBox="0 0 460 345" version="1.1">
  <metadata><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description/></rdf:RDF></metadata>
  <defs>
    <style type="text/css">*{stroke-linejoin: round; stroke-linecap: butt}</style>
    <path id="m01" d="M 0 3 L 3 0 L -3 0 z" style="stroke: #1f77b4"/>
    <clipPath id="p01"><rect x="57" y="41" width="357" height="266"/></clipPath>
  </defs>
  <g id="figure_1">
    <g clip-path="url(#p01)">
      <path d="M 73 295 L 236 160 L 398 53" style="fill: none; stroke: #1f77b4; stroke-width: 2; stroke-linecap: square"/>
      <use xlink:href="#m01" x="236" y="160" style="fill: #1f77b4; stroke: #1f77b4; stroke-miterlimit: 10"/>
    </g>
  </g>
</svg>"""
        fig_id = "c" * 32
        evil_script_id = "d" * 32
        evil_href_id = "e" * 32
        with lib.selected(proj) as (p, _lease, _):
            with p.transaction(write=True) as db:
                figure_store.insert(db, fig_id, "figures/yield_trend.svg", mpl_svg, reuse=True)
                figure_store.insert(
                    db,
                    evil_script_id,
                    "figures/evil.svg",
                    '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
                    reuse=True,
                )
                figure_store.insert(
                    db,
                    evil_href_id,
                    "figures/ext.svg",
                    '<svg xmlns="http://www.w3.org/2000/svg"><use href="https://evil.example/#m"/></svg>',
                    reuse=True,
                )

        loaded = lib.vector_image(proj, fig_id)
        self.assertIn("<svg", loaded["svg"])
        self.assertNotIn("<!DOCTYPE", loaded["svg"])
        self.assertNotIn("<style", loaded["svg"])
        self.assertNotIn("<metadata", loaded["svg"])

        with self.assertRaises(ValueError):
            lib.vector_image(proj, evil_script_id)
        with self.assertRaises(ValueError):
            lib.vector_image(proj, evil_href_id)

    def test_image_provider_status_and_configuration_guidance(self):
        from image_slot_test_support import isolated_slots
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        lib = Library(tmp / "projects", [])
        self.enterContext(isolated_slots(tmp))
        proj = lib.create("图像配置测试")["id"]
        with patch.dict("os.environ", {"SCIAUTO_IMAGES_API_KEY": ""}), patch("sciauto.image_credentials.revision", return_value=None), patch(
            "local_openai_images.read", return_value=None
        ):
            gallery = lib.image_gallery(proj)
            self.assertIn("providerStatus", gallery)
            self.assertFalse(gallery["providerStatus"]["configured"])
            self.assertIn("矢量图", gallery["providerStatus"]["guide"])

            saved = lib.image_provider(
                "save",
                {
                    "baseUrl": "https://api.openai.com",
                    "model": "   ",
                    "apiKey": "sk-test-1234567890",
                },
            )
            self.assertTrue(saved["configured"])
            self.assertEqual("saved", saved["source"])
            self.assertEqual("gpt-image-2", saved["model"])

            # Verify _request_custom_provider releases dispatch BEFORE getresponse() reads the HTTP body
            proof = lambda origin,model:(origin,model)==("https://api.openai.com","gpt-image-2")
            lib.manager.image_route_authority = proof
            in_dispatch = {"active": False, "during_response": None}

            def tracked_dispatch(send):
                in_dispatch["active"] = True
                try:
                    send()
                finally:
                    in_dispatch["active"] = False

            fake_conn = Mock()
            fake_resp = Mock()
            fake_resp.status = 401
            fake_resp.read.return_value = b'{"error":"unauthorized"}'

            def check_unlocked_getresponse():
                in_dispatch["during_response"] = in_dispatch["active"]
                return fake_resp

            fake_conn.getresponse.side_effect = check_unlocked_getresponse
            with patch.object(local_images, "_custom_connection", return_value=fake_conn):
                with self.assertRaises(local_images.ServiceResponseError) as ctx_err:
                    local_images._request_custom_provider(
                        {"base_url": "https://api.openai.com", "model": "   ", "api_key": "sk-test-1234"},
                        {"prompt": "cell", "n": 1, "size": "1024x1024"},
                        tracked_dispatch, authority=proof,
                    )
                self.assertEqual(401, ctx_err.exception.status)
                self.assertIs(False, in_dispatch["during_response"])

            with patch.object(lib.manager, "image_route_authority", return_value=True, create=True), patch.object(local_images, "_request_custom_provider", side_effect=local_images.ServiceResponseError(401, True)) as custom_req, patch.object(
                local_images, "decoder", return_value=Mock()
            ):
                job = lib.generate_image(proj, "f" * 32, "绘制细胞器荧光分布图")
                custom_req.assert_called_once()
                self.assertEqual("failed", job["state"])
                self.assertIn("401", job["detail"])
            cleared = lib.image_provider("clear", {})
            self.assertFalse(cleared["configured"])


if __name__ == "__main__":
    unittest.main()
