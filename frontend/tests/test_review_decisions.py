"""Regression contracts through the same local Library routes as the UI."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import uuid4

from local_backend import Library


class ReviewDecisions(TestCase):
    def setUp(self):
        self.lib = Library(Path(self.enterContext(TemporaryDirectory())), [])
        project = self.lib.create("Project")
        self.pid = project["id"]
        self.chat = self.lib.new_chat(self.pid)["id"]
        self.root = Path(project["workdir"])

    def request(self, op, **args):
        return self.lib.lab_resources(self.pid, op, {"chat": self.chat, **args})

    def stage(self, name="paper.md"):
        path = self.root / name
        before = "".join(f"item {i}\r\n" for i in range(30)).encode()
        path.write_bytes(before)
        item = next(r for r in self.lib.members(self.pid, "")["items"] if r["name"] == name)
        base = self.lib.edit_source(self.pid, self.chat, item)["sha"]
        proposal = before.decode().replace("item 1\r", "A\r").replace("item 26", "B")
        event = self.lib.edit_stage(self.pid, self.chat, item, base, proposal, uuid4().hex)["id"]
        page = self.request("r12-hunk-diff", event=event, page=0)
        self.assertEqual(page["count"], 2)
        self.assertEqual(page["next"], [1, 0, 0])
        return path, before, dict(event=event, baseSha=page["baseSha"], proposedSha=page["proposedSha"])

    def test_invalid_or_ambiguous_decisions_never_write_or_finish(self):
        bad = [dict(excludedRanges=""), dict(excludedRanges={}), dict(excludedRanges=None),
               dict(excludedRanges=[], finishReview="false"), {}, dict(acceptedHunkIds=False),
               dict(acceptedHunkIds=[], excludedRanges=[]), dict(excludedRanges=[[False, 1]]),
               dict(acceptedHunkIds=[], proposedSha="stale")]
        for i, change in enumerate(bad):
            with self.subTest(change=change):
                path, before, args = self.stage(f"note{i}.md")
                with self.assertRaises(ValueError):
                    self.request("r12-hunk-apply", **{**args, "finishReview":True, **change})
                self.assertEqual(path.read_bytes(), before)
                self.assertEqual(self.request("r12-hunk-diff", event=args["event"], page=0)["count"], 2)

    def test_reject_all_includes_pages_not_yet_requested(self):
        path, before, args = self.stage()
        result = self.request("r12-hunk-apply", **args, excludedRanges=[[0,1]], finishReview=True)
        self.assertEqual(result["status"], "done")
        self.assertEqual(path.read_bytes(), before)
        for page in (0,1):
            detail = self.request("r12-hunk-diff", event=args["event"], page=page)
            self.assertEqual(detail["proposedSha"], args["proposedSha"])
            self.assertIs(detail["hunks"][0]["accepted"], False)

    def test_stale_page_or_external_edit_cannot_replace_disk_content(self):
        path, _, args = self.stage()
        for field in ("page","row","column"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.request("r12-hunk-diff", **{"event":args["event"],"page":0,field:False})
        path.write_bytes(b"later edit")
        from local_edit_conflict import ChangedFile
        with self.assertRaises(ChangedFile):
            self.request("r12-hunk-apply", **args, excludedRanges=[[1,1]], finishReview=True)
        self.assertEqual(path.read_bytes(), b"later edit")

    def blind(self, mode, **args):
        return self.request("r18-front", action="integrity-audit", mode="blind-"+mode, **args)

    def test_same_payload_is_idempotent_and_different_prediction_cannot_replace_it(self):
        original = dict(commitmentId="模型_A-1", payload={"score":0,"name":"A"})
        first = self.blind("commit", **original)
        again = self.blind("commit", commitmentId="模型_A-1", payload={"name":"A","score":0})
        self.assertEqual(first, again)
        with self.assertRaises(ValueError):
            self.blind("commit", commitmentId="模型_A-1", prediction="rewritten")
        self.assertTrue(self.blind("verify", **original)["verified"])
        self.assertFalse(self.blind("verify", commitmentId="模型_A-1", prediction="wrong")["verified"])

    def test_concurrent_claims_have_exactly_one_winner(self):
        from workbench.integrity_gates import commit_blind_prediction
        def write(n):
            try:
                commit_blind_prediction(self.root, commitment_id="study", prediction_payload={"n":n})
            except ValueError:
                return None
            return n
        with ThreadPoolExecutor(max_workers=4) as workers:
            winners = [n for n in workers.map(write, range(8)) if n is not None]
        self.assertEqual(len(winners), 1)
        self.assertTrue(self.blind("verify", commitmentId="study", payload={"n":winners[0]})["verified"])

    def test_bad_prediction_or_ambiguous_id_never_generates_a_record(self):
        for fields in [dict(prediction="x"), dict(commitmentId="x",prediction=" "),
                       dict(commitmentId="x",payload=[]), dict(commitmentId="x",payload={}),
                       dict(commitmentId="x",payload={"prediction":""}), dict(commitmentId="a/b",prediction="x"),
                       dict(commitmentId="x",payload={"a":1},prediction="y")]:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.blind("commit", **fields)
        self.assertEqual(list((self.root/".sciauto"/"blind_commitments").glob("*.json")), [])

    def test_corrupt_commitment_is_never_replaced_or_shown_as_a_mismatch(self):
        self.blind("commit",commitmentId="study",prediction="A")
        p = self.root/".sciauto"/"blind_commitments"/"study.json"
        p.write_bytes(b'{"commitmentId":"other"}')
        for op in ("verify","commit"):
            with self.subTest(op=op), self.assertRaises(ValueError):
                self.blind(op,commitmentId="study",prediction="A")
        self.assertEqual(p.read_bytes(), b'{"commitmentId":"other"}')
