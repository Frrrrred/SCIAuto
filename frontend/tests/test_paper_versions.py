import json
from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch
from local_paper_ids import identify
from local_paper_sources import resolve
import local_paper_shelf as shelf

BASE="1908.05482"
DOI="10.1234/sky"
TITLE="Diffuse light near cities"

def page(base,version,pdf,doi=DOI):
    return (f'<meta name="citation_title" content="{TITLE}"><meta name="citation_arxiv_id" content="{base}">'
            f'<meta name="citation_doi" content="{doi}"><strong>[v1]</strong><strong>[v{version}]</strong><a href="/pdf/{pdf}">View PDF</a>').encode()

def data(url):
    if "api.datacite.org" in url:return json.dumps({"data":{"attributes":{"doi":"10.48550/arxiv."+BASE,"url":"https://arxiv.org/abs/"+BASE,"relatedIdentifiers":[{"relatedIdentifierType":"DOI","relationType":"IsVersionOf","relatedIdentifier":DOI}]}}}).encode()
    if "arxiv.org/abs/" in url:return page(BASE,2,url.split("/")[-1])
    if "api.openalex.org" in url:return json.dumps({"id":"https://openalex.org/W1","doi":DOI,"ids":{"openalex":"https://openalex.org/W1","pmid":"https://pubmed.ncbi.nlm.nih.gov/1","doi":DOI}}).encode()
    if "idconv" in url:return json.dumps({"records":[{"pmcid":"PMC2","doi":DOI}]}).encode()
    return json.dumps({"message":{"DOI":DOI,"type":"journal-article","title":[TITLE]}}).encode()

class Versions(TestCase):
    def test_registry_mapping_to_specific_version_and_unversioned_series(self):
        for key in ["PMID:1","PMC2","W1","doi:"+DOI]:
            work=resolve(*identify(key),data)
            self.assertEqual("doi:"+DOI,work["id"]);self.assertEqual(TITLE,work["title"])
        for text,target in [("arXiv:"+BASE+"v1",BASE+"v1"),("arXiv:"+BASE,BASE+"v2"),("10.48550/arxiv."+BASE,BASE+"v2")]:
            work=resolve(*identify(text),data)
            self.assertEqual("arxiv:"+target,work["id"])
            self.assertEqual(["doi:"+DOI],work["related"])
            self.assertEqual("https://arxiv.org/pdf/"+target,work["pdf"])
        self.assertEqual(["doi:"+DOI],work["seriesRelated"])

    def test_wrong_or_missing_source_identity_does_not_alias(self):
        bad=[("arXiv:"+BASE+"v4",page(BASE,2,BASE+"v1")),
             ("arXiv:"+BASE+"v1",page(BASE,1,BASE+"v2")),
             ("arXiv:"+BASE,page("1908.22222",1,BASE)),
             ("PMC2",b'{"records":[]}'),
             ("10.48550/arxiv."+BASE,b'{"data":{"attributes":{"doi":"wrong","url":"x"}}}')]
        for text,raw in bad:
            with self.subTest(text=text),self.assertRaises(ValueError):resolve(*identify(text),lambda _:raw)

    def test_series_relations_keep_each_revision_and_evidence_identity(self):
        works=[{"id":"arxiv:"+BASE+"v1"},{"id":"arxiv:"+BASE+"v2"},{"id":"doi:"+DOI},{"id":"doi:10.1234/sky2"}]
        edges=[("arxiv-series:"+BASE,"doi:"+DOI,"DataCite","r"),("arxiv:"+BASE+"v1","doi:"+DOI,"arXiv","s")]
        shelf.bind_edges(works,edges)
        self.assertEqual(["r","s"],[v["sha"] for v in works[0]["evidence"]])
        self.assertEqual(["r"],[v["sha"] for v in works[1]["evidence"]]);self.assertEqual([],works[3]["evidence"])

    def test_registry_relation_uses_datacite_receipt_after_external_id_lookup(self):
        import sqlite3
        key="arxiv:"+BASE+"v1"
        srcs=["https://api.openalex.org/works/W1","https://api.datacite.org/dois/10.48550/arxiv."+BASE,"https://arxiv.org/abs/"+BASE]
        seen=[(dict(url=url,sha256=str(i)),b"") for i,url in enumerate(srcs)]
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE paper_edges "+shelf.TABLES["paper_edges"])
            shelf.register_edges(db,dict(id=key,related=["doi:"+DOI],seriesRelated=["doi:"+DOI]),seen)
            results=dict(db.execute("SELECT pre,source FROM paper_edges"))
            self.assertEqual(srcs[1],results["arxiv-series:"+BASE])
            self.assertEqual(srcs[2],results[key])

    def test_pdf_cache_and_checked_redirect(self):
        raw=b"%PDF-fixture";url="https://arxiv.org/pdf/"+BASE+"v1"
        record=dict(id="arxiv:"+BASE+"v1",title=TITLE,pdf=url)
        meta=dict(status=200,final=url,sha256=sha256(raw).hexdigest())
        with patch.object(shelf.catalog,"fetch",return_value=(meta,raw)),patch.object(shelf,"engine",return_value={"pages":[TITLE]}):
            self.assertEqual((raw,1,meta|{"doiIdentityVersion":2,"metadataDoi":""}),shelf.fetch_pdf(record))
        with patch.object(shelf.catalog,"fetch",return_value=(meta|{"final":url+"0"},raw)),self.assertRaises(ValueError):
            shelf.fetch_pdf(record)

