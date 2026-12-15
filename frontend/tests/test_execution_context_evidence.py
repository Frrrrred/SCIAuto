"""Offline checks across turn preparation, history and both MCP callers."""
from contextlib import closing, nullcontext
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import local_home
import local_host_skills
import local_lab_rpc
import local_mcp
import local_mcp_agent_bridge as bridge
from workbench import interactive_controls, skill_router, skill_sources
from workbench.project import SkillUnavailable


class SkillEvidence(TestCase):
    def setUp(self):
        self.project = SimpleNamespace(path=Path(self.enterContext(TemporaryDirectory())))
        self.row = dict(slug="spectra", scope="project", source="a"*64, version="2", stamp="fresh")
        self.lookup = self.enterContext(patch.object(local_host_skills, "resolved", return_value=(self.row, "unique body")))
        self.fallback = self.enterContext(patch.object(skill_router, "resolve_skill_markdown",
                                                     return_value=({"slug":"spectra"}, "other source")))
        self.sources = []

    def prompt(self, text, files=()):
        return local_home.prepare_turn(self.project, None, b"demo", text, None, list(files),
                                       library=object(), sources=self.sources)[1]

    def test_optional_resolver_fallback_does_not_log_private_content(self):
        resolver = Mock(side_effect=OSError("private-file-content"))
        with self.assertLogs(interactive_controls.__name__, level="DEBUG") as log:
            pair = interactive_controls._resolve_mention_skill(self.project.path, "spectra", resolver, False)
        self.assertEqual(pair, self.fallback.return_value)
        self.assertNotIn("private-file-content", "".join(log.output))

    def test_denial_and_ambiguous_alias_never_fall_back(self):
        for exc in (PermissionError("denied"), SkillUnavailable("retired"), ValueError("ambiguous")):
            self.lookup.side_effect = exc
            with self.subTest(exc=exc), self.assertRaises(type(exc)):
                self.prompt("@skill:spectra")
        self.fallback.assert_not_called()

    def test_unresolved_strict_skill_never_falls_back(self):
        with self.assertRaises(ValueError):
            interactive_controls.expand_mention_tokens(self.project.path, "@skill:spectra", strict=True,
                                                       skill_resolver=lambda slug: None)
        self.lookup.return_value = None
        with self.assertRaises(SkillUnavailable):
            self.prompt("@skill:spectra")
        self.fallback.assert_not_called()

    def test_legacy_unspecified_resolver_still_accepts_builtin(self):
        result = interactive_controls.expand_mention_tokens(self.project.path, "@skill:spectra", strict=True)
        self.assertIn("other source", result["augmentedPrompt"])

    def test_plain_alias_and_percent_encoded_repeat_have_one_body_and_source(self):
        prompt = self.prompt("@skill:spectra @skill:%73pectra @skill:alias")
        self.assertEqual(1, prompt.count("unique body"))
        self.assertEqual(2, self.lookup.call_count)
        self.assertEqual([dict(slug="spectra", scope="project", source="a"*64, version="2")], self.sources)

    def test_selected_alias_and_plain_share_one_checked_source(self):
        prompt = self.prompt("@skill:alias @[skill:spectra|spectrum] @skill:spectra",
                             [dict(skill="spectra", stamp="fresh")])
        self.assertEqual(1, prompt.count("unique body"))
        self.assertEqual(["spectra"], [s["slug"] for s in self.sources])

    def test_selected_stamp_cannot_be_bypassed_by_plain_reference(self):
        for text in ("@skill:spectra", "@skill:alias", "@skill:spectra @[skill:spectra|spectrum]"):
            with self.subTest(text=text), self.assertRaises(SkillUnavailable):
                self.prompt(text, [dict(skill="spectra", stamp="stale")])
        self.assertEqual([], self.sources)

    def test_repeated_agent_reuses_the_first_authorized_profile(self):
        with patch.object(interactive_controls.subagent_profiles,"load_profiles",
                          return_value={"editor":SimpleNamespace(system_prompt="review the draft")}) as profiles:
            prompt = self.prompt("@agent:editor @agent:editor")
        self.assertEqual(1, prompt.count("review the draft"))
        profiles.assert_called_once()

    def test_conflicting_selections_never_silently_pick_the_last_stamp(self):
        with self.assertRaises(ValueError):
            self.prompt("@skill:spectra", [dict(skill="spectra", stamp="old"),dict(skill="spectra", stamp="fresh")])

    def test_alias_resolving_to_changed_source_aborts_the_turn(self):
        self.lookup.side_effect = [(self.row, "body"), (dict(self.row, source="b"*64), "changed")]
        with self.assertRaises(ValueError):
            self.prompt("@skill:spectra @skill:alias")
        self.assertEqual([], self.sources)

    def test_tool_only_receipt_respects_history_and_actor_without_skill_table(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript("""
                CREATE TABLE chats(id TEXT PRIMARY KEY,actor TEXT);
                INSERT INTO chats VALUES('a','me'),('b','me'),('c','other');
                CREATE TABLE jobs(id TEXT PRIMARY KEY,chat TEXT,actor TEXT);
                INSERT INTO jobs VALUES('one','a','me'),('two','c','other');
                CREATE TABLE fork_jobs(job TEXT,branch TEXT);
                INSERT INTO fork_jobs VALUES('one','b'),('two','b');
            """)
            skill_sources.record_offered(db,"one",[{"name":"read"}])
            skill_sources.record_offered(db,"two",[{"name":"private"}])
            messages = [dict(role="user",turn="one"),dict(role="assistant",turn="one"),
                        dict(role="assistant",turn="two")]
            skill_sources.decorate(db,"b",messages)
            self.assertEqual(["read"],messages[1]["toolLoad"]["names"])
            self.assertGreater(messages[1]["toolLoad"]["schemaTokens"],0)
            for idx in (0,2):
                self.assertNotIn("toolLoad",messages[idx])
            self.assertNotIn("skillSources",messages[1])


class InstalledSkillEvidence(TestCase):
    def test_authorized_root_draft_stamp_and_disabled_project_override(self):
        from local_backend import Library
        import local_installed_skills as installed
        root = Path(self.enterContext(TemporaryDirectory()))
        bundle = root / "builtin" / "spectra"
        bundle.mkdir(parents=True)
        (bundle / "SKILL.md").write_text("---\nname: spectra\n---\nallowed body", encoding="utf8")
        library = Library(root / "library", [])
        key = library.create("spectra")["id"]
        self.enterContext(patch.object(installed,"active_roots",return_value=[bundle.parent]))
        self.enterContext(patch.object(installed,"_load_codex_plugins",return_value=({},None)))
        self.enterContext(patch.object(skill_router,"resolve_skill_markdown",side_effect=AssertionError("unexpected fallback")))
        draft = installed.rows(library,None)[0]
        with library.selected(key) as (project,lease,_):
            def prepare(text,refs):
                return local_home.prepare_turn(project,lease,library.member_key,text,None,refs,library=library)[1]
            text = "@skill:spectra @[skill:spectra|Spectra]"
            self.assertEqual(1,prepare(text,[dict(skill="spectra",stamp=draft["stamp"])]).count("allowed body"))
            override = project.path / ".agents" / "skills" / "spectra"
            override.mkdir(parents=True)
            (override / "SKILL.md").write_text("---\nuser-invocable: false\n---\nprivate body",encoding="utf8")
            with self.assertRaises(PermissionError):
                prepare("@skill:spectra",[])
            (override / "SKILL.md").write_text("authorized alias body",encoding="utf8")
            with patch("local_skill_updates.installed",return_value={"spectra":{"capability":{"aliases":"check"}}}):
                prompt = prepare("@skill:check @skill:spectra",[])
                self.assertEqual(1,prompt.count("authorized alias body"))
                self.assertNotIn("allowed body",prompt)


class ToolEvidence(TestCase):
    def exchange(self, method, params=None, **kwargs):
        if method == "initialize":
            return {"protocolVersion":local_mcp.VERSION,"serverInfo":{"name":"fixture"},"capabilities":{"tools":{}}}
        if method == "tools/list":
            return {"tools":[{"name":"read","inputSchema":{"type":"object"}}]}
        if method == "tools/call":
            return self.reply
        self.assertEqual(method,"notifications/initialized")

    def test_empty_or_malformed_result_cannot_report_success(self):
        for payload in (None, {}, [], {"content":[]}, {"content":"x"}, {"content":[{}]},
                        {"content":[{"type":"text","text":False}]}, {"structuredContent":[]},
                        {"isError":"false","content":[{"type":"text","text":"x"}]},
                        {"error":{"message":"oops"},"content":[{"type":"text","text":"ok"}]}):
            self.reply = payload
            with self.subTest(payload=payload), self.assertRaises(local_mcp.UnconfirmedToolResult):
                local_mcp.call_tool_session(self,"read")

    def test_structured_only_and_non_text_content_are_preserved(self):
        self.reply = {"structuredContent":{"count":0}}
        result = local_mcp.call_tool_session(self,"read")
        self.assertEqual({"count":0},result["structuredContent"])
        self.assertEqual([],result["content"])
        self.reply = {"content":[{"type":"image","mimeType":"image/png","data":"AA=="},
                                 {"type":"audio","mimeType":"audio/wav","data":"AA=="},
                                 {"type":"resource_link","uri":"fixture:one","name":"plot"},
                                 {"type":"resource","resource":{"uri":"fixture:two","text":"sample"}}]}
        self.assertEqual(self.reply["content"],local_mcp.call_tool_session(self,"read")["content"])
        self.reply = {"isError":True}
        self.assertTrue(local_mcp.call_tool_session(self,"read")["isError"])

    def test_manual_call_exposes_error_details_without_ok(self):
        self.reply = {"isError":True,"content":[{"type":"text","text":"missing column"}]}
        lib = Mock()
        lib.profile_scope.return_value = nullcontext((Mock(),Mock()))
        with patch.object(local_mcp,"invoke_tool",return_value=local_mcp.call_tool_session(self,"read")):
            result = local_lab_rpc._connector_action(lib,"a","r15-mcp-call",dict(tool="read"))
        self.assertFalse(result["ok"])
        self.assertEqual(self.reply["content"],result["result"]["content"])

    def test_agent_receipt_distinguishes_invalid_failed_and_complete(self):
        name = "testreceipt"
        gen = bridge.register_runtime_connector(name, {"type":"http","name":name,"version":"v"})
        self.addCleanup(bridge.unregister_runtime_connector,name)
        with patch.object(bridge,"_session_scope",side_effect=lambda *args:nullcontext(self)), \
             patch("workbench.process_monitor.require_extensions"):
            def call():
                return bridge.execute_mcp_tool(SimpleNamespace(),"mcp__testreceipt__read",{})
            self.reply = {}
            with self.assertRaises(local_mcp.UnconfirmedToolResult):
                call()
            self.reply = {"isError":True,"content":[{"type":"text","text":"bad field"}]}
            self.assertFalse(call()["ok"])
            self.reply = {"structuredContent":{"rows":0}}
            self.assertTrue(call()["ok"])
        self.assertEqual(["unknown","failed","complete"],[item["status"] for item in bridge.runtime_catalogue(name,gen)["calls"]])
