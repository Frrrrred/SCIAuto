"""Offline OpenAlex receipts through the real JSON-RPC tool boundary."""
from unittest import TestCase
from urllib.parse import parse_qs, urlsplit

from workbench.research_mcp_server import handle_jsonrpc_message


class CitationGraph(TestCase):
    def call_graph(self, *replies, identifier="W1", direction="referenced", **args):
        self.requests = []
        fixtures = iter(replies)

        def fetch(url, **kwargs):
            self.requests.append(url)
            return next(fixtures)

        params = dict(name="paper_citation_graph", arguments=dict(
            identifier=identifier, direction=direction, **args))
        return handle_jsonrpc_message(dict(jsonrpc="2.0", id=3, method="tools/call", params=params),
                                      fetch_fn=fetch)

    def test_errors_are_not_evidence_of_no_references(self):
        for source in ({"error":"service unavailable"}, {"id":"W1"},
                       {"id":"W2", "referenced_works":[]}, {"id":"W1", "referenced_works":None}):
            with self.subTest(source=source):
                result = self.call_graph(source)
                self.assertTrue(result["result"]["isError"])
                self.assertEqual(len(self.requests), 1)
        for batch in ({}, {"error":"quota"}, {"results":None}):
            self.assertTrue(self.call_graph({"id":"W1"}, batch, direction="citing")["result"]["isError"])

    def test_confirmed_empty_has_a_source_and_count(self):
        graph = self.call_graph({"id":"https://openalex.org/W1", "referenced_works":[]})
        result = graph["result"]["structuredContent"]
        self.assertEqual((result["count"],result["items"]), (0, []))
        self.assertEqual(result["coverage"]["status"], "complete")
        self.assertEqual(result["openalexId"], "W1")
        self.assertEqual(len(self.requests), 1)

    def test_reference_ids_are_traceable_and_not_replaced_by_unrelated_items(self):
        work = {"id":"W1", "referenced_works":["https://openalex.org/W2","W3","W4","W5"]}
        batch = {"results":[{"id":"W4","title":"B"}, {"id":"W8","title":"Mismatch"},
                            {"id":"W2","title":"A","doi":"https://doi.org/10.1111/a"}]}
        result = self.call_graph(work, batch, max_results=3)["result"]["structuredContent"]
        self.assertEqual([row["openalexId"] for row in result["items"]], ["W2","W4"])
        self.assertEqual(result["items"][0]["doi"], "10.1111/a")
        self.assertEqual(result["count"], 2)
        self.assertEqual(result["coverage"]["status"], "partial")
        self.assertEqual(result["coverage"]["missingIds"], ["W3"])
        self.assertTrue(result["coverage"]["truncated"])

    def test_citing_total_and_unknown_total_are_distinct(self):
        work = {"id":"W1", "doi":"https://doi.org/10.1234/abc"}
        for meta, state in (({"count":1},"complete"), ({"count":20},"partial"), ({},"unknown")):
            batch = {"results":[{"id":"W3", "title":"P"}], "meta":meta}
            result = self.call_graph(work, batch, direction="citing", identifier="doi:10.1234/ABC")
            self.assertEqual(result["result"]["structuredContent"]["coverage"]["status"], state)
            self.assertEqual(parse_qs(urlsplit(self.requests[-1]).query)["filter"], ["cites:W1"])
        self.assertTrue(self.call_graph(work, {"results":[]}, identifier="10.1234/xyz", direction="citing")["result"]["isError"])
        self.assertEqual(len(self.requests), 1)

    def test_invalid_request_does_not_query_an_unintended_direction(self):
        for args in ({"direction":"wrong"}, {"identifier":"paper title"}, {"max_results":True},
                     {"max_results":0}, {"max_results":26}):
            self.assertTrue(self.call_graph({"id":"W1","referenced_works":[]}, **args)["result"]["isError"])
            self.assertFalse(self.requests)

    def test_result_limits_do_not_imply_exhaustive_retrieval(self):
        for limit in (1, 25):
            rows = [{"id": f"W{i + 2}"} for i in range(limit)]
            for meta, status, truncated in (({"count":limit}, "complete", False), ({}, "unknown", True)):
                graph = self.call_graph({"id":"W1"}, {"results":rows, "meta":meta},
                                        direction="citing", max_results=limit)
                result = graph["result"]["structuredContent"]
                self.assertEqual(result["count"], limit)
                self.assertEqual(result["coverage"]["status"], status)
                self.assertIs(result["coverage"]["truncated"], truncated)
        graph = self.call_graph({"id":"W1"}, {"results":[{}]}, direction="citing")
        self.assertEqual(graph["result"]["structuredContent"]["coverage"]["status"], "partial")
