"""Read-only attachment previews use saved chart bytes and current document versions."""
import base64
import json
from unittest import TestCase
from unittest.mock import patch

import local_data_figures as plots
import local_recompute_compare as compare
from frontend.tests.test_recompute_compare import IMAGE, NEW, OLD, PATH
from frontend.tests import test_recompute_compare as native
from workbench import manuscript_snapshot


class UpdatePreview(TestCase):
    chart = native.NativeComparison.chart
    snapshot = native.NativeComparison.snapshot

    def setUp(self):
        native.NativeComparison.setUp(self)
        self.svg = self.chart()
        self.db.execute("CREATE TABLE manuscripts(chat TEXT,kind TEXT,rev INTEGER,source TEXT)")
        self.old = base64.b64encode(self.svg.encode()).decode()
        self.result = self.compare()

    def compare(self, after=NEW):
        report, _ = compare.compare(self.snapshot(), {PATH: OLD}, {PATH: after})
        return dict(comparison=report, outputs=[dict(path=PATH, recordedSha256=plots.digest(OLD))])

    def save(self, files, kind="typ", rev=1, chat="scope"):
        self.db.execute("INSERT INTO manuscripts VALUES(?,?,?,?)", (chat, kind, rev, "private draft"))
        manuscript_snapshot.store(self.db, chat, kind, rev, dict(folder="", entry="main."+kind, files=files))

    def edit(self):
        version = "b"*32
        edited = self.svg.replace("#2563a5", "#aa1122")
        plots.remember_edit(self.db, IMAGE, version, edited)
        self.db.execute("UPDATE vector_images SET svg=?,version=?", (edited, version))
        return base64.b64encode(edited.encode()).decode()

    def read(self, result=None):
        import local_update_preview
        self.db.execute("PRAGMA query_only=ON")
        try:
            return local_update_preview.preview(self.db, "scope", result or self.result)
        finally:
            self.db.execute("PRAGMA query_only=OFF")

    def test_match_by_bytes_in_latest_saved_package_only(self):
        item, = self.result["comparison"]["figures"]
        self.save({"removed.svg": self.old})
        self.save({"updated.svg": item["newSvg"], "figs/renamed.svg": self.old,
                   "unrelated.svg": "YWJj", "private.bib": "private reference"}, rev=2)
        self.save({"other.svg": self.old}, chat="other")
        self.save({"paper.svg": self.old}, kind="tex")
        view = self.read()
        self.assertFalse(view["partial"])
        chart, = view["figures"]
        self.assertEqual(chart["status"], "update")
        self.assertEqual(chart["version"], item["version"])
        self.assertEqual(chart["currentVersion"], item["version"])
        self.assertEqual(chart["oldSha256"], plots.digest(self.svg.encode()))
        self.assertEqual(chart["newSha256"], plots.digest(base64.b64decode(item["newSvg"])))
        docs = {d["kind"]: d for d in view["manuscripts"]}
        self.assertEqual(docs["typ"]["rev"], 2)
        self.assertEqual(docs["tex"]["attachments"][0]["name"], "paper.svg")
        matches = {a["name"]: a for a in docs["typ"]["attachments"]}
        self.assertEqual(list(docs), ["tex", "typ"])
        self.assertEqual(list(matches), ["figs/renamed.svg", "updated.svg"])
        self.assertEqual(matches["figs/renamed.svg"]["status"], "update")
        self.assertEqual(matches["updated.svg"]["status"], "unchanged")
        self.assertEqual(matches["updated.svg"]["sha256"], chart["newSha256"])
        for private in ["private", self.old, item["newSvg"], "other.svg", "removed.svg", "unrelated.svg"]:
            self.assertNotIn(private, json.dumps(view))

    def test_manual_edits_and_changed_head_are_distinct(self):
        edited = self.edit()
        self.save({"earlier.svg": self.old, "head.svg": edited})
        changed = self.read()
        self.assertEqual(changed["figures"][0]["status"], "conflict")
        self.assertEqual(changed["figures"][0]["currentVersion"], "b"*32)
        for link in changed["manuscripts"][0]["attachments"]:
            self.assertEqual(link["status"], "conflict")
        reviewed = self.read(self.compare())
        self.assertEqual(reviewed["figures"][0]["status"], "edited")
        self.assertEqual({a["name"]: a["status"] for a in reviewed["manuscripts"][0]["attachments"]},
                         {"earlier.svg": "conflict", "head.svg": "edited"})

    def test_unknown_source_rewound_or_other_chat_is_never_a_match(self):
        self.save({"old.svg": self.old})
        self.db.execute("CREATE TABLE rewound_figures(chat TEXT,image TEXT)")
        self.db.execute("INSERT INTO rewound_figures VALUES(?,?)", ("scope", IMAGE))
        view = self.read()
        self.assertTrue(view["partial"])
        self.assertEqual(view["figures"][0]["status"], "missing")
        self.assertEqual(view["manuscripts"], [])
        self.db.execute("UPDATE data_figures SET chat='other'")
        self.db.execute("UPDATE rewound_figures SET chat='other'")
        self.assertEqual(self.read(), view)

    def test_changed_statistics_without_version_change_do_not_pass(self):
        self.db.execute("UPDATE data_figures SET stats='{}'")
        self.assertEqual(self.read()["figures"][0]["status"], "conflict")

    def test_new_figure_and_unavailable_redraw_are_explicit(self):
        self.save({"plot.svg": self.old})
        added = self.compare()
        added["comparison"]["figures"] = []
        for result in (added, self.compare(after=b"x,y\n1,x\n")):
            view = self.read(result)
            self.assertTrue(view["partial"])
            self.assertEqual(view["figures"][0]["status"], "unavailable")
            self.assertEqual(view["manuscripts"][0]["attachments"][0]["status"], "unavailable")

    def test_identical_result_and_a_name_collision(self):
        item, = self.result["comparison"]["figures"]
        name = f"figure-{IMAGE}-{item['version']}-2.svg"
        self.save({"same.svg": self.old, name: "YWJj"})
        view = self.read(self.compare(after=OLD))
        self.assertEqual(view["figures"][0]["status"], "unchanged")
        self.assertEqual({a["id"] for a in view["manuscripts"][0]["attachments"]}, {IMAGE})
        self.assertEqual({a["name"]: a["status"] for a in view["manuscripts"][0]["attachments"]},
                         {"same.svg": "unchanged", name: "conflict"})

    def test_equal_bytes_across_figures_do_not_silently_pick_a_target(self):
        self.db.execute("INSERT INTO vector_images SELECT ?,prompt,version,svg FROM vector_images", ("c"*32,))
        self.db.execute("INSERT INTO data_figures SELECT ?,chat,source,recipe,stats,initial_svg FROM data_figures",
                        ("c"*32,))
        self.save({"old.svg": self.old})
        pair = self.compare()
        view = self.read(pair)
        self.assertEqual([f["id"] for f in view["figures"]], [IMAGE, "c"*32])
        pair["comparison"]["figures"].reverse()
        self.assertEqual(self.read(pair), view)
        link, = view["manuscripts"][0]["attachments"]
        self.assertEqual(link["status"], "ambiguous")

    def test_same_pixels_from_another_dataset_cannot_authorize_replacement(self):
        other = "d"*32
        self.db.execute("INSERT INTO vector_images SELECT ?,prompt,version,svg FROM vector_images", (other,))
        self.db.execute("""INSERT INTO data_figures SELECT ?,chat,source,json_set(recipe,'$.path','different.csv'),
                           stats,initial_svg FROM data_figures""", (other,))
        name = f"figure-{other}-{self.result['comparison']['figures'][0]['version']}.svg"
        self.save({name:self.old, "plain.svg":self.old})
        for link in self.read()["manuscripts"][0]["attachments"]:
            self.assertIn(link["status"], ("ambiguous","conflict"))

    def test_no_package_or_no_associated_graph_has_no_partial_warning(self):
        self.assertEqual(self.read()["manuscripts"], [])
        self.assertFalse(self.read()["partial"])
        self.save({"old.svg": self.old})
        absent = dict(outputs=[], comparison=dict(figures=[]))
        self.assertEqual(self.read(absent), dict(figures=[], manuscripts=[], partial=False))

    def test_filename_only_raises_a_conflict_for_a_known_inconsistent_version(self):
        item, = self.result["comparison"]["figures"]
        name = f"figure-{IMAGE}-{item['version']}.svg"
        other = f"figure-{'e'*32}-{item['version']}.svg"
        self.save({name: self.old, other: "YWJj"})
        link, = self.read()["manuscripts"][0]["attachments"]
        self.assertEqual((link["id"], link["name"], link["status"]), (IMAGE, name, "update"))

    def test_project_without_manuscripts_and_corrupt_candidate(self):
        self.db.execute("ALTER TABLE manuscripts RENAME TO unused")
        self.assertFalse(self.read()["partial"])
        item, = self.result["comparison"]["figures"]
        item["newSvg"] += "!"
        with self.assertRaises(ValueError):
            self.read()

    def test_incomplete_scan_cannot_claim_no_link_when_an_unlisted_chart_exists(self):
        added = self.compare()
        added["comparison"]["figures"] = []
        with patch.object(compare, "MAX_FIGURES", 0):
            self.assertTrue(self.read(added)["partial"])

    def test_an_incomplete_history_does_not_assert_a_positive_match(self):
        self.save({"head.svg": self.edit()})
        with patch("local_research_impact.MAX_VERSIONS", 2):
            self.assertFalse(self.read(self.compare())["partial"])
        with patch("local_research_impact.MAX_VERSIONS", 1), patch(
                "local_research_impact._versions", side_effect=AssertionError("over-budget history read")):
            view = self.read(self.compare())
        self.assertTrue(view["partial"])
        self.assertEqual(view["manuscripts"], [])

    def test_bad_or_oversized_package_cannot_reveal_an_older_revision(self):
        self.save({"saved.svg": self.old})
        self.save({"latest.svg": self.old}, rev=2)
        with patch("local_research_impact.MAX_BYTES", 1):
            truncated = self.read()
        self.assertTrue(truncated["partial"])
        self.assertEqual(truncated["manuscripts"], [])
        self.db.execute("UPDATE manuscript_packages SET data='broken' WHERE rev=2")
        broken = self.read()
        self.assertTrue(broken["partial"])
        self.assertEqual(broken["manuscripts"], [])
