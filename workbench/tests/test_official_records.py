"""Exact, auditable projection of repetitive historical instrument logs."""
import json
import random
import re
import unittest

from workbench.tests.test_request_reuse import wire,text


def expand(record):
    if isinstance(record,str):
        return record
    def row(line):
        parts=line.split("|")
        return re.sub(r"\{(\d+)\}",lambda m:parts[int(m[1])-1],record["rowTemplate"])
    return record["before"]+"".join(row(s) for s in record["rows"].split("\n"))+record["after"]


def decoded(original):
    messages=[text("user",original),text("assistant","Recorded"),text("user","Recheck sample 0002")]
    baseline=wire(messages,"another")
    result=wire(messages)
    data=result.split("Earlier messages (JSON):\n",1)[1].split("\nCurrent input:",1)[0]
    return json.loads(data)[0]["content"],len(result.encode()),len(baseline.encode())


class HistoryRecords(unittest.TestCase):
    def test_reconstruct_units_ids_missing_values_and_exact_boundaries(self):
        rng=random.Random(193)
        for newline in ("\n","\r\n"):
            rows=[f"Site {i:04d}: instrument B{i%9}, temperature {-rng.randint(1,17)}.30 degC, valid count n={i%8}." for i in range(60)]
            original=newline.join(["Use one-sided tests.",*rows,"Site 0002: missing. Do not impute.","Uncertainty 2.0%."])
            record,new,old=decoded(original)
            self.assertIsInstance(record,dict)
            self.assertLess(new,old*.65)
            self.assertEqual(expand(record),original)
            self.assertIn("missing",record["after"])
            self.assertIn("0002",record["rows"])

    def test_changes_in_format_and_trailing_newline_remain_exact(self):
        rows=[f"Sample {i:03}: channel R{i%5}, concentration {i}.0200 mg/L, age {i+1} days" for i in range(40)]
        for end in ("","\r\n","\n"):
            source="\n".join(rows+["Revised result: −0.07 mg/L"]+list(reversed(rows)))+end
            record,new,old=decoded(source)
            self.assertEqual(expand(record),source)
            self.assertLess(new,old)

    def test_short_tables_code_and_current_question_are_literal(self):
        row="Measurement 8: sample 31, concentration 1.78 mg/L, blank 0.02\n"
        for value in ("1,2,3\n"*64,row*4,"~~~\n"+row*20,("{0} "+row)*30,chr(96)*3+"\n"+row*20):
            self.assertEqual(decoded(value)[0],value)
        self.assertEqual(wire([text("user",row*99)]),row*99)

    def test_longest_consecutive_run_preserves_other_sections(self):
        row="Station 03 measured 3.400 mm across 4 replicates for this reference instrument.\n"
        original=row*12+"Second series\n"+("Recalibrated "+row)*13+"Do not merge."
        record,new,old=decoded(original)
        self.assertEqual(record["before"],row*12+"Second series\n")
        self.assertEqual(expand(record),original)
        self.assertLess(new,old)
