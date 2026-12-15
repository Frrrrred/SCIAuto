"""Receipt-bound, per-turn PDF page selection through the native Official adapter."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import local_home
import local_official_inputs as inputs
import local_turns
from frontend.tests import test_official_inputs as fixture
from workbench import turn_decisions


def manuscript(count=6, empty=()):
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter()
    for number in range(1, count + 1):
        if number in empty:
            writer.add_blank_page(width=220, height=200)
        else:
            reader = PdfReader(BytesIO(fixture.paper(f"FOCUS_{number}_SOURCE")))
            writer.add_page(reader.pages[0])
    data = BytesIO()
    writer.write(data)
    return data.getvalue()


class PaperFocus(TestCase):
    def setUp(self):
        self.f = fixture.OfficialAttachments()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.raw = manuscript()
        self.item = self.f.stage("paper.pdf", self.raw)
        self.version = self.f.lib.draft_models()["version"]
        self.options = {"mode": "research", "effort": "default"}

    def home(self, text, files=None, *, model=fixture.OFFICIAL, options=None):
        return self.f.lib.start_home_turn(self.f.pid, self.version, model, uuid4().hex, text, None,
                                          [self.item] if files is None else files, options or self.options)

    def outgoing(self):
        return "".join(b["text"] for b in self.f.blocks() if b.get("type") == "text")

    def test_home_sends_only_requested_page_text_then_can_read_other_pages_with_same_receipt(self):
        from pypdf import PageObject
        original, reads = PageObject.extract_text, []

        def record(page, *args, **kwargs):
            value = original(page, *args, **kwargs)
            reads.append(value)
            return value

        text = "核对论文 @pages:4-6,2,4 的单位"
        with patch("local_home._extract_pdf_preview", side_effect=AssertionError("unexpected first-page preview")), \
                patch.object(PageObject, "extract_text", record):
            result = self.home(text)
        self.assertEqual([s.strip() for s in reads], [f"FOCUS_{i}_SOURCE-1" for i in (2, 4, 5, 6)])
        self.assertEqual(result["status"], "done")
        first = self.outgoing()
        self.assertIn(text, first)
        self.assertIn("paper.pdf", first)
        self.assertIn(sha256(self.raw).hexdigest(), first)
        self.assertIn("共 6 页", first)
        self.assertIn("未读页码 1,3", first)
        self.assertNotIn("正文已截断", first)
        for n in range(1, 7):
            self.assertEqual(first.count(f"FOCUS_{n}_SOURCE"), int(n in (2, 4, 5, 6)))
        follow = self.f.lib.send_turn(self.f.pid, result["id"], self.version, fixture.OFFICIAL,
                                      uuid4().hex, "@pages:3 核对附表", self.options, [self.item])
        self.assertEqual(follow["status"], "done")
        second = self.outgoing()
        self.assertIn("FOCUS_3_SOURCE", second)
        self.assertIn("未读页码 1-2,4-6", second)
        self.assertEqual(second.count("FOCUS_"), 1)
        chat = self.f.lib.conversation(self.f.pid, result["id"])
        self.assertNotIn("FOCUS_", json.dumps(chat))
        self.assertEqual(chat["messages"][0]["content"], text)

    def test_boundary_and_duplicate_handling(self):
        self.assertEqual(inputs.page_selection("@pages:2,4-6 核实"), (2, 4, 5, 6))
        self.assertEqual(inputs.page_selection("对比 @pages:4，2-4。"), (2, 3, 4))
        self.assertEqual(inputs.page_selection("只读@pages:2"), (2,))
        self.assertEqual(inputs.page_selection("只读：@pages：2，5"), (2, 5))
        with self.assertRaises(ValueError):
            inputs.page_selection("只读@pages:3-2。")
        for text in ("普通草稿", "demo@pages:2", "示例代码 \x60@pages:2\x60"):
            self.assertIsNone(inputs.page_selection(text))
        for spec in ("", "0", "3-1", "abc", "-2", "1--4", "1, 2", "1-999999999", "1.2",
                     "1-101", "2 @pages:3", "2 - 3", "2 4-6"):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                inputs.page_selection("@pages:" + spec)
        self.assertEqual(len(inputs.page_selection("@pages:1-100")), 100)
        with self.assertRaises(ValueError):
            inputs.page_selection("@pages=2-4")

    def test_page_focus_rejects_disguised_second_pdf_and_wrong_reader_bytes(self):
        disguised = self.f.stage("appendix.bin", self.raw)
        for extra in (disguised, dict(disguised, kind="text")):
            with self.assertRaisesRegex(ValueError, "PDF"):
                self.home("@pages:2", [self.item, extra])
        with self.f.lib.selected(self.f.pid) as (project, _, _):
            with self.assertRaises(PermissionError):
                inputs.official_blocks([self.item], lambda _: manuscript(3), root=project.path, pages=(2,))
        self.f.answer.assert_not_called()

    def test_official_can_focus_beyond_default_first_hundred_pages(self):
        item = self.f.stage("long.PDF", manuscript(102))
        self.home("@pages:102", [item])
        body = self.outgoing()
        self.assertIn("FOCUS_102_SOURCE", body)
        self.assertIn("第 102 页", body)
        self.assertIn("未读页码 1-101", body)
        self.assertEqual(body.count("FOCUS_"), 1)

    def test_bad_range_ambiguous_target_unavailable_channel_and_empty_pages_never_fall_back(self):
        for spec, files, pattern in [
            ("@pages:7", [self.item], "6 页"),
            ("@pages:1", [], "PDF"),
            ("@pages:2", [self.item, self.f.stage("second.pdf", self.raw)], "一份"),
            ("@pages:1", [dict(name="fake.pdf", text="FOCUS")], "回执|暂存"),
            ("@pages:1,3", [self.f.stage("scan.pdf", manuscript(empty=(3,)))], "OCR|扫描"),
        ]:
            with self.subTest(spec=spec), self.assertRaisesRegex(ValueError, pattern):
                self.home(spec, files)
        with patch("local_home.staged_bytes", side_effect=AssertionError("no access for unsupported route")):
            with self.assertRaisesRegex(ValueError, "Official"):
                self.home("@pages:1", model="fixture")
        with patch.object(inputs, "MAX_CHARS", 12), self.assertRaisesRegex(ValueError, "分批|缩小"):
            self.home("@pages:2-4")
        self.f.answer.assert_not_called()

    def test_mismatched_receipt_locked_file_and_modified_bytes_fail_before_dispatch(self):
        altered = dict(self.item, stagedReceipt="0"*48)
        with self.assertRaises(PermissionError):
            self.home("@pages:1", [altered])
        with patch("workbench.hooks._list_blind_locks_readonly", return_value=[self.item["stagedPath"]]):
            with self.assertRaises(PermissionError):
                self.home("@pages:1")
        with self.f.lib.selected(self.f.pid) as (project, _, _):
            (Path(project.path) / self.item["stagedPath"]).write_bytes(manuscript(4))
        with self.assertRaises(PermissionError):
            self.home("@pages:1")
        self.f.answer.assert_not_called()

    def test_goal_does_not_silently_read_a_whole_paper(self):
        import local_goals
        with patch("local_goals._choose_goal_inputs", side_effect=AssertionError("unexpected goal read")):
            with self.assertRaisesRegex(ValueError, "/goal"):
                self.home("/goal @pages:2 summarize")
        with self.assertRaisesRegex(ValueError, "/goal"):
            local_goals._planner_inputs({}, {"objective":"@pages:2", "stagedInputs":{}}, None, None)
        self.f.answer.assert_not_called()

    def test_ordinary_paper_and_quoted_decision_do_not_activate_a_page_command(self):
        quoted = {"name":"review.md", "text":"@pages:99"}
        result = self.home("检查全部", [quoted, self.item], options=dict(self.options, mode="plan"))
        self.assertIn("FOCUS_1_SOURCE", self.outgoing())
        self.assertIn("FOCUS_6_SOURCE", self.outgoing())
        with self.f.lib.selected(self.f.pid) as (project, lease, _), project.transaction() as db:
            decision = turn_decisions.decision_reference(
                turn_decisions.current(db, lease, result["id"], fixture.OFFICIAL))
        sent = local_turns.send(self.f.lib, self.f.pid, result["id"], self.version, fixture.OFFICIAL,
                                uuid4().hex, "批准。引文 @pages:99", dict(self.options, mode="plan"), [],
                                decision=decision)
        self.assertEqual(sent["status"], "done")
