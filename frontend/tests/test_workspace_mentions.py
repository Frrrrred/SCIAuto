"""Offline end-to-end tests from the R16 lookup payload to the prepared prompt."""
from contextlib import nullcontext
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import quote

import local_home
import local_lab_r16
from workbench import interactive_controls


class WorkspaceMentions(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.project = SimpleNamespace(path=self.root)

    def write(self, rel, body):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        return path

    def hits(self, kind, query):
        return local_lab_r16._r16_mentions(self.root, None, "", {"scope": kind, "query": query})["items"]

    def pick(self, kind, name):
        hit = next(i for i in self.hits(kind, name) if i["path"] == name)
        self.assertEqual(hit["label"], f"@{kind}:{name}")
        self.assertIn("mentionToken", hit)
        self.assertIn(hit["version"], hit["mentionToken"])
        self.assertNotRegex(hit["mentionToken"], r"[\s,，。；;)\]]")
        return hit["mentionToken"]

    def prompt(self, text):
        return local_home.prepare_turn(self.project, None, b"test", text, None, [])[1]

    def test_selected_file_folder_and_shorter_sibling_are_distinct(self):
        folder = "观察 数据，A；[2]"
        name = f"{folder}/结果 (A),50%#2@turn-1.csv"
        self.write("观察", "wrong")
        self.write(name, "desired content")
        self.write(f"{folder}/结果", "wrong")
        file_token = self.pick("file", name)
        folder_token = self.pick("folder", folder)
        prompt = self.prompt(f"核对 {file_token}，并查看 {folder_token}。")
        self.assertIn("【引用文件 " + name + "】\ndesired content", prompt)
        self.assertIn("【引用目录 " + folder + "】", prompt)
        self.assertNotIn("wrong", prompt)
        self.assertIn("wrong", self.prompt(self.pick("file", "观察") + " 数据，A；[2]"))

    def test_ambiguous_legacy_tokens_never_use_prefix_or_wrong_percent_decoding(self):
        self.write("结果", "wrong prefix")
        self.write("结果 A.csv", "content with space")
        self.write("结果%20A.csv", "literal percent")
        self.write("结果，第二组.csv", "content with punctuation")
        self.write("目录/part", "a")
        self.write("目录 A/part", "b")
        for token in ("@file:结果 A.csv", "@file:结果，第二组.csv", "@file:结果%20A.csv", "@folder:目录 A"):
            with self.subTest(token=token):
                with self.assertRaisesRegex(ValueError, "重新选择"):
                    self.prompt(token)
                self.assertEqual([], interactive_controls.expand_mention_tokens(self.root, token)["blocks"])
        for name, content in (("结果 A.csv", "content with space"), ("结果%20A.csv", "literal percent")):
            self.assertIn(content, self.prompt(self.pick("file", name)))

    def test_unambiguous_old_plain_and_quoted_paths_still_expand(self):
        self.write("说明.txt", "legacy content")
        self.write("旧 数据/说明).txt", "quoted content")
        prompt = self.prompt("检查 @file:说明.txt，再结合 @file:" + quote("旧 数据/说明).txt"))
        self.assertIn("legacy content", prompt)
        self.assertIn("quoted content", prompt)

    def test_changed_content_even_if_size_and_mtime_match_fails_closed(self):
        path = self.write("data.txt", "old")
        token = self.pick("file", "data.txt")
        stamp = path.stat()
        path.write_text("new", encoding="utf-8")
        os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        with self.assertRaisesRegex(ValueError, "重新选择"):
            self.prompt(token)
        self.assertIn("new", self.prompt(self.pick("file", "data.txt")))

    def test_changed_folder_listing_and_cross_project_replay_are_rejected(self):
        self.write("目录/x", "identical")
        folder = self.pick("folder", "目录")
        file = self.pick("file", "目录/x")
        self.write("目录/y", "other")
        with self.assertRaisesRegex(ValueError, "重新选择"):
            self.prompt(folder)
        self.project.path = self.root / "other"
        self.write("other/目录/x", "identical")
        with self.assertRaisesRegex(ValueError, "重新选择"):
            self.prompt(file)

    def test_unsafe_or_protected_paths_cannot_be_selected_or_expanded(self):
        self.write("目录/x", "hidden")
        self.write(".sciauto/internal", "control data")
        with patch("workbench.hooks._list_blind_locks_readonly", return_value=["目录"]):
            self.assertEqual(self.hits("file", "目录"), [])
            self.assertEqual(self.hits("folder", "目录"), [])
            for token in ("@folder:目录", "@file:目录/x", "@file:.sciauto/internal", "@file:..%2Fbad"):
                with self.subTest(token=token), self.assertRaises((ValueError, PermissionError)):
                    self.prompt(token)
        with self.assertRaises((ValueError, PermissionError)):
            self.prompt("@folder:/目录")

    def test_preview_truncation_is_explicit_and_binary_is_not_silently_replaced(self):
        self.write("long.txt", "中" * 12000 + "tail")
        self.assertIn("节选", self.prompt(self.pick("file", "long.txt")))
        (self.root / "invalid.bin").write_bytes(b"\xff\x00\x10")
        with self.assertRaisesRegex(ValueError, "重新选择|UTF-8"):
            self.prompt("@file:invalid.bin")

    def test_hidden_child_project_and_hardlinks_never_appear_in_lookup_or_listing(self):
        self.write("组/可见.txt", "public")
        self.write("组/.env", "secret")
        self.write("组/子工程/.sciauto/marker", "control")
        self.write("组/子工程/记录.txt", "private")
        self.write("组/隐藏.txt", "locked")
        linked = self.write("组/共享.txt", "linked")
        os.link(linked, linked.with_name("关联.txt"))
        with patch("workbench.hooks._list_blind_locks_readonly", return_value=["组/隐藏.txt"]):
            self.assertEqual([i["value"] for i in self.hits("file", "组")], ["组/可见.txt"])
            self.assertEqual([i["value"] for i in self.hits("folder", "组")], ["组"])
            listing = self.prompt(self.pick("folder", "组"))
            self.assertIn("可见.txt", listing)
            for name in (".env", "子工程", "隐藏.txt", "共享.txt", "关联.txt"):
                self.assertNotIn(name, listing)
            for token in ("@file:组/.env", "@file:组/子工程/记录.txt", "@folder:组/子工程", "@file:组/共享.txt"):
                with self.subTest(token=token), self.assertRaisesRegex(ValueError, "重新选择"):
                    self.prompt(token)

    def test_cached_candidates_are_not_authority_and_renamed_file_does_not_rebind(self):
        first = self.write("old.txt", "content")
        original = self.pick("file", "old.txt")
        with patch("workbench.hooks._list_blind_locks_readonly", return_value=["old.txt"]):
            self.assertEqual(self.hits("file", "old.txt"), [])
            with self.assertRaisesRegex(ValueError, "重新选择"):
                self.prompt(original)
        first.rename(first.with_name("renamed.txt"))
        self.write("old.txt", "content")
        with self.assertRaisesRegex(ValueError, "重新选择"):
            self.prompt(original)

    def test_version_in_prompt_survives_edit_after_submission_and_side_chat_rejects_stale(self):
        self.write("观测.txt", "first content")
        token = self.pick("file", "观测.txt")
        prepared = self.prompt(token)
        self.write("观测.txt", "second content")
        self.assertIn("first content", prepared)
        self.assertIn("【引用版本 " + token.rsplit("#", 1)[1] + "】", prepared)
        with self.assertRaisesRegex(ValueError, "重新选择"):
            interactive_controls.run_side_chat(workspace_path=self.root, chat_id="fake", question=token,
                                               requester=lambda *_: self.fail("stale input reached requester"))

    def test_context_file_is_subject_to_the_same_hidden_and_nested_project_policy(self):
        self.write(".env", "private")
        self.write("child/.sciauto/info", "control")
        self.write("child/hidden.txt", "private")
        for path in (".env", "child/hidden.txt"):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "重新选择"):
                interactive_controls.run_side_chat(workspace_path=self.root, chat_id="fake", question="explain",
                                                   context_file=path, requester=lambda *_: self.fail("context leaked"))

    def test_changed_directory_and_invalid_token_cannot_fall_back_to_another_reference(self):
        self.write("测量/原始数据", "first")
        self.write("测量/新数据", "second")
        token = self.pick("file", "测量/原始数据")
        for bad in (token.replace("原始数据", "新数据"), token[:-2], token.replace("file:", "folder:")):
            with self.subTest(token=bad), self.assertRaisesRegex(ValueError, "重新选择"):
                self.prompt(bad)

    def test_unrepresentable_leading_space_is_not_redirected_to_a_different_member(self):
        self.write("data.txt", "short")
        self.write(" data.txt", "different")
        for hit in self.hits("file", "data.txt"):
            self.assertEqual(hit["label"], "@file:" + hit["path"])
        with self.assertRaisesRegex(ValueError, "重新选择"):
            self.prompt("@file:%20data.txt")

    def test_directory_entries_with_commas_are_individually_delimited(self):
        self.write("组/A, B", "one")
        self.write("组/C", "two")
        self.assertIn('["A, B", "C"]', self.prompt(self.pick("folder", "组")))

    def test_folder_limit_is_explicit_and_new_visible_items_invalidate_previous_listing(self):
        for index in range(81):
            self.write(f"目录/file-{index:02}.txt", "a")
        token = self.pick("folder", "目录")
        listing = self.prompt(token)
        self.assertIn("节选前 80 项", listing)
        self.assertIn("file-79", listing)
        self.assertNotIn("file-80", listing)
        expanded = interactive_controls.expand_mention_tokens(self.root, token, strict=True)
        self.assertEqual(expanded["mentionedPaths"], ["目录", *[f"目录/file-{n:02}.txt" for n in range(80)]])
        self.assertEqual(expanded["mentionedFiles"], [])
        self.write("目录/added.txt", "a")
        with self.assertRaisesRegex(ValueError, "重新选择"):
            self.prompt(token)

    def test_mentioned_paths_are_unique_and_match_exactly_the_visible_context(self):
        from workbench import workspace_mentions

        self.write("组/测量, 50%.txt", "first")
        self.write("组/子目录/private.txt", "not included")
        self.write("组/.secret", "hidden")
        self.write("组/blinded", "protected")
        with patch("workbench.hooks._list_blind_locks_readonly", return_value=["组/blinded"]):
            text = self.pick("file", "组/测量, 50%.txt") + " " + self.pick("folder", "组")
            context = interactive_controls.expand_mention_tokens(self.root, text, strict=True)
        self.assertEqual(context["mentionedFiles"], ["组/测量, 50%.txt"])
        self.assertEqual(context["mentionedPaths"], ["组/测量, 50%.txt", "组", "组/子目录"])
        self.assertEqual(interactive_controls.expand_mention_tokens(self.root, "plain")["mentionedPaths"], [])
        with patch("workbench.hooks._list_blind_locks_readonly", return_value=["组/子目录/private.txt"]):
            workspace_mentions.check_paths(self.root, context["mentionedPaths"])
        with patch("workbench.hooks._list_blind_locks_readonly", return_value=["组/子目录"]):
            with self.assertRaises(PermissionError):
                workspace_mentions.check_paths(self.root, context["mentionedPaths"])

    def test_unreadable_top_hits_do_not_hide_the_next_readable_match(self):
        for index in range(8):
            (self.root / f"data-{index}.bin").write_bytes(b"\x00")
        self.write("data-8.txt", "visible")
        result = interactive_controls.search_fuzzy_mentions(self.root, kind="file", query="data-", limit=8)
        self.assertEqual([item["value"] for item in result["items"]], ["data-8.txt"])

    def test_legacy_history_cannot_disguise_a_literal_version_suffix_or_a_percent_escape(self):
        from workbench import workspace_mentions

        raw = "组/data#v1-" + "a" * 24
        for draft, locked in (("@file:" + raw, raw), ("@file:" + raw, "组/data"),
                              ("@file:组%2F数据", "组/数据"), ("@file:组%2F数据", "组%2F数据")):
            refs = list(workspace_mentions.historical_refs(draft))
            with self.subTest(draft=draft, lock=locked), \
                    patch("workbench.hooks._list_blind_locks_readonly", return_value=[locked]), \
                    self.assertRaises(PermissionError):
                workspace_mentions.check_history(self.root, refs)


