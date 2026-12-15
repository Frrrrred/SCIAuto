"""Comparison reads immutable plate versions and never runs saved scripts."""
import base64
import json
import sqlite3
from unittest import TestCase
from unittest.mock import patch

import local_data_figures as plots
import local_recompute_compare as compare
from workbench import figure_store

OLD = b"x,y\n1,3\n2,5\n3,7\n"
NEW = b"x,y\n1,3\n2,5\n3,9\n"
PATH = "means.csv"
IMAGE = "a" * 32


class TableComparison(TestCase):
    def table(self, before, after, path=PATH):
        report, files = compare.compare({"figures": [], "partial": False}, {path: before}, {path: after})
        self.assertEqual(files, {})
        return report["tables"][0]

    def test_positional_decimal_difference_without_rounding_or_missing_as_zero(self):
        item = self.table(b"\xef\xbb\xbfid\ty\nA\t9007199254740992.1\nB\t\n",
                          b"id\ty\nA\t9007199254740992.3\nB\t8\n", "groups.tsv")
        self.assertEqual(item["status"], "changed")
        self.assertEqual(item["beforeRows"], 2)
        self.assertEqual((item["changedRows"], item["changedCells"]), (2, 2))
        self.assertEqual(item["changes"][0], dict(row=1, column="y", before="9007199254740992.1",
                                                after="9007199254740992.3", delta="0.2"))
        self.assertIsNone(item["changes"][1]["delta"])
        self.assertIn("位置", item["notice"])

    def test_columns_rows_and_unreadable_values_are_not_guessed(self):
        for other, status in [(OLD, "unchanged"), (b"y,x\n3,1\n5,2\n7,3\n", "schema"),
                              (OLD+b"4,9\n", "rows"), (b"x,x\n1,3\n", "unavailable"),
                              (b"x,y\n1\n", "unavailable"), (b"x,\xff\n", "unavailable")]:
            with self.subTest(other=other):
                item = self.table(OLD, other)
                self.assertEqual((item["status"], item["changes"]), (status, []))
        self.assertEqual(self.table(OLD, NEW, "unknown.sav")["status"], "unsupported")
        item = self.table(b"x\n-1\nnan\n1E999999999\n", b"x\n1\n1\n2\n")
        self.assertEqual([change["delta"] for change in item["changes"]], ["2", None, None])

    def test_missing_original_and_width_boundaries_do_not_make_a_false_exact_result(self):
        self.assertEqual(self.table(None, NEW)["status"], "unavailable")
        for n in (256, 257):
            result = self.table(b"name\n"+b"x"*n+b"\n", b"name\nnew\n")
            self.assertEqual(result["truncated"], n > 256)
        item = self.table(OLD, OLD.replace(b"\n", b"\r\n"))
        self.assertEqual(item["changes"], [])
        self.assertEqual(item["status"], "changed")
        self.assertIn("字节", item["notice"])
        self.assertEqual(self.table(OLD, OLD + b"\0,1\n")["status"], "unavailable")

    def test_no_header_or_more_than_1024_columns_is_not_an_empty_valid_result(self):
        for width, status in [(0,"unavailable"), (1024,"unchanged"), (1025,"unavailable")]:
            header = (",".join(map(str, range(width))) + "\n").encode()
            self.assertEqual(self.table(header, header)["status"], status)
        self.assertEqual(self.table(b"", b"")["status"], "unavailable")

    def test_wide_table_checks_row_count_past_old_cell_limit(self):
        header = (",".join(str(i) for i in range(1024)) + "\n").encode()
        line = b"1," * 1023 + b"1\n"
        inside = header + line * 244
        self.assertEqual(self.table(inside, inside)["status"], "unchanged")
        result = self.table(inside, inside+line)
        self.assertEqual((result["status"], result["beforeRows"], result["afterRows"]), ("rows", 244, 245))
        self.assertNotIn("changedCells", result)

    def test_large_tsv_scans_last_row_after_multiline_fields_and_keeps_decimal_precision(self):
        header = b"sample\tlabel\tresponse\r\n"
        stable = b'001\t"replicate\nA"\t0.08\r\n' * 100_000
        left = header + stable + b"002\tB\t9007199254740992.1\r\n"
        right = header + stable + b"002\tB\t9007199254740992.3\r\n"
        self.assertGreater(len(left), 2 << 20)
        result = self.table(left, right, "readings.TSV")
        self.assertEqual(result["status"], "changed")
        self.assertEqual((result["beforeRows"], result["afterRows"]), (100_001, 100_001))
        self.assertEqual((result["changedRows"], result["changedCells"]), (1, 1))
        self.assertEqual(result["changes"][0]["row"], 100_001)
        self.assertEqual(result["changes"][0]["delta"], "0.2")
        self.assertFalse(result["truncated"])

    def test_large_csv_counts_all_changes_even_after_sample_limit_or_overlong_cell(self):
        common = b"id,y,label\n" + b"001,1," + b"x"*257 + b"\n"
        left = common + b"002,2,measurement\n" * 125_000
        right = common.replace(b"x", b"y") + b"002,3,reference\n" * 125_000
        result = self.table(left, right)
        self.assertEqual(result["status"], "changed")
        self.assertEqual((result["changedRows"], result["changedCells"]), (125_001, 250_001))
        self.assertEqual(len(result["changes"]), 80)
        self.assertEqual(result["changes"][0]["row"], 2)
        self.assertTrue(result["truncated"])
        self.assertLess(len(json.dumps(result)), 12_000)

    def test_late_malformed_record_discards_provisional_counts_and_samples(self):
        left = OLD + b"4,1\n" * 100_000
        right = NEW + b"4,1\n" * 99_999
        for suffix in (b"1\n", b'4,"unfinished\n', b"4,\xff\n", b"4,\0\n", b","*300_000):
            with self.subTest(prefix=suffix[:8]):
                item = self.table(left, right + suffix)
                self.assertEqual((item["status"], item["changes"]), ("unavailable", []))
                self.assertNotIn("changedCells", item)
        for other, status in [(right, "rows"), (right.replace(b"x,y", b"y,x"), "schema")]:
            item = self.table(left, other)
            self.assertEqual((item["status"], item["changes"]), (status, []))
            self.assertNotIn("changedRows", item)

    def test_record_limit_spans_quoted_newlines_and_resets_after_each_record(self):
        with patch.object(compare, "MAX_RECORD_CHARS", 8):
            good = b'x,y\n1,"a\nb"\n2,"c\nd"\n'
            self.assertEqual(self.table(good, good)["status"], "unchanged")
            self.assertEqual(self.table(good, good.replace(b"d", b"dd"))["status"], "unavailable")
            self.assertEqual(self.table(good, b"x,y\n1,abcdefg\n")["status"], "unavailable")
            # A capped readline must never split an overlong physical line into two apparent rows.
            self.assertEqual(self.table(good, b"x,y\n1,abcdef2,g\n")["status"], "unavailable")
        self.assertFalse(self.table(None, NEW)["truncated"])

    def test_column_or_length_mismatch_exhausts_both_streams(self):
        for small, large, status in [(b"x,y\n", NEW, "rows"), (b"y,x\n0,0\n", OLD, "schema")]:
            n = small.count(b"\n") - 1
            for a, b, counts in ((small, large, (n, 3)), (large, small, (3, n))):
                with self.subTest(status=status, counts=counts):
                    item = self.table(a, b)
                    self.assertEqual(item["status"], status)
                    self.assertEqual((item["beforeRows"], item["afterRows"]), counts)
                    self.assertEqual(self.table(a, b + b"0\n")["status"], "unavailable")
        empty = self.table(b"x,y\n", b"x,y\n")
        self.assertEqual((empty["beforeRows"], empty["afterRows"]), (0, 0))

    def test_equal_cells_count_zero_and_byte_budget(self):
        for other in (OLD, OLD.replace(b"\n", b"\r\n")):
            item = self.table(OLD, other)
            self.assertEqual((item["changedRows"], item["changedCells"]), (0, 0))
        with patch.object(compare, "MAX_TABLE_BYTES", len(OLD)):
            self.assertEqual(self.table(OLD, NEW)["status"], "changed")
            self.assertEqual(self.table(OLD + b"\n", NEW)["status"], "unsupported")

    def test_truncated_comparison_is_explicit(self):
        with patch.object(compare, "MAX_CHANGES", 1):
            report, _ = compare.compare({"figures": [], "partial": False}, {PATH: OLD}, {PATH: OLD.replace(b"5", b"4").replace(b"7", b"8")})
            item, = report["tables"]
            self.assertTrue(report["partial"])
            self.assertEqual(len(item["changes"]), 1)
            self.assertTrue(item["truncated"])


