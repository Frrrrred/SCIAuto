import base64
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from local_backend import Library
import local_public_library as store
import local_public_sources as sources
import local_supplements as files
from local_public_desk import PublicDesk, anchor
from local_project_reading import doi_value, verified_bytes
from local_pdf_markup import SCHEMA as MARKUP

DOI="10.1371/journal.pone.12345"
LINE="The synthetic sky measurements use exactly seven observations in this example."
XML=('<article><front><article-meta><article-id pub-id-type="doi">'+DOI+'</article-id>'
     '<permissions><license><license-p>Creative Commons Attribution License</license-p></license></permissions>'
     '</article-meta></front><body><sec><title>Results</title><p>'+LINE+'</p></sec></body></article>').encode()
PDF=b"%PDF-example"
def digest(raw):return hashlib.sha256(raw).hexdigest()


class ReadingTests(TestCase):
    def setUp(self):
        self.lib=Library(Path(self.enterContext(TemporaryDirectory())),[])
        self.key=self.lib.create("天光")["id"]
        self.source,self.target=[self.lib.new_chat(self.key)["id"] for _ in range(2)]
        self.file=b"counts,7";self.url="https://example.org/sky.csv"
        self.sha=digest(PDF)
        with self.lib.selected(self.key) as scope:
            desk=PublicDesk(scope,self.lib.member_key,self.source)
            with store.transaction(desk,True) as db:
                work=dict(doi=DOI,authors=["Tester"],title="Synthetic study",year=2026)
                db.execute("INSERT INTO lit_queries VALUES(?,?,?,?,?,?,?,?)",("q",self.source,"q","q","all","today","[]",store.dump([work])))
                rows=sources.bind_pages(sources.parse_article(XML,DOI)["paragraphs"],[LINE])
                db.execute("INSERT INTO research_pdfs VALUES(?,?,?,?,?)",(self.sha,PDF,store.dump([LINE]),"Study","Tester"))
                db.execute("INSERT INTO research_library VALUES(?,?,?)",(self.source,self.sha,"sky.pdf"))
                meta=store.dump({"xml":{"url":"https://example.org/sky.xml"},"article":{"supplements":[]}})
                db.execute("INSERT INTO lit_editions VALUES(?,?,?,?,?,?,?)",("saved",DOI,self.sha,digest(XML),XML,meta,store.dump(rows)))
                token=anchor({"id":"saved","doi":DOI},rows[0])
                db.execute("INSERT INTO lit_citations VALUES(?,?,?,?,?,?,?,?,?)",("note",self.source,"q",DOI,"saved",1,token,LINE,"seven"))
                files.ensure_tables(db,True)
                entry=dict(url=self.url,sha=digest(self.file),name="sky.csv",source="https://example.org",bytes=len(self.file))
                files.add_version(db,(self.source,DOI),entry,self.file)
                db.execute("CREATE TABLE "+MARKUP)
                mark=store.dump(dict(page=1,note="check scale",quote=LINE))
                db.execute("INSERT INTO pdf_markup VALUES(?,?,?,?,?,?,?,?)",(self.source,self.sha,1,mark,"today","sky.pdf",digest(b"marked"),b"marked"))
        self.scope=(self.key,self.target)

    def test_versions_survive_changed_screen_and_reopen(self):
        result=self.lib.reading_lookup(*self.scope,"https://doi.org/"+DOI.upper())
        self.assertEqual(("note","seven","saved"),tuple(result["notes"][0][k] for k in ("id","note","edition")))
        self.assertEqual(1,len(result["files"]));self.assertEqual("check scale",result["marks"][0]["note"])
        self.assertEqual(1,len(self.lib.reading_history(*self.scope)["items"]))
        got=self.lib.reading_note(*self.scope,DOI,self.source,"note")
        self.assertEqual((LINE,1,digest(XML)),(got["passage"]["text"],got["passage"]["page"],got["xmlSha"]))
        file=self.lib.reading_file(*self.scope,DOI,self.source,self.url,digest(self.file),None)
        self.assertEqual(self.file,base64.b64decode(file["data"]))
        mark=self.lib.reading_mark(*self.scope,DOI,self.source,self.sha,1)
        self.assertEqual(b"marked",base64.b64decode(mark["pdf"]))

    def test_wrong_project_conversation_doi_and_revision(self):
        other=self.lib.create("对照")["id"];chat=self.lib.new_chat(other)["id"]
        result=self.lib.reading_lookup(other,chat,DOI)
        self.assertEqual([[],[],[]],[result[k] for k in ("notes","files","marks")])
        self.assertEqual([],self.lib.reading_history(*self.scope)["items"])
        with self.assertRaises(PermissionError):self.lib.reading_note(other,chat,DOI,self.source,"note")
        with self.assertRaises(KeyError):self.lib.reading_note(*self.scope,DOI,self.target,"note")
        with self.assertRaises(KeyError):self.lib.reading_note(*self.scope,DOI+"x",self.source,"note")
        with self.assertRaises(ValueError):self.lib.reading_file(*self.scope,DOI+"x",self.source,self.url,digest(self.file),None)
        with self.assertRaises(ValueError):self.lib.reading_mark(*self.scope,DOI+"x",self.source,self.sha,1)
        with self.assertRaisesRegex(ValueError,"有效的批注版本"):self.lib.reading_mark(*self.scope,DOI,self.source,self.sha,0)
        for rev in (True,2):
            with self.subTest(rev=rev),self.assertRaises((ValueError,KeyError)):self.lib.reading_mark(*self.scope,DOI,self.source,self.sha,rev)
        with self.assertRaises(ValueError):doi_value("PMID:123")
        with self.assertRaises(ValueError):verified_bytes(b"other",digest(self.file))

    def test_corrupt_pinned_material_is_refused(self):
        with self.lib.selected(self.key) as (proj,lease,_),proj.transaction(write=True) as db:
            db.execute("UPDATE lit_editions SET xml=?",(XML+b" ",))
            db.execute("UPDATE sup_originals SET data=?",(b"bad",))
            db.execute("UPDATE pdf_markup SET pdf=?",(b"bad",))
        with self.assertRaises(ValueError):self.lib.reading_note(*self.scope,DOI,self.source,"note")
        with self.assertRaises(ValueError):self.lib.reading_file(*self.scope,DOI,self.source,self.url,digest(self.file),None)
        with self.assertRaises(ValueError):self.lib.reading_mark(*self.scope,DOI,self.source,self.sha,1)
