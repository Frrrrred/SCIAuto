"""Exercise the actual optional tool handler with isolated synthetic roots."""
from contextlib import closing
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