class QueuedWorkspaceMentions(TestCase):
    def setUp(self):
        from frontend.tests.test_home_editor import HomeEditorTests

        fixture = self.fixture = HomeEditorTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.lib, self.pid = fixture.library, fixture.key
        self.options = {"mode": "solo", "effort": "default"}
        self.path = fixture.member.parent / "组"
        self.path.mkdir()
        (self.path / "a.txt").write_text("private", encoding="utf-8")
        manager = self.lib.manager
        manager.connect.side_effect = lambda *_: nullcontext(object())
        manager.admit.side_effect = lambda *_: nullcontext()
        self.dispatched, self.reached = [], []
        self.locks = []
        self.enterContext(patch("workbench.jobs.process_key", return_value=(42, 3)))
        self.enterContext(patch("local_panel_model.process_key", return_value=(42, 3)))
        self.enterContext(patch("workbench.wire.published", return_value=manager.catalogue.return_value.items))
        self.enterContext(patch("workbench.wire.streaming", side_effect=self.stream))
        self.enterContext(patch("workbench.wire.answer", side_effect=self.answer))
        self.enterContext(patch("workbench.memory_dreamer.schedule_post_turn_dream"))

    def answer(self, owner, body, selected, send, *args, **kwargs):
        self.reached.append(True)
        with patch("workbench.hooks._list_blind_locks_readonly", return_value=self.locks):
            send(lambda: self.dispatched.append(body["messages"]))
        return "fixture reply @file:never-open-this.txt"

    def stream(self, *args, **kwargs):
        return "end_turn", [{"type": "text", "text": self.answer(*args, **kwargs)}]

    def home(self, token, intent):
        return self.lib.start_home_turn(self.pid, self.fixture.version, "fixture", intent,
                                        token, None, [], self.options)

    def test_blind_lock_acquired_at_wire_boundary_aborts_file_folder_and_listed_member(self):
        for index, (token, lock) in enumerate((("@file:组/a.txt", "组/a.txt"), ("@folder:组", "组"),
                                                ("@folder:组", "组/a.txt"), ("@folder:组", "组/other.txt"))):
            with self.subTest(token=token, lock=lock):
                self.locks = [lock]
                self.dispatched.clear()
                status = self.home(token, str(index + 1) * 32)["status"]
                self.assertEqual(len(self.reached), index + 1)
                allowed = lock == "组/other.txt"
                self.assertEqual(len(self.dispatched), int(allowed))
                self.assertEqual(status, "done" if allowed else "stopped")

    def test_side_chat_rechecks_file_directory_members_and_focus_at_dispatch(self):
        self.locks = ["组/a.txt"]
        for question, focus in (("@file:组/a.txt", ""), ("@folder:组", ""), ("explain", "组/a.txt")):
            with self.subTest(question=question, focus=focus), self.assertRaises(PermissionError):
                self.lib.lab_resources(self.pid, "r16-side-chat",
                                       dict(question=question, contextFile=focus, model="fixture"))
        self.assertEqual(len(self.reached), 3)
        self.assertEqual(self.dispatched, [])

    def test_historical_replay_rechecks_only_selected_user_references_without_reopening(self):
        selected = self.lib.lab_resources(self.pid, "r16-mentions", dict(scope="file", query="组/a.txt"))
        pinned = selected["items"][0]["mentionToken"]
        first = self.home(pinned, "1"*32)["id"]
        folder = self.home("@folder:组", "2"*32)["id"]
        other = self.home("plain", "3"*32)["id"]
        self.locks = ["组/a.txt", "never-open-this.txt"]
        (self.path / "a.txt").unlink()
        self.dispatched.clear()
        for index, chat in enumerate((first, folder, other)):
            version = self.lib.models(self.pid, chat)["version"]
            result = self.lib.send_turn(self.pid, chat, version, "fixture", str(index + 4)*32,
                                        "continue", self.options, [])
            self.assertEqual(result["status"], "done" if chat == other else "stopped")
        self.assertEqual(len(self.dispatched), 1)
        self.locks = []
        version = self.lib.models(self.pid, first)["version"]
        result = self.lib.send_turn(self.pid, first, version, "fixture", "7"*32, "again", self.options, [])
        self.assertEqual(result["status"], "done")
        self.assertIn("private", str(self.dispatched[-1]))

    def test_stale_selection_never_queues_and_accepted_context_survives_later_edits(self):
        fixture = self.fixture
        library, project = fixture.library, fixture.key
        path = fixture.member.with_name("观测 50% (A).txt")
        path.write_text("version one", encoding="utf-8")

        def select():
            result = library.lab_resources(project, "r16-mentions", {"scope": "file", "query": "观测"})
            return next(i["mentionToken"] for i in result["items"] if i["path"] == path.name)

        answer = ("end_turn", [{"type": "text", "text": "fixture answer"}])
        with patch("workbench.jobs.Jobs._request", return_value=answer) as request:
            stale = select()
            path.write_text("version two", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "重新选择"):
                fixture.start("1" * 32, stale)
            request.assert_not_called()
            self.assertFalse(library.open(project)["chats"])
            self.assertEqual(library.home_status(project, "1" * 32), {})

            current = select()
            options = {"mode": "solo", "effort": "default"}
            with local_home.prepared(library, project, fixture.version, "fixture", "2" * 32,
                                     current, None, [], options) as (receipt, execute):
                self.assertEqual(receipt["status"], "queued")
                path.write_text("version three", encoding="utf-8")
                self.assertEqual(execute(), "done")
            request.assert_called_once()
            prompt = request.call_args.args[0].prompt
            self.assertIn("version two", prompt)
            self.assertNotIn("version three", prompt)
            message = library.conversation(project, receipt["id"])["messages"][0]
            self.assertEqual(message["content"], current)
