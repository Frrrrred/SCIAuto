"""Network-free contracts for the six extension adapters and the public coverage recorder."""
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from workbench.mcp_providers.extended_sources import EXTENDED_SOURCES, search_extended_source
from workbench.mcp_providers.search_coverage import observe_source, search_result
from workbench.mcp_providers.source_harvesters import _search_single_source


class ExtendedSources(TestCase):
    def read(self, source, payload, *, year="", limit=2):
        fetch = Mock(return_value=payload)
        records = search_extended_source(source, "science & data", limit, year, fetch)
        fetch.assert_called_once()
        url = urlsplit(fetch.call_args.args[0])
        self.assertEqual(url.scheme, "https")
        self.assertIn(["science & data"], parse_qs(url.query).values())
        return records

    def test_wire_formats_keep_provenance_and_normalize_author_and_doi(self):
        title, url = "A paper", "https://example.invalid/paper.pdf"
        doi = "https://doi.org/10.1234/ABC"
        fixtures = {
            "core": {"results": [dict(title=title, authors=[{"name": "A B"}], yearPublished="2021",
                                      downloadUrl=url, doi=doi)]},
            "hal": {"response": {"docs": [dict(title_s=[None, title], authFullName_s="A B", doiId_s=[doi],
                                               producedDateY_i=2021, fileMain_s=url)]}},
            "openaire": {"results": [dict(mainTitle=title, authors=[{"fullName": "A B"}],
                                          publicationDate="2021-10-23", bestAccessRight={"url": url},
                                          pids=[{"scheme": "DOI"}, {"scheme": "doi", "value": doi}])]},
            "iacr": {"papers": [dict(title=title, authors=["A B"], doi=doi, year="2021", pdfUrl=url)]},
            "chemrxiv": {"itemHits": [{"item": dict(title=title, authors=[dict(firstName="A", lastName="B")],
                                                    doi=doi, publishedDate="2021-01-01",
                                                    asset={"original": {"url": url}})}]},
            "base": {"results": [dict(display_name=title, authorships=[{"author": {"display_name": "A B"}}],
                                      doi=doi, publication_year=2021, open_access={"oa_url": url})]},
        }
        self.assertEqual(set(fixtures), set(EXTENDED_SOURCES))
        for source, payload in fixtures.items():
            with self.subTest(source=source):
                self.assertEqual(self.read(source, payload), [
                    dict(title=title, authors=["A B"], year=2021, doi="10.1234/abc", openAccessUrl=url, source=source)
                ])

    def test_invalid_hits_do_not_spend_the_limit_or_corrupt_other_records(self):
        invalid = [None, {"title": "  "}, {"title": {"text": "bad"}}]
        good = dict(title="Usable", authors=[None, {}, {"name": " Ada "}] + list("123456789"), doi={})
        rows = self.read("core", {"results": invalid + [good, {"title": "Next"}]}, limit=1)
        self.assertEqual(rows, [dict(title="Usable", authors=["Ada", *"1234567"], doi="", year=None,
                                     openAccessUrl="", source="core")])

    def test_damaged_optional_metadata_never_becomes_fabricated_text(self):
        for source, fields in (
            ("openaire", dict(bestAccessRight={}, authors=[{}], pids=42)),
            ("chemrxiv", dict(asset={"original": True}, authors=[{"lastName": None}])),
            ("base", dict(authorships=[1, {"author": 3}], open_access=True)),
            ("hal", dict(doiId_s=["not a DOI"], fileMain_s={"url": "invalid"})),
            ("iacr", dict(id="../invalid", year=True)),
        ):
            with self.subTest(source=source):
                item, = self.read(source, {"results": [dict(title="Paper", **fields)]})
                self.assertEqual((item["authors"], item["openAccessUrl"], item["doi"], item["year"]),
                                 ([], "", "", None))

    def test_date_filter_precedes_limit_including_pre_1900_and_boundaries(self):
        rows = {"results": [dict(title=str(i), publicationDate=i) for i in (None, 1898, "1899-03-01", 1900, 1901)]}
        self.assertEqual([r["year"] for r in self.read("openaire", rows, year="1899-1900")], [1899, 1900])
        self.assertEqual(self.read("openaire", rows, year="1901", limit=1)[0]["year"], 1901)
        # Even an open lower bound must not infer a date for undated records.
        self.assertEqual([r["year"] for r in self.read("openaire", rows, year="0000-1900")], [1898, 1899])

    def test_unknown_source_empty_request_and_invalid_year_do_not_call_upstream(self):
        fetch = Mock(side_effect=AssertionError("unnecessary upstream request"))
        for source, limit in (("unknown", 5), ("core", 0), ("base", -1)):
            self.assertEqual(search_extended_source(source, "q", limit, "", fetch), [])
        for year in ("2023-2022", "2023-2"):
            with self.assertRaises(ValueError):
                search_extended_source("hal", "q", 1, year, fetch)
        fetch.assert_not_called()

    def test_base_uses_the_primary_title_and_requests_publication_year_filter(self):
        fetch = Mock(return_value={"results": [dict(title="Primary", display_name="Alias", publication_year=2022)]})
        item, = search_extended_source("base", "q", 3, "2021-2023", fetch)
        self.assertEqual(item["title"], "Primary")
        params = parse_qs(urlsplit(fetch.call_args.args[0]).query)
        self.assertEqual(params["filter"], ["is_oa:true,publication_year:2021-2023"])
        self.assertEqual(params["per-page"], ["3"])

    def test_source_specific_fallbacks_and_empty_primary_collection(self):
        item, = self.read("iacr", {"papers": [dict(title="Paper", id="2025/234", doi="DOI: 10.1234/IACR")]})
        self.assertEqual(item["openAccessUrl"], "https://eprint.iacr.org/2025/234.pdf")
        self.assertEqual(item["doi"], "10.1234/iacr")

    def test_collection_selection_agrees_with_coverage_even_when_primary_is_empty(self):
        for source, primary, alternate in (
            ("iacr", lambda rows: {"results": rows}, "papers"),
            ("hal", lambda rows: {"response": {"docs": rows}}, "results"),
            ("chemrxiv", lambda rows: {"itemHits": rows}, "results"),
        ):
            for expected in ("primary", "alternate", None):
                with self.subTest(source=source, expected=expected):
                    payload = primary([{"title": "primary"}] if expected == "primary" else [])
                    if expected:
                        payload[alternate] = [{"title": "alternate"}]
                    items, state, _, _, calls = observe_source(
                        _search_single_source, source, "q", 2, "", lambda url: payload)
                    self.assertEqual([i["title"] for i in items], [expected] if expected else [])
                    self.assertEqual((state, calls[0]["rawCount"]), ("complete", len(items)))

    def test_nullable_chemrxiv_item_does_not_hide_outer_metadata(self):
        rows = self.read("chemrxiv", {"results": [{"title": "Outer", "item": None}]})
        self.assertEqual([row["title"] for row in rows], ["Outer"])

    def test_text_dates_keep_year_without_matching_long_numbers(self):
        for source, key in (("openaire", "publicationDate"), ("chemrxiv", "publishedDate")):
            with self.subTest(source=source):
                rows = [{"title": date, key: date} for date in ("12020", "20201", "Mar 29, 2020")]
                hits = self.read(source, {"results": rows}, year="2020")
                self.assertEqual([(i["title"], i["year"]) for i in hits], [("Mar 29, 2020", 2020)])

    def test_credential_failures_do_not_mislabel_network_or_rate_limit_errors(self):
        for code in (401, 403, 429):
            error = HTTPError("https://example.invalid/?q=401", code, "failure", {}, None)
            self.addCleanup(error.close)
            with self.subTest(code=code), patch.dict("os.environ", {"CORE_API_KEY": ""}):
                with self.assertRaises(PermissionError if code != 429 else HTTPError):
                    search_extended_source("core", "q", 2, "", Mock(side_effect=error))
        error = HTTPError("", 403, "", {}, None)
        self.addCleanup(error.close)
        with patch.dict("os.environ", {"CORE_API_KEY": "test-only"}), self.assertRaises(HTTPError):
            search_extended_source("core", "q", 2, "", Mock(side_effect=error))
        with self.assertRaisesRegex(OSError, "port 4010"):
            search_extended_source("core", "q", 2, "", Mock(side_effect=OSError("port 4010")))

    def test_bad_provider_reply_differs_from_no_hits_and_keeps_raw_count(self):
        def observed(payload):
            return observe_source(_search_single_source, "base", "q", 2, "2024", lambda url: payload)

        self.assertEqual(observed({"results": [], "meta": {"count": 0}})[1], "complete")
        for payload in ({"error": "failed"}, {"results": {}}, None):
            self.assertEqual(observed(payload)[1], "failed")
        raw = {"results": [None, {"title": "old", "publication_year": 2020},
                           {"title": "good", "publication_year": "2024"}]}
        combined = search_result("q", ["base"], 2, "2024", {"base": observed(raw)}, "id", 0)
        self.assertEqual(combined["items"][0]["origins"][0]["provider"], "openalex")
        attempt, = combined["coverage"]["attempts"]
        self.assertEqual((attempt["rawCount"], attempt["normalizedCount"], attempt["state"]), (3, 1, "partial"))