class NativeComparison(TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        plots.schema(self.db)

    def chart(self, data=OLD, method="ols", path=PATH):
        spec = dict(x="x", y="y", xUnit="s", yUnit="m", method=method)
        recipe, stats, svg = plots.compute(data, PATH, plots.digest(data), spec)
        recipe["path"] = path
        figure_store.insert(self.db, IMAGE, "fit", svg)
        self.db.execute("INSERT INTO data_figures VALUES(?,?,?,?,?,?)",
                        (IMAGE, "scope", plots.digest(data), json.dumps(recipe), json.dumps(stats), svg))
        self.db.execute("INSERT INTO plot_sources VALUES(?,?)", (plots.digest(data), data))
        return svg

    def snapshot(self, data=OLD, path=PATH):
        return compare.capture(self.db, "scope", {path: plots.digest(data)})

    def test_common_axes_use_combined_data_and_fit_extrema_without_extrapolating(self):
        original = self.chart()
        new = b"x,y\n2,5\n3,7\n4,15\n"
        report, files = compare.compare(self.snapshot(), {PATH: OLD}, {PATH: new})
        figure = report["figures"][0]
        frame = figure["sharedAxes"]
        self.assertEqual(frame["x"],dict(label="x (s)",ticks=["1","4"]))
        self.assertEqual(frame["y"],dict(label="y (m)",ticks=["3","15"]))
        old, fresh = frame["before"], frame["after"]
        self.assertEqual(old["points"][1:],fresh["points"][:2])
        self.assertEqual(old["points"][0],[78,210])
        self.assertEqual(fresh["points"][-1],[560,48])
        self.assertEqual(old["lines"][0][1],old["points"][-1])
        self.assertEqual(fresh["lines"][0][0][0],fresh["points"][0][0])
        self.assertEqual(base64.b64decode(figure["oldSvg"]).decode(),original)
        self.assertEqual(base64.b64decode(figure["newSvg"]),files[f"figures/{IMAGE}/after.svg"])
        self.assertEqual(len(files),2)

    def test_common_axes_include_ols_endpoints_even_outside_the_data(self):
        self.chart()
        report, _ = compare.compare(self.snapshot(), {PATH:OLD}, {PATH:NEW})
        frame = report["figures"][0]["sharedAxes"]
        self.assertEqual(frame["y"]["ticks"],["2.6667","9"])
        self.assertEqual(frame["after"]["lines"][0][0],[78,210])
        self.assertEqual(frame["before"]["points"][0],frame["after"]["points"][0])

    def test_common_axes_preserve_constant_x_and_sample_sd_limits(self):
        before, after = b"x,y\n1,2\n1,4\n", b"x,y\n1,5\n1,7\n"
        self.chart(before,"mean-sd")
        report,_ = compare.compare(self.snapshot(before), {PATH:before}, {PATH:after})
        axes = report["figures"][0]["sharedAxes"]
        self.assertEqual(axes["x"]["ticks"],["1"])
        self.assertEqual(axes["before"]["lines"][0][0],[319,210])
        self.assertEqual(axes["after"]["lines"][0][1],[319,48])
        self.assertTrue(float(axes["y"]["ticks"][0]) < 2)
        self.assertTrue(float(axes["y"]["ticks"][1]) > 7)

    def test_shared_preview_is_optional_and_never_evicts_an_original(self):
        self.chart()
        snapshot = self.snapshot()
        standard, files = compare.compare(snapshot,{PATH:OLD},{PATH:NEW})
        self.assertIn("sharedAxes",standard["figures"][0])
        with patch.object(compare,"MAX_AXES_BYTES",0):
            limited, stored = compare.compare(snapshot,{PATH:OLD},{PATH:NEW})
        standard["figures"][0].pop("sharedAxes")
        self.assertEqual(limited,standard)
        self.assertEqual(stored,files)

    def test_shared_caps_account_for_each_panel_and_skip_identical_figures(self):
        self.chart()
        source = self.snapshot()
        reference, _ = compare.compare(source,{PATH:OLD},{PATH:NEW})
        budget = len(json.dumps(reference["figures"][0]["sharedAxes"]))
        plate = source["figures"][0]
        source["figures"].append(dict(plate,info=dict(plate["info"],id="0"*32)))
        with patch.object(compare,"MAX_AXES_BYTES",budget):
            report, _ = compare.compare(source,{PATH:OLD},{PATH:NEW})
        self.assertEqual(["sharedAxes" in f for f in report["figures"]],[True,False])
        self.assertFalse(report["partial"])
        self.assertNotIn("sharedAxes",compare.compare(self.snapshot(),{PATH:OLD},{PATH:OLD})[0]["figures"][0])

    def test_ambiguous_compact_ticks_only_disable_shared_projection(self):
        old = b"x,y\n1,10000001\n2,10000001\n3,10000001\n"
        new = old.replace(b"10000001",b"10000002")
        self.chart(old)
        report, images = compare.compare(self.snapshot(old),{PATH:old},{PATH:new})
        self.assertEqual(report["figures"][0]["status"],"changed")
        self.assertNotIn("sharedAxes",report["figures"][0])
        self.assertEqual(len(images),2)

    def test_readonly_ols_keeps_edited_head_and_new_native_chart_separate(self):
        original = self.chart()
        first = compare.metadata(self.snapshot())
        edited = original.replace("#2563a5", "#aa1122")
        plots.remember_edit(self.db, IMAGE, "b" * 32, edited)
        self.db.execute("UPDATE vector_images SET svg=?,version=?", (edited, "b" * 32))
        self.db.execute("PRAGMA query_only=ON")
        snapshot = self.snapshot()
        meta = compare.metadata(snapshot)
        self.assertNotEqual(first, meta)
        self.assertNotIn("<svg", json.dumps(meta))
        report, files = compare.compare(snapshot, {PATH: OLD}, {PATH: NEW})
        self.assertFalse(report["partial"])
        plot, = report["figures"]
        self.assertNotIn("sharedAxes",plot)
        self.assertEqual((plot["status"], plot["version"], plot["edited"]), ("changed", "b" * 32, True))
        slope = next(s for s in plot["stats"] if s["name"] == "slope")
        self.assertEqual((slope["before"], slope["after"], slope["delta"]), ("2", "3", "1"))
        folder = f"figures/{IMAGE}/"
        self.assertEqual(files[folder+"initial.svg"], original.encode())
        self.assertEqual(files[folder+"before.svg"], edited.encode())
        self.assertEqual(base64.b64decode(plot["oldSvg"]), edited.encode())
        self.assertEqual(base64.b64decode(plot["newSvg"]), files[folder+"after.svg"])
        self.assertNotIn(b"#aa1122", files[folder+"after.svg"])
        self.assertEqual(compare.metadata(self.snapshot()), meta)

    def test_candidate_ticks_fit_pdf_without_rounding_stats_or_rewriting_the_baseline(self):
        from xml.etree import ElementTree
        original = self.chart()
        report, files = compare.compare(self.snapshot(), {PATH: OLD}, {PATH: NEW})
        plot, = report["figures"]
        svg = files[f"figures/{IMAGE}/after.svg"]
        labels = [e.text for e in ElementTree.fromstring(svg).iter("{http://www.w3.org/2000/svg}text")
                  if e.get("text-anchor") == "end"]
        self.assertEqual(labels, ["2.6667","9"])
        self.assertIn("刻度", plot["notice"])
        self.assertEqual(base64.b64decode(plot["oldSvg"]), original.encode())
        intercept = next(row for row in plot["stats"] if row["name"]=="intercept")
        self.assertGreater(len(intercept["after"]), 40)
        self.assertIn(b"<title>3, 9</title>",svg)

    def test_close_axis_endpoints_must_not_collapse_to_the_same_label(self):
        self.chart()
        data = b"x,y\n1,10000001\n2,10000002\n3,10000003\n"
        report, files = compare.compare(self.snapshot(), {PATH: OLD}, {PATH:data})
        plot, = report["figures"]
        self.assertEqual(plot["status"], "unavailable")
        self.assertIn("刻度", plot["notice"])
        self.assertFalse(files)

    def test_groups_align_by_decimal_key_and_never_by_order(self):
        old = b"x,y\n1,2\n1,4\n2,4\n2,6\n"
        new = b"x,y\n2,5\n2,7\n3,7\n3,9\n"
        self.chart(old, "mean-sd")
        report, _ = compare.compare(self.snapshot(old), {PATH: old}, {PATH: new})
        metrics = {s["name"]: s for s in report["figures"][0]["stats"]}
        self.assertEqual(metrics["x=2 · mean"]["delta"], "1")
        self.assertIsNone(metrics["x=1 · mean"]["after"])
        self.assertIsNone(metrics["x=3 · mean"]["before"])

    def test_both_path_and_bytes_and_live_scope_are_required(self):
        self.chart()
        self.assertFalse(self.snapshot(NEW)["figures"])
        self.assertFalse(self.snapshot(path="other.csv")["figures"])
        self.assertFalse(compare.capture(self.db, "other", {PATH: plots.digest(OLD)})["figures"])
        self.db.execute("CREATE TABLE rewound_figures(chat TEXT,image TEXT)")
        self.db.execute("INSERT INTO rewound_figures VALUES(?,?)", ("scope", IMAGE))
        self.assertFalse(self.snapshot()["figures"])

    def test_old_recipe_or_corrupted_statistics_and_changed_old_file_do_not_validate(self):
        self.chart()
        snap = self.snapshot()
        self.db.execute("UPDATE data_figures SET stats='{}'")
        corrupted = self.snapshot()
        self.assertNotEqual(compare.metadata(snap), compare.metadata(corrupted))
        for case, prior in [(corrupted, OLD), (snap, NEW)]:
            report, files = compare.compare(case, {PATH: prior}, {PATH: NEW})
            self.assertFalse(files)
            self.assertTrue(report["partial"])
            self.assertEqual(report["figures"][0]["status"], "unavailable")

    def test_missing_output_and_data_not_valid_for_fitting_leave_the_old_plot_alone(self):
        svg = self.chart()
        snapshot = self.snapshot()
        for before, after in [({}, {PATH: NEW}), ({PATH: OLD}, {PATH: b"x,y\n1,2\n2,\n3,5\n"})]:
            report, files = compare.compare(snapshot, before, after)
            self.assertTrue(report["partial"])
            self.assertFalse(files)
            self.assertEqual(report["figures"][0]["status"], "unavailable")
        self.assertEqual(self.db.execute("SELECT svg FROM vector_images").fetchone()[0], svg)

    def test_mismatched_identity_oversized_figure_and_damaged_version_are_not_admitted(self):
        self.chart()
        with patch.object(compare, "MAX_FIGURE_BYTES", 1):
            self.assertEqual(self.snapshot(), {"figures": [], "partial": True})
        self.db.execute("UPDATE data_figures SET recipe=json_set(recipe,'$.sha256','wrong')")
        self.assertEqual(self.snapshot(), {"figures": [], "partial": True})
        self.db.execute("UPDATE data_figures SET recipe=json_set(recipe,'$.sha256',source)")
        self.db.execute("CREATE TABLE plot_version_programs(image TEXT, initial TEXT)")
        self.db.execute("INSERT INTO plot_version_programs VALUES(?,?)", (IMAGE, "9"*32))
        self.assertEqual(self.snapshot(), {"figures": [], "partial": True})

    def test_aggregate_preview_budget_omits_large_images_and_records_partial(self):
        self.chart()
        snapshot = self.snapshot()
        reference, svgs = compare.compare(snapshot, {PATH: OLD}, {PATH: NEW})
        size = sum(map(len, svgs.values())) + len(json.dumps(reference["figures"][0]["stats"]))
        with patch.object(compare, "MAX_FIGURE_BYTES", size):
            self.assertEqual(compare.compare(snapshot, {PATH: OLD}, {PATH: NEW}), (reference, svgs))
        with patch.object(compare, "MAX_FIGURE_BYTES", size - 1):
            report, files = compare.compare(snapshot, {PATH: OLD}, {PATH: NEW})
        self.assertEqual(files, {})
        self.assertTrue(report["partial"])
        self.assertEqual(report["figures"][0]["status"], "unavailable")

    def test_larger_table_capacity_does_not_expand_plot_budget(self):
        self.chart()
        large = OLD + b"4,0\n" * (1 << 19)
        with patch.object(plots, "compute", side_effect=AssertionError("oversized plot")):
            report, files = compare.compare(self.snapshot(), {PATH: OLD}, {PATH: large})
        self.assertFalse(files)
        self.assertEqual(report["figures"][0]["status"], "unavailable")
        self.assertEqual(report["tables"][0]["afterRows"], 3 + (1 << 19))

    def test_unsupported_format_does_not_launch_archived_code(self):
        self.chart(path="data.sav")
        with patch.object(plots, "compute", side_effect=AssertionError("unapproved renderer")):
            snapshot = self.snapshot(path="data.sav")
            report, files = compare.compare(snapshot, {"data.sav": OLD}, {"data.sav": NEW})
        self.assertEqual((files, report["figures"][0]["status"]), ({}, "unsupported"))
