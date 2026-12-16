"""Additional comparison pages bind an existing, verified archive to the same chat."""
import base64
import io
import json
import zipfile
from unittest import TestCase
from unittest.mock import patch

from frontend.tests import test_selective_recompute as selective
from frontend.tests import test_recompute_compare as native
from local_backend import Library
import local_recompute_compare as compare
from sciauto.contracts import DomainError
from workbench import agent_tools


class ArchivedPage(TestCase):
    setUp = native.NativeComparison.setUp
    chart = native.NativeComparison.chart
    snapshot = native.NativeComparison.snapshot

    def test_bounds_matching_archive_digest_and_chat(self):
        self.chart()
        with patch.object(compare, "MAX_FIGURE_STAMPS", 1):
            self.assertEqual(self.snapshot(), dict(figures=[], partial=True))
        stamps = compare.metadata(self.snapshot())
        data = io.BytesIO()
        output = dict(path=native.PATH)
        with zipfile.ZipFile(data, "w") as archive:
            for side, raw in (("before", native.OLD), ("after", native.NEW)):
                archive.writestr(side + "/" + native.PATH, raw)
                output[side + "Sha256"] = compare.plots.digest(raw)
        result = dict(comparison=dict(deferredFigures=stamps), outputs=[output])
        def read(chat):
            return compare.figure_page(self.db, chat, result, data.getvalue(), 0)
        self.db.execute("PRAGMA query_only=ON")
        self.assertEqual(read("other")["figures"][0]["status"], "conflict")
        with patch.object(compare, "MAX_PLOT_DATA_BYTES", len(native.OLD)):
            page = read("scope")
        self.assertIsNone(page["nextOffset"])
        self.assertEqual(page["figures"][0]["status"], "changed")
        with patch.object(compare, "MAX_PLOT_DATA_BYTES", len(native.OLD)-1):
            self.assertEqual(read("scope")["figures"][0]["status"], "unavailable")
        output["afterSha256"] = output["beforeSha256"]
        with self.assertRaises(ValueError):
            read("scope")


class FigurePages(TestCase):
    setUp = selective.Selective.setUp
    rpc = selective.Selective.rpc
    plot = selective.Selective.plot
    prepare = selective.Selective.prepare
    preview = selective.Selective.preview
    approve = selective.Selective.approve
    retrieve = selective.Selective.retrieve
    unchanged = selective.Selective.unchanged

    def page(self, result, offset):
        return self.rpc("workflow-recompute-result", workflowRevision=self.revision,
                        resultId=result["id"], figureOffset=offset)

    def test_thirteenth_figure_after_reopen_requires_the_same_version_and_never_reruns(self):
        self.prepare()
        images = [self.plot(intent=letter) for letter in "0123456789abc"]
        plan = self.preview()
        self.assertEqual([row["id"] for row in plan["figures"]], [im["id"] for im in reversed(images)])
        result = self.approve(plan)
        first = result["comparison"]
        self.assertEqual(len(first["figures"]), 12)
        self.assertEqual(first["deferredFigures"], [plan["figures"][-1]])
        self.assertNotIn("Svg", json.dumps(first["deferredFigures"]))
        self.lib = Library(self.home / "projects", [])
        original = images[0]
        with patch.object(agent_tools, "execute_tool", side_effect=AssertionError("replayed")):
            reply = self.page(result, 0)
            self.assertNotIn("result", reply)
            self.assertEqual(reply["resultId"], result["id"])
            self.assertEqual(reply["archiveSha256"], result["archiveSha256"])
            page = reply["figurePage"]
            self.assertEqual((page["offset"], page["nextOffset"], page["total"]), (0, None, 1))
            self.assertFalse(page["partial"])
            item, = page["figures"]
            self.assertEqual(item["id"], original["id"])
            self.assertEqual(base64.b64decode(item["oldSvg"]).decode(), original["svg"])
            self.assertEqual(item["stats"], first["figures"][0]["stats"])
            self.assertEqual(item["newSvg"], first["figures"][0]["newSvg"])
            for bad in (True, -1, 1, "0"):
                with self.assertRaises(DomainError):
                    self.page(result, bad)
            self.lib.save_vector(self.pid, original["id"], original["version"],
                                 original["svg"].replace("#2563a5", "red"))
            stale = self.page(result, 0)["figurePage"]
            self.assertTrue(stale["partial"])
            self.assertEqual(stale["figures"][0]["status"], "conflict")
            self.assertFalse(stale["figures"][0]["newSvg"])
            self.assertEqual(self.retrieve(result["id"])["result"], result)
        self.unchanged()

    def test_byte_limit_splits_the_page_and_preview_binds_every_deferred_version(self):
        self.prepare()
        old = self.plot(intent="a")
        self.plot(intent="b")
        self.plot(intent="c")
        with patch.object(compare, "MAX_FIGURES", 1):
            plan = self.preview()
            self.lib.save_vector(self.pid, old["id"], old["version"], old["svg"].replace("#2563a5", "red"))
            with self.assertRaises(DomainError):
                self.approve(plan)
            result = self.approve(self.preview())
        # Exact output boundary for the largest (edited) pair, including its initial version.
        edited = self.page(result, 1)["figurePage"]["figures"][0]
        size = len(old["svg"].encode()) + len(json.dumps(edited["stats"]))
        size += sum(len(base64.b64decode(edited[key])) for key in ("oldSvg", "newSvg"))
        with patch.object(compare, "MAX_FIGURE_BYTES", size):
            page = self.page(result, 0)["figurePage"]
            self.assertEqual(page["nextOffset"], 1)
            last = self.page(result, page["nextOffset"])["figurePage"]
            self.assertIsNone(last["nextOffset"])
            self.assertFalse(last["partial"])
            self.assertTrue(last["figures"][0]["edited"])
        self.unchanged()
