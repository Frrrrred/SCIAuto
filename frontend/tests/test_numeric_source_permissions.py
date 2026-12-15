"""Numerical records retain their decoded text and real references in permission checks."""
import os
import re
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from workbench import tool_permissions as policy


class NumericSources(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / "records.csv"

    def inspect(self):
        scripts = []
        text = policy._collect_subprocess_source_text({"code": "open('records.csv')"},
                                                      workspace_path=self.root, script_texts_out=scripts)
        return text, scripts

    def test_no_per_row_filesystem_or_shell_probes_for_unmatched_numbers(self):
        for sep in (",", "\t"):
            data = "id" + sep + "y\n" + "".join(f"{i}{sep}-2.5e+2\n" for i in range(100, 200))
            self.source.write_text(data, encoding="utf8")
            with patch.object(policy, "_expand_shell_segments", wraps=policy._expand_shell_segments) as parse, \
                    patch.object(os.path, "lexists", wraps=os.path.lexists) as probe:
                text, scripts = self.inspect()
            self.assertIn(data, text)
            self.assertIn("199" + sep.replace("\t", " ") + "-2.5e+2", scripts)
            self.assertLess(parse.call_count, 10)
            self.assertLess(probe.call_count, 45)

    def test_grouped_observations_keep_lexer_output_and_real_references(self):
        (self.root / "0042,Arm_B,1,9").write_text("actual_record_hit",encoding="utf8")
        (self.root / "GroupA").write_text("actual_group_hit",encoding="utf8")
        (self.root / "late.txt").write_text("late_hit",encoding="utf8")
        data = "id,arm,t,y\n" + "".join(f"{i:04},Arm_B,1,9\n{i}\tGroupA\t0\t1.0\n" for i in range(180))
        data += "0019,A,1,2.4e-5\ntext,1,2,3\n12,trial/part,3\n3,4,A # comment\ncat late.txt\n"
        self.source.write_text(data, encoding="utf8")
        with patch.object(policy, "_NUMERIC_RECORD", re.compile(r"(?!)")), \
                patch.object(policy, "_NUMERIC_REF", re.compile(r"(?!)")):
            reference = self.inspect()
        with patch.object(policy, "_expand_shell_segments", wraps=policy._expand_shell_segments) as parse, \
                patch.object(os.path,"lexists",wraps=os.path.lexists) as probe:
            actual = self.inspect()
        self.assertEqual(actual, reference)
        for marker in ("actual_record_hit","actual_group_hit","late_hit"):
            self.assertIn(marker,actual[1])
        self.assertLess(parse.call_count, 20)
        self.assertLess(probe.call_count, 65)

    def test_numeric_files_dotted_modules_headers_and_late_non_numeric_lines_still_inspected(self):
        (self.root / "103,2").write_text("numeric_csv_hit", encoding="utf8")
        (self.root / "107").write_text("numeric_tsv_hit", encoding="utf8")
        (self.root / "115").mkdir()
        (self.root / "115/3,4.py").write_text("dotted_hit", encoding="utf8")
        (self.root / "id,y").write_text("header_hit", encoding="utf8")
        (self.root / "later.txt").write_text("later_hit", encoding="utf8")
        data = "id,y\n" + "".join(f"{i},2\n" for i in range(100, 200)) + "107\t6\n115.3,4\ncat later.txt\n"
        self.source.write_text(data, encoding="utf8")
        text, scripts = self.inspect()
        for hit in ("numeric_csv_hit", "numeric_tsv_hit", "dotted_hit", "header_hit", "later_hit"):
            self.assertIn(hit, scripts)
            self.assertIn(hit, text)
        self.assertNotIn(policy._FAIL_CLOSED_SENTINEL, text)

    def test_mixed_rows_match_original_lexing_and_reference_resolution(self):
        (self.root / "321").write_text("numeric_hit", encoding="utf8")
        (self.root / "last.txt").write_text("plain_hit", encoding="utf8")
        lines = ["x,y", "001,2", "321\t1.5e-4", "-1.01,2E+2", "+1,+2", "1\t2,3", "9,,3",
                 '"42",1', "1, 2", "3\t\t4", "5.,1", "NaN,4", "12\tlast.txt", "cat last.txt",
                 "1,2 # comment", "cat > last.txt", "6\\", "7,8"]
        self.source.write_text("\n".join(lines * 3), encoding="utf8")
        optimized = self.inspect()
        with patch.object(policy, "_NUMERIC_RECORD", re.compile(r"(?!)")), \
                patch.object(policy, "_NUMERIC_REF", re.compile(r"(?!)")):
            self.assertEqual(optimized, self.inspect())

    def test_directory_error_and_mid_scan_change_fail_closed(self):
        self.source.write_text("x,y\n" + "123,2\n"*40, encoding="utf8")
        def changed(root):
            (root / "123,2").write_text("new_file", encoding="utf8")
            return set()
        for failure in (OSError("directory unreadable"), changed):
            with patch.object(policy, "_numeric_ref_names", side_effect=failure):
                self.assertIn(policy._FAIL_CLOSED_SENTINEL, self.inspect()[0])

    def test_hidden_reference_can_still_block_approval(self):
        (self.root / "999,2").write_text("scancel 1234", encoding="utf8")
        self.source.write_text("x,y\n" + "123,2\n"*40 + "999,2\n", encoding="utf8")
        self.assertTrue(policy._is_forbidden_batch_scancel("sciauto_run_python", {"code": "open('records.csv')"},
                                                           workspace_path=self.root))

    def collect_large(self,data,*,expected=None):
        from hashlib import sha256
        from workbench.reviewed_tables import ReviewedTables
        self.source.write_bytes(data)
        tables=ReviewedTables({"records.csv":sha256(data if expected is None else expected).hexdigest()})
        with patch.object(policy,"MAX_INSPECTED_SCRIPT_BYTES",64):
            return policy._collect_subprocess_source_text({"code":"open('records.csv')"},
                workspace_path=self.root,tool_name="sciauto_run_python",reviewed_tables=tables)

    def test_only_confirmed_numeric_table_with_no_ambiguous_references_is_accepted(self):
        data=b"id,arm,time,y\n"+b"000009,B,1,7\n"*100
        self.assertIn(data.decode(),self.collect_large(data))
        for bad in (b"cat other.py\n",b"2,C,2\n",b"3,C,1,\0\n",b"4,D,1,\xff\n", b"5,\"X\",1,2\n"):
            self.assertIn(policy._FAIL_CLOSED_SENTINEL,self.collect_large(data+bad))
        self.assertIn(policy._FAIL_CLOSED_SENTINEL,self.collect_large(data,expected=b"different"))
        (self.root/"000009,B,1,7").write_text("ambiguous",encoding="utf8")
        self.assertIn(policy._FAIL_CLOSED_SENTINEL,self.collect_large(data))

    def test_short_read_with_matching_digest_still_stops_review(self):
        from hashlib import sha256
        from workbench import reviewed_tables
        valid = b"id,value\n" + b"1,2\n"*100
        self.source.write_bytes(b"!"+valid)
        tables = reviewed_tables.ReviewedTables({self.source.name:sha256(valid).hexdigest()})
        with self.source.open("rb") as stream, patch.object(reviewed_tables.member_io, "open_file", return_value=stream):
            stream.seek(1)
            with self.assertRaises(ValueError):
                tables.inspect(self.root,self.source,lambda root: set(),policy._NUMERIC_RECORD)

    def test_tsv_reinspection_rejects_changed_member_and_ambiguous_group(self):
        from hashlib import sha256
        from workbench.reviewed_tables import ReviewedTables
        raw=b"id\tgroup\tvalue\r\n"+b"0042\tArm_B\t2.33\r\n"*128
        target=self.root/"observations.tsv"
        def inspect(tables):
            with patch.object(policy,"MAX_INSPECTED_SCRIPT_BYTES",64):
                return policy._collect_subprocess_source_text({"code":"open('observations.tsv')"},
                    workspace_path=self.root,tool_name="sciauto_run_python",reviewed_tables=tables)
        target.write_bytes(raw)
        digests={target.name:sha256(raw).hexdigest()}
        tables=ReviewedTables(digests)
        self.assertIn("0042 Arm_B 2.33",inspect(tables))
        target.write_bytes(raw+b"0043\tArm_B\t3.12\n")
        self.assertIn(policy._FAIL_CLOSED_SENTINEL,inspect(tables))
        target.write_bytes(raw)
        (self.root/"Arm_B").write_text("another member",encoding="utf8")
        self.assertIn(policy._FAIL_CLOSED_SENTINEL,inspect(ReviewedTables(digests)))

    def test_untrusted_tool_fields_cannot_supply_a_digest(self):
        from hashlib import sha256
        data=b"id,x\n"+b"1,2\n"*100
        self.source.write_bytes(data)
        with patch.object(policy,"MAX_INSPECTED_SCRIPT_BYTES",64):
            text=policy._collect_subprocess_source_text({"code":"open('records.csv')",
                "reviewed_tables":{"records.csv":sha256(data).hexdigest()}},
                workspace_path=self.root,tool_name="sciauto_run_python")
            self.assertIn(policy._FAIL_CLOSED_SENTINEL,text)

    def test_oversized_input_is_still_refused(self):
        self.source.write_bytes(b"1,2\n" * (1 << 20) + b"0")
        text, scripts = self.inspect()
        self.assertIn(policy._FAIL_CLOSED_SENTINEL, text)
        self.assertFalse(scripts)
