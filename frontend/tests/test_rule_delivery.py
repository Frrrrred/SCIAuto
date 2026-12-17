"""Exercise the project editor and the actual wire boundary using an isolated library."""
from contextlib import nullcontext
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from local_backend import Library
from sciauto.messages import TARGET_MODEL
from workbench.models import Catalogue, Endpoint, PublishedModel
from workbench.project import Busy


class RuleDelivery(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"SCIAUTO_BLIND_VAULT_DIR": str(root / "vault")}))
        self.lib = Library(root / "local", [], Endpoint(str(root / "fixture.exe"), "a"*64, 15721))
        self.pid = self.lib.create("规则冲突测试")["id"]
        self.cid = self.lib.new_chat(self.pid)["id"]
        with self.lib.selected(self.pid) as (project, _, _):
            self.path = project.path

    def test_stale_writer_cannot_overwrite_control_or_either_root(self):
        roots = {"AGENTS.md": b"outside control\r\n", "SCIAuto.md": b"independent"}
        for name, data in roots.items():
            (self.path / name).write_bytes(data)
        left, right = (self.lib.project_instructions(self.pid) for _ in range(2))
        saved = self.lib.save_project_instructions(self.pid, left["version"], "only here")
        with self.assertRaises(Busy):
            self.lib.save_project_instructions(self.pid, right["version"], "stale")
        self.assertEqual({name:(self.path/name).read_bytes() for name in roots}, roots)
        self.assertEqual((self.path / ".sciauto/AGENTS.md").read_bytes(), b"only here")
        for res in (left, right, saved):
            self.assertEqual(res["path"], ".sciauto/AGENTS.md")

    def inspect(self):
        return self.lib.lab_resources(self.pid, "r12-rules-inspect", {"chat": self.cid})

    def test_personal_project_does_not_alias_the_host_editor(self):
        self.lib.save_agent_file("absent", "host document")
        pid = self.lib.personal_id()
        snapshot = self.lib.project_instructions(pid)
        self.assertFalse(snapshot["canWrite"])
        self.assertEqual(snapshot["content"], "")
        with self.assertRaises(PermissionError):
            self.lib.save_project_instructions(pid, self.lib.agent_file()["version"], "unrelated")
        self.assertEqual(self.lib.agent_file()["content"], "host document")

    def send(self, intent="9"*32, *, prompt="fixture", home=False):
        model = PublishedModel(TARGET_MODEL, "fixture")
        self.lib.manager = Mock()
        self.lib.manager.catalogue.return_value = Catalogue(self.lib.endpoint, (42, 3), (model,))
        self.lib.manager.connect.side_effect = lambda *_: nullcontext(object())
        self.lib.manager.admit.side_effect = lambda *_: nullcontext()
        version = self.lib.models(self.pid, self.cid)["version"]
        self.lib.choose(self.pid, self.cid, version, TARGET_MODEL)
        options = {"mode":"solo", "effort":"default"}
        self.lib.set_options(self.pid, self.cid, version, TARGET_MODEL, options)
        systems = []
        def answer(owner, body, model, send, *args, **kwargs):
            send(lambda: None)
            systems.append(body["system"])
            return "fixture reply"
        def stream(*args, **kwargs):
            return "end_turn", [{"type": "text", "text": answer(*args, **kwargs)}]
        with patch("workbench.jobs.process_key", return_value=(42, 3)), \
                patch("workbench.wire.published", return_value=(model,)), \
                patch("workbench.wire.streaming", side_effect=stream), \
                patch("workbench.wire.answer", side_effect=answer):
            if home:
                import local_home
                result = local_home.start(self.lib, self.pid, self.lib.draft_models()["version"], TARGET_MODEL,
                                          intent, prompt, None, [], options)
                self.cid = result["id"]
            else:
                result = self.lib.send_turn(self.pid, self.cid, version, TARGET_MODEL, intent, prompt, options, [])
        self.assertEqual(result["status"], "done")
        return systems[0]

    def test_wire_matches_preview_and_records_all_duplicate_paths_only_once(self):
        self.lib.save_agent_file("absent", "HOST_039")
        self.lib.save_project_instructions(self.pid, "absent", "RULE_042\nLINE_2")
        (self.path / "AGENTS.md").write_bytes(b"\xef\xbb\xbfRULE_042\r\nLINE_2\r\n")
        (self.path / "SCIAuto.md").write_bytes(b"SECOND_034")
        stamp = self.lib.chat_instructions(self.pid, self.cid)["version"]
        self.lib.save_chat_instructions(self.pid, self.cid, stamp, "CHAT_025")
        preview = self.inspect()
        system = self.send()
        for marker in ("HOST_039", "RULE_042", "SECOND_034", "CHAT_025"):
            self.assertEqual(system.count(marker), 1, marker)
            self.assertEqual(preview["rendered"].count(marker), 1, marker)
        self.assertIn(preview["rendered"], system)
        self.assertLess(system.index("SECOND_034"), system.index("CHAT_025"))
        hits = preview["hits"]
        self.assertEqual(hits, self.inspect()["sentHits"])
        self.assertEqual(len(hits), 4)
        paths = {item["path"] for hit in hits for item in [hit, *hit.get("duplicates", [])]}
        self.assertEqual(paths, {"host", "AGENTS.md", "SCIAuto.md", ".sciauto/AGENTS.md", "chat"})

    def test_fallback_root_not_repeated_when_control_file_is_absent(self):
        (self.path / "SCIAuto.md").write_bytes(b"ROOT_ONLY_038")
        self.assertEqual(self.send().count("ROOT_ONLY_038"), 1)

    def test_latest_turn_without_rules_does_not_inherit_previous_receipt(self):
        saved = self.lib.save_project_instructions(self.pid, "absent", "FIRST_ONLY_037")
        self.send()
        self.assertEqual(len(self.inspect()["sentHits"]), 1)
        self.lib.save_project_instructions(self.pid, saved["version"], "")
        self.assertNotIn("FIRST_ONLY_037", self.send("8"*32))
        self.assertEqual(self.inspect()["sentHits"], [])

    def test_shared_body_uses_highest_priority_scope_and_retains_duplicate_sources(self):
        self.lib.save_agent_file("absent", "SHARED_023")
        self.lib.save_project_instructions(self.pid, "absent", "SHARED_023")
        stamp = self.lib.chat_instructions(self.pid, self.cid)["version"]
        self.lib.save_chat_instructions(self.pid, self.cid, stamp, "SHARED_023")
        self.assertEqual(self.send().count("SHARED_023"), 1)
        hit, = self.inspect()["sentHits"]
        self.assertEqual(hit["path"], "chat")
        self.assertEqual([s["path"] for s in hit["duplicates"]], ["host", ".sciauto/AGENTS.md"])

    def test_blind_rules_and_external_candidates_never_reach_preview_or_model(self):
        folder = self.path / "sub"
        folder.mkdir()
        (folder / "a.csv").write_bytes(b"data")
        (folder / "AGENTS.md").write_bytes(b"BLIND_SUB_082")
        (self.path / "AGENTS.md").write_bytes(b"BLIND_ROOT_034")
        with patch("workbench.hooks._list_blind_locks_readonly", return_value=["sub/AGENTS.md", "AGENTS.md"]):
            result = self.lib.lab_resources(self.pid, "r12-rules-inspect",
                                            {"chat":self.cid, "targetPaths":["sub/a.csv"]})
            system = self.send(prompt="review @file:sub/a.csv")
            self.assertNotIn("BLIND_", str(result))
            self.assertNotIn("BLIND_", system)

    def test_mention_only_uses_verified_member_for_rules_on_home_and_follow_up(self):
        folder = self.path / "sub"
        folder.mkdir()
        (folder / "a.csv").write_bytes(b"data")
        (folder / "AGENTS.md").write_bytes(b"SUB_CONTRACT_082")
        rules = self.path / ".sciauto/rules"
        rules.mkdir(exist_ok=True)
        (rules / "csv.md").write_bytes(b"---\ntrigger: glob\nglobs: [sub/*.csv]\n---\nCSV_POLICY_036")
        for home, intent in ((True,"a"*32), (False,"b"*32)):
            with self.subTest(home=home):
                system = self.send(intent, prompt="review @file:sub/a.csv", home=home)
                result = self.lib.lab_resources(self.pid, "r12-rules-inspect",
                                                {"chat":self.cid,"targetPaths":["sub/a.csv"]})
                for marker in ("SUB_CONTRACT_082", "CSV_POLICY_036"):
                    self.assertEqual(result["rendered"].count(marker), 1)
                    self.assertEqual(system.count(marker), 1)
                self.assertEqual(result["sentHits"], result["hits"])


class RuleAssets(TestCase):
    def test_both_builders_link_the_two_editor_exports(self):
        import legacy_assets
        import local_assets

        legacy = {}
        legacy_assets.add_rule_editor(legacy)
        modules = local_assets._open_modules()
        sources = ("ui/live-execution-hud.js", "open_shell/store/rule-editor.js",
                   "open_shell/workspaces/settings-suite.js")
        shell = {modules[source]: local_assets._compile_open_module(source, modules).decode()
                 for source in sources}
        for files, editor, consumers in (
            (legacy, "sciauto-rule-editor.js", ["sciauto-live-execution-hud.js"]),
            (shell, modules[sources[1]], [modules[sources[0]], modules[sources[2]]]),
        ):
            for name in consumers:
                self.assertIn(f'"./{editor}"', files[name])
            for symbol in ("rulePanelKey", "ruleSource", "useRules"):
                self.assertIn(f"export function {symbol}", files[editor])
            self.assertIn('"./sciauto-jsx-runtime.js"', files[editor])
