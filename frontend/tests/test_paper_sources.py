import json
from unittest import TestCase
from unittest.mock import patch
from local_paper_ids import identify
from local_paper_sources import publication,resolve
import local_paper_shelf as shelf

class Identity(TestCase):
    def test_supported_inputs_and_unsupported_links(self):
        pairs={"https://pubmed.ncbi.nlm.nih.gov/123/":("pmid","123"),"https://openalex.org/W11":("openalex","W11"),"PMC321":("pmcid","PMC321"),"https://www.science.org/doi/full/10.1126/a":("doi","10.1126/a"),"https://journals.plos.org/plosone/article?id=10.1371%2Fjournal.pone.1234567":("doi","10.1371/journal.pone.1234567"),"https://www.nature.com/articles/Sky":("doi","10.1038/sky"),"https://arxiv.org/pdf/astro-ph/0108052v1":("arxiv","astro-ph/0108052v1")}
        for source,target in pairs.items():
            self.assertEqual(identify(source),target)
        for bad in ("http://example.org/paper","https://openalex.org/Q1","https://www.nature.com/search","https://doi.org/unknown","not a title","https://openalex.org@localhost/W1","10.48550/arXiv.1908.05482v99"):
            with self.subTest(bad=bad),self.assertRaises(ValueError):identify(bad)

    def test_pdf_checks_full_version_title_and_registry_marker(self):
        pre=dict(id="arxiv:1908.05482v1",title="Diffuse light near cities")
        pub=dict(id="doi:10.1234/sky",title="Diffuse light near cities")
        shelf.check_page(pre,pre["title"])
        shelf.check_page(pre,pre["title"]+" arXiv:1908.05482v1 [astro-ph]")
        shelf.check_page(pub,pub["title"]+" doi:10.1234/sky")
        for rec,first in [(pre,pre["title"]+" arXiv:1908.05482v10 [astro-ph]"),(pre,"Unrelated work"),(pub,pub["title"]+" https://doi.org/10.1234/sky2"),(pub,"Unrelated article. References: doi:10.1234/sky")]:
            with self.subTest(first=first),self.assertRaises(ValueError):shelf.check_page(rec,first)

    def test_publication_deposited_relation_and_wrong_doi(self):
        meta={"message":{"title":["T"],"type":"journal-article","DOI":"10.1234/j","relation":{"has-preprint":[{"id":"10.1234/a","id-type":"doi"}]}}}
        out=publication("10.1234/j",lambda _:json.dumps(meta).encode())
        self.assertEqual(["doi:10.1234/a"],out["preprints"])
        with self.assertRaises(ValueError):publication("10.1234/other",lambda _:json.dumps(meta).encode())

    def test_publisher_and_openalex_mismatches_are_not_aliases(self):
        for url in ("https://journals.plos.org/plosone/article?id=10.1038/foreign","https://www.science.org/doi/10.1038/wrong"):
            with self.assertRaises(ValueError):identify(url)
        obj={"id":"https://openalex.org/W8","doi":"10.1234/sky","ids":{"openalex":"https://openalex.org/W1","doi":"10.1234/sky"}}
        def read(url):
            if "openalex.org" in url:return json.dumps(obj).encode()
            return b'{"message":{"DOI":"10.1234/sky","title":["Work"]}}'
        with self.assertRaises(ValueError):resolve("openalex","W1",read)

    def test_only_confirmed_external_work_is_accepted(self):
        data={"id":"https://openalex.org/W2","doi":"https://doi.org/10.1234/sky","ids":{"openalex":"https://openalex.org/W2","doi":"https://doi.org/10.1234/sky"}}
        for k,v in (("openalex","W3"),("pmid","12")):
            with self.assertRaises(ValueError):resolve(k,v,lambda _:json.dumps(data).encode())

