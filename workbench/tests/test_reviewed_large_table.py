"""Approval is bound to every byte of a table, including records far below its preview."""
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workbench import experiment_io, provenance, reviewed_tables as tables, tool_permissions as policy


class ReviewedLargeTable(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.path = self.root / "观测 数据.csv"

    def inspect(self, review, path=None):
        return review.inspect(self.root, path or self.path, lambda root: (p.name for p in root.iterdir()),
                              policy._NUMERIC_RECORD)

    def write(self, data):
        self.path.write_bytes(data)
        return tables.ReviewedTables({self.path.name: sha256(data).hexdigest()})

    def decision(self, data, **options):
        defaults = dict(workspace_path=self.root, tool_name="sciauto_run_python",
                        args=dict(code=f"open({self.path.name!r})", checkpoint_id="read"),
                        consent_source="human_named", named_targets={"sciauto_run_python"},
                        reviewed_digests=self.write(data).digests)
        with patch.object(policy, "MAX_INSPECTED_SCRIPT_BYTES", 8):
            return policy.evaluate_permission_cascade(**(defaults | options))["decision"]

    def test_actual_large_file_is_reviewed_once_with_bounded_reads(self):
        block = (b"-7.3,+" + b"4"*120 + b"\r\n")*512
        digest = sha256()
        with self.path.open("wb") as dst:
            for chunk in [b"sample,value\r\n"] + [block]*65:
                dst.write(chunk)
                digest.update(chunk)
        self.assertGreater(self.path.stat().st_size, policy.MAX_INSPECTED_SCRIPT_BYTES)
        original_open = tables.member_io.open_file
        opened = []

        @contextmanager
        def bounded(*args):
            with original_open(*args) as source:
                opened.append(source)
                def limited(method):
                    def read(size=-1):
                        self.assertTrue(0 < size <= experiment_io.CHUNK_BYTES)
                        return method(size)
                    return read
                with patch.object(source, "read", limited(source.read)), \
                        patch.object(source, "readline", limited(source.readline)):
                    yield source

        review = tables.ReviewedTables({self.path.name: digest.hexdigest()})
        with patch.object(tables.member_io, "open_file", bounded):
            for _ in range(2):
                source = policy._collect_subprocess_source_text(
                    {"code":f"open({self.path.name!r})"}, workspace_path=self.root,
                    tool_name="sciauto_run_python", reviewed_tables=review)
                self.assertIn("sample,value", source)
                self.assertNotIn(policy._FAIL_CLOSED_SENTINEL, source)
                self.assertLess(len(source), 1024)
        self.assertEqual(len(opened), 1)

    def test_header_and_script_controls_survive_numeric_compaction(self):
        body = b"1,2\n"*50
        data = b"x,y\n"+body
        self.assertEqual(self.decision(data), "allow")
        for header in (b"x,scancel", b"squeue,y", b"x,SCIAUTO_BLIND_VAULT_DIR"):
            self.assertEqual(self.decision(header+b"\n"+body), "deny")
        for changes in (dict(consent_source="none"), dict(named_targets=()), dict(reviewed_digests={}),
                        dict(reviewed_digests={self.path.name:"0"*64}),
                        dict(args={"code":f"open({self.path.name!r})"}),
                        dict(args={"code":f"open({self.path.name!r})\n# sbatch", "checkpoint_id":"read"})):
            self.assertEqual(self.decision(data, **changes), "deny")
        with patch.object(provenance.ProvenanceLedger,"list_blind_locks",return_value=["holdout.csv"]):
            self.assertEqual(self.decision(data), "deny")
        self.path = self.path.with_suffix(".py")
        self.assertEqual(self.decision(data), "deny")

    def test_numeric_budget_can_exceed_text_limit_but_is_shared_across_members(self):
        first = b"t,y\n-1,2.0\n"
        second = b"r\tv\r\n1\t+3.1"
        other = self.root / "other.tsv"
        other.write_bytes(second)
        pair = {self.path.name:sha256(first).hexdigest(),other.name:sha256(second).hexdigest()}
        self.path.write_bytes(first)
        for delta in (0,-1):
            with patch.object(tables, "MAX_BYTES", 8), \
                    patch.object(experiment_io, "MAX_INPUT_BYTES", len(first)+len(second)+delta):
                review = tables.ReviewedTables(pair)
                self.assertIn("t,y",self.inspect(review))
                self.assertIn("t,y",self.inspect(review))
                if delta:
                    with self.assertRaises(ValueError):
                        self.inspect(review,other)
                else:
                    self.assertIn("r\tv",self.inspect(review,other))

    def test_group_labels_and_exponents_need_the_original_full_text_budget(self):
        for final in (b"2,A\n",b"3,-2.1E+3\n",b"4,sbatch\n"):
            data = b"id,y\r\n"+b"1,2\r\n"*25+final
            with patch.object(tables,"MAX_BYTES",len(data)):
                self.assertEqual(self.inspect(self.write(data)),data.decode().replace("\r\n","\n"))
            with patch.object(tables,"MAX_BYTES",len(data)-1), self.assertRaises(ValueError):
                self.inspect(self.write(data))
        self.assertEqual(self.decision(data), "deny")

    def test_tail_width_encoding_member_aliases_and_digest_are_not_preview_checks(self):
        data = b"id,y\n" + b"0,1.5\n"*100
        with patch.object(tables,"MAX_BYTES",16):
            for row in (b"1,2,3",b"3\t4",b"1,",b"1,-",b"1,=3",b"1,\xff",b"1,2 # x",b"1,"+b"0"*254):
                with self.subTest(row=row), self.assertRaises(ValueError):
                    self.inspect(self.write(data+row))
            review = self.write(data)
            self.path.write_bytes(data[:-2]+b"6\n")
            with self.assertRaises(ValueError):
                self.inspect(review)
            for name,row in (("9,8",b"9,8"), ("7",b"7.1,5"), ("id,y",b"3,4")):
                (self.root / name).touch()
                with self.assertRaises(ValueError):
                    self.inspect(self.write(data+row))
            self.path = self.path.with_suffix(".tsv")
            with self.assertRaises(ValueError):
                self.inspect(self.write(b"x\ty\n"+b"1\t2\n"*10+b"6\t7.1"))

    def test_late_blind_lock_after_collection_blocks_only_reviewed_tables(self):
        locks = []
        original_check = policy._is_forbidden_batch_scancel

        def activate(*args, **kwargs):
            result = original_check(*args, **kwargs)
            locks.append("other.csv")
            return result

        with patch.object(policy, "_is_forbidden_batch_scancel", side_effect=activate), \
                patch.object(provenance.ProvenanceLedger, "list_blind_locks", side_effect=lambda: list(locks)):
            self.assertEqual(self.decision(b"x,y\n1,2\n3,4\n"), "deny")
            locks.clear()
            self.assertEqual(self.decision(b"x,y\n1,2\n3,4\n", args=dict(code="print(1)", checkpoint_id="read")),
                             "allow")

    def test_retained_data_shares_budget_and_rechecks_content_before_use(self):
        data = b"id,n\n0,B\n"
        second = self.root / "second.csv"
        second.write_bytes(data)
        self.path.write_bytes(data)
        digests = {p.name: sha256(data).hexdigest() for p in (self.path, second)}
        with patch.object(tables, "MAX_BYTES", 2*len(data)-1):
            review = tables.ReviewedTables(digests)
            self.assertEqual(self.inspect(review), data.decode())
            with self.assertRaises(ValueError):
                self.inspect(review, second)
        with self.path.open("rb") as stream, patch.object(tables.member_io, "open_file", return_value=stream):
            with patch.object(stream, "read", return_value=data.replace(b"B", b"A")), self.assertRaises(ValueError):
                self.inspect(tables.ReviewedTables(digests))

    def test_malformed_header_missing_record_and_boundary_length(self):
        for data in (b"", b"id,n\n", b"one\n1\n", b"id,id\n2,3\n", b"id,n()\n1,2\n",
                     b"x,y\n1,\t2\n", b"x,y\n1,2\n\n", b"x,y\n1," + b"4"*254):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.inspect(self.write(data))
        self.assertIn("x,y", self.inspect(self.write(b"x,y\r\n1," + b"4"*253 + b"\r\n")))
