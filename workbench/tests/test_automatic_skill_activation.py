"""Exercise the actual optional tool handler with isolated synthetic roots."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from workbench import skill_router as router, toolpack_router


class AutomaticActivation(TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        self.project = base / "project"
        self.builtins = base / "builtin"
        self.home = base / "home"
        self.home_lookup = self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.enterContext(patch.object(router, "BUILTIN_SKILLS_DIR", self.builtins))
        self.ctx = SimpleNamespace(project_path=self.project, from_model_turn=True)
        self.handler = toolpack_router.find_optional_handler(router.ACTIVATE_SKILL_NAME)
        self.home_lookup.reset_mock()

    def add(self, kind, slug, body, flags=""):
        folder = {"project":self.project/".agents"/"skills", "builtin":self.builtins,
                  "host":self.home/".agents"/"skills"}[kind] / slug
        folder.mkdir(parents=True)
        (folder/"SKILL.md").write_text(f"---\nname: {slug}\n{flags}---\n{body}", encoding="utf8")
        return folder

    def call(self, slug, **extra):
        return self.handler(self.ctx, {"slug":slug, **extra})

    def test_missing_or_malformed_section_never_falls_back_to_full_text(self):
        body = "## Methods\n" + "x"*16000 + "\n## Results\n42"
        entry = self.add("project","study",body,"version: 7\n")
        for section in ("absent","  ",False,None,{},[]):
            with self.subTest(section=section):
                result = self.call("study",section=section)
                self.assertFalse(result["ok"])
                self.assertNotIn("content",result)
                self.assertIn("error",result)
                self.assertEqual([s["title"] for s in result["sections"]],["Methods","Results"])
                self.assertLess(len(json.dumps(result)),800)
        self.assertEqual(result["version"], "7")
        self.assertEqual(result["sourceSha256"],hashlib.sha256((entry/"SKILL.md").read_bytes()).hexdigest())
        full = self.call("study")
        self.assertTrue(full["ok"])
        self.assertEqual(full["content"],body)
        bad = self.call("study",outline="false")
        self.assertFalse(bad["ok"])
        self.assertNotIn("content",bad)

    def test_heading_limit_never_makes_a_duplicate_heading_look_unique(self):
        entry = self.add("project","study","## a\nx\n## b\ny")
        with patch.object(router,"_HEADING_LIMIT",2):
            outline = self.call("study",outline=True)
            self.assertEqual(self.call("study",section="a")["content"],"## a\nx")
            self.assertFalse(self.call("study",section="#3",sourceSha256=outline["sourceSha256"])["ok"])
            with (entry/"SKILL.md").open("a",encoding="utf8") as f:
                f.write("\n## a\nz")
            failed = self.call("study",section="a")
            self.assertFalse(failed["ok"])
            self.assertNotIn("content",failed)

    def test_nested_headings_duplicate_names_code_fences_and_stale_outline(self):
        code = "~~~~text\n## Methods\n~~~\n## fake\n~~~~\n```r\n# dummy\n```"
        subset = "## Methods ###\n"+code+"\n### Notes\nfirst"
        body = "# Guide\n"+subset+"\n## More methods\n### Notes\nsecond\n    ## indented"
        folder = self.add("project","study",body)
        outline = self.call("study",outline=True)
        self.assertTrue(outline["ok"])
        self.assertNotIn("content",outline)
        self.assertEqual([s["level"] for s in outline["sections"]],[1,2,3,2,3])
        self.assertEqual(self.call("study",section="methods")["content"],subset)
        self.assertEqual(self.call("study",section="## Methods")["content"],subset)
        self.assertEqual(self.call("study",section="More meth")["content"],body[body.index("## More"):])
        for name in ("note","Notes","fake","indented","dummy","#3"):
            self.assertNotIn("content",self.call("study",section=name))
        args = dict(section=outline["sections"][2]["id"],sourceSha256=outline["sourceSha256"])
        self.assertEqual(self.call("study",**args)["content"],"### Notes\nfirst")
        (folder/"SKILL.md").write_text(body.replace("first","replacement"),encoding="utf8")
        stale = self.call("study",**args)
        self.assertFalse(stale["ok"])
        self.assertNotIn("replacement",json.dumps(stale))

    def test_catalogue_is_bounded_and_does_not_disclose_unapproved_headings(self):
        self.add("project","study","\n".join(f"## {i} "+ "a"*300 for i in range(300)))
        view = self.call("study",section="unavailable")
        self.assertTrue(view["truncated"])
        self.assertLess(len(json.dumps(view)),6000)
        self.add("project","private","## hidden","disable-model-invocation: true\n")
        self.assertNotIn("hidden",json.dumps(self.call("private",outline=True)))

    def test_oversized_and_invalid_skill_do_not_unveil_another_source(self):
        entry = self.add("project","guide","## Intro\nsource")
        self.add("builtin","guide","builtin")
        path = entry/"SKILL.md"
        with patch.object(router,"MAX_SKILL_BYTES",path.stat().st_size,create=True):
            self.assertEqual(self.call("guide")["source"],"project")
            path.write_bytes(path.read_bytes()+b"x")
            self.assertFalse(self.call("guide")["ok"])
            path.write_bytes(b"\xff\xfe")
            self.assertFalse(self.call("guide")["ok"])

    def test_managed_project_directory_cannot_bypass_policy_by_renaming_manifest(self):
        entry = self.add("project","managed","controlled")
        (entry/"SKILL.md").write_text("---\nname: new\n---\ncontrolled",encoding="utf8")
        self.ctx.readonly_db = self.enterContext(closing(sqlite3.connect(":memory:")))
        self.ctx.readonly_db.executescript("CREATE TABLE team_skill_policy(slug); INSERT INTO team_skill_policy VALUES('managed');")
        self.assertFalse(self.call("new")["ok"])
        self.ctx.bound_db = self.ctx.readonly_db
        self.assertFalse(self.call("new")["ok"])

    def test_outline_has_no_skill_loaded_event_and_a_loaded_section_has_one(self):
        from workbench import research_turn
        self.add("project","study","## methods\ntext")
        task = SimpleNamespace(chat="synthetic")
        with patch.object(research_turn.telemetry,"record_context_event") as event:
            for args in ({"outline":True},{"section":"missing"},{"section":"methods"}):
                call = {"id":"tool","name":router.ACTIVATE_SKILL_NAME,"input":dict(slug="study",**args)}
                research_turn._record_observation(task, call, json.dumps(self.call("study",**args)), None)
            event.assert_called_once_with("synthetic","skill_loaded","study")

    def test_implicit_host_is_not_read_even_by_alias_or_forged_source(self):
        self.add("host","workspace","unapproved host text","aliases: alias\n")
        for name in ("workspace","alias"):
            result = self.call(name, source="host", include_host=True)
            self.assertFalse(result["ok"])
            self.assertNotIn("workspace", result["availableSlugs"])
        self.home_lookup.assert_not_called()
        self.assertEqual("unapproved host text",router.resolve_skill_markdown(self.project,"alias")[1])

    def test_disabled_project_keeps_shadow_over_builtin_and_host(self):
        for slug, flags in (("hidden","user-invocable: false"),("managed","scope: team"),
                            ("manual","disable-model-invocation: true")):
            self.add("project",slug,"blocked body",flags+"\naliases: old-"+slug+"\n")
            self.add("builtin",slug,"builtin fallback")
            self.add("host",slug,"host fallback")
            for name in (slug,"old-"+slug):
                self.assertFalse(self.call(name)["ok"])
        self.assertEqual([],router.discover_all_available_skills(self.project))
        self.assertEqual("",router.build_compact_skill_index(self.project,include_toolpacks=False))
        self.assertEqual("blocked body",router.resolve_skill_markdown(self.project,"manual")[1])

    def test_project_alias_and_builtin_section_stay_available(self):
        self.add("builtin","guide","## intro\nstart\n## Details\napproved", "version: 3\n")
        self.add("builtin","review","same-name fallback")
        self.add("project","review","project source","aliases: check\n")
        self.assertEqual("project source",self.call("check")["content"])
        self.assertEqual("project",self.call("review")["source"])
        self.assertEqual("## Details\napproved",self.call("guide",section="details")["content"])
        self.assertIn("review",router.build_compact_skill_index(self.project,include_toolpacks=False))
        self.home_lookup.assert_not_called()

    def test_hidden_project_directory_links_are_skipped_before_read(self):
        entry = self.add("project","linked","outside project")
        with patch("workbench.identity.is_reparse_or_link",side_effect=lambda path:path==entry):
            self.assertFalse(self.call("linked")["ok"])

    def test_bom_prefixed_manifest_still_honors_manual_invocation(self):
        entry = self.add("project","manual","private instructions","disable-model-invocation: true\n")
        manifest = entry/"SKILL.md"
        manifest.write_bytes(b"\xef\xbb\xbf" + manifest.read_bytes())
        self.assertFalse(self.call("manual")["ok"])

    def test_empty_explicit_lookup_does_not_scan_host_roots(self):
        self.assertIsNone(router.resolve_skill_markdown(self.project, "  "))
        self.home_lookup.assert_not_called()

    def test_managed_team_policy_applies_to_alias_too(self):
        self.add("project","legacy","team controlled","aliases: oldname\n")
        self.ctx.bound_db = self.enterContext(closing(sqlite3.connect(":memory:")))
        self.ctx.bound_db.executescript("CREATE TABLE team_skill_policy(slug); INSERT INTO team_skill_policy VALUES('legacy');")
        for name in ("legacy","oldname"):
            result = self.call(name)
            self.assertFalse(result["ok"])
            self.assertNotIn("legacy",result["availableSlugs"])
