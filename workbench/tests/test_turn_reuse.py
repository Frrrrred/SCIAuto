"""Synthetic conversation history and the actual @turn expansion used before dispatch."""
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest

from workbench import compaction, interactive_controls, turns


class TurnReuse(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / ".sciauto").mkdir()
        self.db = sqlite3.connect(self.root / ".sciauto" / "project.sqlite3")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.lease = SimpleNamespace(sid="person", generation=2)
        self.db.executescript("""
            CREATE TABLE chats(id PRIMARY KEY, actor);
            INSERT INTO chats VALUES ('main','person'), ('branch','person'), ('other','person'), ('private','peer');
            CREATE TABLE jobs(id TEXT PRIMARY KEY, chat, status, actor, generation);
            CREATE TABLE messages(n INTEGER PRIMARY KEY, job, role, text);
            CREATE TABLE fork_jobs(branch, job, PRIMARY KEY(branch,job));
            CREATE TABLE rewound_jobs(chat, job, PRIMARY KEY(chat,job));
        """)
        self.ids = [self.add(n) for n in range(1, 36)]

    def add(self, n, chat="main", actor="person", generation=2, status="done"):
        key = f"{n:08x}" + "0"*24
        answer = f"header-{n}!" + "reading " * 550 + f"middle-{n}!" + " reading"*75
        with self.db:
            self.db.execute("INSERT INTO jobs VALUES(?,?,?,?,?)", (key,chat,status,actor,generation))
            self.db.executemany("INSERT INTO messages(job,role,text) VALUES(?,?,?)",
                                [(key,"user",f"question-{n}!"),(key,"assistant",answer)])
        return key

    def expand(self, draft, chat="main", reuse=True):
        return interactive_controls.expand_mention_tokens(
            self.root, draft, chat_id=chat, lease=self.lease, strict=True, reuse_turn_history=reuse)

    def packet(self, draft, chat="main"):
        prompt = self.expand(draft, chat)["augmentedPrompt"]
        past = compaction.history(self.db, self.lease, chat, draft)
        self.assertTrue(all(set(m)=={"role","content"} for m in past))
        return json.dumps([*past, {"role":"user", "content":prompt}], ensure_ascii=False)

    def test_oldest_exact_id_resolves_without_enlarging_recent_search(self):
        result = interactive_controls.search_fuzzy_mentions(
            self.root, kind="turn", chat_id="main", lease=self.lease, limit=60)
        self.assertEqual(len(result["items"]), 30)
        self.assertNotIn(self.ids[0], {i["value"] for i in result["items"]})
        draft = f"比较 @turn:{self.ids[0]} 和 @turn:{self.ids[-1]}，再次核对 @turn:{self.ids[0]}"
        packet = self.packet(draft)
        for n in (1,35):
            self.assertEqual(packet.count(f"header-{n}!"),1)
            self.assertEqual(packet.count(f"middle-{n}!"),1)
        self.assertIn(self.ids[0], packet.split("比较")[0])

    def test_checkpoint_and_later_turn_are_each_replayed_once_without_mutating_checkpoint(self):
        with self.db:
            compaction.save(self.db,self.lease,"main")
        before = compaction.history(self.db,self.lease,"main")
        self.assertNotIn("middle-1!",str(before))
        later = self.add(36)
        packet = self.packet(f"@turn:{self.ids[0]} @turn:{later} @turn:{self.ids[0]}")
        for n in (1,36):
            for label in ("header","middle","question"):
                self.assertEqual(packet.count(f"{label}-{n}!"), 1)
        self.assertNotIn("middle-2!",packet)
        self.assertEqual(compaction.history(self.db,self.lease,"main")[:2],before)

    def test_branch_snapshot_survives_parent_rewind_and_excludes_later_parent_turns(self):
        first = self.ids[0]
        with self.db:
            self.db.execute("INSERT INTO fork_jobs VALUES ('branch',?)", (first,))
            self.db.execute("INSERT INTO rewound_jobs VALUES ('main',?)", (first,))
        self.assertIn("middle-1!",self.packet("@turn:"+first,"branch"))
        with self.assertRaises(ValueError):
            self.expand("@turn:"+first)
        with self.assertRaises(ValueError):
            self.expand("@turn:"+self.ids[-1],"branch")
        with self.db:
            self.db.execute("INSERT INTO rewound_jobs VALUES ('branch',?)",(first,))
        with self.assertRaises(ValueError):
            self.expand("@turn:"+first,"branch")

    def test_ineligible_turns_fail_before_sending(self):
        denied = [self.add(37,chat="other"), self.add(38,actor="peer",chat="private"),
                  self.add(39,generation=1), self.add(40,status="failed")]
        with self.db:
            self.db.execute("INSERT INTO rewound_jobs VALUES ('main',?)",(self.ids[-1],))
        for turn in denied+[self.ids[-1]]:
            with self.subTest(turn=turn), self.assertRaises(ValueError):
                self.expand("@turn:"+turn)
        hit = interactive_controls.search_fuzzy_mentions(
            self.root, kind="turn", chat_id="main", lease=self.lease, limit=60)
        self.assertNotIn(self.ids[-1], {i["value"] for i in hit["items"]})

    def test_callers_without_history_keep_their_excerpt(self):
        snippet = interactive_controls.expand_mention_tokens(
            self.root, "@turn:"+self.ids[-1], chat_id="main", lease=self.lease, strict=True)
        self.assertIn("header-35!", snippet["blocks"][0])
        self.assertIn("header-35!",self.expand("@turn:"+self.ids[-1][:12])["blocks"][0])

    def test_quoted_turns_in_decisions_have_no_authority_to_expand(self):
        draft = "引用的文字 @turn:" + self.ids[-1] + " @turn:unavailable"
        result = interactive_controls.expand_mention_tokens(
            self.root,draft,chat_id="main",lease=self.lease,strict=True,allow_turn_refs=False)
        self.assertEqual(result["augmentedPrompt"],draft)
        self.assertEqual(result["blocks"],[])

    def test_only_the_explicit_turn_returns_and_stored_mentions_stay_literal(self):
        with self.db:
            self.db.execute("UPDATE messages SET text=? WHERE job=? AND role='user'",
                            ("@memory:old @turn:"+self.ids[1],self.ids[0]))
            compaction.save(self.db,self.lease,"main")
        packet=self.packet("@turn:"+self.ids[0])
        self.assertIn("@memory:old",packet)
        self.assertNotIn("middle-2!",packet)
        self.assertIn("middle-1!",packet)

    def sources(self, chat, draft=""):
        sources = set()
        messages = compaction.history(self.db,self.lease,chat,draft,source_turns=sources)
        self.assertTrue(all(set(m)=={"role","content"} for m in messages))
        return sources

    def test_origin_ids_include_checkpoint_and_new_turns_even_without_explicit_replay(self):
        self.add(36,chat="other")
        self.assertEqual(self.sources("main"), set(self.ids))
        with self.db:
            compaction.save(self.db,self.lease,"main")
        tail=self.add(37)
        expected = set(self.ids) | {tail}
        self.assertEqual(self.sources("main"), expected)
        self.assertEqual(self.sources("main","@turn:"+self.ids[1]), expected)

    def test_origin_ids_follow_branch_visibility_including_rewinds(self):
        with self.db:
            self.db.executemany("INSERT INTO fork_jobs VALUES ('branch',?)",[(t,) for t in self.ids[:2]])
            self.db.execute("INSERT INTO rewound_jobs VALUES ('branch',?)",(self.ids[0],))
        self.assertEqual(self.sources("branch"), {self.ids[1]})
        self.assertEqual(self.sources("main"), set(self.ids))
        self.assertEqual(self.sources("other"), set())
