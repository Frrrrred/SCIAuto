import unittest
from local_public_sources import parse_article, page_for
from local_public_desk import verdict
from local_bibliography import merge, normalized_doi, packet
from email.message import Message
from io import BytesIO
from unittest.mock import Mock

XML=b"""<article><front><article-meta><article-id pub-id-type="doi">10.1371/journal.pone.12345</article-id><permissions><license><license-p>Creative Commons Attribution License</license-p></license></permissions></article-meta></front><body><sec><title>Results</title><p>Our two cohorts showed an association between deposits and citations after adjustment.</p><p>The design did not establish a causal relationship.</p></sec></body></article>"""
DOI="10.1371/journal.pone.12345"
class PublicLiterature(unittest.TestCase):
    def test_download_receipt_keeps_public_request_and_omits_redirect_query(self):
        origin="https://journals.plos.org/plosone/article/file?id=sample&type=printable"
        target="https://cdn.example.test/file.pdf"
        reply=Mock(read=BytesIO(b"sample").read,headers=Message(),status=200)
        reply.geturl.return_value=target+"?X-Amz-Signature=dummy#temporary"
        metadata,body=packet(origin,reply,100)
        self.assertEqual(origin,metadata["url"])
        self.assertEqual(target,metadata["final"])
        self.assertEqual(b"sample",body)
    def test_early_plos_attribution_license_keeps_full_article_scope(self):
        grant = (b"This is an open-access article distributed under the terms of the Creative Commons "
                 b"Attribution License, which permits unrestricted use, distribution, and reproduction "
                 b"in any medium, provided the original work is properly cited.")
        raw = XML.replace(b"Creative Commons Attribution License", grant)
        self.assertIsNone(parse_article(raw,DOI)["licenseUrl"])
        with self.assertRaises(ValueError):
            parse_article(raw.replace(grant,b"Only the abstract: "+grant),DOI)

    def test_wrong_article_or_unsupported_claim_cannot_be_supported(self):
        value=parse_article(XML,DOI)
        paragraph=value["paragraphs"][0]["text"]
        self.assertEqual("原文支持",verdict(paragraph,paragraph))
        self.assertEqual("证据不足",verdict("Deposits caused an increase.",paragraph))
        with self.assertRaises(ValueError):parse_article(XML,"10.1371/journal.pone.54321")
    def test_original_anchor_needs_a_unique_physical_page(self):
        p=parse_article(XML,DOI)["paragraphs"][0]["text"]
        self.assertEqual(2,page_for(p,["Introduction",p]))
        self.assertIsNone(page_for(p,[p,p]))
        self.assertIsNone(page_for(p,["unrelated"]))
    def test_doi_merges_provenance_not_titles(self):
        first={"doi":DOI,"title":"one","source":"Crossref","id":DOI}
        second=dict(first,title="slightly different",source="OpenAlex",id="W1")
        other=dict(first,doi=DOI+"1")
        records=merge([dict(first,doi=""),first,second,first,other])
        self.assertEqual(2,len(records))
        self.assertEqual(2,len(records[0]["origins"]))
        self.assertEqual(DOI,normalized_doi("https://doi.org/"+DOI.upper()))
