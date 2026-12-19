"""Offline negative cases for the opt-in live gate. No account or internet needed."""
import json
from unittest import TestCase
from release.tests import live_turn as live


class Proof(TestCase):
    def setUp(self):
        self.codes = ("skill-a212f", "mcp-e6d72")
        self.items = [
            {"ok": True, "source":"project", "slug":"reference-check", "content": self.codes[0]},
            {"ok": True, "server":"reference", "tool":"register", "text": self.codes[1]},
            {"ok": True, "count": 1, "source": "wiby", "items": [{"url": "https://example.org/"}]},
            {"ok": True, "papers": [dict(source=s, doi=live.DOI, title="Deep learning.", year=2015)
                                     for s in live.SOURCES],
             "coverage": {"attempts": [dict(source=s, count=1, state="complete") for s in live.SOURCES]}},
        ]
        self.reply = "|".join((*self.codes, "example.org", live.DOI, "Deep learning", "2015", *live.SOURCES))

    def verify(self):
        ops = [dict(name=n, value=json.dumps(v), isError=False) for n, v in zip(live.STEPS, self.items)]
        live.confirm(dict(content=self.reply, tools=ops), self.codes)

    def test_exact_observed(self):
        self.verify()

    def test_failure_with_markers_or_denial_does_not_pass(self):
        for i in (0, 1):
            self.items[i]["ok"] = False
            with self.assertRaises(ValueError):
                self.verify()
            self.items[i]["ok"] = True
        self.reply = "NOT verified " + self.reply
        with self.assertRaises(ValueError):
            self.verify()

    def test_empty_web_host(self):
        self.items[2]["items"][0]["url"] = "http://"
        with self.assertRaises(ValueError):
            self.verify()

    def test_wrong_tool_source_content_or_scheme(self):
        for index, keys in ((0, ("source", "slug", "content")), (1, ("server", "tool", "text"))):
            for key in keys:
                with self.subTest(index=index, key=key):
                    original = self.items[index][key]
                    self.items[index][key] = "unexpected"
                    with self.assertRaises(ValueError):
                        self.verify()
                    self.items[index][key] = original
        self.items[2]["items"][0]["url"] = "ftp://example.org/"
        with self.assertRaises(ValueError):
            self.verify()

    def test_duplicate_source_is_not_corroboration(self):
        self.items[-1]["papers"][1]["source"] = live.SOURCES[0]
        with self.assertRaises(ValueError):
            self.verify()

    def test_failed_attempt_and_wrong_paper(self):
        paper = self.items[-1]["papers"][0]
        for key, value in (("doi", "10.1000/wrong"), ("year", 2000), ("title", "Deep learning x")):
            old = paper[key]
            paper[key] = value
            with self.assertRaises(ValueError):
                self.verify()
            paper[key] = old
        self.items[-1]["coverage"]["attempts"][0]["state"] = "rate_limited"
        with self.assertRaises(ValueError):
            self.verify()

    def test_no_credit_for_unconsumed_results_or_empty_web(self):
        old = self.reply
        for marker in self.codes:
            self.reply = old.replace(marker, "")
            with self.assertRaises(ValueError):
                self.verify()
        self.reply = old
        self.items[2]["items"] = []
        with self.assertRaises(ValueError):
            self.verify()

    def test_only_one_call_for_exact_arguments(self):
        name = list(live.STEPS)[1]
        req = dict(tool=name, input=json.dumps(live.STEPS[name]))
        self.assertFalse(live.approvable(req, set()))
        self.assertTrue(live.approvable(req, {live.SKILL}))
        self.assertFalse(live.approvable(req, {name}))
        self.assertFalse(live.approvable(dict(req, input='{"doi":"another"}'), {live.SKILL}))
        self.assertFalse(live.approvable(dict(req, tool="other"), set()))
