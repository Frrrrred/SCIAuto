from workbench.tests.lease_fixtures import expire_fixture, grant_fixture, lease_fixture
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from local_backend import Library
import local_memory_search


class ProjectSearch(TestCase):
    def setUp(self):
        self.library = Library(Path(self.enterContext(TemporaryDirectory())), [])
        self.main = self.library.create("spectrum")["id"]
        self.other = self.library.create("second")["id"]
        self.a = self.note(self.main, "First", "Retain cold specimens")
        self.b = self.note(self.main, "Second", "Discard warm specimens")
        self.hidden = self.note(self.other, "Foreign", "A perfect match")

    def note(self, project, title, body):
        return self.library.save_memory(project, None, None, dict(title=title, description="", body=body, type="reference"))

    def search(self, query, score):
        with patch("local_memory_search.semantic_scores", side_effect=score):
            return self.library.search_memories(self.main, query)

    def test_project_candidates_order_and_exact_title(self):
        seen = []
        def score(query, documents):
            seen.extend(documents)
            return [0.88 if "First" in d["heading"] else None for d in documents]
        hits = self.search("unrelated words", score)
        self.assertCountEqual([d["body"] for d in seen], ["Retain cold specimens", "Discard warm specimens"])
        self.assertEqual(hits["entries"], [self.a])
        only = self.search(" FIRST ", lambda q, docs:[.8]*len(docs))
        self.assertEqual(only["entries"], [self.a])

    def test_model_failure_preserves_literal_search_and_discloses_status(self):
        hits = self.search("warm", OSError)
        self.assertEqual(hits["entries"], [self.b])
        self.assertTrue(hits["notice"])

    def test_stale_hit_suppressed_and_lease_rechecked(self):
        def change(query, documents):
            self.library.save_memory(self.main, self.a["filename"], self.a["version"],
                dict(title="First", description="", body="Changed", type="reference"))
            return [0.99 if "First" in d["heading"] else None for d in documents]
        self.assertEqual(self.search("observation", change)["entries"], [])

    def test_invalid_query_and_no_notes(self):
        for invalid in (None, 7, " ", "x"*513):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.library.search_memories(self.main, invalid)
        empty = self.library.create("empty")["id"]
        with patch("local_memory_search.semantic_scores", side_effect=AssertionError):
            self.assertEqual(self.library.search_memories(empty, "anything")["entries"], [])

    def test_category_and_grant_rechecked_at_readback(self):
        with self.assertRaises(ValueError):
            self.library.search_memories(self.main, "delta", "unknown")
        with patch("local_memory_search.semantic_scores",side_effect=AssertionError):
            self.assertEqual(self.library.search_memories(self.main, "delta", "user")["entries"], [])
        sid="S-1-5-21-901011-901012-901013-1042"
        with self.library.selected(self.main) as (project, owner, _):
            grant_fixture(project, owner,sid,"reader")
            reader=lease_fixture(project, sid)
            def withdraw(*args):
                expire_fixture(project, owner,sid)
                return [.9,.91]
            with patch("local_memory_search.semantic_scores",side_effect=withdraw), self.assertRaises(PermissionError):
                local_memory_search.search(project,reader,"observation","all")
            with self.library.selected(self.other) as (other,_,_), self.assertRaises(PermissionError):
                local_memory_search.search(other,reader,"perfect match","all")


    def test_search_checks_hit_versions_without_decoding_note_bodies_twice(self):
        import local_memory
        with patch.object(local_memory, "record", wraps=local_memory.record) as decode:
            result = self.search("First", lambda *args: [None])
        self.assertEqual([row["filename"] for row in result["entries"]], [self.a["filename"]])
        self.assertEqual(decode.call_count, 2)
