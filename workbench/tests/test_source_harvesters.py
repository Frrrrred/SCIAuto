"""Offline contract tests for the standard bibliographic adapters."""
import unittest
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

from workbench.mcp_providers.search_coverage import observe_source, search_result
from workbench.mcp_providers.source_harvesters import _search_single_source as search


class SourceHarvesters(unittest.TestCase):
    def read(self, source, payload, year="", limit=1):
        fetch = Mock(return_value=payload)
        rows = search(source, "a/b & c", limit, year, fetch)
        self.assertEqual(fetch.call_count, 1)
        self.url = urlsplit(fetch.call_args.args[0])
        self.params = parse_qs(self.url.query)
        return rows

    def test_crossref_filters_and_posted_date_with_individual_and_group_authors(self):
        for source, prefix in [("crossref", ""),("acm","10.1145"),("biorxiv","10.1101"),("medrxiv","10.1101")]:
            with self.subTest(source=source):
                doi = (prefix or "10.1000") + "/example"
                row = dict(title="Full title", DOI="doi: " + doi.upper(),
                           resource={"primary":{"URL":f"https://www.{source}.org/content/{doi}"}},
                           author=[None,{"given":"A","family":"B"},{"name":"Group"}],
                           issued={"date-parts":[[1995]]},published={"date-parts":[[2020]]},
                           posted={"date-parts":[[2019]]})
                item, = self.read(source, {"message":{"items":[None, {}, row]}})
                self.assertEqual((item["title"],item["doi"],item["authors"]),("Full title", doi, ["A B","Group"]))
                self.assertEqual(item["year"],2019 if prefix=="10.1101" else 2020)
                self.assertEqual(self.params.get("filter"), ["prefix:"+prefix] if prefix else None)
                self.assertEqual(item["source"],source)
                self.assertEqual(bool(item["openAccessUrl"]),bool(prefix))

    def test_shared_preprint_prefix_does_not_establish_the_specific_host(self):
        payload = {"message":{"items":[{"title":["Example"],"DOI":"10.1101/paper"}]}}
        row, = self.read("medrxiv", payload)
        self.assertEqual(row["openAccessUrl"], "")
        self.assertEqual(row["doi"], "10.1101/paper")

    def test_same_title_without_a_stable_id_needs_corroborating_metadata(self):
        rows=[{"title":"Repeated"} for _ in range(2)]
        rows += [dict(title="Study", authors=["A"], year=year) for year in (2020,2020,2021)]
        result=search_result("q", ["crossref"], 7, "", {"crossref":(rows,"complete",None,None,[])},"trial",0)
        self.assertEqual([r.get("year") for r in result["items"]],[None,None,2020,2021])

    def test_openalex_rejects_damaged_hits_before_year_and_limit(self):
        raw = {"results":[None, {"title":{}}, {"title":"old", "publication_year":2018},
                          {"title":"  ", "id":"W9", "display_name":" Study ", "doi":{"id":"unknown"},
                           "publication_year":"2020", "authorships":[{},None,{"author":{"display_name":"A"}}],
                           "open_access":[], "cited_by_count":"bad"}]}
        rows, state, _, _, calls = observe_source(search, "openalex", "q", 1, "2020-2021", lambda url: raw)
        self.assertEqual((state, calls[0]["rawCount"]),("partial",4))
        item, = rows
        self.assertEqual((item["id"],item["title"],item["doi"],item["authors"]),("W9","Study","",["A"]))
        self.assertIsNone(item["citedByCount"])
        self.assertEqual(parse_qs(urlsplit(calls[0]["url"]).query)["filter"],["publication_year:2020-2021"])

    def test_semantic_scholar_keeps_zero_and_missing_counts_distinct(self):
        row=dict(title="Title", paperId="abc", externalIds={"DOI":"https://doi.org/10.1000/Ab"},
                 authors=[{"name":str(i)} for i in range(14)],year=2020,citationCount=0,
                 openAccessPdf={"url":"https://example.invalid/full"})
        a,b = self.read("semantic_scholar",{"data":[row,dict(row,paperId="def",citationCount="unknown",
                        externalIds=[],openAccessPdf=12)]},"2020",limit=3)
        self.assertEqual(self.params["year"],["2020"])
        self.assertEqual((a["id"],a["doi"],a["citedByCount"]),("abc","10.1000/ab",0))
        self.assertEqual(len(a["authors"]),8)
        self.assertIsNone(b["citedByCount"])
        self.assertEqual((b["openAccessUrl"],b["doi"]),("",""))

    def test_dblp_zenodo_doaj_and_europepmc_wire_shapes(self):
        expected = "https://example.invalid/full"
        cases = {
            "dblp":{"result":{"hits":{"hit":[{"info":dict(title="T.",authors={"author":{"text":"A"}},
                                                          year="2020",ee=[expected])}]}}},
            "zenodo":{"hits":{"hits":[dict(metadata={"title":"T","publication_date":"2020-05","creators":[{"name":"A"}]},
                        files=[None,{"key":"bad.pdf"},{"key":"doc.PDF","links":{"self":expected}}])]}},
            "doaj":{"results":[{"bibjson":dict(title="T",author=[{"name":"A"}], year="2020",
                    identifier=[{"type":"doi","id":"10.1234/XYZ"}],link=[{"type":"fulltext","url":expected}])}]},
            "europepmc":{"resultList":{"result":[dict(title="T.",authorString="A, ",pubYear="2020",
                        citedByCount="2",pmcid="PMC42")]}},
        }
        for name,payload in cases.items():
            with self.subTest(source=name):
                row,=self.read(name,payload)
                self.assertEqual((row["title"],row["authors"],row["year"]),("T",["A"],2020))
                if name=="europepmc":
                    self.assertIn("PMC42",row["openAccessUrl"])
                    self.assertEqual(row["citedByCount"],2)
                else:
                    self.assertEqual(row["openAccessUrl"],expected)
                if name=="doaj":
                    self.assertIn("a%2Fb%20%26%20c",self.url.path)
                    self.assertEqual(row["doi"],"10.1234/xyz")

    def test_ncbi_two_stage_identity_and_empty_window(self):
        for db in ("pubmed","pmc"):
            self.assertEqual(self.read(db,{"esearchresult":{"idlist":[]}}),[])
            fetch=Mock(side_effect=[{"esearchresult":{"idlist":[None, "x",42,"42","7"]}},
                {"result":{"42":{"title":"T.","pubdate":"Dec 1880","authors":[{"name":"A"}],
                 "articleids":[{"idtype":"doi","value":"10.1234/a"}]},"7":{"uid":"8","title":"Wrong"}}}])
            row,=search(db,"cat",4,"",fetch)
            self.assertEqual((row["id"], row["year"], row["doi"]),("42",1880,"10.1234/a"))
            self.assertEqual(parse_qs(urlsplit(fetch.call_args.args[0]).query)["id"],["42,7"])
            self.assertEqual(bool(row["openAccessUrl"]),db=="pmc")

    def test_atom_legacy_identifier_and_malformed_feed_receipt(self):
        raw = b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title> T  X </title>' \
              b'<id>http://arxiv.org/abs/math/0301001v2</id><published>2003-01-01</published>' \
              b'<summary> X </summary><author><name>A</name></author></entry></feed>'
        row,=self.read("arxiv",raw)
        self.assertEqual((row["arxivId"],row["doi"],row["title"]),("math/0301001","10.48550/arxiv.math/0301001","T X"))
        self.assertTrue(row["texSourceUrl"].endswith("/math/0301001"))
        bad=raw.replace(b"http://arxiv.org/abs/math/0301001v2",b"https://arxivXorg/abs/0301.0001")
        self.assertEqual(self.read("arxiv",{"xml":bad})[0]["doi"],"")
        result=observe_source(search,"arxiv","q",2,"",lambda url:b"<feed>")
        self.assertEqual(result[1],"failed")
        self.assertEqual(len(result[-1]),1)

    def test_identifier_precedes_title_and_is_scoped_to_its_provider(self):
        notes = [{"id":key, "content":{"title":{"value":"Shared title"},"authors":{"value":["A"]}}}
                 for key in ("a","b","a")]
        other = {"data":[{"paperId":"a","title":"Shared title"}]}
        responses = {s:observe_source(search,s,"q",8,"",lambda url:payload)
                     for s,payload in (("openreview",{"notes":notes}),("semantic_scholar",other))}
        result=search_result("q",list(responses),8,"",responses,"trial",0)
        self.assertEqual([(r["source"],r["id"]) for r in result["items"]],
                         [("openreview","a"),("openreview","b"),("semantic_scholar","a")])
        self.assertEqual([len(r["origins"]) for r in result["items"]],[1,1,1])

    def test_no_fetch_for_invalid_or_empty_search(self):
        fetch=Mock(side_effect=AssertionError("unexpected transport"))
        self.assertEqual(search("unknown","q",1,"",fetch),[])
        self.assertEqual(search("crossref","q",0,"",fetch),[])
        self.assertEqual(search("crossref","q",0,"2024-1990",fetch),[])
        with self.assertRaises(ValueError):
            search("openalex","q",2,"2024-1990",fetch)
        fetch.assert_not_called()
